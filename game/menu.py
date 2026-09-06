"""Экран выбора машины: две карточки (спрайт + характеристики + фото-референс,
если пользователь положил его в assets/reference/)."""
import os
from PIL import Image, ImageTk

from game.constants import CAR_SPECS, KEYS_LEFT, KEYS_RIGHT, KEYS_FORWARD
from game.rendering import ASSETS_DIR


CAR_ORDER = ["auris", "lancer"]


class MenuView:
    def __init__(self, canvas, canvas_w, canvas_h, on_start):
        self.canvas = canvas
        self.w, self.h = canvas_w, canvas_h
        self.on_start = on_start
        self.selected = 0
        self._photo_refs = []
        self._card_bboxes = []  # (x0,y0,x1,y1) для кликов
        self.render()

    def _load_thumb(self, path, max_w, max_h):
        if not os.path.exists(path):
            return None
        img = Image.open(path).convert("RGBA")
        ratio = min(max_w / img.width, max_h / img.height)
        img = img.resize((max(1, int(img.width * ratio)), max(1, int(img.height * ratio))), Image.LANCZOS)
        return ImageTk.PhotoImage(img)

    def render(self):
        c = self.canvas
        c.delete("all")
        self._photo_refs.clear()
        self._card_bboxes.clear()

        c.create_rectangle(0, 0, self.w, self.h, fill="#1c1f26", outline="")
        c.create_text(self.w / 2, 46, text="ПАРКОВОЧНЫЙ ТРЕНАЖЁР", fill="#ecf0f1",
                       font=("Helvetica", 28, "bold"))
        c.create_text(self.w / 2, 78, text="Выбери машину: ←/→ или A/D, старт - Enter/Space",
                       fill="#95a5a6", font=("Helvetica", 13))

        card_w = self.w * 0.42
        card_h = self.h * 0.72
        gap = self.w * 0.04
        total_w = card_w * 2 + gap
        start_x = (self.w - total_w) / 2
        top_y = self.h * 0.16

        for i, key in enumerate(CAR_ORDER):
            spec = CAR_SPECS[key]
            x0 = start_x + i * (card_w + gap)
            y0 = top_y
            x1, y1 = x0 + card_w, y0 + card_h
            self._card_bboxes.append((x0, y0, x1, y1))
            selected = (i == self.selected)
            border = "#2ecc71" if selected else "#4a4f5a"
            c.create_rectangle(x0, y0, x1, y1, fill="#262b33", outline=border, width=4 if selected else 2)
            c.create_text((x0 + x1) / 2, y0 + 26, text=spec["display_name"],
                           fill="#ecf0f1", font=("Helvetica", 16, "bold"))

            # спрайт (плейсхолдер или готовый арт - подхватится сам)
            body_path = os.path.join(ASSETS_DIR, "cars", spec["body_sprite"])
            sprite_area_h = card_h * 0.42
            thumb = self._load_thumb(body_path, card_w * 0.5, sprite_area_h)
            if thumb:
                self._photo_refs.append(thumb)
                c.create_image((x0 + x1) / 2, y0 + 50 + sprite_area_h / 2, image=thumb)

            # референс-фото пользователя (если положено)
            ref_path = os.path.join(ASSETS_DIR, "reference", spec["reference_photo"])
            ref_y = y0 + 60 + sprite_area_h
            ref_h = card_h * 0.28
            ref_thumb = self._load_thumb(ref_path, card_w * 0.85, ref_h)
            if ref_thumb:
                self._photo_refs.append(ref_thumb)
                c.create_image((x0 + x1) / 2, ref_y + ref_h / 2, image=ref_thumb)
            else:
                c.create_rectangle(x0 + 10, ref_y, x1 - 10, ref_y + ref_h, outline="#4a4f5a", dash=(4, 3))
                c.create_text((x0 + x1) / 2, ref_y + ref_h / 2,
                               text=f"фото-референс:\nassets/reference/{spec['reference_photo']}",
                               fill="#6b7280", font=("Helvetica", 10), justify="center")

            stats_y = ref_y + ref_h + 18
            top100 = 100.0 / spec["accel"] / 3.6  # грубая оценка 0-100 из accel (для наглядности)
            stats = [
                f"{spec['length']:.3f} м x {spec['width']:.3f} м, база {spec['wheelbase']:.3f} м",
                f"0-100 км/ч: ~{top100:.1f} с       Разгон: {spec['accel']:.2f} м/с²",
                f"Макс. руль: {spec['max_steer_deg']:.0f}°       Тормоз: {spec['brake_decel']:.1f} м/с²",
            ]
            for j, line in enumerate(stats):
                c.create_text((x0 + x1) / 2, stats_y + j * 18, text=line,
                               fill="#bdc3c7", font=("Helvetica", 11))

        c.create_text(self.w / 2, self.h - 24,
                      text="Управление в игре: WASD или стрелки. S/вниз после остановки (с задержкой) - задняя передача. R - рестарт уровня.",
                      fill="#7f8c8d", font=("Helvetica", 11))

    def handle_key(self, keysym):
        if keysym in KEYS_LEFT:
            self.selected = (self.selected - 1) % len(CAR_ORDER)
            self.render()
        elif keysym in KEYS_RIGHT:
            self.selected = (self.selected + 1) % len(CAR_ORDER)
            self.render()
        elif keysym in ("Return", "space") or keysym in KEYS_FORWARD:
            self.on_start(CAR_ORDER[self.selected])

    def handle_click(self, x, y):
        for i, (x0, y0, x1, y1) in enumerate(self._card_bboxes):
            if x0 <= x <= x1 and y0 <= y <= y1:
                if i == self.selected:
                    self.on_start(CAR_ORDER[self.selected])
                else:
                    self.selected = i
                    self.render()
                return
