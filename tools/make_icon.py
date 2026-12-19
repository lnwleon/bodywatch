"""Draws the app icon (no external assets, deterministic)."""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "assets" / "icon.ico"
PNG = OUT.with_suffix(".png")
S = 256


def rounded_gradient() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    grad = Image.new("RGBA", (S, S))
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x / S + y / S) / 2
            px[x, y] = (int(18 + 26 * (1 - t)), int(20 + 12 * (1 - t)), int(26 + 18 * (1 - t)), 255)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([8, 8, S - 8, S - 8], radius=58, fill=255)
    img.paste(grad, (0, 0), mask)
    return img


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    img = rounded_gradient()
    d = ImageDraw.Draw(img)

    # subtle rose glow behind the pulse
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([40, 88, 216, 176], fill=(255, 92, 122, 26))
    img.alpha_composite(glow)

    pts = [(34, 132), (74, 132), (96, 84), (128, 186), (152, 108), (168, 132), (222, 132)]
    for width, alpha in ((14, 34), (9, 70), (6, 255)):
        d.line(pts, fill=(255, 92, 122, alpha), width=width, joint="curve")
    d.line(pts, fill=(255, 210, 218, 255), width=2, joint="curve")

    img.save(PNG)
    img.save(OUT, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(OUT)


if __name__ == "__main__":
    main()
