"""
Exports a short slideshow in every file type and checks each one.
Run:  .venv\\Scripts\\python.exe tests\\test_formats.py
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

# What FFmpeg should report inside each file: (video codec, audio codec, container)
EXPECTED = {
    "mp4": ("h264", "aac", "mov,mp4"),
    "mp4_compat": ("h264", "aac", "mov,mp4"),
    "avi": ("mpeg4", "mp3", "avi"),
    "wmv": ("wmv2", "wmav2", "asf"),
    "mpg": ("mpeg2video", "mp2", "mpeg"),
    "mov": ("h264", "aac", "mov,mp4"),
}


def inspect(path):
    out = subprocess.run([FF, "-hide_banner", "-i", path, "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    video = re.search(r"Video: (\w+)(?: \((\w+)\))?.*?(\d{3,4})x(\d{3,4})", out)
    audio = re.search(r"Audio: (\w+)", out)
    container = re.search(r"Input #0, ([\w,]+),", out)
    frames = re.findall(r"frame=\s*(\d+)", out)
    return {
        "video": video.group(1) if video else None,
        "profile": video.group(2) if video else None,
        "size": (int(video.group(3)), int(video.group(4))) if video else None,
        "audio": audio.group(1) if audio else None,
        "container": container.group(1) if container else None,
        "frames": int(frames[-1]) if frames else 0,
        "errors": "error" in out.lower().split("output #0")[-1],
    }


def main():
    folder = tempfile.mkdtemp(prefix="ssm_fmt_")
    photos = []
    for i, color in enumerate(["red", "green", "blue", "orange"]):
        path = os.path.join(folder, f"IMG_{i + 1}.jpg")
        Image.new("RGB", (1600, 1200), color).save(path)
        photos.append(engine.Photo(path))
    song = os.path.join(folder, "song.mp3")
    subprocess.run([FF, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=30", "-ac", "2", song], check=True)

    ok = True
    print(f"{'type':12} {'video':12} {'audio':8} {'size':10} {'frames':>6} {'MB':>5} {'secs':>5}  result")
    for key, (vcodec, acodec, container) in EXPECTED.items():
        settings = engine.Settings(seconds_per_photo=3, video_format=key)
        out = os.path.join(folder, "show_" + key + engine.VIDEO_FORMATS[key]["ext"])
        steps = []
        t = time.time()
        engine.SlideshowMaker(engine.Project(photos, [song], settings), out,
                              progress=lambda f, m: steps.append(f)).run()
        took = time.time() - t
        info = inspect(out)
        want_size = (1280, 720) if key == "mp4_compat" else (1920, 1080)
        checks = [
            info["video"] == vcodec,
            info["audio"] == acodec,
            info["container"] and info["container"].startswith(container.split(",")[0]),
            info["size"] == want_size,
            abs(info["frames"] - 360) <= 2,                 # 4 photos x 3 s x 30 fps
            steps[-1] == 1.0 and steps == sorted(steps),    # progress only goes up
            not os.path.exists(out.replace(engine.VIDEO_FORMATS[key]["ext"],
                                           ".unfinished" + engine.VIDEO_FORMATS[key]["ext"])),
        ]
        if key == "mp4_compat":
            checks.append(info["profile"] == "Main")
        passed = all(checks)
        ok &= passed
        size = f"{info['size'][0]}x{info['size'][1]}" if info["size"] else "?"
        print(f"{key:12} {str(info['video']):12} {str(info['audio']):8} {size:10} "
              f"{info['frames']:>6} {os.path.getsize(out) / 1e6:>5.1f} {took:>5.1f}  "
              f"{'PASS' if passed else 'FAIL ' + str(checks)}", flush=True)

    print("\nALL PASSED" if ok else "\nSOME FAILED")
    print("files:", folder)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
