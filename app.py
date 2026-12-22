"""
app.py - the Slideshow Made Simple window. Start the app by running this file.

The window has four areas:
  - Top bar:  Undo, open / save a slideshow, Help, and a line saying what to do next
  - Step 1:   the photo grid (drag to reorder, rotate, remove)
  - Step 2:   the music list
  - Step 3:   timing, preview, save the video, make a DVD, more settings
On a small screen everything is drawn a little smaller so it still fits.

The real video work happens in engine.py. Slow jobs (making thumbnails,
exporting) run in background threads so the window never freezes.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QSettings, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QIcon, QImage, QKeySequence,
                           QPainter, QPixmap, QTransform)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFrame, QFormLayout,
                               QHBoxLayout, QLabel, QListView,
                               QListWidget, QListWidgetItem, QMainWindow,
                               QMessageBox, QProgressBar, QPushButton,
                               QRadioButton, QScrollArea,
                               QVBoxLayout, QWidget)

import engine

APP_NAME = "Slideshow Made Simple"
GUIDE_FILE = "Slideshow Made Simple - Step by Step Guide.pdf"
UNDO_STEPS = 50
THUMB = 190                                    # thumbnail size in pixels
PHOTO_ROLE = Qt.ItemDataRole.UserRole          # where each item keeps its data
MUSIC_ROLE = Qt.ItemDataRole.UserRole


def ask(parent, text, buttons, icon=QMessageBox.Icon.Question):
    """Show a message with our own plainly worded buttons. Returns the number of the
    one clicked. The last button is the safe one: closing the box counts as clicking it."""
    box = QMessageBox(icon, APP_NAME, text, parent=parent)
    added = [box.addButton(label, QMessageBox.ButtonRole.ActionRole) for label in buttons]
    box.setDefaultButton(added[0])
    box.setEscapeButton(added[-1])
    box.exec()
    clicked = box.clickedButton()
    return added.index(clicked) if clicked in added else len(added) - 1


def plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


# ---------------------------------------------------------------------------
# Background jobs
# ---------------------------------------------------------------------------

def pil_to_qimage(img):
    """Convert a Pillow RGB image to a Qt QImage."""
    data = img.tobytes("raw", "RGB")
    return QImage(data, img.width, img.height, img.width * 3,
                  QImage.Format.Format_RGB888).copy()


class ThumbnailLoader(QThread):
    """Makes thumbnails for a batch of photos, 4 at a time."""
    loaded = Signal(int, QImage)       # photo id, thumbnail
    failed = Signal(int, str)          # photo id, file path

    def __init__(self, jobs):
        super().__init__()
        self.jobs = jobs               # list of (photo id, path)

    def run(self):
        def work(job):
            photo_id, path = job
            if self.isInterruptionRequested():
                return photo_id, path, None
            try:
                return photo_id, path, pil_to_qimage(engine.make_thumbnail(path, THUMB))
            except Exception:
                return photo_id, path, None

        with ThreadPoolExecutor(4) as pool:
            for photo_id, path, image in pool.map(work, self.jobs):
                if self.isInterruptionRequested():
                    return
                if image is None:
                    self.failed.emit(photo_id, path)
                else:
                    self.loaded.emit(photo_id, image)


class MusicLoader(QThread):
    """Measures the length of each MP3."""
    loaded = Signal(str, float)        # path, seconds
    failed = Signal(str)               # path

    def __init__(self, paths):
        super().__init__()
        self.paths = paths

    def run(self):
        with ThreadPoolExecutor(4) as pool:
            for path, seconds in zip(self.paths, pool.map(engine.media_duration, self.paths)):
                if seconds:
                    self.loaded.emit(path, seconds)
                else:
                    self.failed.emit(path)


class ExportWorker(QThread):
    """Runs engine.SlideshowMaker in the background."""
    progress = Signal(float, str)
    succeeded = Signal(str, list)      # output path, skipped files
    failed = Signal(str)               # message for the user
    cancelled = Signal()

    def __init__(self, project, output_path, preview, dvd=False, copy_from=None):
        super().__init__()
        self.copy_from = copy_from     # a finished video to copy to output_path instead
        self.project, self.output_path, self.preview = project, output_path, preview
        self.dvd = dvd                 # True = make a DVD disc image instead of an MP4
        self.maker = None
        self.cancel_requested = False

    def cancel(self):
        self.cancel_requested = True
        if self.maker:
            self.maker.cancel()

    def run(self):
        try:
            if self.copy_from:
                self.maker = engine.FileCopier(self.copy_from, self.output_path,
                                               progress=self.progress.emit)
            elif self.dvd:
                self.maker = engine.DvdMaker(self.project, self.output_path,
                                             progress=self.progress.emit)
            else:
                self.maker = engine.SlideshowMaker(self.project, self.output_path,
                                                   self.preview, progress=self.progress.emit)
            if self.cancel_requested:
                raise engine.ExportCancelled()
            with engine.keep_awake():
                skipped = self.maker.run()
            self.succeeded.emit(self.output_path, skipped)
        except engine.ExportCancelled:
            self.cancelled.emit()
        except engine.ExportError as e:
            self.failed.emit(str(e))
        except Exception as e:
            log_error(traceback.format_exc())
            self.failed.emit(f"Something unexpected went wrong: {e}")


# ---------------------------------------------------------------------------
# Error log (so a problem can be looked at later)
# ---------------------------------------------------------------------------

def log_path():
    folder = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "SlideshowMadeSimple")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "error.log")


def log_error(text):
    try:
        with open(log_path(), "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# The photo grid
# ---------------------------------------------------------------------------

class PhotoGrid(QListWidget):
    """A wrapping grid of thumbnails that can be dragged into a new order."""
    delete_pressed = Signal()

    def __init__(self):
        super().__init__()
        # "List mode" that flows left to right and wraps looks like a grid,
        # and (unlike "icon mode") dragging really changes the order.
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setIconSize(QSize(THUMB, THUMB))
        self.setGridSize(QSize(THUMB + 18, THUMB + 18))
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(True)
        self.setMovement(QListView.Movement.Snap)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_pressed.emit()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.count() == 0:       # friendly message instead of an empty white box
            p = QPainter(self.viewport())
            p.setPen(QColor(INK_SOFT))
            font = QFont(self.font())
            font.setPointSize(16)
            p.setFont(font)
            p.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter,
                       "No photos yet.\n\nClick  “＋ Add photos”  above to choose your pictures.")
            p.end()


def _number_badge(painter, number):
    """Draw the photo's place in the order as a big, easy-to-read number."""
    if not number:
        return
    text = str(number)
    font = QFont("Segoe UI", 15, QFont.Weight.Bold)
    painter.setFont(font)
    width = max(38, painter.fontMetrics().horizontalAdvance(text) + 20)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(ACCENT))
    painter.drawRoundedRect(4, 4, width, 38, 19, 19)
    painter.setPen(QColor("white"))
    painter.drawText(4, 4, width, 38, Qt.AlignmentFlag.AlignCenter, text)


def placeholder_icon(number=0, text="Loading…"):
    pix = QPixmap(THUMB, THUMB)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.fillRect(8, 30, THUMB - 16, THUMB - 60, QColor(228, 231, 236))
    p.setPen(QColor(INK_SOFT))
    p.setFont(QFont("Segoe UI", 12))
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, text)
    _number_badge(p, number)
    p.end()
    return QIcon(pix)


def thumbnail_icon(image, rotation, number=0):
    """Square icon: the thumbnail centred, turned by `rotation`, with its number."""
    pix = QPixmap.fromImage(image)
    if rotation:
        pix = pix.transformed(QTransform().rotate(rotation),
                              Qt.TransformationMode.SmoothTransformation)
    square = QPixmap(THUMB, THUMB)
    square.fill(Qt.GlobalColor.transparent)
    p = QPainter(square)
    p.drawPixmap((THUMB - pix.width()) // 2, (THUMB - pix.height()) // 2, pix)
    _number_badge(p, number)
    p.end()
    return QIcon(square)


# ---------------------------------------------------------------------------
# Look and feel: big text, big buttons, strong contrast
# ---------------------------------------------------------------------------

ACCENT = "#1a56db"          # blue for the main buttons and step numbers
INK = "#14181f"             # main text: near black
INK_SOFT = "#4b5563"        # secondary text, still easy to read on white

STYLE = f"""
* {{ font-family: "Segoe UI"; font-size: 13pt; color: {INK}; }}
QMainWindow, QDialog, QMessageBox {{ background: #eef1f5; }}
QFrame#card {{ background: white; border: 1px solid #cfd6df; border-radius: 14px; }}
QScrollArea, QWidget#right {{ background: transparent; border: none; }}
QLabel#stepNumber {{
    background: {ACCENT}; color: white; font-size: 16pt; font-weight: bold;
    border-radius: 20px; min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px; }}
QLabel#stepTitle {{ font-size: 18pt; font-weight: 600; }}
QLabel#appTitle {{ font-size: 22pt; font-weight: 700; }}
QLabel#soft {{ color: {INK_SOFT}; }}
QLabel#summary {{ font-size: 15pt; font-weight: 600; }}
QLabel#next {{
    background: #fff6d1; border: 2px solid #e2b93b; border-radius: 12px;
    padding: 9px 18px; font-size: 15pt; }}
QLabel#warning {{ color: #a1260d; font-weight: 600; }}

QPushButton {{
    background: white; border: 2px solid #8d99a8; border-radius: 10px;
    padding: 8px 18px; min-height: 34px; }}
QPushButton:hover {{ border-color: {ACCENT}; background: #eaf1ff; }}
QPushButton:pressed {{ background: #d6e4ff; }}
QPushButton:focus {{ border: 3px solid {ACCENT}; }}
QPushButton:disabled {{ color: #9aa3af; border-color: #d6dbe2; background: #f5f6f8; }}
QPushButton#primary {{
    background: {ACCENT}; color: white; border: none; font-size: 17pt; font-weight: 600;
    padding: 14px 24px; }}
QPushButton#primary:hover {{ background: #1648b8; }}
QPushButton#primary:focus {{ border: 3px solid #0b2a6b; }}
QPushButton#primary:disabled {{ background: #a7b7d8; color: #f2f5fa; }}
QPushButton#stepper {{ font-size: 20pt; font-weight: bold; padding: 0;
    min-width: 50px; max-width: 50px; min-height: 50px; max-height: 50px; }}

QListWidget {{ background: white; border: 2px solid #cfd6df; border-radius: 10px; padding: 4px; }}
QListWidget::item {{ border-radius: 8px; padding: 4px; }}
QListWidget::item:selected {{ background: #cfe0ff; border: 3px solid {ACCENT}; color: {INK}; }}
QListWidget::item:hover {{ background: #eef3fb; }}
QListWidget#music::item {{ padding: 8px; }}

QRadioButton, QCheckBox {{ spacing: 10px; }}
QRadioButton::indicator, QCheckBox::indicator {{ width: 24px; height: 24px; }}
QComboBox, QDoubleSpinBox {{
    background: white; border: 2px solid #8d99a8; border-radius: 8px;
    padding: 6px 12px; min-height: 34px; }}
QLabel#seconds {{ font-size: 16pt; font-weight: 600; background: white; min-width: 170px;
    border: 2px solid #8d99a8; border-radius: 8px; padding: 6px 10px; }}
QLabel#seconds:disabled {{ color: #9aa3af; border-color: #d6dbe2; background: #f5f6f8; }}
QComboBox QAbstractItemView {{ font-size: 13pt; }}

QProgressBar {{ min-height: 30px; border: 2px solid #8d99a8; border-radius: 10px;
    background: white; text-align: center; }}
QProgressBar::chunk {{ background: #1a7f37; border-radius: 8px; }}
QToolTip {{ font-size: 12pt; color: {INK}; background: #fffbe6; border: 1px solid #c9b458; }}
"""


def _small_style():
    """The same look with smaller text and tighter buttons, for small screens."""
    small = re.sub(r"font-size: (\d+)pt", lambda m: f"font-size: {round(int(m[1]) * 0.85)}pt", STYLE)
    for normal, tight in (
            ("padding: 8px 18px; min-height: 34px;", "padding: 3px 12px; min-height: 28px;"),
            ("padding: 14px 24px;", "padding: 5px 16px;"),
            ("padding: 9px 18px;", "padding: 5px 14px;"),
            ("border-radius: 20px; min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px;",
             "border-radius: 15px; min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px;"),
            ("min-width: 50px; max-width: 50px; min-height: 50px; max-height: 50px;",
             "min-width: 38px; max-width: 38px; min-height: 38px; max-height: 38px;"),
            ("QListWidget#music::item { padding: 8px; }", "QListWidget#music::item { padding: 3px; }")):
        assert normal in small, normal
        small = small.replace(normal, tight)
    return small


SMALL_STYLE = _small_style()


# ---------------------------------------------------------------------------
# The main window
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings_store = QSettings("SlideshowMaker", "SlideshowMaker")
        self.project_path = None       # where the project was last saved
        self.dirty = False             # unsaved changes?
        self.thumbs = {}               # photo id -> QImage
        self.next_id = 1
        self.loaders = []              # running thumbnail / music loaders
        self.load_failures = []        # files that could not be added
        self.worker = None             # running export
        self.preview_files = []        # previews made this session (deleted on quit)
        self.generation = 0            # goes up each time a project is opened
        self.opening = False           # True while an opened project is loading
        self._renumber_pending = False
        self.history = []              # earlier photo and song lists, for Undo
        self.last_state = ((), ())
        self._joining_songs = False    # several songs added at once are one Undo step
        self.fit_wanted = False        # opened slideshow fits its music, but that is missing
        self.small = None              # True when drawn smaller for a small screen

        self.resize(1400, 950)
        self.setMinimumSize(960, 560)
        self._build_ui()
        self._fit_to_screen()
        self._refresh()
        self._set_dirty(False)

    # -- building the window -------------------------------------------------

    def _card(self, number, title, extra=None):
        """A white panel with a big step number and title (and an optional button
        on the right of the title). Returns (card, layout)."""
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        self.card_layouts.append(layout)
        head = QHBoxLayout()
        head.setSpacing(12)
        badge = QLabel(str(number))
        badge.setObjectName("stepNumber")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_label = QLabel(title)
        title_label.setObjectName("stepTitle")
        head.addWidget(badge)
        head.addWidget(title_label)
        head.addStretch()
        if extra is not None:
            head.addWidget(extra)
        layout.addLayout(head)
        return card, layout

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        self.card_layouts = []
        page = self.page_layout = QVBoxLayout(central)

        # --- Title bar: name of the app, open / save ---------------------------
        top = QHBoxLayout()
        title = QLabel(APP_NAME)
        title.setObjectName("appTitle")
        top.addWidget(title)
        top.addStretch()
        self.open_btn = QPushButton("Open a saved slideshow")
        self.open_btn.clicked.connect(lambda: self.open_project())
        self.save_btn = QPushButton("Save my slideshow")
        self.save_btn.setToolTip("Keep your photos, order and music so you can come back later")
        self.save_btn.clicked.connect(self.save_project)
        self.undo_btn = QPushButton("Undo")
        self.undo_btn.setToolTip("Take back the last change to your photos or songs")
        self.undo_btn.clicked.connect(self.undo)
        self.help_btn = QPushButton("Help")
        self.help_btn.setToolTip("Open the step-by-step guide")
        self.help_btn.clicked.connect(self.open_help)
        for w in (self.undo_btn, self.open_btn, self.save_btn, self.help_btn):
            top.addWidget(w)
        page.addLayout(top)

        save_action = QAction(self)
        save_action.setShortcut(QKeySequence.StandardKey.Save)
        save_action.triggered.connect(self.save_project)
        self.addAction(save_action)
        undo_action = QAction(self)
        undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        undo_action.triggered.connect(self.undo)
        self.addAction(undo_action)

        # --- "What to do next" ----------------------------------------------------
        self.next_label = QLabel()
        self.next_label.setObjectName("next")
        self.next_label.setWordWrap(True)
        next_row = QHBoxLayout()
        next_row.addWidget(self.next_label, stretch=1)
        self.find_btn = QPushButton("Find missing files")
        self.find_btn.clicked.connect(lambda: self.find_missing())
        self.find_btn.hide()
        next_row.addWidget(self.find_btn)
        page.addLayout(next_row)

        columns = QHBoxLayout()
        columns.setSpacing(14)
        page.addLayout(columns, stretch=1)

        # --- Step 1 (left, full height): photos --------------------------------------
        photos_card, photos = self._card(1, "Choose your photos")
        row = QHBoxLayout()
        row.setSpacing(12)
        self.add_photos_btn = QPushButton("＋  Add photos")
        self.add_photos_btn.clicked.connect(self.add_photo_files)
        self.add_folder_btn = QPushButton("＋  Add a whole folder")
        self.add_folder_btn.clicked.connect(self.add_photo_folder)
        self.photo_count_label = QLabel()
        self.photo_count_label.setObjectName("soft")
        row.addWidget(self.add_photos_btn)
        row.addWidget(self.add_folder_btn)
        row.addSpacing(8)
        row.addWidget(self.photo_count_label)
        row.addStretch()
        self.sort_btn = QPushButton("Sort by name")
        self.sort_btn.setToolTip("Put the photos back in file-name order")
        self.sort_btn.clicked.connect(self.sort_photos)
        row.addWidget(self.sort_btn)
        photos.addLayout(row)

        self.grid = PhotoGrid()
        self.grid.delete_pressed.connect(self.remove_photos)
        self.grid.itemSelectionChanged.connect(self._refresh)
        model = self.grid.model()
        for sig in (model.rowsMoved, model.rowsInserted, model.rowsRemoved):
            sig.connect(self._order_changed)
        photos.addWidget(self.grid, stretch=1)

        self.tools_label = QLabel()
        self.tools_label.setObjectName("soft")
        self.tools_label.setWordWrap(True)
        photos.addWidget(self.tools_label)
        tools = QHBoxLayout()
        tools.setSpacing(10)
        self.rotate_left_btn = QPushButton("⟲  Turn left")
        self.rotate_left_btn.clicked.connect(lambda: self.rotate_photos(-90))
        self.rotate_right_btn = QPushButton("⟳  Turn right")
        self.rotate_right_btn.clicked.connect(lambda: self.rotate_photos(90))
        self.earlier_btn = QPushButton("◀  Move earlier")
        self.earlier_btn.clicked.connect(lambda: self.move_photo(-1))
        self.later_btn = QPushButton("Move later  ▶")
        self.later_btn.clicked.connect(lambda: self.move_photo(1))
        self.remove_btn = QPushButton("✕  Remove")
        self.remove_btn.clicked.connect(self.remove_photos)
        for w in (self.rotate_left_btn, self.rotate_right_btn, self.earlier_btn,
                  self.later_btn, self.remove_btn):
            tools.addWidget(w)
        tools.addStretch()
        photos.addLayout(tools)
        columns.addWidget(photos_card, stretch=1)

        right = QVBoxLayout()
        right.setSpacing(14)
        right_widget = QWidget()
        right_widget.setObjectName("right")
        right_widget.setLayout(right)
        right.setContentsMargins(0, 0, 0, 0)
        # On a very small screen this side scrolls, so no button is ever out of reach.
        self.right_side = QScrollArea()
        self.right_side.setWidgetResizable(True)
        self.right_side.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.right_side.setWidget(right_widget)
        self.right_side.viewport().setAutoFillBackground(False)
        columns.addWidget(self.right_side)

        # --- Step 2 (right, top): music ------------------------------------------------
        self.add_music_btn = QPushButton("＋  Add music")
        self.add_music_btn.clicked.connect(self.add_music)
        music_card, music = self._card(2, "Add music", self.add_music_btn)
        self.music_list = QListWidget()
        self.music_list.setObjectName("music")
        self.music_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.music_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.music_list.model().rowsMoved.connect(lambda *a: self._changed())
        self.music_list.itemSelectionChanged.connect(self._refresh)
        music.addWidget(self.music_list, stretch=1)
        music_row = QHBoxLayout()
        self.music_total_label = QLabel()
        self.music_total_label.setObjectName("soft")
        self.music_total_label.setWordWrap(True)
        self.remove_music_btn = QPushButton("✕  Remove song")
        self.remove_music_btn.clicked.connect(self.remove_music)
        music_row.addWidget(self.music_total_label, stretch=1)
        music_row.addWidget(self.remove_music_btn)
        music.addLayout(music_row)
        right.addWidget(music_card)

        # --- Step 3 (right, bottom): timing and saving ---------------------------------
        make_card, make = self._card(3, "Make your slideshow")
        self.seconds_radio = QRadioButton("Each photo shows for:")
        make.addWidget(self.seconds_radio)
        # The value lives in a hidden spin box; people see a big number between − and +.
        self.seconds_spin = QDoubleSpinBox(self)
        self.seconds_spin.setRange(engine.MIN_SECONDS_PER_PHOTO, 60)
        self.seconds_spin.setSingleStep(1)
        self.seconds_spin.setDecimals(0)
        self.seconds_spin.setValue(5.0)
        self.seconds_spin.hide()
        timing = QHBoxLayout()
        timing.setSpacing(10)
        self.minus_btn = QPushButton("−")
        self.minus_btn.setObjectName("stepper")
        self.minus_btn.setToolTip("Shorter")
        self.seconds_display = QLabel()
        self.seconds_display.setObjectName("seconds")
        self.seconds_display.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.plus_btn = QPushButton("+")
        self.plus_btn.setObjectName("stepper")
        self.plus_btn.setToolTip("Longer")
        self.minus_btn.clicked.connect(self.seconds_spin.stepDown)
        self.plus_btn.clicked.connect(self.seconds_spin.stepUp)
        for button in (self.minus_btn, self.plus_btn):    # the user has chosen seconds now
            button.clicked.connect(lambda: setattr(self, "fit_wanted", False))
        timing.addSpacing(34)                  # line up under the radio button's text
        timing.addWidget(self.minus_btn)
        timing.addWidget(self.seconds_display)
        timing.addWidget(self.plus_btn)
        timing.addStretch()
        make.addLayout(timing)
        self.fit_radio = QRadioButton("Or: just long enough for the music")
        make.addWidget(self.fit_radio)
        self.timing_group = QButtonGroup(self)
        self.timing_group.addButton(self.seconds_radio)
        self.timing_group.addButton(self.fit_radio)
        self.seconds_radio.setChecked(True)

        self.summary_label = QLabel()
        self.summary_label.setObjectName("summary")
        make.addWidget(self.summary_label)

        # The buttons, and (in the same place, while a video is being made) the progress.
        self.actions_panel = QWidget()
        actions = QVBoxLayout(self.actions_panel)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(10)
        make.addWidget(self.actions_panel)

        self.export_btn = QPushButton("Save the video")
        self.export_btn.setObjectName("primary")
        self.export_btn.clicked.connect(self.export)
        actions.addWidget(self.export_btn)
        self.hint_label = QLabel()
        self.hint_label.setObjectName("warning")
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        actions.addWidget(self.hint_label)

        others = QHBoxLayout()
        others.setSpacing(10)
        self.preview_btn = QPushButton("▶  Watch a preview")
        self.preview_btn.setToolTip("A quick, lower-quality version to check before saving")
        self.preview_btn.clicked.connect(self.preview)
        self.dvd_btn = QPushButton("Make a DVD")
        self.dvd_btn.setToolTip("Make a disc for a TV DVD player")
        self.dvd_btn.clicked.connect(self.make_dvd)
        self.more_btn = QPushButton("More settings…")
        self.more_btn.setToolTip("Fades, picture size, file type and DVD options")
        self.more_btn.clicked.connect(self.show_more_settings)
        others.addWidget(self.preview_btn)
        others.addWidget(self.dvd_btn)
        others.addWidget(self.more_btn)
        actions.addLayout(others)

        self.progress_row = QWidget()
        prow = QVBoxLayout(self.progress_row)
        prow.setContentsMargins(0, 0, 0, 0)
        prow.setSpacing(10)
        self.progress_label = QLabel()
        self.progress_label.setObjectName("summary")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setTextVisible(False)
        self.cancel_btn = QPushButton("Stop")
        stop_row = QHBoxLayout()
        stop_row.addStretch()
        stop_row.addWidget(self.cancel_btn)
        self.cancel_btn.clicked.connect(self.cancel_export)
        prow.addWidget(self.progress_label)
        prow.addWidget(self.progress_bar)
        prow.addLayout(stop_row)
        self.progress_row.hide()
        make.addWidget(self.progress_row)
        self.format_caption = QLabel()          # only shown when not the usual MP4 / 1080p
        self.format_caption.setObjectName("soft")
        make.addWidget(self.format_caption)
        make.addStretch()
        right.addWidget(make_card, stretch=1)

        self._build_more_settings()
        self.seconds_spin.valueChanged.connect(self._changed)
        self.timing_group.buttonToggled.connect(lambda *a: self._changed())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_to_screen()

    def _fit_to_screen(self):
        """Use smaller text and spacing when the window is too small for the normal size
        (small laptops, or Windows set to 150% scaling)."""
        narrow = self.width() < 1200         # no room for the symbols on these buttons
        for button, symbol, text in ((self.rotate_left_btn, "⟲  ", "Turn left"),
                                     (self.rotate_right_btn, "⟳  ", "Turn right"),
                                     (self.earlier_btn, "◀  ", "Move earlier"),
                                     (self.remove_btn, "✕  ", "Remove")):
            button.setText(text if narrow else symbol + text)
        self.later_btn.setText("Move later" if narrow else "Move later  ▶")
        small = self.height() < 800 or self.width() < 1400
        if small == self.small:
            return
        self.small = small
        self.setStyleSheet(SMALL_STYLE if small else STYLE)
        self.page_layout.setContentsMargins(*((12, 6, 12, 8) if small else (20, 12, 20, 14)))
        self.page_layout.setSpacing(7 if small else 12)
        for i, layout in enumerate(self.card_layouts):
            layout.setContentsMargins(*((14, 7, 14, 8) if small else (18, 10, 18, 11)))
            layout.setSpacing(6 if small else 8 if i == 2 else 12)
        self.right_side.setFixedWidth(490 if small else 560)
        self.music_list.setMinimumHeight(48)
        self.music_list.setMaximumHeight(70 if small else 104)
        self.export_btn.setMinimumHeight(48 if small else 68)

    def _build_more_settings(self):
        """The settings most people never need, kept in their own window."""
        self.more_dialog = QDialog(self)
        self.more_dialog.setWindowTitle("More settings")
        self.more_dialog.setMinimumWidth(760)
        outer = QVBoxLayout(self.more_dialog)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(16)
        form = QFormLayout()
        form.setVerticalSpacing(14)
        form.setHorizontalSpacing(18)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self.crossfade_combo = QComboBox()
        for label, value in (("No fade (a quick cut)", 0.0), ("Half a second", 0.5),
                             ("1 second (normal)", 1.0), ("2 seconds (slow)", 2.0),
                             ("3 seconds (very slow)", 3.0)):
            self.crossfade_combo.addItem(label, value)
        form.addRow("Fade between photos:", self.crossfade_combo)

        self.music_fade_combo = QComboBox()
        for label, value in (("No fade", 0.0), ("2 seconds", 2.0), ("3 seconds (normal)", 3.0),
                             ("5 seconds", 5.0), ("10 seconds", 10.0)):
            self.music_fade_combo.addItem(label, value)
        form.addRow("Music fades out at the end:", self.music_fade_combo)

        self.fit_combo = QComboBox()
        self.fit_combo.addItem("Show the whole photo (black bars at the sides)", "fit")
        self.fit_combo.addItem("Fill the screen (trims the edges)", "fill")
        form.addRow("Photo shape:", self.fit_combo)

        self.resolution_combo = QComboBox()
        self.resolution_combo.addItem("Full HD 1080p — best picture", "1080p")
        self.resolution_combo.addItem("HD 720p — for older projectors and TVs", "720p")
        form.addRow("Picture size:", self.resolution_combo)

        self.format_combo = QComboBox()
        for key, fmt in engine.VIDEO_FORMATS.items():
            self.format_combo.addItem(fmt["label"], key)
        form.addRow("File type:", self.format_combo)
        tip = QLabel("MP4 plays almost everywhere. If a TV or projector won't play it, "
                     "try “MP4 extra compatible”, then AVI.")
        tip.setObjectName("soft")
        tip.setWordWrap(True)
        form.addRow("", tip)

        self.dvd_loop_check = QCheckBox("Start again after the last photo")
        form.addRow("DVD:", self.dvd_loop_check)
        outer.addLayout(form)

        close = QPushButton("Done")
        close.setObjectName("primary")
        close.clicked.connect(self.more_dialog.accept)
        row = QHBoxLayout()
        version = QLabel(f"{APP_NAME} {engine.VERSION}")
        version.setObjectName("soft")
        row.addWidget(version)
        row.addStretch()
        row.addWidget(close)
        outer.addLayout(row)

        self.crossfade_combo.setCurrentIndex(self.crossfade_combo.findData(1.0))
        self.music_fade_combo.setCurrentIndex(self.music_fade_combo.findData(3.0))
        for w in (self.crossfade_combo, self.music_fade_combo, self.fit_combo,
                  self.resolution_combo, self.format_combo):
            w.currentIndexChanged.connect(self._changed)
        self.dvd_loop_check.toggled.connect(self._changed)

    @staticmethod
    def _select_value(combo, value, label_maker):
        """Pick `value` in a combo box, adding it first if it is not one of the choices
        (a project saved with an unusual value keeps it)."""
        for i in range(combo.count()):
            if abs(combo.itemData(i) - value) < 1e-6:
                combo.setCurrentIndex(i)
                return
        combo.addItem(label_maker(value), value)
        combo.setCurrentIndex(combo.count() - 1)

    def show_more_settings(self):
        self.more_dialog.exec()

    # -- reading the window into a Project ------------------------------------

    def photo_items(self):
        return [self.grid.item(i) for i in range(self.grid.count())]

    def music_items(self):
        return [self.music_list.item(i) for i in range(self.music_list.count())]

    def music_seconds(self):
        return sum(item.data(MUSIC_ROLE)["seconds"] for item in self.music_items())

    def missing_count(self):
        """(photos, songs) in the list that can't be found at the moment."""
        return (sum(bool(i.data(PHOTO_ROLE).get("missing")) for i in self.photo_items()),
                sum(bool(i.data(MUSIC_ROLE).get("missing")) for i in self.music_items()))

    def current_settings(self):
        return engine.Settings(
            seconds_per_photo=self.seconds_spin.value(),
            fit_to_music=self.fit_radio.isChecked(),
            crossfade=self.crossfade_combo.currentData(),
            music_fade=self.music_fade_combo.currentData(),
            photo_fit=self.fit_combo.currentData(),
            resolution=self.resolution_combo.currentData(),
            video_format=self.format_combo.currentData(),
            dvd_loop=self.dvd_loop_check.isChecked())

    def current_project(self, only_loaded=False):
        """Everything in the window. only_loaded leaves out files that can't be found."""
        photos = []
        for item in self.photo_items():
            data = item.data(PHOTO_ROLE)
            if only_loaded and data["id"] not in self.thumbs:
                continue
            photos.append(engine.Photo(data["path"], data["rotation"]))
        music = [item.data(MUSIC_ROLE)["path"] for item in self.music_items()
                 if not (only_loaded and item.data(MUSIC_ROLE).get("missing"))]
        settings = self.current_settings()
        if self.fit_wanted and not only_loaded:      # saving: don't forget this choice
            settings.fit_to_music = True
        return engine.Project(photos, music, settings)

    # -- keeping labels and buttons up to date ---------------------------------

    def _changed(self, *args):
        self._track()
        self._set_dirty(True)
        self._refresh()

    def _set_dirty(self, dirty):
        if dirty and self.opening:     # filling the window from a file is not a change
            return
        self.dirty = dirty
        name = os.path.basename(self.project_path) if self.project_path else "Untitled"
        self.setWindowTitle(f"{name}{' *' if dirty else ''} — {APP_NAME}")

    # -- undo --------------------------------------------------------------------

    def _state(self):
        """The photo and song lists as plain values, so two moments can be compared."""
        photos = tuple((d["id"], d["path"], d["rotation"], bool(d.get("missing")), bool(d.get("keep")))
                       for d in (item.data(PHOTO_ROLE) for item in self.photo_items()))
        songs = tuple((d["path"], d["seconds"], bool(d.get("missing")))
                      for d in (item.data(MUSIC_ROLE) for item in self.music_items()))
        return photos, songs

    def _track(self, join=False):
        """Remember how the lists were before the latest change. join: this change
        belongs with the one before it."""
        state = self._state()
        if state == self.last_state:
            return
        if not self.opening and not join:
            self.history.append(self.last_state)
            del self.history[:-UNDO_STEPS]
        self.last_state = state

    def _forget_history(self):
        self.history = []
        self.last_state = self._state()

    def undo(self):
        if self.worker:
            return
        self._track()                  # include a drag that has only just finished
        if not self.history:
            return
        photos, songs = self.last_state = self.history.pop()
        scroll = self.grid.verticalScrollBar().value()
        self.grid.clear()
        for photo_id, path, rotation, missing, keep in photos:
            self._add_photo_item({"id": photo_id, "path": path, "rotation": rotation,
                                  "missing": missing, "keep": keep})
        self.music_list.clear()
        for path, seconds, missing in songs:
            self._add_song_item(path, seconds, missing)
        self._renumber()
        self.grid.doItemsLayout()
        self.grid.verticalScrollBar().setValue(scroll)

    def _loading(self):
        return any(loader.isRunning() for loader in self.loaders)

    def _refresh(self):
        count = self.grid.count()
        lost_photos, lost_songs = self.missing_count()
        playable = count - lost_photos
        total_music = self.music_seconds()
        has_music = total_music > 0
        busy = self.worker is not None
        loading = self._loading()
        selected = len(self.grid.selectedItems())

        # "Just long enough for the music" only makes sense with music.
        self.fit_radio.setEnabled(has_music and not busy)
        if not has_music and self.fit_radio.isChecked():
            self.seconds_radio.setChecked(True)
        use_seconds = self.seconds_radio.isChecked() and not busy
        value = self.seconds_spin.value()
        self.seconds_display.setText(f"{value:g} second{'' if value == 1 else 's'}")
        self.seconds_display.setEnabled(use_seconds)
        self.minus_btn.setEnabled(use_seconds and value > self.seconds_spin.minimum())
        self.plus_btn.setEnabled(use_seconds and value < self.seconds_spin.maximum())

        # Counts and totals
        self.photo_count_label.setText(
            plural(count, "photo") if count else "")
        songs = self.music_list.count()
        self.music_total_label.setText(
            f"{songs} song{'' if songs == 1 else 's'} · {engine.format_duration(total_music)} total"
            if songs else "No music yet. The video will be silent.")

        # Summary line
        settings = self.current_settings()
        length = engine.slideshow_seconds(playable, settings, total_music)
        if playable:
            each = engine.seconds_per_photo(playable, settings, total_music)
            each_text = f"{each:.1f}".rstrip("0").rstrip(".")
            text = (f"{plural(playable, 'photo')} · {each_text} seconds each · "
                    f"{engine.format_duration(length)} long")
            if settings.fit_to_music and each < engine.MIN_SECONDS_PER_PHOTO:
                text = f"Too many photos for this music ({each:.2f} seconds each)"
            self.summary_label.setText(text)
        else:
            self.summary_label.setText("No photos yet")

        # Buttons
        self.undo_btn.setEnabled(bool(self.history) and not busy)
        self.grid.setDragEnabled(not busy)
        for w in (self.rotate_left_btn, self.rotate_right_btn, self.remove_btn):
            w.setEnabled(selected > 0 and not busy)
        for w in (self.earlier_btn, self.later_btn):
            w.setEnabled(selected == 1 and not busy)
        self.tools_label.setText(
            "Click a photo to pick it, then use these buttons. "
            "You can also drag photos to change the order." if not selected else
            f"{selected} photo{'' if selected == 1 else 's'} picked — use these buttons:")
        self.sort_btn.setEnabled(count > 1 and not busy)
        self.remove_music_btn.setEnabled(bool(self.music_list.selectedItems()) and not busy)
        can_export = playable > 0 and not busy
        for w in (self.export_btn, self.preview_btn, self.dvd_btn):
            w.setEnabled(can_export)
        fmt = engine.VIDEO_FORMATS[self.format_combo.currentData()]
        size = "720p" if fmt.get("max_720p") else self.resolution_combo.currentData()
        usual = self.format_combo.currentData() == "mp4" and size == "1080p"
        self.format_caption.setText(f"Saves as {fmt['label'].split(' —')[0]} · {size}")
        self.format_caption.setVisible(not usual)
        if count == 0:
            self.hint_label.setText("Add photos first")
        elif loading:
            self.hint_label.setText("Still loading photos…")
        else:
            self.hint_label.setText("")
        # One line of space for both: with no photos the hint replaces the summary, and
        # while loading the yellow box already says so.
        self.hint_label.setVisible(count == 0)
        self.summary_label.setVisible(count > 0)
        for w in (self.add_photos_btn, self.add_folder_btn, self.add_music_btn, self.open_btn,
                  self.save_btn, self.seconds_radio, self.more_btn):
            w.setEnabled(not busy)

        # What to do next, in plain words
        self.find_btn.setVisible(bool(lost_photos or lost_songs) and not busy and not loading)
        if busy and self.worker.copy_from:
            nxt = "Please wait — your video is being copied. <b>Don't unplug the thumb drive yet.</b>"
        elif busy:
            nxt = ("Please wait — your video is being made. This can take a few minutes. "
                   "You can keep using the computer.")
        elif loading:
            nxt = "Loading your photos… one moment."
        elif lost_photos or lost_songs:
            nxt = (f"<b>{self._missing_text(lost_photos, lost_songs)} can't be found.</b> If they are "
                   f"on a thumb drive, plug it in, then click “Find missing files”.")
        elif count == 0:
            nxt = "<b>Start here:</b> click  <b>“＋ Add photos”</b>  to choose your pictures."
        elif not has_music:
            nxt = ("<b>Next:</b> drag the photos into the order you like. Then add music in "
                   "step 2, or skip straight to step 3.")
        else:
            nxt = self._music_advice(playable, settings, length, total_music) or (
                "<b>All set!</b> Click  <b>“Save the video”</b>  in step 3. "
                "You can watch a preview first.")
        self.next_label.setText(nxt)

    @staticmethod
    def _missing_text(photos, songs):
        return " and ".join(plural(n, word) for n, word in ((photos, "photo"), (songs, "song")) if n)

    @staticmethod
    def _music_advice(count, settings, length, music):
        """Say so when the music and the photos don't last equally long ('' = fine)."""
        if settings.fit_to_music or abs(music - length) <= 5:
            return ""
        photos_time, music_time = engine.format_duration(length), engine.format_duration(music)
        if music > length:
            text = (f"<b>All set!</b> The music ({music_time}) is longer than the photos "
                    f"({photos_time}), so it will fade out early.")
        else:
            text = (f"<b>All set!</b> The music ({music_time}) is shorter than the photos "
                    f"({photos_time}), so it will play again.")
        if 2 <= music / count <= 15:       # only suggest it when the result is watchable
            text += " To match them, pick “just long enough for the music”."
        return text

    def _order_changed(self, *args):
        """Photos were added, removed or dragged: renumber them (once)."""
        if not self._renumber_pending:
            self._renumber_pending = True
            QTimer.singleShot(0, self._renumber)

    def _renumber(self):
        self._renumber_pending = False
        for i, item in enumerate(self.photo_items()):
            data = item.data(PHOTO_ROLE)
            if data.get("number") != i + 1:
                data["number"] = i + 1
                item.setData(PHOTO_ROLE, data)
                self._update_icon(item)
        self._changed()

    def _update_icon(self, item):
        """Redraw a thumbnail with its current rotation and number."""
        data = item.data(PHOTO_ROLE)
        image = self.thumbs.get(data["id"])
        number = data.get("number", 0)
        item.setIcon(thumbnail_icon(image, data["rotation"], number) if image is not None
                     else placeholder_icon(number, "Can't find\nthis photo" if data.get("missing")
                                           else "Loading…"))

    # -- photos ---------------------------------------------------------------

    def _last_folder(self, key, default="~\\Pictures"):
        folder = self.settings_store.value(key, "")
        return folder if folder and os.path.isdir(folder) else os.path.expanduser(default)

    def add_photo_files(self):
        exts = " ".join(f"*{e}" for e in sorted(engine.PHOTO_EXTENSIONS))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add photos", self._last_folder("photo_folder"), f"Photos ({exts})")
        if paths:
            self.settings_store.setValue("photo_folder", os.path.dirname(paths[0]))
            self._add_chosen(paths)

    def add_photo_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Add a folder of photos", self._last_folder("photo_folder"))
        if not folder:
            return
        self.settings_store.setValue("photo_folder", folder)
        paths = [os.path.join(folder, name) for name in os.listdir(folder)
                 if os.path.splitext(name)[1].lower() in engine.PHOTO_EXTENSIONS]
        if not paths:
            QMessageBox.information(self, APP_NAME,
                                    "That folder has no JPG, PNG or HEIC photos in it.")
            return
        self._add_chosen(paths)

    def _add_chosen(self, paths):
        """Add photos the user picked, asking first about any that are already there."""
        same = lambda p: os.path.normcase(os.path.normpath(p))  # noqa: E731
        have = {same(item.data(PHOTO_ROLE)["path"]) for item in self.photo_items()}
        repeats = [p for p in paths if same(p) in have]
        if repeats:
            one = len(repeats) == 1
            if ask(self, f"{plural(len(repeats), 'photo')} you picked "
                         f"{'is' if one else 'are'} already in the slideshow.",
                   ["Show again" if one else "Show them again",
                    "Leave it out" if one else "Leave them out"]) == 1:
                paths = [p for p in paths if same(p) not in have]
        if paths:
            self.add_photos([engine.Photo(p) for p in sorted(paths, key=engine.natural_sort_key)])

    def _add_photo_item(self, data):
        item = QListWidgetItem("")
        item.setData(PHOTO_ROLE, data)
        item.setToolTip(data["path"])
        self.grid.addItem(item)
        self._update_icon(item)

    def _add_song_item(self, path, seconds, missing=False):
        item = QListWidgetItem()
        self._fill_song_item(item, path, seconds, missing)
        self.music_list.addItem(item)

    @staticmethod
    def _fill_song_item(item, path, seconds, missing):
        name = os.path.basename(path)
        item.setText(f"Can't find:  {name}" if missing else
                     f"{name}  —  {engine.format_duration(seconds)}")
        item.setData(MUSIC_ROLE, {"path": path, "seconds": seconds, "missing": missing})
        item.setToolTip(path)

    def add_photos(self, photos, mark_dirty=True, project_path=None):
        """Put photos in the grid now; their thumbnails arrive in the background.

        project_path: set when these come from a saved slideshow. Photos that can't be
        found then stay in the grid, so saving again never loses them."""
        jobs = []
        for photo in photos:
            if os.path.splitext(photo.path)[1].lower() not in engine.PHOTO_EXTENSIONS:
                self.load_failures.append(photo.path)
                continue
            photo_id = self.next_id
            self.next_id += 1
            path = photo.path
            if project_path:
                path = engine.find_moved_file(path, project_path)
            self._add_photo_item({"id": photo_id, "path": path or photo.path,
                                  "rotation": photo.rotation % 360,
                                  "missing": path is None, "keep": project_path is not None})
            if path:
                jobs.append((photo_id, path))
        if jobs:
            self._start_loader(ThumbnailLoader(jobs))
        if mark_dirty:
            self._set_dirty(True)
        self._refresh()
        if not jobs:
            self._report_failures()

    def _from_current(self, loader):
        """False for a loader started before a project was opened (its results are stale)."""
        return getattr(loader, "generation", self.generation) == self.generation

    def _start_loader(self, loader):
        loader.generation = self.generation
        if isinstance(loader, ThumbnailLoader):
            loader.loaded.connect(self._thumbnail_ready)
            loader.failed.connect(self._thumbnail_failed)
        else:
            loader.loaded.connect(self._music_ready)
            loader.failed.connect(self._music_failed)
        loader.finished.connect(lambda: self._loader_done(loader))
        self.loaders.append(loader)
        loader.start()

    def _loader_done(self, loader):
        if loader in self.loaders:
            self.loaders.remove(loader)
        if not self._loading():
            QTimer.singleShot(0, self._finish_opening)
            self._report_failures()
        self._refresh()

    def _finish_opening(self):
        if self.opening and not self._loading():
            self.opening = False
            self._forget_history()
            self._refresh()
            if any(self.missing_count()):
                self.find_missing()

    # -- photos and songs of a saved slideshow that can't be found ----------------

    def find_missing(self):
        """Help the user find files that were moved or are on an unplugged drive."""
        first = "{} can't be found."
        while any(self.missing_count()):
            photos, songs = self.missing_count()
            text = first.format(self._missing_text(photos, songs))
            choice = ask(
                self, f"{text}\n\nIf they are on a thumb drive, plug it in now and click “Look "
                      f"again”. If they were moved, click “Show me the folder”.\n\nThey stay in "
                      f"your slideshow either way, but the video is made without them until "
                      f"they are found.",
                ["Look again", "Show me the folder", "Carry on without them"],
                QMessageBox.Icon.Warning)
            if choice == 2:
                return
            if choice == 0:
                lookup = lambda p: engine.find_moved_file(p, self.project_path or p)  # noqa: E731
            else:
                folder = QFileDialog.getExistingDirectory(
                    self, "Pick the folder they are in now", self._last_folder("photo_folder"))
                if not folder:
                    continue
                lost = [i.data(PHOTO_ROLE) for i in self.photo_items()] + \
                       [i.data(MUSIC_ROLE) for i in self.music_items()]
                names = [os.path.basename(d["path"]) for d in lost if d.get("missing")]
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    found = engine.find_in_folder(folder, names)
                finally:
                    QApplication.restoreOverrideCursor()
                lookup = lambda p: found.get(os.path.basename(p).lower())  # noqa: E731
            if self._relink(lookup):
                return                 # any still missing are shown in the yellow box
            first = "Sorry, {} still can't be found."

    def _relink(self, lookup):
        """Point missing items at the files `lookup` finds. Returns how many it found."""
        jobs, songs = [], 0
        for item in self.photo_items():
            data = item.data(PHOTO_ROLE)
            path = lookup(data["path"]) if data.get("missing") else None
            if path:
                data.update(path=path, missing=False)
                item.setData(PHOTO_ROLE, data)
                item.setToolTip(path)
                self._update_icon(item)
                jobs.append((data["id"], path))
        for item in self.music_items():
            data = item.data(MUSIC_ROLE)
            path = lookup(data["path"]) if data.get("missing") else None
            seconds = engine.media_duration(path) if path else None
            if seconds:
                self._fill_song_item(item, path, seconds, False)
                songs += 1
        if jobs or songs:
            self._forget_history()
            self._set_dirty(True)
            self._use_fit_if_wanted()
            if jobs:
                self._start_loader(ThumbnailLoader(jobs))
            self._refresh()
        return len(jobs) + songs

    def _report_failures(self):
        if not self.load_failures:
            return
        names = "\n".join("• " + os.path.basename(p) for p in self.load_failures[:25])
        more = len(self.load_failures) - 25
        if more > 0:
            names += f"\n…and {more} more"
        self.load_failures = []
        QMessageBox.warning(
            self, APP_NAME,
            "These files were skipped because they are missing, broken or not a "
            f"supported type:\n\n{names}")

    def _find_photo_item(self, photo_id):
        for item in self.photo_items():
            if item.data(PHOTO_ROLE)["id"] == photo_id:
                return item
        return None

    def _thumbnail_ready(self, photo_id, image):
        if not self._from_current(self.sender()):
            return
        self.thumbs[photo_id] = image
        item = self._find_photo_item(photo_id)
        if item:
            self._update_icon(item)

    def _thumbnail_failed(self, photo_id, path):
        if not self._from_current(self.sender()):
            return
        item = self._find_photo_item(photo_id)
        if item and item.data(PHOTO_ROLE).get("keep"):     # from a saved slideshow: keep its place
            data = item.data(PHOTO_ROLE)
            data["missing"] = True
            item.setData(PHOTO_ROLE, data)
            self._update_icon(item)
            self._forget_history()
            return
        self.load_failures.append(path)
        # Undo must not bring a broken photo back.
        without = lambda st: (tuple(p for p in st[0] if p[0] != photo_id), st[1])  # noqa: E731
        self.history = [without(state) for state in self.history]
        self.last_state = without(self.last_state)
        if item:
            self.grid.takeItem(self.grid.row(item))

    def rotate_photos(self, degrees):
        if self.worker:
            return
        for item in self.grid.selectedItems():
            data = item.data(PHOTO_ROLE)
            data["rotation"] = (data["rotation"] + degrees) % 360
            item.setData(PHOTO_ROLE, data)
            if data["id"] in self.thumbs:
                self._update_icon(item)
        self._changed()

    def remove_photos(self):
        if self.worker:
            return
        for item in self.grid.selectedItems():       # (thumbnails are kept for Undo)
            self.grid.takeItem(self.grid.row(item))
        self._changed()

    def move_photo(self, step):
        items = self.grid.selectedItems()
        if len(items) != 1:
            return
        row = self.grid.row(items[0])
        new_row = max(0, min(self.grid.count() - 1, row + step))
        if new_row == row:
            return
        item = self.grid.takeItem(row)
        self.grid.insertItem(new_row, item)
        self.grid.setCurrentItem(item)
        item.setSelected(True)

    def sort_photos(self):
        items = [self.grid.takeItem(0) for _ in range(self.grid.count())]
        items.sort(key=lambda it: engine.natural_sort_key(it.data(PHOTO_ROLE)["path"]))
        for item in items:
            self.grid.addItem(item)

    # -- music ------------------------------------------------------------------

    def add_music(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add music", self._last_folder("music_folder", "~\\Music"),
            "MP3 music (*.mp3)")
        if paths:
            self.settings_store.setValue("music_folder", os.path.dirname(paths[0]))
            self.add_music_files(paths)

    def add_music_files(self, paths):
        self._joining_songs = False
        self._start_loader(MusicLoader(paths))
        self._set_dirty(True)

    def _music_ready(self, path, seconds):
        if not self._from_current(self.sender()):
            return
        self._add_song_item(path, seconds)
        self._track(join=self._joining_songs)
        self._joining_songs = True
        self._refresh()

    def _music_failed(self, path):
        if not self._from_current(self.sender()):
            return
        if self.opening:               # from a saved slideshow: keep its place in the list
            self._add_song_item(path, 0.0, missing=True)
        else:
            self.load_failures.append(path)

    def remove_music(self):
        for item in self.music_list.selectedItems():
            self.music_list.takeItem(self.music_list.row(item))
        self._changed()

    # -- projects -------------------------------------------------------------------

    def save_project(self):
        """Save to the current file, or ask where if it was never saved."""
        if self._loading():            # songs join the list only when they have loaded
            QMessageBox.information(self, APP_NAME, "One moment — your photos and music are still "
                                                    "loading. Please try again in a few seconds.")
            return False
        if not self.project_path:
            return self.save_project_as()
        try:
            self.current_project().save(self.project_path)
        except OSError as e:
            QMessageBox.critical(self, APP_NAME, f"Your slideshow could not be saved:\n{e}")
            return False
        self._set_dirty(False)
        return True

    def save_project_as(self):
        start = os.path.join(self._last_folder("project_folder"), "My slideshow.slideshow")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save my slideshow", start, f"Saved slideshow (*{engine.PROJECT_EXTENSION})")
        if not path:
            return False
        if not path.lower().endswith(engine.PROJECT_EXTENSION):
            path += engine.PROJECT_EXTENSION
        self.settings_store.setValue("project_folder", os.path.dirname(path))
        self.project_path = path
        return self.save_project()

    def _ok_to_discard(self):
        """Ask to save unsaved changes. False means the user pressed Cancel."""
        if not self.dirty or self.grid.count() == 0:
            return True
        answer = ask(self, "Do you want to save your slideshow first?\n\nIf you don't, your latest "
                           "changes will be lost.", ["Save", "Don't save", "Go back"])
        return self.save_project() if answer == 0 else answer == 1

    def open_project(self, path=None):
        if not self._ok_to_discard():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Open a saved slideshow", self._last_folder("project_folder"),
                f"Saved slideshow (*{engine.PROJECT_EXTENSION})")
            if not path:
                return
        try:
            project = engine.Project.load(path)
        except ValueError as e:
            QMessageBox.critical(self, APP_NAME, str(e))
            return
        self.settings_store.setValue("project_folder", os.path.dirname(path))

        # Clear the window, then fill it from the project.
        for loader in self.loaders:
            loader.requestInterruption()
        self.generation += 1
        self.opening = True
        self.grid.clear()
        self.music_list.clear()
        self.thumbs.clear()
        s = project.settings
        self.seconds_spin.setValue(s.seconds_per_photo)
        self._select_value(self.crossfade_combo, float(s.crossfade), lambda v: f"{v:g} seconds")
        self._select_value(self.music_fade_combo, float(s.music_fade), lambda v: f"{v:g} seconds")
        self.fit_combo.setCurrentIndex(max(0, self.fit_combo.findData(s.photo_fit)))
        self.resolution_combo.setCurrentIndex(max(0, self.resolution_combo.findData(s.resolution)))
        self.format_combo.setCurrentIndex(max(0, self.format_combo.findData(s.video_format)))
        self.dvd_loop_check.setChecked(bool(s.dvd_loop))
        self.fit_wanted = bool(s.fit_to_music and project.music)
        self.seconds_radio.setChecked(True)

        self.add_photos(project.photos, mark_dirty=False, project_path=path)
        songs = [engine.find_moved_file(m, path) or m for m in project.music]
        if songs:
            loader = MusicLoader(songs)
            loader.finished.connect(self._after_project_music)
            self._start_loader(loader)
        self.project_path = path
        self._set_dirty(False)
        if not self._loading():
            QTimer.singleShot(0, self._finish_opening)
            self._report_failures()

    def _after_project_music(self):
        """Music from an opened slideshow has loaded."""
        if self._from_current(self.sender()):
            self._use_fit_if_wanted()
            self._refresh()

    def _use_fit_if_wanted(self):
        """Turn "just long enough for the music" back on once there is music to fit."""
        if self.fit_wanted and self.music_seconds() > 0:
            self.fit_wanted = False
            self._refresh()                       # enables the button
            self.fit_radio.setChecked(True)

    # -- export ------------------------------------------------------------------------

    def _check_ready(self):
        """Common checks for Preview and Export. Returns a Project or None."""
        if self._loading():
            QMessageBox.information(self, APP_NAME,
                                    "Please wait a moment — photos are still loading.")
            return None
        project = self.current_project(only_loaded=True)
        if not project.photos:
            QMessageBox.information(self, APP_NAME, "Add photos first.")
            return None
        each = engine.seconds_per_photo(len(project.photos), project.settings, self.music_seconds())
        if each < engine.MIN_SECONDS_PER_PHOTO:
            QMessageBox.warning(
                self, APP_NAME,
                f"To fit the music, each photo would only show for {each:.2f} seconds. "
                f"Add more music, remove some photos, or choose how many seconds each "
                f"photo shows.")
            return None
        return project

    def preview(self):
        project = self._check_ready()
        if project:
            # A new name each time, in case the last preview is still open in a player.
            path = os.path.join(tempfile.gettempdir(), f"SlideshowMaker_preview_{os.getpid()}_"
                                                       f"{len(self.preview_files) + 1}.mp4")
            self.preview_files.append(path)
            self._start_worker(project, path, preview=True)

    def export(self):
        project = self._check_ready()
        if not project:
            return
        if not project.music:
            if ask(self, "There is no music. Do you want to make a silent video?",
                   ["Yes, make it without music", "Go back"]) == 1:
                return

        fmt = engine.VIDEO_FORMATS[project.settings.video_format]
        ext = fmt["ext"]
        start_name = "Slideshow" + ext
        if self.project_path:
            start_name = os.path.splitext(os.path.basename(self.project_path))[0] + ext
        start = os.path.join(self._last_folder("export_folder", "~\\Videos"), start_name)
        path, _ = QFileDialog.getSaveFileName(self, "Save the slideshow video", start,
                                              fmt["filter"])
        if not path:
            return
        if not path.lower().endswith(ext):
            path += ext
        self.settings_store.setValue("export_folder", os.path.dirname(path))

        warnings = engine.preflight_warnings(project, path, self.music_seconds())
        if warnings:
            if ask(self, "Before you save the video:\n\n" + "\n\n".join(warnings),
                   ["Save it anyway", "Go back"], QMessageBox.Icon.Warning) == 1:
                return
        self._start_worker(project, path, preview=False)

    def make_dvd(self):
        """Make a DVD disc image (.iso), then offer to burn it."""
        project = self._check_ready()
        if not project:
            return
        seconds = engine.slideshow_seconds(len(project.photos), project.settings,
                                           self.music_seconds())
        if seconds > engine.dvd_max_seconds():
            QMessageBox.warning(
                self, APP_NAME,
                f"This slideshow is {engine.format_duration(seconds)} long, which is too long "
                f"for one DVD. The most that fits is about "
                f"{engine.format_duration(engine.dvd_max_seconds())}. Remove some photos or "
                f"shorten the time per photo.")
            return
        if not project.music:
            if ask(self, "There is no music. Do you want to make a silent DVD?",
                   ["Yes, make it without music", "Go back"]) == 1:
                return

        start_name = "Slideshow DVD.iso"
        if self.project_path:
            start_name = os.path.splitext(os.path.basename(self.project_path))[0] + " DVD.iso"
        start = os.path.join(self._last_folder("export_folder", "~\\Videos"), start_name)
        path, _ = QFileDialog.getSaveFileName(
            self, "Save the DVD disc image", start, "DVD disc image (*.iso)")
        if not path:
            return
        if not path.lower().endswith(".iso"):
            path += ".iso"
        self.settings_store.setValue("export_folder", os.path.dirname(path))

        # The DVD is built in the temp folder: slideshow + DVD video + layout + image.
        need = int(engine.DVD_BYTES * 2.5)
        free = engine.free_bytes(tempfile.gettempdir())
        if free is not None and free < need:
            if ask(self, f"Making a DVD can need up to {need / 1024 ** 3:.0f} GB of working "
                         f"space on the C: drive, and {free / 1024 ** 3:.1f} GB is free.",
                   ["Make it anyway", "Go back"], QMessageBox.Icon.Warning) == 1:
                return
        self._start_worker(project, path, preview=False, dvd=True)

    def _dvd_ready(self, path, skipped):
        drives = engine.dvd_burner_drives()
        if drives:
            text = (f"The DVD is ready to burn.\n\nPut a blank DVD-R or DVD+R in drive "
                    f"{drives[0]}, then click Burn DVD. Windows' Disc Image Burner opens; "
                    f"click Burn there.")
        else:
            text = ("The DVD disc image is ready, but no DVD burner was found.\n\n"
                    "Plug in your USB DVD burner and put in a blank DVD-R or DVD+R. Then "
                    "right-click the .iso file and choose \"Burn disc image\".")
        buttons = (["Burn DVD"] if drives else []) + ["Open folder", "Close"]
        choice = buttons[ask(self, text + f"\n\n{path}" + self._skipped_text(skipped), buttons,
                             QMessageBox.Icon.Information)]
        if choice == "Burn DVD":
            engine.burn_disc_image(path, drives[0])
        elif choice == "Open folder":
            self._show_in_folder(path)

    @staticmethod
    def _show_in_folder(path):
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')

    # -- copying the finished video to a thumb drive ------------------------------------

    def copy_to_thumb_drive(self, video):
        """Pick a thumb drive, check the video fits, and copy it. False = went back."""
        while not (drives := engine.thumb_drives()):
            if ask(self, "Plug your thumb drive into the computer and wait a few seconds.\n\n"
                         "Then click “It's plugged in”.", ["It's plugged in", "Go back"]) == 1:
                return False
        names = [f"{name or 'Thumb drive'} ({drive})" for drive, name in drives]
        pick = 0
        if len(drives) > 1:
            pick = ask(self, "Which thumb drive do you want to use?", names + ["Go back"])
            if pick == len(drives):
                return False
        root = drives[pick][0] + "\\"
        target = os.path.join(root, os.path.basename(video))
        size, free = os.path.getsize(video), engine.free_bytes(root)
        if engine.drive_file_system(root).upper().startswith("FAT") and size > engine.FAT32_LIMIT:
            problem = ("This video is too big for this kind of thumb drive, which can't hold files "
                       "over 4 GB. Open “More settings…”, choose “HD 720p” as the picture size, "
                       "and save the video again.")
        elif free is not None and free < size + 1_000_000:
            problem = (f"There isn't enough room on {names[pick]}. The video needs "
                       f"{size / 1024 ** 2:,.0f} MB and {free / 1024 ** 2:,.0f} MB is free.\n\n"
                       f"Delete something from the thumb drive, or use another one.")
        else:
            problem = ""
        if problem:
            QMessageBox.warning(self, APP_NAME, problem)
            return False
        if os.path.exists(target) and ask(
                self, f"There is already a “{os.path.basename(video)}” on {names[pick]}.",
                ["Replace it with the new one", "Go back"]) == 1:
            return False
        self._when_idle(lambda: self._start_worker(None, target, preview=False, copy_from=video))
        return True

    def _when_idle(self, action):
        """Run `action` once the job that has just finished is completely done."""
        if self.worker is None:
            action()
        else:
            QTimer.singleShot(50, lambda: self._when_idle(action))

    def open_help(self):
        """Open the PDF guide (a copy, because the app's own files vanish when it closes)."""
        here = os.path.dirname(os.path.abspath(__file__))
        source = os.path.join(getattr(sys, "_MEIPASS", here), GUIDE_FILE)
        copy = os.path.join(os.path.dirname(log_path()), GUIDE_FILE)
        try:
            try:
                shutil.copyfile(source, copy)
            except OSError:
                if not os.path.isfile(copy):     # (it may just be open in a reader already)
                    raise
            os.startfile(copy)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"The guide could not be opened:\n{e}")

    def _start_worker(self, project, path, preview, dvd=False, copy_from=None):
        self.worker = ExportWorker(project, path, preview, dvd, copy_from)
        self.worker.progress.connect(self._on_progress)
        self.worker.succeeded.connect(self._on_success)
        self.worker.failed.connect(self._on_failure)
        self.worker.cancelled.connect(self._on_cancelled)
        self.worker.finished.connect(self._on_worker_finished)
        self.progress_bar.setValue(0)
        self.progress_label.setText("Copying…" if copy_from else
                                    "Making a preview…" if preview else
                                    "Making your DVD…" if dvd else "Making your video…")
        self.cancel_btn.setEnabled(True)
        self.actions_panel.hide()
        self.progress_row.show()
        self._refresh()
        self.worker.start()

    def cancel_export(self):
        if self.worker:
            self.cancel_btn.setEnabled(False)
            self.progress_label.setText("Stopping…")
            self.worker.cancel()

    def _on_progress(self, fraction, message):
        self.progress_bar.setValue(int(fraction * 1000))
        prefix = "Preview: " if self.worker and self.worker.preview else ""
        self.progress_label.setText(f"{prefix}{message} — {int(fraction * 100)}%")

    def _skipped_text(self, skipped):
        if not skipped:
            return ""
        names = "\n".join(f"• {os.path.basename(p)} ({why})" for p, why in skipped[:15])
        return f"\n\nThese files were left out:\n{names}"

    def _on_success(self, path, skipped):
        if self.worker.copy_from:
            QMessageBox.information(
                self, APP_NAME, f"Your video is on the thumb drive.\n\n{path}\n\nYou can take the "
                                f"thumb drive out and plug it into the TV or projector.")
            return
        if self.worker.dvd:
            self._dvd_ready(path, skipped)
            return
        if self.worker.preview:
            if skipped:
                QMessageBox.warning(self, APP_NAME, "Preview made." + self._skipped_text(skipped))
            try:
                os.startfile(path)
            except OSError as e:
                QMessageBox.warning(self, APP_NAME, f"The preview could not be played:\n{e}")
            return
        size_mb = os.path.getsize(path) / 1024 ** 2
        text = (f"Your slideshow is ready!\n\n{path}\n({size_mb:,.0f} MB)"
                + self._skipped_text(skipped))
        buttons = ["Copy to thumb drive", "Play it", "Open folder", "Close"]
        on_thumb_drive = os.path.splitdrive(path)[0].upper() in [d for d, _ in engine.thumb_drives()]
        if on_thumb_drive:
            buttons.remove("Copy to thumb drive")
        # The message comes back after "Play it", so the video can still be copied.
        while (choice := buttons[ask(self, text, buttons, QMessageBox.Icon.Information)]) != "Close":
            if choice == "Play it":
                try:
                    os.startfile(path)
                except OSError as e:
                    QMessageBox.warning(self, APP_NAME, f"The video could not be played:\n{e}")
            elif choice == "Open folder":
                self._show_in_folder(path)
            elif self.copy_to_thumb_drive(path):
                return

    def _on_failure(self, message):
        QMessageBox.critical(self, APP_NAME, message + "\n\nYour slideshow is still open.")

    def _on_cancelled(self):
        if not self.worker.preview:
            QMessageBox.information(self, APP_NAME, "Stopped. The unfinished file was deleted.")

    def _on_worker_finished(self):
        self.worker = None
        self.progress_row.hide()
        self.actions_panel.show()
        self._refresh()

    # -- closing ---------------------------------------------------------------------

    def closeEvent(self, event):
        if self.worker:
            what = "copied" if self.worker.copy_from else "made"
            if ask(self, f"Your video is still being {what}. Stop it and close?",
                   ["Stop and close", "Keep going"]) == 1:
                event.ignore()
                return
            if self.worker is None:        # it finished while the question was showing
                event.ignore()
                return
            self.worker.cancel()
            self.worker.wait(10000)
        if not self._ok_to_discard():
            event.ignore()
            return
        for loader in self.loaders:
            loader.requestInterruption()
            loader.wait(3000)
        for path in self.preview_files:
            try:
                os.remove(path)
            except OSError:
                pass
        event.accept()


# ---------------------------------------------------------------------------
# Start-up
# ---------------------------------------------------------------------------

def show_unexpected_error(kind, value, tb):
    """Last line of defence: show a message instead of crashing."""
    text = "".join(traceback.format_exception(kind, value, tb))
    log_error(text)
    QMessageBox.critical(None, APP_NAME,
                         f"Something unexpected went wrong:\n{value}\n\n"
                         f"Your slideshow is still open. Details were saved to:\n{log_path()}")


def command_line_export(project_file, output_file):
    """Testing aid:  SlideshowMadeSimple.exe --export my.slideshow out.mp4   (or out.iso for a DVD)
    Exports without opening the window. Exit code 0 = success."""
    try:
        project = engine.Project.load(project_file)
        if output_file.lower().endswith(".iso"):
            engine.DvdMaker(project, output_file).run()
        else:
            engine.SlideshowMaker(project, output_file).run()
        return 0
    except Exception:
        log_error(traceback.format_exc())
        return 1


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--export":
        return command_line_export(sys.argv[2], sys.argv[3])
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)          # big text, big buttons, strong contrast
    icon_file = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))),
                             "icon.ico")
    if os.path.isfile(icon_file):
        app.setWindowIcon(QIcon(icon_file))
    sys.excepthook = show_unexpected_error
    window = MainWindow()
    window.showMaximized()            # use the whole screen: everything as big as possible
    # Double-clicking a .slideshow file opens it.
    if len(sys.argv) > 1 and sys.argv[1].lower().endswith(engine.PROJECT_EXTENSION):
        window.open_project(sys.argv[1])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
