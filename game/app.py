"""Главный цикл игры: tkinter-окно, состояния меню/игры, ввод, коллизии, HUD."""
import math
import random
import time
import tkinter as tk

from game.constants import (
    CAR_SPECS, WINDOW_WIDTH, WINDOW_HEIGHT, DT,
    KEYS_FORWARD, KEYS_BACK, KEYS_LEFT, KEYS_RIGHT, KEYS_RESTART, KEYS_DEBUG_VECTORS,
    STOP_SPEED_EPS,
)
from game.physics import Car, polygons_overlap, polygon_inside
from game.level import generate_level, reroll_parked_cars
from game.rendering import (
    ASSETS_DIR, Camera, SpriteCache, CarRenderer,
    draw_rect_obstacle, draw_rect_wall, draw_spot, draw_debug_vectors, draw_ground_grid,
    drain_async_rotation_results,
)
from game.menu import MenuView
import os

PARK_ANGLE_TOLERANCE = math.radians(14.0)
FOLLOW_PPM = 60.0  # камера ближе и всегда следует за машиной (не подгоняется под весь двор)

# Верхний предел шага физики по реальному времени, сек (~5 кадров при 60fps) -
# защита от телепортации/пролёта сквозь стену одним огромным скачком dt после
# сворачивания окна, паузы отладчика и т.п.
MAX_FRAME_DT = DT * 5

# Переход "припарковано -> проходит время -> теперь выезжай" - две экранные
# заставки подряд, подольше, чтобы не выглядело как мгновенный щелчок
PARKED_MSG_FRAMES = 80    # ~1.3с - "Уровень пройден, припарковано!"
TIME_SKIP_MSG_FRAMES = 130  # ~2.2с - "Спустя N часов..." (в это время меняются соседи)

# Ещё два полноэкранных перехода: успешный выезд (переход между уровнями) и
# авария (перезапуск) - раньше это было незаметное сообщение внизу экрана,
# непонятно было, что вообще произошло (провал уровня vs просто едешь дальше).
CRASH_MSG_FRAMES = 70            # ~1.2с - "Авария! Перезапуск уровня."
LEVEL_COMPLETE_MSG_FRAMES = 90   # ~1.5с - "Уровень N пройден!"

# Выезд засчитывается не мгновенно по факту покидания разметки, а через 5 секунд
# после этого (нужно реально уехать, а не чуть высунуться и вернуться) - ЛИБО
# сразу, если уже отъехал достаточно далеко (в корпусах машины) от места.
EXIT_CONFIRM_DELAY = 5.0
EXIT_DISTANCE_CAR_LENGTHS = 2.75

# Парковка засчитывается не мгновенно в момент остановки в зелёной зоне, а
# только если машина простояла в ней неподвижно (и ровно) хотя бы столько -
# иначе чуть притормозил в разметке и тут же поехал дальше уже засчитывалось.
PARK_CONFIRM_DELAY = 0.5


def _angle_align_ok(a, b, tol):
    diff = (a - b + math.pi) % (2 * math.pi) - math.pi
    diff2 = (a - b - math.pi + math.pi) % (2 * math.pi) - math.pi  # сравнение и с разворотом на 180°
    return abs(diff) <= tol or abs(diff2) <= tol


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Parking Trainer")
        self.canvas = tk.Canvas(self.root, width=WINDOW_WIDTH, height=WINDOW_HEIGHT,
                                 bg="#43484f", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.focus_set()

        self.held = set()
        self.state = "menu"
        self.debug_vectors = False
        self.sprite_cache = SpriteCache()
        self.level_photo_refs = []  # держит PhotoImage стен/препятствий текущего кадра (иначе GC)

        self.level_item_ids = []
        self.debug_item_ids = []
        self.overlay_item_ids = []
        self.message = ("", 0)
        # "enter" - едем парковаться, "parked_msg"/"time_skip_msg" - заставки между
        # парковкой и выездом (ввод заморожен), "exit" - едем выезжать
        self.level_phase = "enter"
        self.phase_timer = 0
        self.hours_skipped = 1
        self.exit_clear_timer = 0.0  # сколько подряд машина уже вне разметки на фазе "exit"
        self.park_confirm_timer = 0.0  # сколько подряд машина уже неподвижна в зелёной зоне

        self.car = None
        self.car_renderer = None
        self.camera = None
        self.level = None
        self.level_number = 1
        self.rng = random.Random()
        self.car_spec_key = None

        self.hud_ids = {}

        self.menu_view = MenuView(self.canvas, WINDOW_WIDTH, WINDOW_HEIGHT, self.start_game)

        self.root.bind("<KeyPress>", self._on_key_press)
        self.root.bind("<KeyRelease>", self._on_key_release)
        self.canvas.bind("<Button-1>", self._on_click)

        self._last_tick_time = time.perf_counter()
        self._tick()

    def run(self):
        self.root.mainloop()

    # --- ввод ---
    def _on_key_press(self, event):
        key = event.keysym
        self.held.add(key)
        if self.state == "menu":
            self.menu_view.handle_key(key)
        elif self.state == "play":
            if key in KEYS_RESTART:
                self.restart_level()
            elif key in KEYS_DEBUG_VECTORS:
                self.debug_vectors = not self.debug_vectors
            elif key == "Escape":
                self.state = "menu"
                self.menu_view.render()

    def _on_key_release(self, event):
        self.held.discard(event.keysym)

    def _on_click(self, event):
        if self.state == "menu":
            self.menu_view.handle_click(event.x, event.y)

    # --- управление уровнями ---
    def start_game(self, car_key):
        self.car_spec_key = car_key
        self.level_number = 1
        self.rng = random.Random()
        self.canvas.delete("all")
        self._build_level(self.level_number)
        self._build_hud()
        self.state = "play"

    def _build_level(self, number):
        spec = CAR_SPECS[self.car_spec_key]
        self.level = generate_level(number, spec, self.rng)

        # уровень (стены/препятствия/разметка) перерисовывается КАЖДЫЙ кадр в
        # _render_frame, потому что камера теперь следует за машиной и двигается -
        # статичный набор canvas-item'ов, нарисованный один раз, не поехал бы вместе с камерой
        for iid in self.level_item_ids:
            self.canvas.delete(iid)
        self.level_item_ids = []

        if self.car is None:
            self.car = Car(spec, *self.level.spawn)
        else:
            self.car.spec = spec
            self.car.reset(*self.level.spawn)

        if self.car_renderer is not None:
            self.car_renderer.destroy()
        body_path = os.path.join(ASSETS_DIR, "cars", spec["body_sprite"])
        wheel_path = os.path.join(ASSETS_DIR, "cars", "wheel.png")
        self.car_renderer = CarRenderer(self.canvas, self.sprite_cache, body_path, wheel_path, spec)

        self.level_phase = "enter"
        self.phase_timer = 0
        self.exit_clear_timer = 0.0
        self.park_confirm_timer = 0.0
        self._set_message(f"Уровень {number} ({self.level.pattern}) - заезжай в зелёную разметку", 90)

    def restart_level(self, silent=False):
        self.car.reset(*self.level.spawn)
        self.level_phase = "enter"
        self.phase_timer = 0
        self.exit_clear_timer = 0.0
        self.park_confirm_timer = 0.0
        if not silent:
            self._set_message("Уровень перезапущен.", 70)

    def _crash(self):
        """Столкновение - не мгновенный сброс машины, а сначала полноэкранная
        заставка "Авария!" (иначе непонятно, что вообще произошло), и только
        после неё позиция машины реально сбрасывается на старт уровня."""
        self.level_phase = "crash_msg"
        self.phase_timer = CRASH_MSG_FRAMES

    def _car_parked(self):
        """Машина успешно припаркована - не конец уровня: сначала заставка "успех",
        потом заставка "проходит время" (во время неё меняются соседи), и только
        затем возвращается управление с задачей выехать."""
        self.level_phase = "parked_msg"
        self.phase_timer = PARKED_MSG_FRAMES

    def _advance_transition(self):
        if self.level_phase == "parked_msg":
            self.level_phase = "time_skip_msg"
            self.phase_timer = TIME_SKIP_MSG_FRAMES
            self.hours_skipped = self.rng.choice([1, 2, 2, 3, 4, 5, 6, 8])
            reroll_parked_cars(self.level, self.rng, self.level_number)
        elif self.level_phase == "time_skip_msg":
            self.level_phase = "exit"
            self.phase_timer = 0
            self.exit_clear_timer = 0.0
        elif self.level_phase == "crash_msg":
            self.restart_level(silent=True)
        elif self.level_phase == "level_complete_msg":
            self._next_level()

    def _car_exited(self):
        """Машина полностью выехала за пределы разметки после парковки - показываем
        полноэкранную заставку "уровень пройден", и только потом строим следующий."""
        self.level_phase = "level_complete_msg"
        self.phase_timer = LEVEL_COMPLETE_MSG_FRAMES

    def _next_level(self):
        self.level_number += 1
        self._build_level(self.level_number)

    def _set_message(self, text, frames):
        self.message = (text, frames)

    # --- HUD ---
    def _build_hud(self):
        for iid in self.hud_ids.values():
            self.canvas.delete(iid)
        self.hud_ids = {
            "level": self.canvas.create_text(14, 14, anchor="nw", fill="#ecf0f1", tags="hud",
                                              font=("Helvetica", 14, "bold"), text=""),
            "speed": self.canvas.create_text(14, 36, anchor="nw", fill="#ecf0f1", tags="hud",
                                              font=("Helvetica", 13), text=""),
            "gear": self.canvas.create_text(14, 56, anchor="nw", fill="#ecf0f1", tags="hud",
                                             font=("Helvetica", 13), text=""),
            "message": self.canvas.create_text(WINDOW_WIDTH / 2, WINDOW_HEIGHT - 20, tags="hud",
                                                fill="#f1c40f", font=("Helvetica", 14, "bold"), text=""),
            "hint": self.canvas.create_text(WINDOW_WIDTH - 14, 14, anchor="ne", fill="#95a5a6", tags="hud",
                                             font=("Helvetica", 11),
                                             text="WASD/стрелки, R-рестарт, V-векторы, Esc-меню"),
        }

    def _update_hud(self):
        speed_kmh = self.car.speed * 3.6
        if self.level_phase == "enter":
            phase_hint = "заезжай в разметку"
        elif self.exit_clear_timer > 0:
            remaining = max(0.0, EXIT_CONFIRM_DELAY - self.exit_clear_timer)
            phase_hint = f"выехал - зачёт через {remaining:.1f}с (или отъедь подальше)"
        else:
            phase_hint = "теперь выезжай"
        self.canvas.itemconfig(self.hud_ids["level"],
                                text=f"Уровень {self.level_number}  ({self.level.pattern})  -  {phase_hint}")
        self.canvas.itemconfig(self.hud_ids["speed"], text=f"Скорость: {speed_kmh:+.1f} км/ч")
        self.canvas.itemconfig(self.hud_ids["gear"], text=f"Передача: {self.car.gear}")

        text, frames = self.message
        if frames > 0:
            self.canvas.itemconfig(self.hud_ids["message"], text=text)
            self.message = (text, frames - 1)
        else:
            self.canvas.itemconfig(self.hud_ids["message"], text="")

    # --- игровой цикл ---
    def _tick(self):
        # Физика идёт по РЕАЛЬНОМУ прошедшему времени, а не по фиксированному DT -
        # иначе при подвисании кадра (тяжёлый рендер/лаг системы) игра просто тикает
        # реже, но каждый шаг физики по-прежнему считает как будто прошло ровно
        # 1/60с, и всё "тормозит" в реальном времени вместо потери плавности.
        # dt сверху ограничен (защита от одного огромного скачка после сворачивания
        # окна/паузы - иначе машина за один шаг проедет сквозь стену).
        now = time.perf_counter()
        dt = min(now - self._last_tick_time, MAX_FRAME_DT)
        self._last_tick_time = now
        if self.state == "play":
            self._update_play(dt)
        self.root.after(int(DT * 1000), self._tick)

    def _update_play(self, dt):
        if self.level_phase in ("parked_msg", "time_skip_msg", "crash_msg", "level_complete_msg"):
            # полноэкранная заставка - машина стоит, ввод игнорируется
            self.phase_timer -= 1
            if self.phase_timer <= 0:
                self._advance_transition()
            self._render_frame()
            return

        throttle = any(k in self.held for k in KEYS_FORWARD)
        brake = any(k in self.held for k in KEYS_BACK)
        # Мир рисуется с y вниз (как экран), поэтому рост heading - это визуально ПО
        # часовой стрелке (проверено эмпирически на повороте спрайта). Значит для
        # поворота НАЛЕВО steer_input должен быть ОТРИЦАТЕЛЬНЫМ - иначе руль инвертирован
        # (баг, пойманный тестом на реальном запуске: "стрелки местами перепутаны").
        steer_input = 0.0
        if any(k in self.held for k in KEYS_LEFT):
            steer_input -= 1.0
        if any(k in self.held for k in KEYS_RIGHT):
            steer_input += 1.0

        self.car.update(dt, throttle, brake, steer_input)

        car_corners = self.car.obb_corners()
        for wall in self.level.walls:
            if polygons_overlap(car_corners, wall.corners()):
                self._crash()
                self._render_frame()
                return
        for obs in self.level.obstacles:
            if polygons_overlap(car_corners, obs.corners()):
                self._crash()
                self._render_frame()
                return

        if self.level_phase == "enter":
            if (abs(self.car.speed) < STOP_SPEED_EPS
                    and polygon_inside(car_corners, self.level.spot.corners())
                    and _angle_align_ok(self.car.heading, self.level.spot.heading, PARK_ANGLE_TOLERANCE)):
                self.park_confirm_timer += dt
                if self.park_confirm_timer >= PARK_CONFIRM_DELAY:
                    self._car_parked()
            else:
                self.park_confirm_timer = 0.0
        elif self.level_phase == "exit":
            outside = not polygons_overlap(car_corners, self.level.spot.corners())
            if outside:
                self.exit_clear_timer += dt
                dist = math.hypot(self.car.x - self.level.spot.x, self.car.y - self.level.spot.y)
                far_enough = dist >= EXIT_DISTANCE_CAR_LENGTHS * self.car.spec["length"]
                if far_enough or self.exit_clear_timer >= EXIT_CONFIRM_DELAY:
                    self._car_exited()
            else:
                # вернулся в разметку - выезд не засчитан, отсчёт заново
                self.exit_clear_timer = 0.0

        self._render_frame()

    def _render_frame(self):
        # забираем готовые повороты спрайтов, посчитанные фоновым потоком (см.
        # rendering.py) - должно вызываться из главного потока каждый кадр
        drain_async_rotation_results()

        self.camera = Camera(self.car.x, self.car.y, FOLLOW_PPM, WINDOW_WIDTH, WINDOW_HEIGHT,
                             heading=self.car.heading)

        for iid in self.level_item_ids:
            self.canvas.delete(iid)
        self.level_item_ids = []
        self.level_photo_refs = []  # старые PhotoImage можно отпустить - их canvas-item уже удалён
        self.level_item_ids.extend(draw_ground_grid(self.canvas, self.camera))
        for wall in self.level.walls:
            self.level_item_ids.append(draw_rect_wall(self.canvas, wall, self.camera, self.level_photo_refs))
        for obs in self.level.obstacles:
            self.level_item_ids.extend(
                draw_rect_obstacle(self.canvas, obs, self.camera, self.sprite_cache, self.level_photo_refs))
        self.level_item_ids.extend(draw_spot(self.canvas, self.level.spot, self.camera))

        self.car_renderer.draw(self.car, self.camera)

        for iid in self.debug_item_ids:
            self.canvas.delete(iid)
        self.debug_item_ids = []
        if self.debug_vectors:
            self.debug_item_ids = draw_debug_vectors(self.canvas, self.car, self.camera)

        self._update_hud()
        self.canvas.tag_raise("hud")

        for iid in self.overlay_item_ids:
            self.canvas.delete(iid)
        self.overlay_item_ids = []
        if self.level_phase == "parked_msg":
            self._draw_transition_overlay(f"Уровень {self.level_number} — припарковано!", "")
        elif self.level_phase == "time_skip_msg":
            hours_word = "час" if self.hours_skipped == 1 else ("часа" if self.hours_skipped < 5 else "часов")
            self._draw_transition_overlay(f"Спустя {self.hours_skipped} {hours_word}...",
                                           "Пока тебя не было, машины во дворе сменились")
        elif self.level_phase == "crash_msg":
            self._draw_transition_overlay("Авария!", "Перезапуск уровня...")
        elif self.level_phase == "level_complete_msg":
            self._draw_transition_overlay(f"Уровень {self.level_number} пройден!", "")

    def _draw_transition_overlay(self, title, subtitle):
        """Полноэкранная затемнённая заставка между парковкой и выездом - не просто
        строка в HUD, а отдельный "экран" с крупным текстом (просили "смежные
        переходные экраны", а не мгновенный щелчок)."""
        dim = self.canvas.create_rectangle(0, 0, WINDOW_WIDTH, WINDOW_HEIGHT,
                                            fill="#000000", stipple="gray50", outline="")
        self.overlay_item_ids.append(dim)
        title_id = self.canvas.create_text(WINDOW_WIDTH / 2, WINDOW_HEIGHT / 2 - 16,
                                            text=title, fill="#ecf0f1",
                                            font=("Helvetica", 30, "bold"))
        self.overlay_item_ids.append(title_id)
        if subtitle:
            sub_id = self.canvas.create_text(WINDOW_WIDTH / 2, WINDOW_HEIGHT / 2 + 26,
                                              text=subtitle, fill="#bdc3c7",
                                              font=("Helvetica", 14))
            self.overlay_item_ids.append(sub_id)


def main():
    App().run()


if __name__ == "__main__":
    main()
