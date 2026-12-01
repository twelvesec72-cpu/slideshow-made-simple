"""Draws the app icon (icon.ico): a photo with a play button. Run once before building."""
from PIL import Image, ImageDraw

size = 256
img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((16, 40, 240, 216), radius=24, fill=(31, 111, 235))          # frame
d.rounded_rectangle((32, 56, 224, 200), radius=12, fill=(220, 236, 255))         # photo
d.polygon([(40, 192), (100, 110), (150, 170), (180, 135), (216, 192)], fill=(76, 160, 90))  # hills
d.ellipse((168, 70, 200, 102), fill=(255, 196, 60))                              # sun
d.ellipse((88, 88, 168, 168), fill=(255, 255, 255, 235))                          # play button
d.polygon([(116, 108), (116, 148), (150, 128)], fill=(31, 111, 235))
img.save("icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon.ico written")
