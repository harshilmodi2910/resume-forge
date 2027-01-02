"""Draw resume_forge/web/static/icon.ico: a sheet with the first letter and one marked line."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

STATIC = Path(__file__).resolve().parents[1] / "resume_forge" / "web" / "static"
N = 1024


def draw() -> Image.Image:
    im = Image.new("RGBA", (N, N))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((32, 32, N - 32, N - 32), 200, fill="#165B56")
    font = ImageFont.truetype(str(STATIC / "fonts" / "newsreader" / "Newsreader.ttf"), 860)
    font.set_variation_by_axes([600 if a["name"] in (b"Weight", "Weight") else a["default"] for a in font.get_variation_axes()])
    box = d.textbbox((0, 0), "r", font=font)
    d.text(((N - box[0] - box[2]) / 2, 700 - box[3]), "r", font=font, fill="#F1F5F4")
    d.rounded_rectangle((232, 776, N - 232, 836), 30, fill="#4DA8A0")
    return im


if __name__ == "__main__":
    draw().save(STATIC / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
