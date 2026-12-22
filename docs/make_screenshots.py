"""
Takes the screenshots for the user guide (without showing anything on screen)
and marks the button to click with a red box.

Run:  .venv\\Scripts\\python.exe docs\\make_screenshots.py <photo folder> <song.mp3>
Images are saved in docs\\images.
"""
import glob
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import app as appmod  # noqa: E402
import engine  # noqa: E402

OUT = os.path.join(HERE, "images")
RED = (214, 32, 32)


def settle(qapp, seconds=0.25):
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)


def rect_of(widget, window):
    """Where a widget sits inside the window, as (x, y, w, h)."""
    top_left = widget.mapTo(window, QPoint(0, 0))
    return top_left.x(), top_left.y(), widget.width(), widget.height()


def shoot(window, name, marks=(), crop=None, scale=1.0):
    """Save a picture of `window`, with a red box (and number) round each widget in marks.

    crop: (x, y, w, h) part of the window to keep. Returns the file path.
    """
    path = os.path.join(OUT, name + ".png")
    window.grab().save(path)
    img = Image.open(path).convert("RGB")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 30)
    for i, (widget, label) in enumerate(marks):
        x, y, w, h = rect_of(widget, window) if not isinstance(widget, tuple) else widget
        pad = 6
        draw.rounded_rectangle((x - pad, y - pad, x + w + pad, y + h + pad), radius=14,
                               outline=RED, width=6)
        if label:
            bx, by = x + w - 10, y - 34
            if crop and by < crop[1] + 2:          # would be cut off: put it below instead
                by = y + h - 10
            draw.ellipse((bx, by, bx + 44, by + 44), fill=RED)
            draw.text((bx + 22, by + 21), label, fill="white", font=font, anchor="mm")
    if crop:
        x, y, w, h = crop
        img = img.crop((max(0, x), max(0, y), min(img.width, x + w), min(img.height, y + h)))
    if scale != 1.0:
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    img.save(path)
    return path


def grab_message_box(qapp, title, text, buttons, name, icon=QMessageBox.Icon.Information):
    box = QMessageBox(icon, title, text)
    for label, role in buttons:
        box.addButton(label, role)
    box.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    box.show()
    settle(qapp)
    box.grab().save(os.path.join(OUT, name + ".png"))
    box.hide()


def main():
    photo_folder, song = sys.argv[1], sys.argv[2]
    os.makedirs(OUT, exist_ok=True)
    qapp = QApplication(sys.argv)
    qapp.setStyle("Fusion")
    qapp.setStyleSheet(appmod.STYLE)

    w = appmod.MainWindow()
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.resize(1600, 820)
    w.show()
    settle(qapp)

    # 1. The empty window, and where to start
    shoot(w, "01_start")
    shoot(w, "02_add_photos", [(w.add_photos_btn, "1"), (w.add_folder_btn, "2")])

    # Add photos and a song
    photos = sorted(glob.glob(os.path.join(photo_folder, "*.jpg")), key=engine.natural_sort_key)[:12]
    w.add_photos([engine.Photo(p) for p in photos])
    end = time.time() + 30
    while (w._loading() or len(w.thumbs) < len(photos)) and time.time() < end:
        settle(qapp, 0.1)
    settle(qapp)
    left = rect_of(w.grid.parentWidget(), w)          # the whole step-1 card
    shoot(w, "03_photos_added", crop=(0, 0, left[0] + left[2] + 20, w.height()))

    # 2. Order and turn
    w.grid.item(2).setSelected(True)
    settle(qapp)
    item_rect = w.grid.visualItemRect(w.grid.item(2))
    origin = w.grid.viewport().mapTo(w, QPoint(0, 0))
    photo_box = (origin.x() + item_rect.x(), origin.y() + item_rect.y(),
                 item_rect.width(), item_rect.height())
    # one box round the whole row of photo buttons
    first, last = rect_of(w.rotate_left_btn, w), rect_of(w.remove_btn, w)
    buttons_box = (first[0], first[1], last[0] + last[2] - first[0], first[3])
    shoot(w, "04_pick_photo", [(photo_box, "1"), (buttons_box, "2")],
          crop=(0, 120, left[0] + left[2] + 20, w.height() - 120))
    w.grid.clearSelection()

    # 3. Music
    w.add_music_files([song])
    end = time.time() + 20
    while (w._loading() or w.music_list.count() < 1) and time.time() < end:
        settle(qapp, 0.1)
    settle(qapp)
    right = rect_of(w.add_music_btn.parentWidget(), w)     # the step-2 card
    shoot(w, "05_add_music", [(w.add_music_btn, "")],
          crop=(right[0] - 10, right[1] - 7, right[2] + 20, right[3] + 14))

    # 4. Timing
    step3 = rect_of(w.export_btn.parentWidget().parentWidget(), w)
    shoot(w, "06_timing", [(w.minus_btn, ""), (w.plus_btn, ""), (w.fit_radio, "")],
          crop=(step3[0] - 10, step3[1] - 7, step3[2] + 20, step3[3] + 14))

    # 5. Preview and save
    shoot(w, "07_save", [(w.preview_btn, "1"), (w.export_btn, "2")],
          crop=(step3[0] - 10, step3[1] - 7, step3[2] + 20, step3[3] + 14))

    # 6. While it is working
    w.worker = appmod.ExportWorker(None, "", False)      # (never started)
    w.actions_panel.hide()
    w.progress_row.show()
    w.progress_bar.setValue(430)
    w.progress_label.setText("Making video — 43%")
    w._refresh()
    settle(qapp)
    shoot(w, "08_working", [(w.cancel_btn, "")],
          crop=(step3[0] - 10, step3[1] - 7, step3[2] + 20, step3[3] + 14))
    w.worker = None
    w.progress_row.hide()
    w.actions_panel.show()
    w._refresh()

    # 7. Save / open the slideshow
    top_right = rect_of(w.open_btn, w)
    shoot(w, "10_save_project", [(w.save_btn, ""), (w.open_btn, "")],
          crop=(top_right[0] - 11, 0, w.width() - top_right[0] + 11, 76))

    # 8. More settings
    w.more_dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.more_dialog.show()
    settle(qapp)
    shoot(w.more_dialog, "12_more_settings", [(w.format_combo, "")])
    w.more_dialog.hide()

    # Message boxes
    grab_message_box(
        qapp, appmod.APP_NAME,
        "Your slideshow is ready!\n\nC:\\Users\\You\\Videos\\Family Trip.mp4\n(152 MB)",
        [(label, QMessageBox.ButtonRole.ActionRole) for label in
         ("Copy to thumb drive", "Play it", "Open folder", "Close")], "09_ready")
    grab_message_box(
        qapp, appmod.APP_NAME,
        "The DVD is ready to burn.\n\nPut a blank DVD-R or DVD+R in drive E:, then click Burn "
        "DVD. Windows' Disc Image Burner opens; click Burn there.\n\n"
        "C:\\Users\\You\\Videos\\Family Trip DVD.iso",
        [("Burn DVD", QMessageBox.ButtonRole.AcceptRole),
         ("Open folder", QMessageBox.ButtonRole.ActionRole),
         ("Close", QMessageBox.ButtonRole.RejectRole)], "11_dvd_ready")

    w.dirty = False
    print("screenshots saved in", OUT)


if __name__ == "__main__":
    main()
