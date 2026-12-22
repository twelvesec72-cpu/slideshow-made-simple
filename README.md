# Slideshow Made Simple

A Windows app that turns family photos and songs into one video slideshow,
ready for a thumb drive, a projector, a TV or a DVD. It has big buttons and
plain words, and was made for people who don't use computers much.

![The Slideshow Made Simple window](screenshot.png)

## Download

Get **SlideshowMadeSimple.exe** from the [Releases](../../releases) page and double-click it.
There is nothing to install. It runs on Windows 10 and 11, from a thumb drive if you like.

Windows may say "Windows protected your PC" the first time, because the app isn't signed.
Click **More info**, then **Run anyway**.

A large-print, step-by-step PDF guide with pictures is included:
[Slideshow Made Simple - Step by Step Guide.pdf](Slideshow%20Made%20Simple%20-%20Step%20by%20Step%20Guide.pdf).

## What it does

- Photos: JPG, PNG and HEIC (iPhone). Sideways phone photos are turned the right way automatically.
- Put photos in order by dragging, or with **Move earlier / Move later**. Turn or remove photos.
- Add one or more MP3 songs. The music fades out at the end.
- Show each photo for a set number of seconds, or make the slideshow exactly as long as the music.
- Gentle crossfades between photos.
- **Preview** a quick version before making the real one.
- Saves an MP4 video (H.264/AAC, 30 fps, 1080p or 720p).
- Other file types in case a player won't play the MP4:

| File type | Use it for |
| --- | --- |
| MP4 (H.264) | Almost everything (default) |
| MP4 extra compatible | Fussy TVs and projectors (720p, simpler H.264) |
| AVI (Xvid + MP3) | Older USB media players and DVD players with a USB port |
| WMV | Older Windows PCs and PowerPoint |
| MPEG-2 (.mpg) | Very old players |
| MOV | Macs, iPads, Keynote |

- **Make a DVD** that plays in a TV DVD player (NTSC). The app makes a disc image and
  opens Windows' own disc burner. Up to about 3½ hours fits on one disc.
- **Copy to thumb drive** with one click when the video is ready.
- **Undo** takes back changes to the photos and songs.
- **Save my slideshow** keeps the photo list and settings in a small `.slideshow` file to finish later.
  If photos have moved or a thumb drive is unplugged, the app helps find them.
- **Help** opens the step-by-step guide.
- Fits small laptop screens and Windows scaling up to 150%.

Your photos are never changed or deleted.

## Build it yourself

You need Python 3.11, [FFmpeg](https://www.gyan.dev/ffmpeg/builds/)
(`winget install Gyan.FFmpeg`), and for DVDs, `dvdauthor.exe` and `mkisofs.exe` with their DLLs
(both come with [DVDStyler](https://www.dvdstyler.org/)). Put them here:

```
bin\ffmpeg.exe
bin\dvd\dvdauthor.exe, mkisofs.exe, libiconv-2.dll, liblzma-5.dll, libxml2-2.dll, zlib1.dll
```

Then run these in PowerShell:

```powershell
.\build_exe.ps1                              # makes dist\SlideshowMadeSimple.exe
.\.venv\Scripts\python.exe app.py            # or run it from the source code
```

Tests:

```powershell
.\.venv\Scripts\python.exe tests\test_engine.py
.\.venv\Scripts\python.exe tests\test_app.py
.\.venv\Scripts\python.exe tests\test_formats.py
.\.venv\Scripts\python.exe tests\test_dvd.py
.\.venv\Scripts\python.exe tests\test_v11.py
```

| File | What it is |
| --- | --- |
| `app.py` | The window and buttons (PySide6) |
| `engine.py` | Makes the video (photos → frames → FFmpeg pieces → MP4, and DVDs) |
| `build_exe.ps1` | Builds the single .exe with PyInstaller |
| `docs\make_screenshots.py`, `docs\make_guide.py` | Rebuild the PDF guide |

Problems are logged to `%LOCALAPPDATA%\SlideshowMadeSimple\error.log`.

## License

GPL-3.0. The .exe includes FFmpeg, dvdauthor and mkisofs, which are GPL software.
[THIRD_PARTY.md](THIRD_PARTY.md) lists everything included and where to get its source code.
