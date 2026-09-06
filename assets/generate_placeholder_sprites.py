"""Генерирует плейсхолдер-спрайты (PNG, альфа) для машин и колеса, вид сверху,
нос повёрнут вверх картинки. Временно, пока ChatGPT не сгенерирует финальные
арты по промптам из CHATGPT_PROMPTS.md - просто положи готовые PNG с теми же
именами файлов в assets/cars/, движок подхватит их автоматически (см. constants.py).

Запуск: python assets/generate_placeholder_sprites.py
"""
import math
import os
import sys

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from game.constants import CAR_SPECS  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cars")
SCALE = 90  # px на метр для плейсхолдера (независимо от игрового PIXELS_PER_METER)


def _hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _shade(rgb, factor):
    return tuple(max(0, min(255, int(c * factor))) for c in rgb)


def draw_body(spec):
    W = round(spec["width"] * SCALE)
    L = round(spec["length"] * SCALE)
    pad = 6
    img = Image.new("RGBA", (W + pad * 2, L + pad * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    body_rgb = _hex_to_rgb(spec["color"])
    win_rgb = _hex_to_rgb(spec["window_color"])

    x0, y0, x1, y1 = pad, pad, pad + W, pad + L
    radius = int(W * 0.22)
    d.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=body_rgb + (255,),
                         outline=_shade(body_rgb, 0.55) + (255,), width=3)

    # лобовое / заднее стекло (трапеции) + крыша
    roof_top = y0 + L * 0.16
    roof_bot = y0 + L * 0.62
    inset_top = W * 0.14
    inset_bot = W * 0.10
    d.polygon([
        (x0 + inset_top, roof_top), (x1 - inset_top, roof_top),
        (x1 - inset_bot, roof_bot), (x0 + inset_bot, roof_bot),
    ], fill=_shade(body_rgb, 0.8) + (255,), outline=_shade(body_rgb, 0.5) + (255,))

    windshield_h = L * 0.09
    d.polygon([
        (x0 + inset_top + 4, roof_top), (x1 - inset_top - 4, roof_top),
        (x1 - inset_top - 10, roof_top + windshield_h), (x0 + inset_top + 10, roof_top + windshield_h),
    ], fill=win_rgb + (230,))
    rear_h = L * 0.07
    d.polygon([
        (x0 + inset_bot + 8, roof_bot - rear_h), (x1 - inset_bot - 8, roof_bot - rear_h),
        (x1 - inset_bot - 4, roof_bot), (x0 + inset_bot + 4, roof_bot),
    ], fill=win_rgb + (230,))

    # боковые окна
    d.rectangle([x0 + inset_top + 6, roof_top + windshield_h + 2,
                 x1 - inset_top - 6, roof_bot - rear_h - 2],
                fill=_shade(list(win_rgb), 1.0) + (200,))

    # передние фары
    lamp_w = W * 0.14
    lamp_h = L * 0.03
    d.ellipse([x0 + W * 0.06, y0 + L * 0.02, x0 + W * 0.06 + lamp_w, y0 + L * 0.02 + lamp_h],
              fill=(255, 244, 214, 255))
    d.ellipse([x1 - W * 0.06 - lamp_w, y0 + L * 0.02, x1 - W * 0.06, y0 + L * 0.02 + lamp_h],
              fill=(255, 244, 214, 255))
    # задние фонари
    d.ellipse([x0 + W * 0.08, y1 - L * 0.035, x0 + W * 0.08 + lamp_w * 0.8, y1 - L * 0.005],
              fill=(200, 30, 30, 255))
    d.ellipse([x1 - W * 0.08 - lamp_w * 0.8, y1 - L * 0.035, x1 - W * 0.08, y1 - L * 0.005],
              fill=(200, 30, 30, 255))

    # зеркала
    mirror_y = roof_top - L * 0.02
    d.ellipse([x0 - 5, mirror_y, x0 + 6, mirror_y + L * 0.035], fill=_shade(body_rgb, 0.6) + (255,))
    d.ellipse([x1 - 6, mirror_y, x1 + 5, mirror_y + L * 0.035], fill=_shade(body_rgb, 0.6) + (255,))

    return img


def draw_wheel(spec):
    W = round(spec["wheel_width"] * SCALE)
    L = round(spec["wheel_length"] * SCALE)
    img = Image.new("RGBA", (W, L), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, L - 1], radius=int(W * 0.25), fill=(24, 24, 24, 255))
    # протектор - несколько поперечных полос
    n_treads = 5
    for i in range(n_treads):
        ty = L * (i + 0.5) / n_treads
        d.line([(W * 0.15, ty), (W * 0.85, ty)], fill=(45, 45, 45, 255), width=max(1, int(L * 0.03)))
    # намёк на диск в центре
    cx, cy = W / 2.0, L / 2.0
    r = min(W, L) * 0.22
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(120, 120, 120, 255), outline=(60, 60, 60, 255), width=2)
    return img


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    for name, spec in CAR_SPECS.items():
        body = draw_body(spec)
        path = os.path.join(OUT_DIR, spec["body_sprite"])
        body.save(path)
        print(f"OK  {path}  ({body.size[0]}x{body.size[1]})")

    # общее колесо генерируем из первой машины, второе - для проверки другого размера
    wheel = draw_wheel(CAR_SPECS["lancer"])
    wheel_path = os.path.join(OUT_DIR, "wheel.png")
    wheel.save(wheel_path)
    print(f"OK  {wheel_path}  ({wheel.size[0]}x{wheel.size[1]})")


if __name__ == "__main__":
    main()
