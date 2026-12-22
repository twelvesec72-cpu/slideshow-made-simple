"""
Drives the real window without showing it. Run:
    .venv\\Scripts\\python.exe tests\\test_app.py
"""
import os
import random
import subprocess
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PIL import Image, ImageDraw  # noqa: E402
import pillow_heif  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

import app as appmod  # noqa: E402
import engine  # noqa: E402

FF = engine.find_ffmpeg()
results = []


def check(cond, label):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + label, flush=True)


def wait_until(qapp, cond, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def make_library(folder):
    """100 phone-sized photos (90 JPG, 10 HEIC) and 3 songs."""
    random.seed(1)
    photos = []
    for i in range(100):
        img = Image.new("RGB", (4032, 3024), tuple(random.randrange(256) for _ in range(3)))
        d = ImageDraw.Draw(img)
        for _ in range(30):   # some detail so files are realistic in size
            x, y = random.randrange(4000), random.randrange(3000)
            d.ellipse((x, y, x + 400, y + 300), fill=tuple(random.randrange(256) for _ in range(3)))
        if i % 10 == 9:
            path = os.path.join(folder, f"IMG_{i + 1}.heic")
            pillow_heif.from_pillow(img).save(path, quality=70)
        else:
            path = os.path.join(folder, f"IMG_{i + 1}.jpg")
            img.save(path, quality=88)
        photos.append(path)
    songs = []
    for i, secs in enumerate((150, 120, 90)):
        path = os.path.join(folder, f"song{i + 1}.mp3")
        subprocess.run([FF, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"sine=frequency={300 + 100 * i}:duration={secs}", "-ac", "2",
                        "-b:a", "192k", path], check=True)
        songs.append(path)
    return photos, songs


def main():
    folder = tempfile.mkdtemp(prefix="ssm_app_")
    print("making sample library…", flush=True)
    photos, songs = make_library(folder)

    qapp = QApplication(sys.argv)
    # Auto-answer message boxes and remember what they said.
    said = []
    # Our own questions: click the first button, except close the "ready" message.
    appmod.ask = lambda parent, text, buttons, icon=None: (
        said.append(text), len(buttons) - 1 if "ready" in text else 0)[1]
    # Keep the tests away from the real app's remembered folders.
    appmod.QSettings = lambda *a: QSettings(os.path.join(folder, "test.ini"), QSettings.Format.IniFormat)
    QMessageBox.information = staticmethod(lambda *a, **k: said.append(a[2]))
    QMessageBox.warning = staticmethod(lambda *a, **k: said.append(a[2]))
    QMessageBox.critical = staticmethod(lambda *a, **k: said.append(a[2]))

    w = appmod.MainWindow()
    w.show()
    check(not w.export_btn.isEnabled() and w.hint_label.text() == "Add photos first",
          "Save disabled with 'Add photos first' when empty")
    check("Start here" in w.next_label.text(), "guidance line says where to start")

    # The − / + buttons change the seconds and the big number shown.
    w.plus_btn.click()
    check(w.seconds_spin.value() == 6 and w.seconds_display.text() == "6 seconds", "+ button")
    w.minus_btn.click()
    check(w.seconds_spin.value() == 5 and w.seconds_display.text() == "5 seconds", "− button")

    # --- Add folder of photos + 3 songs, timed ---
    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: folder)
    QFileDialog.getOpenFileNames = staticmethod(lambda *a, **k: (songs, ""))
    t = time.time()
    w.add_photo_folder()
    w.add_music()
    loaded = wait_until(qapp, lambda: not w.loaders and len(w.thumbs) == 100
                        and w.music_list.count() == 3)
    took = time.time() - t
    check(loaded and took < 30, f"100 photos + 3 MP3s loaded in {took:.1f} s (< 30 s)")
    num = lambda i: w.grid.item(i).data(appmod.PHOTO_ROLE).get("number")  # noqa: E731
    check(num(0) == 1 and num(99) == 100, "photos numbered 1..100")
    check("Start here" not in w.next_label.text() and "All set" in w.next_label.text(),
          f"guidance line moves on: {w.next_label.text()[:40]}")
    names = [os.path.basename(w.grid.item(i).data(appmod.PHOTO_ROLE)["path"]) for i in range(3)]
    check(names == ["IMG_1.jpg", "IMG_2.jpg", "IMG_3.jpg"], f"sorted by file name {names}")
    check("6:00 total" in w.music_total_label.text(), f"music total: {w.music_total_label.text()}")

    # --- Fit to music summary ---
    w.fit_radio.setChecked(True)
    qapp.processEvents()
    check("3.6 seconds each" in w.summary_label.text() and "6:00 long" in w.summary_label.text(),
          f"fit to music summary: {w.summary_label.text()}")

    # --- Reorder: move photo 1 later by one; drag-style model move ---
    w.grid.setCurrentRow(0)
    w.move_photo(1)
    qapp.processEvents()
    first = os.path.basename(w.grid.item(0).data(appmod.PHOTO_ROLE)["path"])
    check(first == "IMG_2.jpg" and num(1) == 2 and
          os.path.basename(w.grid.item(1).data(appmod.PHOTO_ROLE)["path"]) == "IMG_1.jpg",
          "Move later moves a photo and renumbers")
    # The same model move a drag-and-drop performs:
    w.grid.model().moveRow(w.grid.rootIndex(), 5, w.grid.rootIndex(), 0)
    qapp.processEvents()
    qapp.processEvents()
    first = os.path.basename(w.grid.item(0).data(appmod.PHOTO_ROLE)["path"])
    check(first == "IMG_6.jpg" and num(0) == 1, f"drag move reorders ({first})")

    # --- Rotate and remove ---
    w.grid.clearSelection()
    w.grid.item(0).setSelected(True)
    w.rotate_photos(90)
    check(w.grid.item(0).data(appmod.PHOTO_ROLE)["rotation"] == 90, "rotate right = 90°")
    w.grid.clearSelection()
    w.grid.item(99).setSelected(True)
    w.remove_photos()
    qapp.processEvents()
    check(w.grid.count() == 99, "remove photo")
    check(w.dirty and w.windowTitle().startswith("Untitled *"), "unsaved changes shown in title")

    # --- Save, reopen ---
    project_file = os.path.join(folder, "Test show.slideshow")
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (project_file, ""))
    w.save_project()
    check(os.path.isfile(project_file) and not w.dirty, "project saved")
    before = w.current_project()
    w2 = appmod.MainWindow()
    w2.open_project(project_file)
    wait_until(qapp, lambda: not w2._loading() and len(w2.thumbs) == 99 and w2.music_list.count() == 3)
    wait_until(qapp, lambda: not w2.opening, 5)
    after = w2.current_project()
    check(after == before, "reopened project has the same photos, order, rotation and settings")
    # Unusual fade values from a saved project are kept, not lost.
    p = engine.Project.load(project_file)
    p.settings.crossfade, p.settings.music_fade = 1.5, 4.0
    odd_file = os.path.join(folder, "Odd.slideshow")
    p.save(odd_file)
    w5 = appmod.MainWindow()
    w5.open_project(odd_file)
    wait_until(qapp, lambda: not w5._loading())
    s5 = w5.current_settings()
    check(s5.crossfade == 1.5 and s5.music_fade == 4.0, "unusual fade values kept on reopen")
    w5.dirty = False
    w5.close()
    check(not w2.dirty, f"reopened project is not marked unsaved ({w2.windowTitle()})")

    # --- Missing file on reopen ---
    said.clear()
    broken = os.path.join(folder, "IMG_bad.jpg")
    with open(broken, "wb") as f:
        f.write(b"not a photo")
    w2.add_photos([engine.Photo(broken), engine.Photo(os.path.join(folder, "gone.jpg"))])
    wait_until(qapp, lambda: not w2._loading())
    qapp.processEvents()
    check(any("IMG_bad.jpg" in s and "gone.jpg" in s for s in said),
          "broken + missing photos skipped with a list")
    check(w2.grid.count() == 99, "skipped photos are not in the grid")

    # --- Export through the window (short show for speed) ---
    w3 = appmod.MainWindow()
    w3.add_photos([engine.Photo(p) for p in photos[:8]])
    w3.add_music_files(songs[2:3])
    wait_until(qapp, lambda: not w3._loading() and len(w3.thumbs) == 8 and w3.music_list.count() == 1)
    w3.seconds_spin.setValue(3)
    out = os.path.join(folder, "From window.mp4")
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (out, ""))
    said.clear()
    w3.export()
    check(w3.worker is not None and not w3.progress_row.isHidden() and w3.actions_panel.isHidden(),
          "export shows the progress bar in place of the buttons")
    wait_until(qapp, lambda: w3.worker is None, 300)
    check(os.path.isfile(out) and any("ready" in s for s in said), "export finished, 'ready' message shown")
    frames = engine.media_duration(out)
    check(frames and abs(frames - 24) < 0.1, f"8 photos × 3 s = 24 s video ({frames})")

    # Export with no music asks about a silent video.
    w4 = appmod.MainWindow()
    w4.add_photos([engine.Photo(photos[0])])
    wait_until(qapp, lambda: not w4._loading())
    said.clear()
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: ("", ""))   # user cancels the dialog
    w4.export()
    check(any("silent" in s for s in said), "no music → asks about a silent video")

    # Cancel mid-export
    w3.seconds_spin.setValue(10)
    out2 = os.path.join(folder, "Cancelled.mp4")
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (out2, ""))
    said.clear()
    w3.export()
    wait_until(qapp, lambda: w3.progress_bar.value() > 50, 60)
    w3.cancel_export()
    wait_until(qapp, lambda: w3.worker is None, 60)
    check(not os.path.exists(out2) and any("Stopped" in s for s in said),
          "cancel deletes the partial file and says so")

    for win in (w, w2, w3, w4):
        win.dirty = False
        win.close()
    print("\nALL PASSED" if all(results) else "\nSOME FAILED")
    print("library:", folder)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
