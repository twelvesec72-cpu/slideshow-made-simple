"""
Checks the things added in version 1.1, without showing the window. Run:
    .venv\\Scripts\\python.exe tests\\test_v11.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PIL import Image, ImageCms  # noqa: E402
from PySide6.QtCore import QPoint, QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton  # noqa: E402

import app as appmod  # noqa: E402
import engine  # noqa: E402

results = []


def check(cond, label):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + label, flush=True)


def main():
    folder = tempfile.mkdtemp(prefix="ssm_v11_")
    qapp = QApplication(sys.argv)
    qapp.setStyle("Fusion")
    qapp.setStyleSheet(appmod.STYLE)
    said, answers = [], []

    def fake_ask(parent, text, buttons, icon=None):
        """Click the button named next in `answers`; otherwise the last (safe) one."""
        said.append(text)
        return buttons.index(answers.pop(0)) if answers else len(buttons) - 1
    appmod.ask = fake_ask
    for name in ("information", "warning", "critical"):
        setattr(QMessageBox, name, staticmethod(lambda *a, **k: said.append(a[2])))
    appmod.QSettings = lambda *a: QSettings(os.path.join(folder, "t.ini"), QSettings.Format.IniFormat)

    def wait(cond, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            qapp.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return False

    def settle(w):
        wait(lambda: not w._loading())
        wait(lambda: False, 0.15)

    # 3 photos on the PC, 3 photos and a song on a "thumb drive"
    usb = os.path.join(folder, "usb")
    os.mkdir(usb)
    paths = []
    for i in range(6):
        p = os.path.join(usb if i >= 3 else folder, f"p{i}.jpg")
        Image.new("RGB", (800, 600), (40 * i, 90, 120)).save(p)
        paths.append(p)
    song = os.path.join(usb, "song.mp3")
    subprocess.run([engine.find_ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=duration=24", song], check=True)
    show = os.path.join(folder, "show.slideshow")
    engine.Project([engine.Photo(p, 90) for p in paths], [song],
                   engine.Settings(fit_to_music=True)).save(show)
    saved = json.load(open(show, encoding="utf-8"))

    # --- Files that can't be found are kept ---
    away = os.path.join(folder, "elsewhere")
    os.rename(usb, away)
    w = appmod.MainWindow()
    # Real Windows fonts (so sizes are right), but nothing appears on the screen.
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.show()
    w.open_project(show)
    settle(w)
    check(w.grid.count() == 6 and w.missing_count() == (3, 1), "missing photos and song stay in the list")
    check(any("3 photos and 1 song can't be found" in s for s in said), "says what is missing")
    check(not w.find_btn.isHidden(), "'Find missing files' button is shown")
    w.save_project()
    check(json.load(open(show, encoding="utf-8")) == saved, "saving with files missing loses nothing")
    ready = w.current_project(only_loaded=True)
    check(len(ready.photos) == 3 and not ready.music, "the video leaves the missing files out")
    check("3 photos" in w.summary_label.text(), f"length counts only found photos: {w.summary_label.text()}")

    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: folder)
    answers[:] = ["Show me the folder"]
    w.find_missing()
    settle(w)
    check(w.missing_count() == (0, 0) and w.find_btn.isHidden(), "'Show me the folder' finds them")
    check(w.fit_radio.isChecked(), "'just long enough for the music' comes back with the song")
    check(len(w.current_project(only_loaded=True).photos) == 6, "found photos are used again")
    w.dirty = False

    os.rename(away, usb)
    w.open_project(show)
    settle(w)
    check(w.missing_count() == (0, 0) and w.fit_radio.isChecked(), "nothing missing: opens normally")
    check(not w.history and not w.undo_btn.isEnabled() and not w.dirty, "a fresh slideshow has nothing to undo")

    # --- A slideshow moved together with its photos ---
    moved = os.path.join(folder, "moved")
    os.mkdir(moved)
    os.rename(paths[0], os.path.join(moved, "p0.jpg"))
    check(engine.find_moved_file(paths[0], os.path.join(moved, "x.slideshow")) ==
          os.path.join(moved, "p0.jpg"), "finds photos next to the slideshow file")
    os.rename(os.path.join(moved, "p0.jpg"), paths[0])

    # --- Undo ---
    before = w._state()
    w.grid.selectAll()
    w.remove_photos()
    settle(w)
    check(w.grid.count() == 0 and w.undo_btn.isEnabled(), "all photos removed")
    w.undo()
    settle(w)
    check(w._state() == before, "Undo brings back all photos, order and rotation")
    check(not w.grid.item(0).icon().isNull() and w.grid.item(5).data(appmod.PHOTO_ROLE)["number"] == 6,
          "Undo restores pictures and numbers")
    w.grid.model().moveRow(w.grid.rootIndex(), 5, w.grid.rootIndex(), 0)
    settle(w)
    w.grid.clearSelection()
    w.grid.item(0).setSelected(True)
    w.rotate_photos(90)
    w.music_list.item(0).setSelected(True)
    w.remove_music()
    settle(w)
    check(len(w.history) == 3, "drag, turn and remove song are three steps")
    for _ in range(3):
        w.undo()
        settle(w)
    check(w._state() == before and not w.history, "three Undos go back to the start")

    # --- Same photos twice ---
    answers[:] = ["Leave them out"]
    w._add_chosen(paths)
    settle(w)
    check(w.grid.count() == 6, "photos already there can be left out")
    answers[:] = ["Show them again"]
    w._add_chosen(paths[:2])
    settle(w)
    check(w.grid.count() == 8, "or shown again on purpose")

    # A broken photo is reported, and Undo does not bring it back
    broken = os.path.join(folder, "broken.jpg")
    open(broken, "w").write("no")
    w._add_chosen([broken])
    settle(w)
    while w.history:
        w.undo()
        settle(w)
    check(all("broken" not in i.data(appmod.PHOTO_ROLE)["path"] for i in w.photo_items()),
          "Undo never brings back a broken photo")

    # --- Music and photos of different lengths ---
    advice = lambda n, secs, music, fit=False: w._music_advice(  # noqa: E731
        n, engine.Settings(fit_to_music=fit), secs, music)
    check("longer" in advice(6, 30, 60) and "To match" in advice(6, 30, 60), "says when music is longer")
    check("To match" not in advice(6, 30, 300), "no silly advice (50 seconds per photo)")
    check("play again" in advice(20, 100, 60), "says when music will repeat")
    check(not advice(6, 30, 33) and not advice(6, 30, 60, True), "quiet when they match")

    # --- Every button fits on small screens ---
    w.dirty = False
    empty = appmod.MainWindow()
    empty.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    empty.show()
    for name, size in (("1366x768", (1366, 689)), ("1920x1080 at 150%", (1280, 641)),
                       ("1920x1080 at 125%", (1536, 785)), ("1600x900", (1600, 820)),
                       ("1920x1080 at 100%", (1920, 1000))):
        w.resize(*size)
        empty.resize(*size)
        wait(lambda: False, 0.2)
        scrolls = [empty.right_side.verticalScrollBar().maximum()]       # no photos yet
        w.format_combo.setCurrentIndex(1)                                # extra line of text
        wait(lambda: False, 0.1)
        scrolls.append(w.right_side.verticalScrollBar().maximum())
        w.format_combo.setCurrentIndex(0)
        w.worker = appmod.ExportWorker(None, "", False)                  # busy (never started)
        w.actions_panel.hide()
        w.progress_row.show()
        w._refresh()
        wait(lambda: False, 0.1)
        scrolls.append(w.right_side.verticalScrollBar().maximum())
        w._on_worker_finished()
        wait(lambda: False, 0.1)
        scrolls.append(w.right_side.verticalScrollBar().maximum())
        bad = [b.text() for b in w.findChildren(QPushButton) if b.isVisible() and b.window() is w and
               (b.width() < b.sizeHint().width() or b.mapTo(w, QPoint(0, b.height())).y() > w.height())]
        check((w.width(), w.height()) == size and not bad and
              not any(scrolls), f"everything fits: {name} {bad or ''} {scrolls if any(scrolls) else ''}")

    # --- Copy to a thumb drive (a folder stands in for the drive) ---
    drive = os.path.join(folder, "drive")
    os.mkdir(drive)
    video = os.path.join(folder, "Trip.mp4")
    data = os.urandom(9_000_000)
    open(video, "wb").write(data)
    engine.FileCopier(video, os.path.join(drive, "Trip.mp4")).run()
    check(open(os.path.join(drive, "Trip.mp4"), "rb").read() == data and
          os.listdir(drive) == ["Trip.mp4"], "copy is exact and leaves nothing extra")
    copier = engine.FileCopier(video, os.path.join(drive, "Two.mp4"))
    copier.progress = lambda f, m: copier.cancel()
    try:
        copier.run()
        stopped = False
    except engine.ExportCancelled:
        stopped = True
    check(stopped and os.listdir(drive) == ["Trip.mp4"], "Stop deletes the half-made copy")
    try:
        engine.FileCopier(video, os.path.join(folder, "no such drive", "x.mp4")).run()
        message = ""
    except engine.ExportError as e:
        message = str(e)
    check("still safe" in message, "drive pulled out: clear message")

    # The whole path through the window: no drive at first, then plugged in.
    real_join = os.path.join
    states = [[], [("Q:", "MY USB")]]
    engine.thumb_drives = lambda: states.pop(0) if len(states) > 1 else states[0]
    engine.free_bytes = lambda p: 10 ** 10
    engine.drive_file_system = lambda p: "FAT32"
    started = []
    w._start_worker = lambda *a, **k: started.append((a, k))
    answers[:] = ["It's plugged in"]
    check(w.copy_to_thumb_drive(video) and started[0][0][1] == real_join("Q:\\", "Trip.mp4"),
          "asks for the thumb drive, then copies to it")
    engine.free_bytes = lambda p: 1000
    said.clear()
    check(not w.copy_to_thumb_drive(video) and "enough room" in said[-1], "full thumb drive: clear message")
    limit, engine.FAT32_LIMIT = engine.FAT32_LIMIT, 1000
    check(not w.copy_to_thumb_drive(video) and "too big" in said[-1], "over 4 GB on FAT32: clear message")
    engine.FAT32_LIMIT = limit

    # --- Help ---
    opened = []
    real_start, os.startfile = os.startfile, opened.append
    w.open_help()
    os.startfile = real_start
    check(opened and os.path.getsize(opened[0]) > 100_000, "Help opens the PDF guide")

    # --- Saving safely, damaged files, iPhone colours ---
    good = open(show, encoding="utf-8").read()
    real_dump = json.dump

    def full_disk(*a, **k):
        raise OSError("No space left")
    json.dump = full_disk
    w.save_project()
    json.dump = real_dump
    check(open(show, encoding="utf-8").read() == good and not os.path.exists(show + ".unfinished"),
          "a failed save leaves the old slideshow untouched")
    for text in ("[]", "{", '{"photos": [1]}'):
        bad_file = os.path.join(folder, "bad.slideshow")
        open(bad_file, "w").write(text)
        try:
            engine.Project.load(bad_file)
            ok = False
        except ValueError:
            ok = True
        check(ok, f"damaged slideshow file is reported: {text}")

    # A profile with red and blue swapped shows whether profiles are really used.
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    check(engine._to_srgb(Image.new("RGB", (4, 4), (200, 30, 40))).getpixel((0, 0)) == (200, 30, 40),
          "photo without a profile is unchanged")
    img = Image.new("RGB", (4, 4), (200, 30, 40))
    img.info["icc_profile"] = srgb
    check(engine._to_srgb(img).getpixel((0, 0)) == (200, 30, 40), "standard-colour photo is unchanged")
    wide = bytearray(srgb)                # give it different colours and another name
    i, j = wide.find(b"rXYZ"), wide.find(b"bXYZ")
    wide[i:i + 4], wide[j:j + 4] = b"bXYZ", b"rXYZ"
    wide = bytes(wide).replace("sRGB".encode("utf-16-be"), "Test".encode("utf-16-be"))
    img.info["icc_profile"] = wide
    turned = engine._to_srgb(img).getpixel((0, 0))
    check(turned[2] > 150 and turned[0] < 80, f"a photo's own colour profile is used {turned}")
    img.info["icc_profile"] = b"rubbish"
    check(engine._to_srgb(img).getpixel((0, 0)) == (200, 30, 40), "a broken profile is ignored")

    w.dirty = False
    w.close()
    empty.close()
    print("\nALL PASSED" if all(results) else "\nSOME FAILED")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
