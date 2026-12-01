"""
app.py - the Slideshow Made Simple window. Start the app by running this file.

The window has three areas:
  - Top bar:  Add Photos, Add Music, Open Project, Save Project
  - Middle:   the photo grid (drag to reorder, rotate, remove)
  - Bottom:   music list, timing, fade and file-type settings, Preview, Export, Make DVD

The real video work happens in engine.py. Slow jobs (making thumbnails,
exporting) run in background threads so the window never freezes.
"""

import os
import subprocess
import sys
import tempfile
import traceback
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QSettings, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QIcon, QImage, QKeySequence,
                           QPainter, QPixmap, QTransform, QValidator)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFrame, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QListView,
                               QListWidget, QListWidgetItem, QMainWindow,
                               QMessageBox, QProgressBar, QPushButton,
                               QRadioButton, QSizePolicy,
                               QVBoxLayout, QWidget)

import engine

APP_NAME = "Slideshow Made Simple"
THUMB = 190                                    # thumbnail size in pixels
PHOTO_ROLE = Qt.ItemDataRole.UserRole          # where each item keeps its data
MUSIC_ROLE = Qt.ItemDataRole.UserRole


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

    def __init__(self, project, output_path, preview, dvd=False):
        super().__init__()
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
            if self.dvd:
                self.maker = engine.DvdMaker(self.project, self.output_path,
                                             progress=self.progress.emit)
            else:
                self.maker = engine.SlideshowMaker(self.project, self.output_path,
                                                   self.preview, progress=self.progress.emit)
            if self.cancel_requested:
                raise engine.ExportCancelled()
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


def placeholder_icon(number=0):
    pix = QPixmap(THUMB, THUMB)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.fillRect(8, 30, THUMB - 16, THUMB - 60, QColor(228, 231, 236))
    p.setPen(QColor(INK_SOFT))
    p.setFont(QFont("Segoe UI", 12))
    p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "Loading…")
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

        self.resize(1400, 950)
        self.setMinimumSize(1100, 760)
        self._build_ui()
        self._refresh()
        self._set_dirty(False)

    # -- building the window -------------------------------------------------

    def _card(self, number, title, extra=None):
        """A white panel with a big step number and title (and an optional button
        on the right of the title). Returns (card, layout)."""
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(12)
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
        page = QVBoxLayout(central)
        page.setContentsMargins(20, 12, 20, 14)
        page.setSpacing(12)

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
        top.addWidget(self.open_btn)
        top.addWidget(self.save_btn)
        page.addLayout(top)

        save_action = QAction(self)
        save_action.setShortcut(QKeySequence.StandardKey.Save)
        save_action.triggered.connect(self.save_project)
        self.addAction(save_action)

        # --- "What to do next" ----------------------------------------------------
        self.next_label = QLabel()
        self.next_label.setObjectName("next")
        self.next_label.setWordWrap(True)
        page.addWidget(self.next_label)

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
        right_widget.setLayout(right)
        right_widget.setFixedWidth(560)
        right.setContentsMargins(0, 0, 0, 0)
        columns.addWidget(right_widget)

        # --- Step 2 (right, top): music ------------------------------------------------
        self.add_music_btn = QPushButton("＋  Add music")
        self.add_music_btn.clicked.connect(self.add_music)
        music_card, music = self._card(2, "Add music", self.add_music_btn)
        self.music_list = QListWidget()
        self.music_list.setObjectName("music")
        self.music_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.music_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.music_list.setMinimumHeight(70)
        self.music_list.setMaximumHeight(104)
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
        make.setSpacing(10)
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
        self.export_btn.setMinimumHeight(68)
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
        self.cancel_btn.setToolTip("Stop making the video")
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
        photos = []
        for item in self.photo_items():
            data = item.data(PHOTO_ROLE)
            if only_loaded and data["id"] not in self.thumbs:
                continue
            photos.append(engine.Photo(data["path"], data["rotation"]))
        music = [item.data(MUSIC_ROLE)["path"] for item in self.music_items()]
        return engine.Project(photos, music, self.current_settings())

    # -- keeping labels and buttons up to date ---------------------------------

    def _changed(self, *args):
        self._set_dirty(True)
        self._refresh()

    def _set_dirty(self, dirty):
        if dirty and self.opening:     # filling the window from a file is not a change
            return
        self.dirty = dirty
        name = os.path.basename(self.project_path) if self.project_path else "Untitled"
        self.setWindowTitle(f"{name}{' *' if dirty else ''} — {APP_NAME}")

    def _loading(self):
        return any(loader.isRunning() for loader in self.loaders)

    def _refresh(self):
        count = self.grid.count()
        has_music = self.music_list.count() > 0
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
            f"{count} photo{'' if count == 1 else 's'}" if count else "")
        total_music = self.music_seconds()
        songs = self.music_list.count()
        self.music_total_label.setText(
            f"{songs} song{'' if songs == 1 else 's'} · {engine.format_duration(total_music)} total"
            if has_music else "No music yet. The video will be silent.")

        # Summary line
        settings = self.current_settings()
        if count:
            each = engine.seconds_per_photo(count, settings, total_music)
            length = engine.slideshow_seconds(count, settings, total_music)
            each_text = f"{each:.1f}".rstrip("0").rstrip(".")
            text = (f"{count} photo{'' if count == 1 else 's'} · {each_text} seconds each · "
                    f"{engine.format_duration(length)} long")
            if settings.fit_to_music and each < engine.MIN_SECONDS_PER_PHOTO:
                text = f"Too many photos for this music ({each:.2f} seconds each)"
            self.summary_label.setText(text)
        else:
            self.summary_label.setText("No photos yet")

        # Buttons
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
        can_export = count > 0 and not busy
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
        self.hint_label.setVisible(bool(self.hint_label.text()))
        for w in (self.add_photos_btn, self.add_folder_btn, self.add_music_btn, self.open_btn,
                  self.save_btn, self.seconds_radio, self.more_btn):
            w.setEnabled(not busy)

        # What to do next, in plain words
        if busy:
            nxt = ("Please wait — your video is being made. This can take a few minutes. "
                   "You can keep using the computer.")
        elif loading:
            nxt = "Loading your photos… one moment."
        elif count == 0:
            nxt = "<b>Start here:</b> click  <b>“＋ Add photos”</b>  to choose your pictures."
        elif not has_music:
            nxt = ("<b>Next:</b> drag the photos into the order you like. Then add music in "
                   "step 2, or skip straight to step 3.")
        else:
            nxt = ("<b>All set!</b> Click  <b>“Save the video”</b>  in step 3. "
                   "You can watch a preview first.")
        self.next_label.setText(nxt)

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
                     else placeholder_icon(number))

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
            self.add_photos([engine.Photo(p) for p in sorted(paths, key=engine.natural_sort_key)])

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
        self.add_photos([engine.Photo(p) for p in sorted(paths, key=engine.natural_sort_key)])

    def add_photos(self, photos, mark_dirty=True):
        """Put photos in the grid now; their thumbnails arrive in the background."""
        jobs = []
        icon = placeholder_icon()
        for photo in photos:
            if os.path.splitext(photo.path)[1].lower() not in engine.PHOTO_EXTENSIONS:
                self.load_failures.append(photo.path)
                continue
            photo_id = self.next_id
            self.next_id += 1
            item = QListWidgetItem(icon, "")
            item.setData(PHOTO_ROLE, {"id": photo_id, "path": photo.path,
                                      "rotation": photo.rotation % 360})
            item.setToolTip(photo.path)
            self.grid.addItem(item)
            jobs.append((photo_id, photo.path))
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
        if not self._loading():
            self.opening = False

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
        self.thumbs[photo_id] = image
        item = self._find_photo_item(photo_id)
        if item:
            self._update_icon(item)

    def _thumbnail_failed(self, photo_id, path):
        if not self._from_current(self.sender()):
            return
        self.load_failures.append(path)
        item = self._find_photo_item(photo_id)
        if item:
            self.grid.takeItem(self.grid.row(item))

    def rotate_photos(self, degrees):
        for item in self.grid.selectedItems():
            data = item.data(PHOTO_ROLE)
            data["rotation"] = (data["rotation"] + degrees) % 360
            item.setData(PHOTO_ROLE, data)
            if data["id"] in self.thumbs:
                self._update_icon(item)
        self._changed()

    def remove_photos(self):
        for item in self.grid.selectedItems():
            self.thumbs.pop(item.data(PHOTO_ROLE)["id"], None)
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
        self._start_loader(MusicLoader(paths))
        self._set_dirty(True)

    def _music_ready(self, path, seconds):
        if not self._from_current(self.sender()):
            return
        name = os.path.basename(path)
        item = QListWidgetItem(f"{name}  —  {engine.format_duration(seconds)}")
        item.setData(MUSIC_ROLE, {"path": path, "seconds": seconds})
        item.setToolTip(path)
        self.music_list.addItem(item)
        self._refresh()

    def _music_failed(self, path):
        if self._from_current(self.sender()):
            self.load_failures.append(path)

    def remove_music(self):
        for item in self.music_list.selectedItems():
            self.music_list.takeItem(self.music_list.row(item))
        self._changed()

    # -- projects -------------------------------------------------------------------

    def save_project(self):
        """Save to the current file, or ask where if it was never saved."""
        if not self.project_path:
            return self.save_project_as()
        try:
            self.current_project().save(self.project_path)
        except OSError as e:
            QMessageBox.critical(self, APP_NAME, f"The project could not be saved:\n{e}")
            return False
        self._set_dirty(False)
        return True

    def save_project_as(self):
        start = os.path.join(self._last_folder("project_folder"), "My slideshow.slideshow")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save project", start, f"Slideshow project (*{engine.PROJECT_EXTENSION})")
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
        answer = QMessageBox.question(
            self, APP_NAME, "Save the changes to this slideshow first?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Save:
            return self.save_project()
        return answer == QMessageBox.StandardButton.Discard

    def open_project(self, path=None):
        if not self._ok_to_discard():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Open project", self._last_folder("project_folder"),
                f"Slideshow project (*{engine.PROJECT_EXTENSION})")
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
        self._fit_after_music_load = s.fit_to_music
        self.seconds_radio.setChecked(True)

        missing = [p.path for p in project.photos if not os.path.isfile(p.path)]
        missing += [m for m in project.music if not os.path.isfile(m)]
        self.load_failures += missing
        self.add_photos([p for p in project.photos if os.path.isfile(p.path)], mark_dirty=False)
        songs = [m for m in project.music if os.path.isfile(m)]
        if songs:
            loader = MusicLoader(songs)
            loader.finished.connect(self._after_project_music)
            self._start_loader(loader)
        self.project_path = path
        self.dirty = False
        self._set_dirty(False)
        if not self._loading():
            QTimer.singleShot(0, self._finish_opening)
            self._report_failures()

    def _after_project_music(self):
        """Music from an opened project has loaded: turn "Fit to music" back on."""
        if not self._from_current(self.sender()):
            return
        if getattr(self, "_fit_after_music_load", False) and self.music_list.count():
            self._refresh()                       # enables the "Fit to music" button
            self.fit_radio.setChecked(True)
        self._fit_after_music_load = False
        self._refresh()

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
                f"With \"Fit to music\", each photo would only show for {each:.2f} seconds. "
                f"Add more music, remove some photos, or choose seconds per photo instead.")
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
            answer = QMessageBox.question(
                self, APP_NAME, "No music has been added. Export a silent video?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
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
            box = QMessageBox(QMessageBox.Icon.Warning, APP_NAME,
                              "Before you export:\n\n" + "\n\n".join(warnings), parent=self)
            go = box.addButton("Export anyway", QMessageBox.ButtonRole.AcceptRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is not go:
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
            answer = QMessageBox.question(
                self, APP_NAME, "No music has been added. Make a silent DVD?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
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
            box = QMessageBox(QMessageBox.Icon.Warning, APP_NAME,
                              f"Making a DVD can need up to {need / 1024 ** 3:.0f} GB of working "
                              f"space on the C: drive, and {free / 1024 ** 3:.1f} GB is free.",
                              parent=self)
            go = box.addButton("Make it anyway", QMessageBox.ButtonRole.AcceptRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is not go:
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
        box = QMessageBox(QMessageBox.Icon.Information, APP_NAME,
                          text + f"\n\n{path}" + self._skipped_text(skipped), parent=self)
        burn_btn = box.addButton("Burn DVD", QMessageBox.ButtonRole.AcceptRole) if drives else None
        open_btn = box.addButton("Open folder", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if burn_btn is not None and box.clickedButton() is burn_btn:
            engine.burn_disc_image(path, drives[0])
        elif box.clickedButton() is open_btn:
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')

    def _start_worker(self, project, path, preview, dvd=False):
        self.worker = ExportWorker(project, path, preview, dvd)
        self.worker.progress.connect(self._on_progress)
        self.worker.succeeded.connect(self._on_success)
        self.worker.failed.connect(self._on_failure)
        self.worker.cancelled.connect(self._on_cancelled)
        self.worker.finished.connect(self._on_worker_finished)
        self.progress_bar.setValue(0)
        self.progress_label.setText("Making a preview…" if preview else
                                    "Making your DVD…" if dvd else "Making your video…")
        self.cancel_btn.setEnabled(True)
        self.actions_panel.hide()
        self.progress_row.show()
        self._refresh()
        self.worker.start()

    def cancel_export(self):
        if self.worker:
            self.cancel_btn.setEnabled(False)
            self.progress_label.setText("Cancelling…")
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
        box = QMessageBox(QMessageBox.Icon.Information, APP_NAME,
                          f"Your slideshow is ready!\n\n{path}\n({size_mb:,.0f} MB)"
                          + self._skipped_text(skipped), parent=self)
        open_btn = box.addButton("Open folder", QMessageBox.ButtonRole.AcceptRole)
        play_btn = box.addButton("Play it", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is open_btn:
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        elif box.clickedButton() is play_btn:
            os.startfile(path)

    def _on_failure(self, message):
        QMessageBox.critical(self, APP_NAME, message + "\n\nYour project is still open.")

    def _on_cancelled(self):
        if not self.worker.preview:
            what = "DVD" if self.worker.dvd else "Export"
            QMessageBox.information(self, APP_NAME,
                                    f"{what} cancelled. The unfinished file was deleted.")

    def _on_worker_finished(self):
        self.worker = None
        self.progress_row.hide()
        self.actions_panel.show()
        self._refresh()

    # -- closing ---------------------------------------------------------------------

    def closeEvent(self, event):
        if self.worker:
            answer = QMessageBox.question(self, APP_NAME, "An export is running. Stop it and quit?")
            if answer != QMessageBox.StandardButton.Yes:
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
                         f"Your project is still open. Details were saved to:\n{log_path()}")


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
