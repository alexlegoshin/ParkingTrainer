"""Кинематическая модель машины (rigid-body, no-slip по колёсам) + геометрия OBB.

Модель осознанно без заносов: у заднего моста (недвижимого руля) скорость всегда
направлена строго по курсу машины (условие качения без проскальзывания), у переднего
моста - строго по направлению (heading+steer). Это стандартная kinematic bicycle model,
но интегрируется явно от заднего моста, а не "от фонаря" из центра кузова - так контур
кузова и все 4 колеса остаются геометрически согласованы кадр к кадру, и это можно
проверить: скорость переднего колеса обязана получиться v/cos(steer) под углом
heading+steer - см. wheel_speeds_check().
"""
import math
from game.constants import (
    SHIFT_TO_REVERSE_DELAY, STOP_SPEED_EPS, BRAKE_JERK_PER_SEC, MOVING_STEER_RATE_MULTIPLIER,
    PLAYER_HITBOX_CUT_FRAC,
)


def octagon_from_rect(x, y, length, width, heading, cut_frac):
    """Углы восьмиугольника (прямоугольник со срезанными углами) - хитбокс,
    который плотнее облегает реальный (скруглённый/суженный по углам) силуэт
    машины, чем голый прямоугольник во весь габарит."""
    hl, hw = length / 2.0, width / 2.0
    cut = min(hl, hw) * cut_frac
    local = [
        (hl - cut, -hw), (hl, -hw + cut), (hl, hw - cut), (hl - cut, hw),
        (-hl + cut, hw), (-hl, hw - cut), (-hl, -hw + cut), (-hl + cut, -hw),
    ]
    c, s = math.cos(heading), math.sin(heading)
    return [(x + lx * c - ly * s, y + lx * s + ly * c) for lx, ly in local]


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _launch_accel_fraction(t, lag, base_frac, punch_time):
    """Доля от полного ускорения в момент t (сек) с начала непрерывного нажатия газа.

    Не единый линейный рост (был "синусоидальный"/размазанный разгон без характера),
    а двухфазная кривая: плоская полка на уровне base_frac пока t<lag (турбояма -
    ощутимо у Lancer, у Auris lag=0 и фаза пропускается), затем быстрый рост до 100%
    за punch_time - это и есть "тычок". Тойота: lag=0, punch_time побольше -> отклик
    сразу, но без рывка. Lancer: lag заметный, punch_time маленький -> пауза, потом рывок.
    """
    if t <= lag:
        return base_frac
    progress = min(1.0, (t - lag) / max(punch_time, 1e-6))
    return base_frac + (1.0 - base_frac) * progress


class Car:
    """Машина игрока. x,y (в метрах) и heading (рад) описывают ГЕОМЕТРИЧЕСКИЙ ЦЕНТР кузова."""

    def __init__(self, spec, x=0.0, y=0.0, heading=0.0):
        self.spec = spec
        self.x = x
        self.y = y
        self.heading = heading

        self.speed = 0.0          # м/с со знаком - скорость ЗАДНЕГО МОСТА вдоль курса (+ вперёд)
        self.steer_angle = 0.0    # рад, угол передних колёс относительно кузова
        self.gear = "D"
        self._shift_timer = 0.0
        self._shift_timer_fwd = 0.0
        self._applied_accel = 0.0
        self._throttle_hold_time = 0.0   # сколько подряд держим газ вперёд (для турбоямы/тычка)
        self._reverse_hold_time = 0.0    # то же самое, но для газа на заднем ходу

        self.max_steer = math.radians(spec["max_steer_deg"])
        self.steer_rate = math.radians(spec["steer_rate_deg"])

        # векторы для отладочной верификации (скорость/ускорение центра и колёс)
        self.velocity_vector = (0.0, 0.0)
        self.accel_vector = (0.0, 0.0)
        self.angular_velocity = 0.0
        self.wheel_velocity_vectors = [(0.0, 0.0)] * 4
        self._prev_wheel_pos = None

        self.crashed = False
        self.parked = False

    def reset(self, x, y, heading):
        self.x, self.y, self.heading = x, y, heading
        self.speed = 0.0
        self.steer_angle = 0.0
        self.gear = "D"
        self._shift_timer = 0.0
        self._shift_timer_fwd = 0.0
        self._applied_accel = 0.0
        self._throttle_hold_time = 0.0
        self._reverse_hold_time = 0.0
        self.velocity_vector = (0.0, 0.0)
        self.accel_vector = (0.0, 0.0)
        self.angular_velocity = 0.0
        self._prev_wheel_pos = None
        self.crashed = False
        self.parked = False

    def _rear_axle(self, heading=None):
        heading = self.heading if heading is None else heading
        L = self.spec["wheelbase"]
        return self.x - (L / 2.0) * math.cos(heading), self.y - (L / 2.0) * math.sin(heading)

    def update(self, dt, throttle, brake, steer_input):
        """throttle/brake: bool, steer_input: -1..1 (лево/право)."""
        spec = self.spec
        prev_vel = self.velocity_vector
        prev_center = (self.x, self.y)

        # --- руль: плавно едет к целевому углу, само возвращается к 0 ---
        # На ходу (любая ненулевая скорость) крутится быстрее, чем на месте -
        # так попросили сделать физически правдоподобнее.
        rate_mult = MOVING_STEER_RATE_MULTIPLIER if abs(self.speed) > STOP_SPEED_EPS else 1.0
        target_steer = steer_input * self.max_steer
        max_delta = self.steer_rate * rate_mult * dt
        diff = clamp(target_steer - self.steer_angle, -max_delta, max_delta)
        self.steer_angle = clamp(self.steer_angle + diff, -self.max_steer, self.max_steer)

        stopped = abs(self.speed) < STOP_SPEED_EPS

        # --- передачи и педали (продольная динамика, скаляр self.speed) ---
        if self.gear == "D":
            self._shift_timer_fwd = 0.0
            if brake and stopped:
                self._shift_timer += dt
                if self._shift_timer >= SHIFT_TO_REVERSE_DELAY:
                    self.gear = "R"
                    self._shift_timer = 0.0
            else:
                self._shift_timer = 0.0

            if throttle and not brake:
                self._throttle_hold_time += dt
                frac = _launch_accel_fraction(self._throttle_hold_time, spec["launch_lag"],
                                               spec["launch_base_frac"], spec["launch_punch_time"])
                self._applied_accel = spec["accel"] * frac  # кривая лаг+тычок задаёт форму сама, без jerk-clamp
            else:
                self._throttle_hold_time = 0.0
                if brake:
                    target_accel = -spec["brake_decel"]
                    jerk_limit = BRAKE_JERK_PER_SEC * dt  # тормоз реагирует быстро всегда
                else:
                    target_accel = -math.copysign(spec["coast_decel"], self.speed) if abs(self.speed) > 1e-3 else 0.0
                    jerk_limit = BRAKE_JERK_PER_SEC * dt
                da = clamp(target_accel - self._applied_accel, -jerk_limit, jerk_limit)
                self._applied_accel += da

            self.speed += self._applied_accel * dt
            self.speed = clamp(self.speed, 0.0, spec["max_speed_forward"])
            if brake and stopped:
                self.speed = 0.0

        else:  # gear == "R"
            self._shift_timer = 0.0
            if throttle and stopped:
                self._shift_timer_fwd += dt
                if self._shift_timer_fwd >= SHIFT_TO_REVERSE_DELAY:
                    self.gear = "D"
                    self._shift_timer_fwd = 0.0
            else:
                self._shift_timer_fwd = 0.0

            if brake and not throttle:
                self._reverse_hold_time += dt
                frac = _launch_accel_fraction(self._reverse_hold_time, spec["launch_lag"],
                                               spec["launch_base_frac"], spec["launch_punch_time"])
                self._applied_accel = -spec["accel"] * 0.8 * frac
            else:
                self._reverse_hold_time = 0.0
                if throttle:
                    target_accel = spec["brake_decel"]
                    jerk_limit = BRAKE_JERK_PER_SEC * dt
                else:
                    # накат должен гасить скорость к нулю, а не разгонять её дальше -
                    # знак противоположен self.speed (было: copysign БЕЗ минуса, из-за
                    # чего машина на R без нажатых педалей сама бесконечно разгонялась
                    # назад до max_speed_reverse - баг, пойманный реальным тестом).
                    target_accel = -math.copysign(spec["coast_decel"], self.speed) if abs(self.speed) > 1e-3 else 0.0
                    jerk_limit = BRAKE_JERK_PER_SEC * dt
                da = clamp(target_accel - self._applied_accel, -jerk_limit, jerk_limit)
                self._applied_accel += da

            self.speed += self._applied_accel * dt
            self.speed = clamp(self.speed, -spec["max_speed_reverse"], 0.0)
            if throttle and stopped:
                self.speed = 0.0

        # --- rigid-body no-slip кинематика, интегрируем от заднего моста ---
        L = spec["wheelbase"]
        rear_x, rear_y = self._rear_axle()

        if abs(self.steer_angle) > 1e-4:
            angular_vel = self.speed * math.tan(self.steer_angle) / L
        else:
            angular_vel = 0.0
        self.angular_velocity = angular_vel

        # semi-implicit Euler: сначала курс, потом продвижение заднего моста по НОВОМУ
        # курсу - устойчивее на крутых манёврах парковки, чем "старый курс + позиция разом"
        self.heading += angular_vel * dt
        rear_x += self.speed * math.cos(self.heading) * dt
        rear_y += self.speed * math.sin(self.heading) * dt

        # геометрический центр = задний мост + половина базы вперёд по новому курсу
        self.x = rear_x + (L / 2.0) * math.cos(self.heading)
        self.y = rear_y + (L / 2.0) * math.sin(self.heading)

        # --- векторы для верификации (реальная, а не аналитическая производная) ---
        vx = (self.x - prev_center[0]) / dt
        vy = (self.y - prev_center[1]) / dt
        self.velocity_vector = (vx, vy)
        self.accel_vector = ((vx - prev_vel[0]) / dt, (vy - prev_vel[1]) / dt)

        wheels_now = [(wx, wy) for wx, wy, _ in self.wheel_positions()]
        if self._prev_wheel_pos is not None:
            self.wheel_velocity_vectors = [
                ((nx - px) / dt, (ny - py) / dt)
                for (nx, ny), (px, py) in zip(wheels_now, self._prev_wheel_pos)
            ]
        self._prev_wheel_pos = wheels_now

    def verify_rigid_body(self):
        """Двойная численная проверка модели (по конечным разностям реального движения):

        1) Жёсткость корпуса: скорость каждого колеса обязана раскладываться как
           v_center + omega x r (r - плечо от центра масс). Если нет - кузов и колёса
           разъехались, ошибка в геометрии/интеграции.
        2) Отсутствие проскальзывания: скорость ЗАДНИХ колёс обязана быть строго вдоль
           heading, скорость ПЕРЕДНИХ - строго вдоль heading+steer_angle (боковая
           составляющая = занос). В этой модели заносов нет по построению, но проверяем
           фактическое движение, а не только формулы.

        Возвращает dict с максимальными невязками (м/с); всё должно быть ~0.
        """
        vcx, vcy = self.velocity_vector
        omega = self.angular_velocity
        rigid_err = 0.0
        lateral_slip_err = 0.0
        wheels = self.wheel_positions()
        for i, ((wx, wy, wangle), (vwx, vwy)) in enumerate(zip(wheels, self.wheel_velocity_vectors)):
            rx, ry = wx - self.x, wy - self.y
            expected = (vcx - omega * ry, vcy + omega * rx)
            rigid_err = max(rigid_err, math.hypot(vwx - expected[0], vwy - expected[1]))

            lateral_dir = (-math.sin(wangle), math.cos(wangle))
            lateral_component = vwx * lateral_dir[0] + vwy * lateral_dir[1]
            lateral_slip_err = max(lateral_slip_err, abs(lateral_component))
        return {"rigid_body_error": rigid_err, "lateral_slip": lateral_slip_err}

    # --- геометрия для коллизий и рендера ---
    def obb_corners(self):
        """Хитбокс кузова (восьмиугольник, срезанные углы - плотнее облегает
        реальный силуэт, чем голый прямоугольник), мировые координаты, метры."""
        L, W = self.spec["length"], self.spec["width"]
        return octagon_from_rect(self.x, self.y, L, W, self.heading, PLAYER_HITBOX_CUT_FRAC)

    def wheel_positions(self):
        """Координаты и углы 4 колёс (мир): [(x,y,angle), ...] в порядке FL,FR,RL,RR.

        Локальная система: +ly = левая сторона машины (world = center + lx*heading_vec
        + ly*left_vec). Передние колёса получают угол по Ackermann-геометрии (не оба
        под self.steer_angle), иначе внутреннее/внешнее колесо в повороте физически не
        могут одновременно катиться без проскальзывания - см. tests/test_physics.py."""
        spec = self.spec
        L = spec["wheelbase"]
        half_track = spec["width"] / 2.0 + spec["track_poke"]
        front_x = L / 2.0
        rear_x = -L / 2.0
        c, s = math.cos(self.heading), math.sin(self.heading)

        def world(lx, ly):
            return (self.x + lx * c - ly * s, self.y + lx * s + ly * c)

        fl_xy = world(front_x, half_track)     # front-left (+ly = левая сторона)
        fr_xy = world(front_x, -half_track)    # front-right
        rl_xy = world(rear_x, half_track)
        rr_xy = world(rear_x, -half_track)

        delta = self.steer_angle
        if abs(delta) > 1e-4:
            # inv_R = 1/R (а не R сам) - при R=L/tan(delta) считать через R ломается
            # при delta<0: atan2(L, R-half_track) на отрицательном delta даёт угол
            # ~180°-что-то вместо маленького отрицательного (потеря знака через tan/atan2,
            # см. историю сессии - баг "колёса переворачиваются на развороте/заднем ходу").
            # Через inv_R и обычный atan (не atan2) знак сохраняется всегда: наши углы
            # руля всегда в пределах (-90°,90°), atan туда и метит без разрывов.
            inv_R = math.tan(delta) / L
            fl_local_angle = math.atan((L * inv_R) / (1.0 - half_track * inv_R))
            fr_local_angle = math.atan((L * inv_R) / (1.0 + half_track * inv_R))
        else:
            fl_local_angle = fr_local_angle = 0.0

        return [
            (fl_xy[0], fl_xy[1], self.heading + fl_local_angle),
            (fr_xy[0], fr_xy[1], self.heading + fr_local_angle),
            (rl_xy[0], rl_xy[1], self.heading),
            (rr_xy[0], rr_xy[1], self.heading),
        ]


def obb_from_rect(x, y, length, width, heading):
    """Углы OBB для произвольного прямоугольника (препятствия, стены)."""
    hl, hw = length / 2.0, width / 2.0
    local = [(hl, -hw), (hl, hw), (-hl, hw), (-hl, -hw)]
    c, s = math.cos(heading), math.sin(heading)
    return [(x + lx * c - ly * s, y + lx * s + ly * c) for lx, ly in local]


def _axes(corners):
    axes = []
    n = len(corners)
    for i in range(n):
        x1, y1 = corners[i]
        x2, y2 = corners[(i + 1) % n]
        edge = (x2 - x1, y2 - y1)
        normal = (-edge[1], edge[0])
        length = math.hypot(*normal)
        if length > 1e-9:
            axes.append((normal[0] / length, normal[1] / length))
    return axes


def _project(corners, axis):
    dots = [c[0] * axis[0] + c[1] * axis[1] for c in corners]
    return min(dots), max(dots)


def polygons_overlap(corners_a, corners_b):
    """SAT: True если два выпуклых полигона (списки (x,y)) пересекаются."""
    for axis in _axes(corners_a) + _axes(corners_b):
        min_a, max_a = _project(corners_a, axis)
        min_b, max_b = _project(corners_b, axis)
        if max_a < min_b or max_b < min_a:
            return False
    return True


def polygon_inside(inner_corners, outer_corners):
    """True если все точки inner находятся внутри выпуклого outer (для проверки парковки)."""
    axes = _axes(outer_corners)
    for axis in axes:
        min_o, max_o = _project(outer_corners, axis)
        for p in inner_corners:
            d = p[0] * axis[0] + p[1] * axis[1]
            if d < min_o - 1e-6 or d > max_o + 1e-6:
                return False
    return True
