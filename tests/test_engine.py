"""
Checks for engine.py. Run:  .venv\\Scripts\\python.exe tests\\test_engine.py

Makes sample photos and songs, exports slideshows and checks the results.
"""
import os
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import engine  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
import pillow_heif  # noqa: E402

FF = engine.find_ffmpeg()


def make_samples(folder):
    photos = []
    colors = ["red", "green", "blue", "orange", "purple", "teal"]
    for i, color in enumerate(colors):
        img = Image.new("RGB", (1600, 1200), color)
        ImageDraw.Draw(img).text((50, 50), f"Photo {i + 1}", fill="white")
        path = os.path.join(folder, f"IMG_{i + 1}.jpg")
        img.save(path, quality=90)
        photos.append(path)

    # A "sideways phone photo": stored landscape, EXIF says rotate 90 clockwise.
    img = Image.new("RGB", (1200, 900), "yellow")
    img.paste("black", (0, 0, 600, 900))            # left half black
    exif = Image.Exif()
    exif[0x0112] = 6
    sideways = os.path.join(folder, "IMG_7_sideways.jpg")
    img.save(sideways, exif=exif)
    photos.append(sideways)

    # PNG with a see-through area, a HEIC, and a huge photo.
    png = Image.new("RGBA", (800, 800), (0, 0, 255, 0))
    png.paste((255, 255, 255, 255), (200, 200, 600, 600))
    png_path = os.path.join(folder, "IMG_8.png")
    png.save(png_path)
    photos.append(png_path)

    heic_path = os.path.join(folder, "IMG_9.heic")
    pillow_heif.from_pillow(Image.new("RGB", (1000, 750), "pink")).save(heic_path)
    photos.append(heic_path)

    huge_path = os.path.join(folder, "IMG_10_huge.jpg")
    Image.new("RGB", (9000, 6000), "gray").save(huge_path, quality=85)
    photos.append(huge_path)

    broken = os.path.join(folder, "IMG_11_broken.jpg")
    with open(broken, "wb") as f:
        f.write(b"\xff\xd8\xff\xe0 this is not really a photo")
    photos.append(broken)

    songs = []
    for i, (freq, secs) in enumerate([(440, 7), (660, 5)]):
        path = os.path.join(folder, f"song{i + 1}.mp3")
        subprocess.run([FF, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"sine=frequency={freq}:duration={secs}", "-ac", "2",
                        "-b:a", "128k", path], check=True)
        songs.append(path)
    return photos, songs


def probe(path):
    """(video seconds, audio seconds or None, width, height, frame count)."""
    out = subprocess.run([FF, "-hide_banner", "-i", path, "-map", "0:v:0",
                          "-f", "null", "-"], capture_output=True, text=True).stderr
    frames = int(re.findall(r"frame=\s*(\d+)", out)[-1])
    w, h = map(int, re.search(r", (\d{3,4})x(\d{3,4})", out).groups())
    has_audio = "Audio: aac" in out
    dur = engine.media_duration(path)
    return dur, has_audio, w, h, frames


def frame_at(path, seconds):
    out = os.path.join(tempfile.gettempdir(), "frame_check.png")
    subprocess.run([FF, "-y", "-loglevel", "error", "-ss", str(seconds), "-i", path,
                    "-frames:v", "1", out], check=True)
    return Image.open(out).convert("RGB")


def main():
    folder = tempfile.mkdtemp(prefix="ssm_test_")
    photos, songs = make_samples(folder)
    ok = True

    def check(cond, label):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + label)
        ok &= bool(cond)

    # 1. Sort order
    sorted_names = [os.path.basename(p) for p in sorted(photos, key=engine.natural_sort_key)]
    check(sorted_names[0] == "IMG_1.jpg" and sorted_names[9].startswith("IMG_10"),
          "natural sort puts IMG_10 after IMG_9")

    # 2. Fit to music, 1080p, 2 songs = 12 s, 11 photos (1 broken -> 10 used)
    project = engine.Project([engine.Photo(p) for p in photos], songs,
                             engine.Settings(fit_to_music=True))
    out = os.path.join(folder, "fit.mp4")
    t = time.time()
    maker = engine.SlideshowMaker(project, out)
    skipped = maker.run()
    print(f"     export took {time.time() - t:.1f} s")
    dur, has_audio, w, h, frames = probe(out)
    check(len(skipped) == 1 and "broken" in skipped[0][0], "broken photo skipped and listed")
    check((w, h) == (1920, 1080), f"1080p size ({w}x{h})")
    check(has_audio, "has AAC audio")
    check(frames == 360, f"fit to music: 12 s of music -> 360 frames (got {frames})")
    check(abs(dur - 12.0) < 0.1, f"file length 12 s (got {dur})")
    check(not os.path.exists(os.path.join(folder, "fit.unfinished.mp4")), "no leftover partial file")

    # Sideways photo: photo 7 slot = frames 216..251; mid at 7.8 s.
    # Upright means the black half is on TOP (EXIF 6 turns it clockwise).
    img = frame_at(out, 6 * 1.2 + 0.6 - 0.2)
    top, bottom = img.getpixel((960, 300)), img.getpixel((960, 800))
    check(sum(top) < 60 and bottom[0] > 200 and bottom[1] > 200,
          f"sideways photo shown upright (top {top}, bottom {bottom})")

    # Black bars on a 4:3 photo (photo 1 at 0.3 s): left edge black, centre red.
    img = frame_at(out, 0.3)
    check(sum(img.getpixel((50, 540))) < 40 and img.getpixel((960, 540))[0] > 200,
          "fit mode adds black bars")

    # 3. Fixed timing, music shorter than slideshow -> loops; 720p; fill mode.
    project = engine.Project([engine.Photo(p) for p in photos[:6]], songs[:1],
                             engine.Settings(seconds_per_photo=3, photo_fit="fill",
                                             resolution="720p"))
    project.photos[0].rotation = 90
    out2 = os.path.join(folder, "fixed.mp4")
    engine.SlideshowMaker(project, out2).run()
    dur, has_audio, w, h, frames = probe(out2)
    check((w, h) == (1280, 720), "720p size")
    check(frames == 540, f"6 photos x 3 s = 540 frames (got {frames})")
    check(abs(dur - 18) < 0.1, f"music loops to fill 18 s (got {dur})")
    img = frame_at(out2, 0.3)
    check(sum(img.getpixel((20, 360))) > 200, "fill mode has no black bars")

    # Audio still playing in the middle and silent at the very end (faded).
    def loudness(path, start, length):
        r = subprocess.run([FF, "-hide_banner", "-ss", str(start), "-t", str(length), "-i", path,
                            "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True).stderr
        return float(re.search(r"mean_volume: (-?[\d.]+|-inf) dB", r).group(1))
    check(loudness(out2, 10, 1) > -30, "music audible mid-show (looped)")
    check(loudness(out2, 17.85, 0.1) < loudness(out2, 10, 1) - 15, "music fades out at the end")

    # 4. No music -> silent video
    project = engine.Project([engine.Photo(p) for p in photos[:2]], [], engine.Settings())
    out3 = os.path.join(folder, "silent.mp4")
    engine.SlideshowMaker(project, out3).run()
    dur, has_audio, w, h, frames = probe(out3)
    check(not has_audio and frames == 300, f"silent video, 2 x 5 s (frames {frames})")

    # 5. Cancel deletes the partial file
    project = engine.Project([engine.Photo(p) for p in photos[:6]] * 5, songs, engine.Settings())
    out4 = os.path.join(folder, "cancel.mp4")
    maker = engine.SlideshowMaker(project, out4)

    def progress(fraction, message):
        if fraction > 0.3:
            maker.cancel()
    maker.progress = progress
    try:
        maker.run()
        check(False, "cancel raises ExportCancelled")
    except engine.ExportCancelled:
        check(True, "cancel raises ExportCancelled")
    check(not os.path.exists(out4) and not os.path.exists(out4.replace(".mp4", ".unfinished.mp4")),
          "cancel leaves no file")

    # 6. Too many photos for the music
    project = engine.Project([engine.Photo(photos[0])] * 20, songs[:1],
                             engine.Settings(fit_to_music=True))
    try:
        engine.SlideshowMaker(project, os.path.join(folder, "x.mp4")).run()
        check(False, "too-short timing refused")
    except engine.ExportError as e:
        check("only show" in str(e), "too-short timing refused: " + str(e)[:60])

    # 7. Project save / load
    p = engine.Project([engine.Photo(photos[0], 90)], songs, engine.Settings(crossfade=0.5))
    path = os.path.join(folder, "a.slideshow")
    p.save(path)
    q = engine.Project.load(path)
    check(q == p, "project saves and reopens identically")

    # 8. FAT32 warning
    fs = engine.drive_file_system(folder)
    check(fs != "", f"file system detected ({fs})")

    print("\nALL PASSED" if ok else "\nSOME FAILED")
    print("samples:", folder)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
