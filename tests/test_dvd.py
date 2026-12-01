"""
Checks the DVD feature. Run:  .venv\\Scripts\\python.exe tests\\test_dvd.py

Makes a short DVD disc image, then reads it back with FFmpeg's DVD reader
(the same libdvdread library many players use) to check it plays.
"""
import os
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import engine  # noqa: E402
from PIL import Image  # noqa: E402

FF = engine.find_ffmpeg()
results = []


def check(cond, label):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + label, flush=True)


def main():
    folder = tempfile.mkdtemp(prefix="ssm_dvd_")
    photos = []
    for i, color in enumerate(["red", "green", "blue", "orange", "purple", "teal"]):
        path = os.path.join(folder, f"IMG_{i + 1}.jpg")
        Image.new("RGB", (1600, 1200), color).save(path)
        photos.append(engine.Photo(path))
    song = os.path.join(folder, "song.mp3")
    subprocess.run([FF, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=20", "-ac", "2", song], check=True)

    # Bitrate maths
    check(engine.dvd_video_kbps(600) == engine.DVD_MAX_VIDEO_KBPS, "short show gets top quality")
    two_hours = engine.dvd_video_kbps(7200)
    check(two_hours and 4000 < two_hours < 5000, f"2-hour show fits ({two_hours} kbps)")
    check(engine.dvd_video_kbps(4 * 3600) is None, "4-hour show refused as too long")
    print(f"     longest DVD: {engine.format_duration(engine.dvd_max_seconds())}")

    # Make a real disc image: 6 photos x 3 s = 18 s, looping.
    project = engine.Project(photos, [song], engine.Settings(seconds_per_photo=3, dvd_loop=True))
    iso = os.path.join(folder, "Test DVD.iso")
    t = time.time()
    steps = []
    engine.DvdMaker(project, iso, progress=lambda f, m: steps.append((f, m))).run()
    print(f"     DVD made in {time.time() - t:.0f} s, {os.path.getsize(iso) / 1e6:.0f} MB")
    check(os.path.isfile(iso), "disc image made")
    check(steps and steps[-1][0] == 1.0 and all(a[0] <= b[0] + 1e-9 for a, b in zip(steps, steps[1:])),
          "progress goes steadily up to 100%")

    # Read it back as a DVD.
    out = subprocess.run([FF, "-hide_banner", "-f", "dvdvideo", "-title", "1", "-i", iso,
                          "-map", "0:v:0", "-f", "null", "-"], capture_output=True, text=True).stderr
    check("Video: mpeg2video" in out, "DVD title 1 has MPEG-2 video")
    check("720x480" in out and "DAR 16:9" in out, "NTSC 720x480 widescreen")
    check("29.97" in out, "29.97 fps (NTSC)")
    check("ac3" in out, "AC-3 sound")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", out)
    seconds = int(m.group(2)) * 60 + float(m.group(3)) if m else 0
    check(abs(seconds - 18) < 0.5, f"title plays 18 s ({seconds})")
    frames = re.findall(r"frame=\s*(\d+)", out)
    check(frames and abs(int(frames[-1]) - 18 * 29.97) < 20, f"all frames decode ({frames[-1] if frames else 0})")

    # Silent DVD still gets a (silent) sound track.
    project = engine.Project(photos[:2], [], engine.Settings(seconds_per_photo=3))
    iso2 = os.path.join(folder, "Silent.iso")
    engine.DvdMaker(project, iso2).run()
    out = subprocess.run([FF, "-hide_banner", "-f", "dvdvideo", "-i", iso2],
                         capture_output=True, text=True).stderr
    check("ac3" in out, "silent DVD has a silent sound track")

    # Cancel leaves nothing behind.
    iso3 = os.path.join(folder, "Cancel.iso")
    maker = engine.DvdMaker(engine.Project(photos * 5, [song], engine.Settings()), iso3)
    maker.progress = lambda f, m: maker.cancel() if f > 0.2 else None
    try:
        maker.run()
        check(False, "cancel works")
    except engine.ExportCancelled:
        check(not os.path.exists(iso3), "cancel works and leaves no file")

    print("burner drives found:", engine.dvd_burner_drives() or "none")
    print("\nALL PASSED" if all(results) else "\nSOME FAILED")
    print("files:", folder)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
