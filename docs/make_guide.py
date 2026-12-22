"""
Builds the large-print user guide:  "Slideshow Made Simple - Step by Step Guide.pdf"

Run (after docs\\make_screenshots.py):
    .venv\\Scripts\\python.exe docs\\make_guide.py
"""
import os

from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Flowable, Image, KeepTogether, PageBreak, Paragraph,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

HERE = os.path.dirname(os.path.abspath(__file__))
IMAGES = os.path.join(HERE, "images")
OUTPUT = os.path.join(HERE, "..", "Slideshow Made Simple - Step by Step Guide.pdf")

# Fonts: Segoe UI is the Windows font the app itself uses, so the guide matches the screen.
FONTS = "C:/Windows/Fonts/"
pdfmetrics.registerFont(TTFont("Body", FONTS + "segoeui.ttf"))
pdfmetrics.registerFont(TTFont("Body-Bold", FONTS + "segoeuib.ttf"))
pdfmetrics.registerFont(TTFont("Body-Semi", FONTS + "seguisb.ttf"))
pdfmetrics.registerFontFamily("Body", normal="Body", bold="Body-Bold",
                              italic="Body", boldItalic="Body-Bold")

BLUE = colors.HexColor("#1a56db")
INK = colors.HexColor("#14181f")
SOFT = colors.HexColor("#4b5563")
YELLOW = colors.HexColor("#fff6d1")
YELLOW_EDGE = colors.HexColor("#e2b93b")
RED = colors.HexColor("#d62020")

PAGE_W, PAGE_H = letter
MARGIN = 0.75 * inch
CONTENT_W = PAGE_W - 2 * MARGIN

body = ParagraphStyle("body", fontName="Body", fontSize=15, leading=22, textColor=INK,
                      spaceAfter=8)
step = ParagraphStyle("step", parent=body, leftIndent=34, firstLineIndent=0, spaceAfter=10)
small = ParagraphStyle("small", parent=body, fontSize=12.5, leading=17, textColor=SOFT)
title = ParagraphStyle("title", fontName="Body-Bold", fontSize=34, leading=40, textColor=INK,
                       spaceAfter=6)
subtitle = ParagraphStyle("subtitle", fontName="Body", fontSize=18, leading=25,
                          textColor=SOFT, spaceAfter=18)
h2 = ParagraphStyle("h2", fontName="Body-Bold", fontSize=20, leading=26, textColor=INK,
                    spaceBefore=10, spaceAfter=8)
caption = ParagraphStyle("caption", parent=small, alignment=TA_CENTER, spaceBefore=4)


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------

class StepHeading(Flowable):
    """A big blue circle with the step number, then the step's title."""

    def __init__(self, number, text):
        super().__init__()
        self.number, self.text = number, text
        self.height = 58

    def wrap(self, avail_w, avail_h):
        self.width = avail_w
        return avail_w, self.height

    def draw(self):
        c = self.canv
        c.setFillColor(BLUE)
        c.circle(26, 26, 26, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Body-Bold", 26)
        c.drawCentredString(26, 17, str(self.number))
        c.setFillColor(INK)
        c.setFont("Body-Bold", 27)
        c.drawString(68, 15, self.text)


def heading(number, text):
    return [StepHeading(number, text), Spacer(1, 12)]


def numbered(items):
    """Numbered instructions with big, easy-to-follow numbers."""
    rows = []
    for i, text in enumerate(items, 1):
        rows.append([Paragraph(f"<font name='Body-Bold' color='#1a56db'>{i}.</font>", body),
                     Paragraph(text, body)])
    t = Table(rows, colWidths=[34, CONTENT_W - 34])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return t


def tip(text, label="Tip"):
    """A pale yellow box, like the guidance line at the top of the app."""
    p = Paragraph(f"<b>{label}:</b> {text}", body)
    t = Table([[p]], colWidths=[CONTENT_W])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), YELLOW),
        ("BOX", (0, 0), (-1, -1), 1.5, YELLOW_EDGE),
        ("ROUNDEDCORNERS", [10, 10, 10, 10]),
        ("LEFTPADDING", (0, 0), (-1, -1), 14),
        ("RIGHTPADDING", (0, 0), (-1, -1), 14),
        ("TOPPADDING", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return t


def picture(name, max_w=CONTENT_W, max_h=4.1 * inch, note=None):
    """A screenshot, scaled to fit, with a thin border and an optional caption."""
    path = os.path.join(IMAGES, name + ".png")
    w, h = PILImage.open(path).size
    scale = min(max_w / w, max_h / h)
    img = Image(path, width=w * scale, height=h * scale)
    framed = Table([[img]], colWidths=[w * scale + 8])
    framed.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#cfd6df")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    parts = [Spacer(1, 6), framed]
    if note:
        parts.append(Paragraph(note, caption))
    parts.append(Spacer(1, 10))
    return KeepTogether(parts)


def b(text):
    """A button name, shown the way it looks in the app: bold, in quotes."""
    return f"<b>“{text}”</b>"


def red_box():
    return "<font color='#d62020'><b>red box</b></font>"


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Body", 11)
    canvas.setFillColor(SOFT)
    canvas.drawString(MARGIN, 0.45 * inch, "Slideshow Made Simple — Step by Step Guide")
    canvas.drawRightString(PAGE_W - MARGIN, 0.45 * inch, f"Page {doc.page}")
    canvas.restoreState()


# ---------------------------------------------------------------------------
# The guide
# ---------------------------------------------------------------------------

def build():
    icon_png = os.path.join(IMAGES, "icon.png")
    PILImage.open(os.path.join(HERE, "..", "icon.ico")).convert("RGBA").resize(
        (256, 256)).save(icon_png)

    s = []

    # --- Cover ---------------------------------------------------------------------
    s += [Paragraph("Making a Photo Slideshow", title),
          Paragraph("A step-by-step guide to Slideshow Made Simple", subtitle)]
    s.append(Paragraph(
        "Slideshow Made Simple turns your photos and favourite songs into one video. The photos "
        "gently fade from one to the next while the music plays. You can watch the video on "
        "the computer, on a TV or projector from a USB thumb drive, or on a DVD player.", body))
    s.append(Paragraph("What you need", h2))
    s.append(numbered([
        "Your photos, saved on this computer.",
        "Some music as MP3 files, if you want music. (This is optional.)",
        "A USB thumb drive, if you want to play the video on a TV or projector.",
    ]))
    s.append(Paragraph("The steps at a glance", h2))
    glance = [
        ("1", "Open Slideshow Made Simple"), ("2", "Add your photos"),
        ("3", "Put the photos in order"), ("4", "Add music (optional)"),
        ("5", "Choose how long each photo shows"), ("6", "Watch a preview"),
        ("7", "Save the video"), ("8", "Copy it to a thumb drive"),
    ]
    rows = [[Paragraph(f"<font name='Body-Bold' color='#1a56db' size='17'>{n}</font>", body),
             Paragraph(t, body)] for n, t in glance]
    t = Table(rows, colWidths=[34, CONTENT_W / 2 - 34] * 1)
    half = (len(rows) + 1) // 2
    t = Table([rows[i] + (rows[i + half] if i + half < len(rows) else ["", ""])
               for i in range(half)],
              colWidths=[30, CONTENT_W / 2 - 30, 30, CONTENT_W / 2 - 30])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    s.append(t)
    s.append(Spacer(1, 12))
    s.append(tip("Take your time. Nothing you do in Slideshow Made Simple changes or deletes the "
                 "photos and music on your computer. If something goes wrong, see "
                 "<b>“If something goes wrong”</b> near the end of this guide.",
                 "Good to know"))
    s.append(Paragraph("Who to call for help", h2))
    s.append(Paragraph("Name: ________________________   "
                       "Phone: ________________________", body))
    s.append(PageBreak())

    # --- Step 1: open --------------------------------------------------------------------
    s += heading(1, "Open Slideshow Made Simple")
    icon = Image(icon_png, width=0.9 * inch, height=0.9 * inch)
    s.append(Table([[icon, Paragraph(
        f"Find the {b('Slideshow Made Simple')} picture (icon) on the desktop and "
        "<b>double-click</b> it: click the left mouse button twice, quickly. "
        "After a few seconds the program fills the screen.", body)]],
        colWidths=[1.1 * inch, CONTENT_W - 1.1 * inch],
        style=[("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    s.append(Spacer(1, 6))
    s.append(picture("01_start", note="What you see when Slideshow Made Simple opens"))
    s.append(Paragraph(
        "The screen has three numbered parts, which you use in order: "
        "<b>1</b> your photos, <b>2</b> music, and <b>3</b> making the video.", body))
    s.append(tip("The <b>yellow box</b> at the top always tells you what to do next. "
                 "If you are ever unsure, read it. The <b>Help</b> button at the top right "
                 "opens this guide."))
    s.append(PageBreak())

    # --- Step 2: add photos -----------------------------------------------------------------
    s += heading(2, "Add your photos")
    s.append(picture("02_add_photos", max_h=3.4 * inch,
                     note="Use button 1 for some photos, or button 2 for a whole folder"))
    s.append(Paragraph("<b>To pick some photos:</b>", body))
    s.append(numbered([
        f"Click {b('+ Add photos')} (marked <b>1</b>). A window opens showing your files.",
        "Open the folder your photos are in. Most photos are in <b>Pictures</b>.",
        "Click a photo to choose it. To choose more than one, hold down the <b>Ctrl</b> key "
        "while you click each photo. To choose every photo in the folder, press <b>Ctrl</b> "
        "and <b>A</b> together.",
        f"Click {b('Open')}.",
    ]))
    s.append(Paragraph(f"<b>To add every photo in a folder:</b> click "
                       f"{b('+ Add a whole folder')} (marked <b>2</b>), click the folder "
                       f"once, then click {b('Select Folder')}.", body))
    s.append(Paragraph("The photos appear in step 1 after a moment, each with a "
                       "<b>blue number</b> showing its place in the slideshow. You can add "
                       "more photos at any time; they go at the end.", body))
    s.append(PageBreak())

    # --- Step 3: order ------------------------------------------------------------------------
    s += heading(3, "Put the photos in order")
    s.append(Paragraph("The slideshow plays the photos in number order: 1, 2, 3 and so on.",
                       body))
    s.append(Paragraph("<b>To move a photo by dragging it:</b> point at the photo, press and "
                       "<b>hold down</b> the left mouse button, move the photo to its new "
                       "place, then let go. The numbers update by themselves.", body))
    s.append(picture("04_pick_photo", max_h=2.35 * inch,
                     note="Click a photo (1), then use the buttons underneath (2)"))
    s.append(Paragraph("<b>Or use the buttons:</b> click a photo once so it has a blue "
                       "border (<b>1</b>). Then click a button underneath (<b>2</b>):", body))
    rows = [
        ("Turn left / Turn right", "turns a sideways photo the right way up"),
        ("Move earlier / Move later", "moves it one place"),
        ("Remove", "takes it out of the slideshow, not off your computer"),
        ("Undo", "(top of the screen) takes back your last change"),
        ("Sort by name", "puts the photos in file-name order"),
    ]
    t = Table([[Paragraph(f"<b>{a}</b>", body), Paragraph(c, body)] for a, c in rows],
              colWidths=[2.75 * inch, CONTENT_W - 2.75 * inch])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LINEBELOW", (0, 0), (-1, -2), 0.5, colors.HexColor("#d9dee5")),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 5)]))
    s.append(t)
    s.append(PageBreak())

    # --- Step 4: music -----------------------------------------------------------------------------
    s += heading(4, "Add music (optional)")
    s.append(picture("05_add_music", max_w=4.6 * inch, max_h=2.6 * inch))
    s.append(numbered([
        f"Click {b('+ Add music')} (in the {red_box()}).",
        "Open the folder your songs are in. Most music is in <b>Music</b>.",
        "Click a song. To choose more than one, hold <b>Ctrl</b> while you click.",
        f"Click {b('Open')}.",
    ]))
    s.append(Paragraph("The songs play one after another, top to bottom. To change their "
                       f"order, drag a song up or down. To take one out, click it, then "
                       f"click {b('Remove song')}.", body))
    s.append(Paragraph("If the music is shorter than the slideshow, it starts again from the "
                       "beginning. If it is longer, it fades out gently at the end.", body))
    s.append(tip("Music must be in the <b>MP3</b> format. Songs bought from iTunes or saved "
                 "from a CD may need converting first; ask a family member if a song won't add."))
    s.append(PageBreak())

    # --- Step 5: timing --------------------------------------------------------------------------------
    s += heading(5, "Choose how long each photo shows")
    s.append(picture("06_timing", max_w=4.6 * inch, max_h=3.2 * inch))
    s.append(Paragraph("Each photo shows for <b>5 seconds</b> unless you change it:", body))
    s.append(numbered([
        f"Click {b('+')} to show each photo for longer, or {b('−')} for shorter.",
        f"Or click <b>“Or: just long enough for the music”</b>. The photos then share out "
        "the music's time, so the last photo ends just as the last song ends.",
    ]))
    s.append(Paragraph("The line underneath tells you how many photos there are, how long "
                       "each one shows, and how long the whole slideshow will be.", body))
    s.append(tip("4 to 6 seconds per photo is comfortable to watch. For 100 photos at "
                 "5 seconds, the slideshow lasts about 8 minutes."))
    s.append(PageBreak())

    # --- Step 6 + 7: preview and save -------------------------------------------------------------------
    s += heading(6, "Watch a preview")
    s.append(picture("07_save", max_w=4.6 * inch, max_h=3.0 * inch,
                     note="1: Watch a preview     2: Save the video"))
    s.append(Paragraph(f"Click {b('Watch a preview')} (marked <b>1</b>). After a short "
                       "wait, a quick, lower-quality version plays in your video player. "
                       "This is only to check the order and timing. When you have seen "
                       "enough, close the video player with the <b>X</b> in its top-right "
                       "corner.", body))
    s.append(Spacer(1, 10))
    s += heading(7, "Save the video")
    s.append(numbered([
        f"Click the big blue {b('Save the video')} button (marked <b>2</b>).",
        "A window opens, already in your <b>Videos</b> folder. Type a name for the video, "
        f"for example <i>Family Trip</i>, then click {b('Save')}.",
        "A green bar shows how far along the video is. This usually takes one or two "
        "minutes; you can use the computer while you wait.",
    ]))
    s.append(PageBreak())
    s.append(picture("08_working", max_w=4.4 * inch, max_h=2.6 * inch,
                     note="While the video is being made. “Stop” cancels it."))
    s.append(Paragraph(f"When it is finished, this message appears. Click {b('Play it')} to "
                       "watch your video. The message comes back afterwards, so you can also "
                       f"click {b('Copy to thumb drive')} (step 8).", body))
    s.append(picture("09_ready", max_w=5.6 * inch, max_h=1.8 * inch))
    s.append(tip(f"Changed your mind about something? Make your changes and click "
                 f"{b('Save the video')} again. You can give the new video a new name, "
                 "or use the same name to replace the old one."))
    s.append(PageBreak())

    # --- Step 8: thumb drive --------------------------------------------------------------------------------
    s += heading(8, "Copy the video to a thumb drive")
    s.append(Paragraph("To play the slideshow on a TV or projector, copy it to a USB thumb "
                       "drive:", body))
    s.append(numbered([
        "Plug the thumb drive into the computer.",
        f"In the {b('Your slideshow is ready!')} message, click {b('Copy to thumb drive')}.",
        "Wait for the green bar to finish. Large videos can take a few minutes. "
        "<b>Don't unplug the thumb drive yet.</b>",
        "When the message says your video is on the thumb drive, take it out of the computer.",
    ]))
    s.append(Paragraph("<b>To copy a video you made earlier:</b> open your <b>Videos</b> folder. "
                       "<b>Right-click</b> the video (click with the right mouse button), point "
                       f"to {b('Send to')}, then click your thumb drive. On Windows 11 you may "
                       f"need to click {b('Show more options')} first.", body))
    s.append(Paragraph("<b>To play it on the TV or projector:</b> plug in the thumb drive, "
                       "choose <b>USB</b> or <b>Media</b> with the remote control, then pick "
                       "your video from the list.", body))
    s.append(tip("If the TV or projector won't play the video, see “If something goes wrong” "
                 "below. There is an easy fix."))
    s.append(PageBreak())

    # --- Save for later --------------------------------------------------------------------------------------
    s.append(Paragraph("Finishing later: saving your slideshow", h2))
    s.append(picture("10_save_project", max_w=4.8 * inch, max_h=1.2 * inch))
    s.append(Paragraph(
        f"To stop and carry on another day, click {b('Save my slideshow')} at the top right "
        "of the screen. Type a name and click <b>“Save”</b>. This remembers your photos, "
        "their order, the music and the timing. It is not the video itself.", body))
    s.append(Paragraph(
        f"Next time, open Slideshow Made Simple and click {b('Open a saved slideshow')}, then "
        "pick the name you saved.", body))
    s.append(tip("If you close Slideshow Made Simple without saving, it asks whether to save first. "
                 "Click <b>“Save”</b> to keep your work, or <b>“Go back”</b> if you didn't mean "
                 "to close it."))

    # --- DVD ------------------------------------------------------------------------------------------------------
    s.append(Paragraph("Making a DVD (optional)", h2))
    s.append(Paragraph("To watch on a TV with a DVD player, you need a <b>DVD burner</b> "
                       "plugged into the computer and a blank <b>DVD-R</b> or <b>DVD+R</b> "
                       "disc.", body))
    s.append(numbered([
        f"In step 3, click {b('Make a DVD')}.",
        f"Type a name and click {b('Save')}. Then wait for the green bar to finish. "
        "A DVD takes a little longer than a video.",
        "Put the blank disc in the DVD burner.",
        f"In the message that appears, click {b('Burn DVD')}. A Windows window opens: "
        f"click {b('Burn')} in it and wait until it says the disc is finished.",
    ]))
    s.append(PageBreak())

    # --- Troubleshooting ----------------------------------------------------------------------------------------
    s.append(Paragraph("If something goes wrong", h2))
    problems = [
        ("The TV or projector won't play the video.",
         f"Click {b('More settings…')} in step 3. Next to <b>File type</b>, choose "
         f"<b>“MP4 extra compatible”</b>, click {b('Done')}, then click "
         f"{b('Save the video')} again and copy the new video to the thumb drive. "
         "If it still won't play, try <b>“AVI”</b> the same way."),
        ("A message says some photos or songs can't be found.",
         "They were moved, or they are on a thumb drive that isn't plugged in. Plug it in "
         f"and click {b('Look again')}. If you moved them to another folder, click "
         f"{b('Show me the folder')} and pick it."),
        ("I removed a photo by mistake.",
         f"Click {b('Undo')} at the top of the screen."),
        ("A photo is sideways or upside down.",
         f"Click the photo, then click {b('Turn left')} or {b('Turn right')} until "
         "it is the right way up."),
        ("A message says some files were skipped.",
         "Those files are not photos the program can use, or they are damaged. All the "
         "other photos are fine, and you can carry on."),
        ("A message says the file may be too big for the drive.",
         f"Click {b('More settings…')} and choose <b>“HD 720p”</b> as the Picture size. "
         "This makes a smaller video. Or ask a family member to help with the thumb drive."),
        ("The buttons are grey and won't click.",
         "A video is being made. Wait for the green bar to finish, or click "
         f"{b('Stop')}. If you have no photos yet, start with {b('+ Add photos')}."),
        ("I closed the program by mistake.",
         f"Open it again and click {b('Open a saved slideshow')}. This only works if you "
         "saved your slideshow before."),
    ]
    rows = [[Paragraph(f"<b>{p}</b>", body), Paragraph(f, body)] for p, f in problems]
    # Show the More settings window right under the first answer, where it is needed.
    shot = os.path.join(IMAGES, "12_more_settings.png")
    sw, sh = PILImage.open(shot).size
    width = CONTENT_W - 2.45 * inch - 4
    rows[0][1] = [rows[0][1], Spacer(1, 4), Image(shot, width=width, height=sh * width / sw),
                  Paragraph("The More settings window. The file type is in the red box.",
                            caption)]
    t = Table(rows, colWidths=[2.45 * inch, CONTENT_W - 2.45 * inch])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -2), 0.75, colors.HexColor("#d9dee5")),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (0, -1), 14),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    s.append(t)
    s.append(Spacer(1, 6))

    doc = SimpleDocTemplate(OUTPUT, pagesize=letter, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=0.7 * inch, bottomMargin=0.8 * inch,
                            title="Slideshow Made Simple — Step by Step Guide",
                            author="Slideshow Made Simple", subject="How to make a photo slideshow")
    doc.build(s, onFirstPage=footer, onLaterPages=footer)
    print("written:", os.path.abspath(OUTPUT))


if __name__ == "__main__":
    build()
