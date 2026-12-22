"""
engine.py - the part of Slideshow Made Simple that makes the video.

This file has no windows or buttons. The window (app.py) uses it.

How a slideshow is made, step by step:
  1. All the MP3s are joined into one music file, and its exact length is measured.
  2. Every photo is turned upright (using the camera's rotation data), rotated
     if the user asked, and resized to exactly the video size (for example
     1920x1080). These ready-made "frames" go in a temporary folder.
  3. FFmpeg makes a short video piece for each photo (a "hold") and for each
     crossfade between two photos (a "fade").
  4. The pieces are joined into one MP4, and the music is added on top.
"""

import contextlib
import ctypes
import io
import json
import os
import re
import shutil
import string
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field

from PIL import Image, ImageCms, ImageOps
import pillow_heif

# Teach Pillow how to open iPhone HEIC photos.
pillow_heif.register_heif_opener()


# ---------------------------------------------------------------------------
# Fixed settings
# ---------------------------------------------------------------------------

VERSION = "1.1"
FPS = 30                                    # frames per second in the video
PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".heif"}
MUSIC_EXTENSIONS = {".mp3"}
RESOLUTIONS = {"1080p": (1920, 1080), "720p": (1280, 720)}
PREVIEW_SIZE = (640, 360)
AUDIO_KBPS = 192
MAX_VIDEO_MBPS = {"1080p": 10, "720p": 6, "preview": 2}   # caps the file size
FAT32_LIMIT = 4 * 1024 ** 3 - 1            # biggest file a FAT32 drive can hold
MIN_SECONDS_PER_PHOTO = 1.0
END_FADE_SECONDS = 1.0                      # picture fades to black at the very end
PROJECT_EXTENSION = ".slideshow"


class ExportCancelled(Exception):
    """Raised when the user presses Cancel during an export."""


class ExportError(Exception):
    """Raised when an export fails. The message is written for the user."""


# ---------------------------------------------------------------------------
# The project: what the user has picked
# ---------------------------------------------------------------------------

@dataclass
class Settings:
    seconds_per_photo: float = 5.0
    fit_to_music: bool = False
    crossfade: float = 1.0          # seconds
    music_fade: float = 3.0         # seconds
    photo_fit: str = "fit"          # "fit" = black bars, "fill" = crop
    resolution: str = "1080p"       # "1080p" or "720p"
    video_format: str = "mp4"       # a key of VIDEO_FORMATS
    dvd_loop: bool = False          # DVD only: start again after the last photo


@dataclass
class Photo:
    path: str
    rotation: int = 0               # extra clockwise turn: 0, 90, 180 or 270


@dataclass
class Project:
    photos: list = field(default_factory=list)   # list of Photo
    music: list = field(default_factory=list)    # list of MP3 paths
    settings: Settings = field(default_factory=Settings)

    def save(self, path):
        """Save the project as a small text (JSON) file."""
        data = {
            "version": 1,
            "photos": [asdict(p) for p in self.photos],
            "music": list(self.music),
            "settings": asdict(self.settings),
        }
        # Write a new file first, then swap it in, so a crash or a full disk
        # can never damage the slideshow that was saved before.
        partial = path + ".unfinished"
        try:
            with open(partial, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(partial, path)
        except OSError:
            with contextlib.suppress(OSError):
                os.remove(partial)
            raise

    @staticmethod
    def load(path):
        """Open a saved project. Raises ValueError if the file is not a project."""
        try:
            # "utf-8-sig" also reads files saved by Notepad/PowerShell with a BOM mark.
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            settings = Settings()
            for key, value in data.get("settings", {}).items():
                if hasattr(settings, key) and value is not None:
                    setattr(settings, key, value)
            photos = [Photo(p["path"], int(p.get("rotation", 0)) % 360)
                      for p in data.get("photos", [])]
            music = [str(m) for m in data.get("music", [])]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            raise ValueError(f"This file is not a saved slideshow, or it is damaged ({e}).")
        return Project(photos, music, settings)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def natural_sort_key(path):
    """Sort 'IMG_2' before 'IMG_10', the way Windows Explorer does."""
    name = os.path.basename(path).lower()
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def format_duration(seconds):
    """Turn 205.4 into '3:25' (or '1:03:25' when over an hour)."""
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def find_ffmpeg():
    """Find ffmpeg.exe: first next to the app (bundled), then on the PC."""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    places = []
    if getattr(sys, "frozen", False):                  # running as the .exe
        places.append(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)))
        places.append(os.path.dirname(sys.executable))
    here = os.path.dirname(os.path.abspath(__file__))
    places += [os.path.join(here, "bin"), here]
    for folder in places:
        candidate = os.path.join(folder, exe)
        if os.path.isfile(candidate):
            return candidate
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise ExportError("FFmpeg is missing, so the app cannot make videos. "
                      "Please reinstall Slideshow Made Simple.")


def _no_window_flag():
    """Stop a black console window flashing up each time FFmpeg runs."""
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def friendly_ffmpeg_error(stderr):
    """Turn FFmpeg's technical error text into plain words."""
    text = stderr.lower()
    if "no space left" in text:
        return "The disk is full. Free up some space or save to another drive."
    if "file too large" in text or "file size limit" in text:
        return ("The drive cannot hold a file this big (FAT32 drives stop at 4 GB). "
                "Try 720p, or format the thumb drive as exFAT.")
    if "permission denied" in text:
        return "Windows would not let the app write there. Try saving to another folder."
    last_lines = "\n".join(stderr.strip().splitlines()[-3:])
    return "Making the video failed. Technical details:\n" + last_lines


# ---------------------------------------------------------------------------
# Photos
# ---------------------------------------------------------------------------

_SRGB = ImageCms.createProfile("sRGB")


def _to_srgb(img):
    """Convert a photo with its own colour profile (iPhones use "Display P3") to the
    standard colours that videos use. Without this such photos look a little dull."""
    profile = img.info.get("icc_profile")
    if not profile or img.mode not in ("RGB", "CMYK"):
        return img
    try:
        source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        if "srgb" in ImageCms.getProfileDescription(source).lower():
            return img
        return ImageCms.profileToProfile(img, source, _SRGB, outputMode="RGB")
    except (ImageCms.PyCMSError, OSError, ValueError):
        return img                       # an odd profile is no reason to lose the photo


def _to_rgb(img):
    """Make any photo plain RGB. See-through parts of PNGs become black."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        background = Image.new("RGB", img.size, (0, 0, 0))
        background.paste(img, mask=img.getchannel("A"))
        return background
    return img.convert("RGB")


def load_upright(path, at_least=None):
    """Open a photo and turn it upright using the camera's rotation data.

    at_least: (w, h). For big JPEGs, decode at a smaller size that is still at
    least this big. This is much faster and keeps memory low for huge photos.
    """
    with Image.open(path) as img:
        if at_least and img.format == "JPEG":
            img.draft("RGB", at_least)
        img.load()
        img = ImageOps.exif_transpose(img)
        return _to_rgb(_to_srgb(img))


def make_thumbnail(path, box=160):
    """Small upright copy of a photo for the grid. Raises if the file is broken."""
    img = load_upright(path, at_least=(box * 2, box * 2))
    img.thumbnail((box, box), Image.LANCZOS)
    return img


def make_frame(path, rotation, size, photo_fit):
    """Make one video frame of exactly `size` from a photo."""
    longest = max(size)
    img = load_upright(path, at_least=(longest, longest))
    if rotation % 360:
        img = img.rotate(-rotation, expand=True)        # PIL turns anticlockwise
    if photo_fit == "fill":
        return ImageOps.fit(img, size, Image.LANCZOS)    # fill the frame, crop edges
    img = ImageOps.contain(img, size, Image.LANCZOS)     # fit inside, keep shape
    frame = Image.new("RGB", size, (0, 0, 0))
    frame.paste(img, ((size[0] - img.width) // 2, (size[1] - img.height) // 2))
    return frame


# ---------------------------------------------------------------------------
# Music
# ---------------------------------------------------------------------------

def media_duration(path):
    """Length of an audio file in seconds, or None if it is not playable audio."""
    try:
        result = subprocess.run(
            [find_ffmpeg(), "-hide_banner", "-nostdin", "-i", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=_no_window_flag(), timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if "Audio:" not in result.stderr:
        return None
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
    if not match:
        return None
    h, m, s = match.groups()
    seconds = int(h) * 3600 + int(m) * 60 + float(s)
    return seconds if seconds > 0 else None


# ---------------------------------------------------------------------------
# Timing
# ---------------------------------------------------------------------------

def photo_frame_counts(photo_count, settings, music_seconds):
    """How many video frames each photo is on screen for.

    With "Fit to music", the music length is shared out so the last photo ends
    exactly when the last song ends (a few photos may get one extra frame).
    """
    if photo_count == 0:
        return []
    if settings.fit_to_music and music_seconds:
        total = int(round(music_seconds * FPS))
        base, extra = divmod(total, photo_count)
        return [base + 1 if i < extra else base for i in range(photo_count)]
    each = int(round(settings.seconds_per_photo * FPS))
    return [each] * photo_count


def crossfade_frames(settings, counts):
    """Crossfade length in frames, never more than half the shortest photo."""
    if len(counts) < 2:
        return 0
    return max(0, min(int(round(settings.crossfade * FPS)), min(counts) // 2))


def slideshow_seconds(photo_count, settings, music_seconds):
    return sum(photo_frame_counts(photo_count, settings, music_seconds)) / FPS


def seconds_per_photo(photo_count, settings, music_seconds):
    if photo_count == 0:
        return 0.0
    return slideshow_seconds(photo_count, settings, music_seconds) / photo_count


# ---------------------------------------------------------------------------
# File types
# ---------------------------------------------------------------------------
#
# Every slideshow is first made as an MP4. For the other file types FFmpeg then
# converts that MP4. "args" are the FFmpeg settings for the conversion; None
# means the MP4 itself is the result.

VIDEO_FORMATS = {
    "mp4": {
        "label": "MP4 (H.264) — best choice, plays almost everywhere",
        "ext": ".mp4", "filter": "MP4 video (*.mp4)", "args": None,
    },
    "mp4_compat": {
        "label": "MP4 extra compatible — for fussy TVs and projectors (720p)",
        "ext": ".mp4", "filter": "MP4 video (*.mp4)", "max_720p": True,
        "args": ["-c:v", "libx264", "-preset", "medium", "-crf", "21",
                 "-profile:v", "main", "-level:v", "3.1", "-pix_fmt", "yuv420p",
                 "-maxrate", "5M", "-bufsize", "10M", "-g", "30", "-bf", "2",
                 "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
                 "-movflags", "+faststart", "-f", "mp4"],
    },
    "avi": {
        "label": "AVI (Xvid + MP3) — for older USB media players and DVD players",
        "ext": ".avi", "filter": "AVI video (*.avi)", "max_mbps": {"1080p": 12, "720p": 8},
        "args": ["-c:v", "mpeg4", "-vtag", "XVID", "-q:v", "3", "-g", "30", "-bf", "2",
                 "-c:a", "libmp3lame", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-f", "avi"],
    },
    "wmv": {
        "label": "WMV (Windows Media) — for older Windows PCs and PowerPoint",
        "ext": ".wmv", "filter": "Windows Media video (*.wmv)", "max_mbps": {"1080p": 10, "720p": 6},
        "args": ["-c:v", "wmv2", "-b:v", "{mbps}M", "-g", "30",
                 "-c:a", "wmav2", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-f", "asf"],
    },
    "mpg": {
        "label": "MPEG-2 (.mpg) — for very old players",
        "ext": ".mpg", "filter": "MPEG-2 video (*.mpg)", "max_mbps": {"1080p": 15, "720p": 9},
        "args": ["-c:v", "mpeg2video", "-b:v", "{mbps}M", "-maxrate", "{mbps}M",
                 "-bufsize", "4M", "-g", "15", "-bf", "2", "-pix_fmt", "yuv420p",
                 "-c:a", "mp2", "-b:a", "224k", "-ar", "48000", "-ac", "2", "-f", "vob"],
    },
    "mov": {
        "label": "MOV (QuickTime) — for Macs, iPads and Keynote",
        "ext": ".mov", "filter": "QuickTime movie (*.mov)",
        "args": ["-c", "copy", "-movflags", "+faststart", "-f", "mov"],
    },
}


# ---------------------------------------------------------------------------
# Checks before export (disk space, FAT32)
# ---------------------------------------------------------------------------

def estimate_file_bytes(seconds, resolution, with_music=True, video_format="mp4"):
    """A safe upper guess of the video's size. Real files are usually smaller."""
    fmt = VIDEO_FORMATS.get(video_format, VIDEO_FORMATS["mp4"])
    mbps = fmt.get("max_mbps", {}).get(resolution, MAX_VIDEO_MBPS[resolution])
    if fmt.get("max_720p"):
        mbps = min(mbps, MAX_VIDEO_MBPS["720p"])
    bits_per_second = mbps * 1_000_000
    if with_music:
        bits_per_second += AUDIO_KBPS * 1000
    return int(seconds * bits_per_second / 8) + 1_000_000


def drive_file_system(path):
    """'NTFS', 'FAT32', 'exFAT' ... for the drive holding `path` (Windows only)."""
    if os.name != "nt":
        return ""
    root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    name = ctypes.create_unicode_buffer(64)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(
        ctypes.c_wchar_p(root), None, 0, None, None, None, name, len(name))
    return name.value if ok else ""


def free_bytes(folder):
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return None


def _same_drive(a, b):
    return os.path.splitdrive(os.path.abspath(a))[0].lower() == \
        os.path.splitdrive(os.path.abspath(b))[0].lower()


def preflight_warnings(project, output_path, music_seconds):
    """Problems worth telling the user about before the export starts."""
    warnings = []
    seconds = slideshow_seconds(len(project.photos), project.settings, music_seconds)
    s = project.settings
    out_size = estimate_file_bytes(seconds, s.resolution, bool(project.music), s.video_format)
    gb = out_size / 1024 ** 3

    # The video pieces and ready-made frames live in the temp folder first
    # (other file types are made from an MP4, which is in there too).
    mp4_size = estimate_file_bytes(seconds, s.resolution, bool(project.music))
    temp_need = mp4_size * (1 if s.video_format == "mp4" else 2) \
        + len(project.photos) * 1_500_000 + int(seconds * 130_000)
    out_folder = os.path.dirname(os.path.abspath(output_path))
    temp_folder = tempfile.gettempdir()

    out_free = free_bytes(out_folder)
    temp_free = free_bytes(temp_folder)
    if _same_drive(out_folder, temp_folder):
        if out_free is not None and out_free < out_size + temp_need:
            warnings.append(
                f"The drive may not have enough free space. The export can need up to "
                f"{(out_size + temp_need) / 1024 ** 3:.1f} GB and "
                f"{out_free / 1024 ** 3:.1f} GB is free.")
    else:
        if out_free is not None and out_free < out_size:
            warnings.append(
                f"The drive you are saving to may be too full. The video can be up to "
                f"{gb:.1f} GB and {out_free / 1024 ** 3:.1f} GB is free.")
        if temp_free is not None and temp_free < temp_need:
            warnings.append(
                f"The C: drive may not have enough working space. The export needs up "
                f"to {temp_need / 1024 ** 3:.1f} GB and {temp_free / 1024 ** 3:.1f} GB is free.")

    if drive_file_system(out_folder).upper().startswith("FAT") and out_size > FAT32_LIMIT:
        warnings.append(
            f"You are saving to a FAT32 drive, which cannot hold files over 4 GB. "
            f"This video could be up to {gb:.1f} GB, so it may not fit. Choose 720p, "
            f"or format the thumb drive as exFAT.")
    return warnings


# ---------------------------------------------------------------------------
# Drives, missing files and copying
# ---------------------------------------------------------------------------

def _drives_of_type(kind):
    """Drive letters of one kind, e.g. ['E:']. Kinds: 2 = removable, 5 = CD/DVD."""
    if os.name != "nt":
        return []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [f"{letter}:" for i, letter in enumerate(string.ascii_uppercase)
            if mask & (1 << i) and ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\") == kind]


def thumb_drives():
    """[(drive, name)] for each thumb drive that is plugged in, e.g. [('E:', 'KINGSTON')]."""
    found = []
    for drive in _drives_of_type(2):
        name = ctypes.create_unicode_buffer(64)
        # Fails for an empty card reader, which is exactly what we want to leave out.
        if ctypes.windll.kernel32.GetVolumeInformationW(
                ctypes.c_wchar_p(drive + "\\"), name, len(name), None, None, None, None, 0):
            found.append((drive, name.value))
    return found


def find_moved_file(path, project_path):
    """Where a file from a saved slideshow is now, or None if it can't be found.

    Looks at the saved place, next to the slideshow file, and at the same folder on
    any thumb drive (Windows can give a drive a different letter each time)."""
    if os.path.isfile(path):
        return path
    places = [os.path.join(os.path.dirname(os.path.abspath(project_path)), os.path.basename(path))]
    drive, tail = os.path.splitdrive(path)
    if len(drive) == 2:
        places += [d + tail for d, _ in thumb_drives()]
    return next((p for p in places if os.path.isfile(p)), None)


def find_in_folder(folder, names):
    """Look for files by name in a folder and the folders inside it.
    Returns {lower-case name: full path}."""
    wanted = {n.lower() for n in names}
    found = {}
    for here, _, files in os.walk(folder):
        for name in files:
            if name.lower() in wanted:
                found.setdefault(name.lower(), os.path.join(here, name))
        if len(found) == len(wanted):
            break
    return found


@contextlib.contextmanager
def keep_awake():
    """Stop the computer going to sleep while a long job runs in this thread."""
    if os.name != "nt":
        yield
        return
    continuous, system_required = 0x80000000, 0x00000001
    ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(continuous | system_required))
    try:
        yield
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(continuous))


class FileCopier:
    """Copies a finished video to a thumb drive. Used like SlideshowMaker: run(), cancel()."""

    CHUNK = 4 * 1024 * 1024

    def __init__(self, source, target, progress=None):
        self.source, self.target = source, target
        self.progress = progress or (lambda fraction, message: None)
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        partial = self.target + ".unfinished"
        try:
            size = max(1, os.path.getsize(self.source))
            done = 0
            with open(self.source, "rb") as src, open(partial, "wb") as dst:
                while chunk := src.read(self.CHUNK):
                    if self._cancel.is_set():
                        raise ExportCancelled()
                    dst.write(chunk)
                    # Really write it to the drive now, so the progress bar is honest and
                    # the drive can be unplugged as soon as we say it is finished.
                    dst.flush()
                    os.fsync(dst.fileno())
                    done += len(chunk)
                    self.progress(min(done / size, 1.0) * 0.99, "Copying to the thumb drive")
            os.replace(partial, self.target)
            self.progress(1.0, "Done")
            return []
        except BaseException as e:
            with contextlib.suppress(OSError):
                os.remove(partial)
            if isinstance(e, OSError):
                raise ExportError("The video could not be copied. Check that the thumb drive is "
                                  "plugged in and has room, then try again. Your video is still "
                                  "safe on this computer.") from e
            raise


# ---------------------------------------------------------------------------
# Making the video
# ---------------------------------------------------------------------------

class SlideshowMaker:
    """Makes one MP4. Create it, call run(), and call cancel() from another
    thread to stop early.

    progress(fraction, message) is called now and then, fraction 0.0 to 1.0.
    """

    SEGMENT_WORKERS = 3     # how many FFmpeg pieces are made at the same time

    def __init__(self, project, output_path, preview=False, progress=None):
        self.project = project
        self.output_path = os.path.abspath(output_path)
        self.preview = preview
        self.progress = self._steady(progress or (lambda fraction, message: None))
        self.ffmpeg = find_ffmpeg()
        self.skipped = []               # (path, reason) for photos/songs left out
        self._cancel = threading.Event()
        self._procs = set()
        self._lock = threading.Lock()
        self._done_units = 0
        self._total_units = 1

        s = project.settings
        if preview:
            self.size = PREVIEW_SIZE
            self.quality_key = "preview"
            self.x264 = ["-preset", "ultrafast", "-crf", "30"]
            self.audio_kbps = 96
            self.jpeg_quality = 80
        else:
            self.size = RESOLUTIONS.get(s.resolution, RESOLUTIONS["1080p"])
            self.quality_key = s.resolution if s.resolution in RESOLUTIONS else "1080p"
            self.x264 = ["-preset", "medium", "-crf", "20"]
            self.audio_kbps = AUDIO_KBPS
            self.jpeg_quality = 95

        # File type (a preview is always a plain MP4).
        self.format_key = "mp4" if preview else s.video_format
        self.format = VIDEO_FORMATS.get(self.format_key, VIDEO_FORMATS["mp4"])
        if self.format.get("max_720p") and self.quality_key == "1080p":
            self.size, self.quality_key = RESOLUTIONS["720p"], "720p"

    # -- public ------------------------------------------------------------

    def cancel(self):
        """Stop the export as soon as possible (safe to call from any thread)."""
        self._cancel.set()
        with self._lock:
            for proc in list(self._procs):
                try:
                    proc.kill()
                except OSError:
                    pass

    def run(self):
        """Make the video. Returns the list of skipped files.

        Raises ExportCancelled or ExportError. A failed or cancelled export
        never leaves a half-made video behind.
        """
        if not self.project.photos:
            raise ExportError("Add photos first.")
        work = tempfile.mkdtemp(prefix="SlideshowMaker_")
        # Write to a temporary name first, then rename when everything worked.
        root, ext = os.path.splitext(self.output_path)
        partial = root + ".unfinished" + (ext or self.format["ext"])
        convert = self.format["args"] is not None
        report = self.progress
        if convert:     # making the MP4 is the first 75%, converting it the rest
            self.progress = lambda f, m: report(min(f, 0.99) * 0.75, m)
        try:
            music_seconds = self._make_music(work)
            frames = self._make_frames(work)
            mp4 = os.path.join(work, "slideshow.mp4") if convert else partial
            seconds = self._make_video(work, frames, music_seconds, mp4)
            self._check_cancel()
            if convert:
                self._convert(work, mp4, partial, seconds, report)
            self.progress = report
            try:
                os.replace(partial, self.output_path)
            except OSError:
                raise ExportError(f"The video could not be saved as {self.output_path}. "
                                  f"If that file is open in a player, close it and try again.")
            self.progress(1.0, "Done")
            return self.skipped
        except BaseException:
            for path in (partial,):
                try:
                    os.remove(path)
                except OSError:
                    pass
            raise
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # -- steps ---------------------------------------------------------------

    def _make_music(self, work):
        """Join all MP3s into work/music.flac. Returns its length in seconds (or 0)."""
        songs = []
        for path in self.project.music:
            if os.path.isfile(path) and media_duration(path):
                songs.append(path)
            else:
                self.skipped.append((path, "missing or not a playable MP3"))
        if not songs:
            return 0.0
        self.progress(0.0, "Preparing music")
        args = []
        for song in songs:
            args += ["-i", song]
        parts = "".join(
            f"[{i}:a:0]aresample=48000,aformat=sample_fmts=s16:channel_layouts=stereo[a{i}];"
            for i in range(len(songs)))
        joins = "".join(f"[a{i}]" for i in range(len(songs)))
        graph = parts + f"{joins}concat=n={len(songs)}:v=0:a=1[out]"
        self._ffmpeg(args + ["-filter_complex", graph, "-map", "[out]",
                             "-c:a", "flac", "music.flac"], cwd=work)
        seconds = media_duration(os.path.join(work, "music.flac"))
        if not seconds:
            raise ExportError("The music could not be read.")
        return seconds

    def _make_frames(self, work):
        """Make one ready-sized JPEG per photo. Returns their paths in order."""
        photos = self.project.photos
        # Units of work: one per photo now, then about two video pieces per photo.
        self._total_units = len(photos) * 3
        self._done_units = 0

        def one(index_photo):
            index, photo = index_photo
            self._check_cancel()
            out = os.path.join(work, f"frame_{index:05d}.jpg")
            try:
                frame = make_frame(photo.path, photo.rotation, self.size,
                                   self.project.settings.photo_fit)
                frame.save(out, "JPEG", quality=self.jpeg_quality)
                result = out
            except ExportCancelled:
                raise
            except Exception as e:                 # broken, missing, unsupported
                self.skipped.append((photo.path, f"could not be opened ({e.__class__.__name__})"))
                result = None
            self._step(f"Preparing photos")
            return result

        workers = min(4, os.cpu_count() or 2)
        with ThreadPoolExecutor(workers) as pool:
            results = list(pool.map(one, enumerate(photos)))
        frames = [r for r in results if r]
        if not frames:
            raise ExportError("None of the photos could be opened.")
        return frames

    def _make_video(self, work, frames, music_seconds, output):
        settings = self.project.settings
        if settings.fit_to_music and not music_seconds:
            raise ExportError("The slideshow is set to last as long as the music, "
                              "but none of the music could be opened.")
        counts = photo_frame_counts(len(frames), settings, music_seconds)
        if min(counts) < MIN_SECONDS_PER_PHOTO * FPS:
            raise ExportError(
                f"Each photo would only show for {min(counts) / FPS:.1f} seconds. "
                f"Add more music, or choose how many seconds each photo shows.")
        fade = crossfade_frames(settings, counts)

        # Plan the pieces: hold photo 1, fade 1->2, hold photo 2, fade 2->3 ...
        pieces = []
        for i, frame in enumerate(frames):
            last = i == len(frames) - 1
            hold = counts[i] - (0 if last else fade)
            pieces.append(("hold", frame, None, hold, last))
            if not last and fade:
                pieces.append(("fade", frame, frames[i + 1], fade, False))

        # Progress: the photos are done; the pieces are the second half.
        self._total_units = len(frames) + len(pieces) + 1
        self._done_units = len(frames)

        def one(index_piece):
            index, (kind, a, b, count, last) = index_piece
            name = f"piece_{index:05d}.mp4"
            self._make_piece(work, kind, a, b, count, last, name)
            self._step("Making video")
            return name

        with ThreadPoolExecutor(self.SEGMENT_WORKERS) as pool:
            names = list(pool.map(one, enumerate(pieces)))

        with open(os.path.join(work, "pieces.txt"), "w", encoding="utf-8") as f:
            for name in names:
                f.write(f"file '{name}'\n")

        # Join the pieces and add the music.
        self.progress(self._done_units / self._total_units, "Adding music")
        total = sum(counts) / FPS
        args = ["-f", "concat", "-safe", "0", "-i", "pieces.txt"]
        if music_seconds:
            fade_len = min(settings.music_fade, total)
            audio_filter = f"afade=t=out:st={max(0.0, total - fade_len):.3f}:d={fade_len:.3f}" \
                if fade_len > 0 else "anull"
            args += ["-stream_loop", "-1", "-i", "music.flac",   # loops if too short
                     "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                     "-af", audio_filter, "-c:a", "aac", "-b:a", f"{self.audio_kbps}k",
                     "-ar", "48000", "-ac", "2"]
        else:
            args += ["-map", "0:v:0", "-c:v", "copy", "-an"]
        args += ["-t", f"{total:.3f}", "-movflags", "+faststart", "-f", "mp4", output]
        self._ffmpeg(args, cwd=work)
        self._step("Finishing")
        return total

    def _convert(self, work, mp4, output, seconds, report):
        """Turn the finished MP4 into the chosen file type."""
        mbps = self.format.get("max_mbps", {}).get(self.quality_key, 8)
        settings = [a.replace("{mbps}", str(mbps)) for a in self.format["args"]]
        label = self.format["label"].split(" —")[0]

        def on_line(line):
            if line.startswith("out_time_us="):
                try:
                    done = int(line.split("=")[1]) / 1e6 / max(seconds, 0.1)
                except ValueError:
                    return
                report(0.75 + 0.24 * max(0.0, min(done, 1.0)), f"Converting to {label}")
        report(0.75, f"Converting to {label}")
        self._ffmpeg(["-i", mp4, *settings, "-progress", "pipe:1", "-nostats", output],
                     cwd=work, on_line=on_line)

    def _make_piece(self, work, kind, a, b, count, last, name):
        """Make one short video piece with FFmpeg."""
        rate = ["-loop", "1", "-framerate", str(FPS)]
        # JPEG colours are "PC range". Players, TVs and projectors expect standard
        # "TV range" HD colour (BT.709), so convert every piece to that.
        tv_colour = "scale=out_range=tv:out_color_matrix=bt709,format=yuv420p"
        if kind == "hold":
            args = rate + ["-i", a]
            chain = tv_colour
            if last:                                  # fade to black at the very end
                end = min(int(END_FADE_SECONDS * FPS), count // 2)
                if end:
                    chain = f"fade=t=out:start_frame={count - end}:nb_frames={end}," + chain
            args += ["-vf", chain]
        else:
            seconds = count / FPS
            args = rate + ["-i", a] + rate + ["-i", b] + [
                "-filter_complex",
                f"[0:v][1:v]xfade=transition=fade:duration={seconds:.4f}:offset=0,{tv_colour}"]
        mbps = MAX_VIDEO_MBPS[self.quality_key]
        args += ["-frames:v", str(count), "-r", str(FPS),
                 "-c:v", "libx264", *self.x264,
                 "-maxrate", f"{mbps}M", "-bufsize", f"{mbps * 2}M",
                 "-pix_fmt", "yuv420p", "-profile:v", "high", "-level:v", "4.1",
                 "-color_range", "tv", "-colorspace", "bt709",
                 "-color_primaries", "bt709", "-color_trc", "bt709",
                 "-video_track_timescale", "15360", "-an", name]
        self._ffmpeg(args, cwd=work)

    # -- plumbing --------------------------------------------------------------

    @staticmethod
    def _steady(report):
        """Wrap a progress function so the bar never jumps backwards
        (work finishes out of order when several pieces are made at once)."""
        state = {"best": 0.0}
        lock = threading.Lock()

        def steady(fraction, message):
            with lock:
                state["best"] = max(state["best"], fraction)
                report(state["best"], message)
        return steady

    def _check_cancel(self):
        if self._cancel.is_set():
            raise ExportCancelled()

    def _step(self, message):
        with self._lock:
            self._done_units += 1
            fraction = self._done_units / max(1, self._total_units)
        self.progress(min(fraction, 0.99), message)

    def _ffmpeg(self, args, cwd, on_line=None):
        """Run FFmpeg and wait. Raises ExportError (plain words) if it fails.

        on_line: optional function given each line FFmpeg prints (for progress).
        """
        self._check_cancel()
        command = [self.ffmpeg, "-y", "-hide_banner", "-nostdin", "-loglevel", "error"] + args
        proc = subprocess.Popen(command, cwd=cwd,
                                stdout=subprocess.PIPE if on_line else subprocess.DEVNULL,
                                stderr=subprocess.PIPE, creationflags=_no_window_flag())
        with self._lock:
            self._procs.add(proc)
        try:
            if on_line:
                # Read errors in the background so neither pipe can fill up and stall.
                chunks = []
                reader = threading.Thread(target=lambda: chunks.append(proc.stderr.read()))
                reader.start()
                for raw in proc.stdout:
                    on_line(raw.decode("utf-8", "replace").strip())
                proc.wait()
                reader.join()
                err = b"".join(chunks)
            else:
                _, err = proc.communicate()
        finally:
            with self._lock:
                self._procs.discard(proc)
        self._check_cancel()
        if proc.returncode != 0:
            raise ExportError(friendly_ffmpeg_error(err.decode("utf-8", "replace")))


# ---------------------------------------------------------------------------
# DVD (NTSC DVD-Video disc for a TV DVD player)
# ---------------------------------------------------------------------------
#
# How a DVD is made:
#   1. The normal slideshow is made at 720p (sharper than DVD, so no quality lost).
#   2. FFmpeg turns it into DVD video: MPEG-2, 720x480 widescreen, 29.97 fps, AC-3 sound.
#   3. dvdauthor lays it out as the VIDEO_TS folder that DVD players read.
#   4. mkisofs packs that folder into one disc image (.iso) laid out the way players expect.
#   5. Windows' own "Disc Image Burner" burns the .iso to a blank DVD.

DVD_BYTES = 4_480_000_000           # usable space on a 4.7 GB DVD-R / DVD+R, with a safety margin
DVD_AUDIO_KBPS = 192
DVD_MAX_VIDEO_KBPS = 8000           # the DVD limit is 9800 in total; stay well under it
DVD_MIN_VIDEO_KBPS = 2500           # below this the picture gets blocky
DVD_CHAPTER_SECONDS = 300           # a chapter every 5 minutes (the >>| button skips ahead)


def find_tool(name):
    """Find a bundled helper program such as dvdauthor.exe or mkisofs.exe."""
    exe = name + (".exe" if os.name == "nt" else "")
    places = []
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        places += [os.path.join(base, "dvd"), base]
    here = os.path.dirname(os.path.abspath(__file__))
    places += [os.path.join(here, "bin", "dvd"), os.path.join(here, "bin")]
    for folder in places:
        candidate = os.path.join(folder, exe)
        if os.path.isfile(candidate):
            return candidate
    raise ExportError(f"{exe} is missing, so the app cannot make DVDs. "
                      f"Please reinstall Slideshow Made Simple.")


def dvd_video_kbps(seconds):
    """Video bitrate that fills one DVD without going over. None = too long to fit."""
    total_kbps = DVD_BYTES * 8 / 1000 / max(seconds, 1)
    video = int(total_kbps * 0.96) - DVD_AUDIO_KBPS      # 4% for the DVD's own overhead
    if video < DVD_MIN_VIDEO_KBPS:
        return None
    return min(video, DVD_MAX_VIDEO_KBPS)


def dvd_max_seconds():
    """The longest slideshow that fits on one DVD at acceptable quality."""
    return DVD_BYTES * 8 / 1000 * 0.96 / (DVD_MIN_VIDEO_KBPS + DVD_AUDIO_KBPS)


def dvd_burner_drives():
    """Drive letters of CD/DVD drives, e.g. ['E:']. Empty if none is plugged in."""
    return _drives_of_type(5)


def burn_disc_image(iso_path, drive):
    """Open Windows' Disc Image Burner, ready to burn `iso_path` in `drive`."""
    isoburn = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "isoburn.exe")
    subprocess.Popen([isoburn, "/Q", drive, os.path.abspath(iso_path)])


def _dvd_xml(seconds, loop):
    """The instructions dvdauthor follows: play the slideshow as soon as the disc goes in."""
    marks = ["0"] + [format_duration(t) for t in
                     range(DVD_CHAPTER_SECONDS, int(seconds) - 30, DVD_CHAPTER_SECONDS)]
    post = "<post>jump title 1;</post>" if loop else ""
    return f"""<dvdauthor dest="dvd">
  <vmgm>
    <fpc>jump title 1;</fpc>
  </vmgm>
  <titleset>
    <titles>
      <video format="ntsc" aspect="16:9" widescreen="nopanscan"/>
      <audio format="ac3" lang="en"/>
      <pgc>
        <vob file="movie.mpg" chapters="{','.join(marks)}"/>
        {post}
      </pgc>
    </titles>
  </titleset>
</dvdauthor>
"""


def _video_seconds(ffmpeg, path):
    """Length of a video even with no sound track (media_duration needs audio)."""
    result = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-i", path],
                            capture_output=True, text=True, errors="replace",
                            creationflags=_no_window_flag())
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
    if not match:
        raise ExportError("The slideshow video could not be read.")
    h, m, s = match.groups()
    return int(h) * 3600 + int(m) * 60 + float(s)


class DvdMaker:
    """Makes a DVD disc image (.iso). Used like SlideshowMaker: run(), cancel()."""

    def __init__(self, project, output_iso, progress=None):
        self.project = project
        self.output_iso = os.path.abspath(output_iso)
        self.progress = progress or (lambda fraction, message: None)
        self.ffmpeg = find_ffmpeg()
        self.dvdauthor = find_tool("dvdauthor")
        self.mkisofs = find_tool("mkisofs")
        self.skipped = []
        self._cancel = threading.Event()
        self._inner = None
        self._proc = None
        self._lock = threading.Lock()

    def cancel(self):
        """Stop as soon as possible (safe to call from any thread)."""
        self._cancel.set()
        with self._lock:
            if self._inner:
                self._inner.cancel()
            if self._proc:
                try:
                    self._proc.kill()
                except OSError:
                    pass

    def run(self):
        """Make the .iso. Returns skipped files. Raises ExportCancelled or ExportError."""
        work = tempfile.mkdtemp(prefix="SlideshowMaker_DVD_")
        try:
            # 1. The slideshow itself, at 720p (0-55% of the progress bar).
            settings = Settings(**asdict(self.project.settings))
            settings.resolution = "720p"
            settings.video_format = "mp4"
            show = Project(self.project.photos, self.project.music, settings)
            show_mp4 = os.path.join(work, "show.mp4")
            with self._lock:
                self._inner = SlideshowMaker(
                    show, show_mp4, progress=lambda f, m: self.progress(f * 0.55, m))
            self._check_cancel()
            self.skipped = self._inner.run()

            # 2. DVD video (55-92%).
            seconds = _video_seconds(self.ffmpeg, show_mp4)
            kbps = dvd_video_kbps(seconds)
            if kbps is None:
                raise ExportError(
                    f"This slideshow is {format_duration(seconds)} long, which is too long for "
                    f"one DVD. The most that fits is about {format_duration(dvd_max_seconds())}.")
            args = [self.ffmpeg, "-y", "-hide_banner", "-nostdin", "-loglevel", "error",
                    "-i", "show.mp4"]
            if media_duration(show_mp4) is None:   # DVD players expect a sound track, so add a silent one
                args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest"]
            args += ["-vf", "scale=720:480:flags=lanczos,setsar=32/27",
                     "-target", "ntsc-dvd", "-aspect", "16:9",
                     "-b:v", f"{kbps}k", "-maxrate", "9000k", "-bufsize", "1835k",
                     "-c:a", "ac3", "-b:a", f"{DVD_AUDIO_KBPS}k", "-ar", "48000", "-ac", "2",
                     "-progress", "pipe:1", "-nostats", "movie.mpg"]

            def on_line(line):
                if line.startswith("out_time_us="):
                    try:
                        done = int(line.split("=")[1]) / 1e6 / seconds
                    except ValueError:
                        return
                    self.progress(0.55 + 0.37 * max(0.0, min(done, 1.0)), "Making DVD video")
            self._run(args, work, on_line=on_line)

            # 3. DVD layout (the VIDEO_TS folder).
            self.progress(0.93, "Laying out the DVD")
            with open(os.path.join(work, "dvd.xml"), "w", encoding="utf-8") as f:
                f.write(_dvd_xml(seconds, self.project.settings.dvd_loop))
            self._run([self.dvdauthor, "-x", "dvd.xml"], work,
                      env=dict(os.environ, VIDEO_FORMAT="NTSC"))

            # 4. One disc image file.
            self.progress(0.97, "Making the disc image")
            self._run([self.mkisofs, "-dvd-video", "-quiet", "-V", "SLIDESHOW",
                       "-o", "disc.iso", "dvd"], work)
            self._check_cancel()
            try:
                if os.path.exists(self.output_iso):
                    os.remove(self.output_iso)
                shutil.move(os.path.join(work, "disc.iso"), self.output_iso)
            except OSError:
                raise ExportError(f"The disc image could not be saved as {self.output_iso}. "
                                  f"If it is open in another program, close it, or try "
                                  f"another folder.")
            self.progress(1.0, "Done")
            return self.skipped
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _check_cancel(self):
        if self._cancel.is_set():
            raise ExportCancelled()

    def _run(self, command, cwd, env=None, on_line=None):
        """Run a helper program and wait. Raises ExportError if it fails."""
        self._check_cancel()
        proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=_no_window_flag())
        with self._lock:
            self._proc = proc
        # Read the error text in the background so neither pipe can fill up and stall.
        err_chunks = []
        reader = threading.Thread(target=lambda: err_chunks.append(proc.stderr.read()))
        reader.start()
        for raw in proc.stdout:
            if on_line:
                on_line(raw.decode("utf-8", "replace").strip())
        proc.wait()
        reader.join()
        with self._lock:
            self._proc = None
        self._check_cancel()
        if proc.returncode != 0:
            err = b"".join(err_chunks).decode("utf-8", "replace")
            raise ExportError(friendly_ffmpeg_error(err))
