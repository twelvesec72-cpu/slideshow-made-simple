"""
Draws the window to PNG files (without showing it on screen) so the design can be checked.
Run:  .venv\\Scripts\\python.exe tests\\render_ui.py <photo folder> <song.mp3> <out folder>
"""
import glob
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app as appmod  # noqa: E402
import engine  # noqa: E402


def settle(qapp, seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)


def main():
    photo_folder, song, out = sys.argv[1], sys.argv[2], sys.argv[3]
    qapp = QApplication(sys.argv)
    qapp.setStyle("Fusion")
    qapp.setStyleSheet(appmod.STYLE)
    w = appmod.MainWindow()
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.resize(1600, 820)       # a maximized window on a 1600x900 screen
    w.show()
    settle(qapp)
    w.grab().save(os.path.join(out, "ui_empty.png"))

    photos = sorted(glob.glob(os.path.join(photo_folder, "IMG_*.*")), key=engine.natural_sort_key)[:14]
    w.add_photos([engine.Photo(p) for p in photos])
    w.add_music_files([song])
    end = time.time() + 30
    while (w._loading() or len(w.thumbs) < len(photos)) and time.time() < end:
        settle(qapp, 0.1)
    settle(qapp)
    w.grid.item(2).setSelected(True)
    settle(qapp)
    w.grab().save(os.path.join(out, "ui_photos.png"))

    w.more_dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.more_dialog.show()
    settle(qapp)
    w.more_dialog.grab().save(os.path.join(out, "ui_more.png"))
    w.more_dialog.hide()
    w.dirty = False
    print("saved")


if __name__ == "__main__":
    main()
