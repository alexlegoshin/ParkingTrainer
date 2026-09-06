"""Процедурная генерация уровней парковки: перпендикулярная / параллельная /
диагональная разметка, случайные препятствия, стены, конусы."""
import math
import random

from game.constants import GENERIC_CAR_COLORS, OBSTACLE_HITBOX_CUT_FRAC, N_CROWD_SPRITES
from game.physics import obb_from_rect, octagon_from_rect


def lerp(a, b, t):
    return a + (b - a) * t


def difficulty_t(level_number):
    """0.0 (level 1) -> 1.0 (level ~16+), дальше плато на максимальной сложности."""
    return max(0.0, min(1.0, (level_number - 1) / 15.0))


class Rect:
    __slots__ = ("x", "y", "length", "width", "heading")

    def __init__(self, x, y, length, width, heading):
        self.x, self.y, self.length, self.width, self.heading = x, y, length, width, heading

    def corners(self):
        return obb_from_rect(self.x, self.y, self.length, self.width, self.heading)


class Obstacle(Rect):
    def __init__(self, x, y, length, width, heading, color, kind="car", sprite_index=None):
        super().__init__(x, y, length, width, heading)
        self.color = color
        self.kind = kind
        self.sprite_index = sprite_index  # индекс в crowd-спрайтах (см. rendering.py), None = без картинки

    def corners(self):
        # хитбокс "машины" - восьмиугольник (тот же срез, что и в рендере, см.
        # rendering.draw_rect_obstacle) - плотнее облегает нарисованный силуэт,
        # чем голый прямоугольник. Конусы малы и просты - им хватает прямоугольника.
        if self.kind == "car":
            return octagon_from_rect(self.x, self.y, self.length, self.width,
                                      self.heading, OBSTACLE_HITBOX_CUT_FRAC)
        return obb_from_rect(self.x, self.y, self.length, self.width, self.heading)


class Level:
    def __init__(self, number, pattern, walls, obstacles, spot, spawn):
        self.number = number
        self.pattern = pattern
        self.walls = walls
        self.obstacles = obstacles
        self.spot = spot
        self.spawn = spawn  # (x, y, heading)

    def bounds(self):
        xs, ys = [], []
        for rect in list(self.walls) + list(self.obstacles) + [self.spot]:
            for (cx, cy) in rect.corners():
                xs.append(cx)
                ys.append(cy)
        xs.append(self.spawn[0])
        ys.append(self.spawn[1])
        return min(xs), min(ys), max(xs), max(ys)


WALL_THICK = 0.25
WALL_GAP = 0.25  # зазор между стеной и краем разметки - иначе правильная парковка
                 # впритык к бухте математически касается стены и сбрасывает уровень


def _pick_pattern(level_number, rng):
    if level_number <= 1:
        return 90.0  # первый уровень - самый простой, перпендикулярная парковка
    roll = rng.random()
    if roll < 0.40:
        return 90.0                          # перпендикулярная
    elif roll < 0.70:
        return rng.uniform(35.0, 65.0) * rng.choice([1, -1])  # диагональная (echelon)
    else:
        return 0.0                           # параллельная


def generate_level(level_number, car_spec, rng=None):
    rng = rng or random.Random()
    t = difficulty_t(level_number)

    spot_offset_deg = _pick_pattern(level_number, rng)
    phi = math.radians(spot_offset_deg)
    is_parallel_like = abs(spot_offset_deg) < 20.0

    L, W = car_spec["length"], car_spec["width"]
    margin_l = lerp(1.45, 0.78, t)   # запас по длине бухты (критично для параллельной парковки)
    margin_w = lerp(0.95, 0.34, t)   # запас по ширине бухты
    infl_L, infl_W = L + margin_l, W + margin_w

    pitch = infl_L * abs(math.cos(phi)) + infl_W * abs(math.sin(phi))
    depth = infl_L * abs(math.sin(phi)) + infl_W * abs(math.cos(phi))

    lane_width = lerp(4.6, 3.3, t) if is_parallel_like else lerp(7.4, 5.3, t)

    lo_n = int(round(lerp(4, 8, t)))
    n_spots = rng.randint(lo_n, lo_n + 2)
    gap_index = rng.randrange(n_spots)

    row_angle = rng.uniform(0.0, 2 * math.pi)
    ux, uy = math.cos(row_angle), math.sin(row_angle)
    vx, vy = -math.sin(row_angle), math.cos(row_angle)

    row_length = n_spots * pitch
    origin_x, origin_y = 0.0, 0.0

    def to_world(u, v):
        return origin_x + u * ux + v * vx, origin_y + u * uy + v * vy

    spot_heading = row_angle + phi

    obstacles = []
    spot = None
    for i in range(n_spots):
        u_i = (i + 0.5) * pitch - row_length / 2.0
        v_i = depth / 2.0
        wx, wy = to_world(u_i, v_i)
        if i == gap_index:
            spot = Rect(wx, wy, infl_L, infl_W, spot_heading)
        else:
            ol = rng.uniform(3.75, 4.95)
            # ширина ПРИВЯЗАНА к длине через реалистичное соотношение (~0.41, как у
            # настоящих машин), а не берётся независимым рандомом - иначе изредка
            # получались то слишком "тощие" (0.33), то слишком "пузатые" (0.51)
            # хитбоксы, хотя в среднем по популяции соотношение и было ок.
            ow = ol * rng.uniform(0.38, 0.44)
            color = rng.choice(GENERIC_CAR_COLORS)
            sprite_index = rng.randrange(N_CROWD_SPRITES)
            obstacles.append(Obstacle(wx, wy, ol, ow, spot_heading, color, kind="car",
                                       sprite_index=sprite_index))

    # Зазор между ЦЕНТРОМ машины на спавне и ЦЕНТРОМ торцевой стены должен быть не
    # меньше (половина длины машины + половина толщины стены + запас) - машина стоит
    # задом к стене (heading смотрит внутрь двора), иначе задний бампер утыкается в
    # стену прямо на спавне. Первая версия перепутала буфер с нижней границей offset
    # вместо реального требуемого зазора - баг, пойманный scratchpad/debug_level.py
    # ("SPAWN COLLIDES: wall" на каждом сгенерированном уровне).
    wall_clear = L / 2.0 + WALL_THICK / 2.0 + 0.6
    pad = wall_clear + 2.0
    aisle_v = depth + lane_width / 2.0

    walls = [
        Rect(*to_world(0.0, -WALL_GAP - WALL_THICK / 2.0), row_length + 2 * pad, WALL_THICK, row_angle),
        Rect(*to_world(0.0, depth + lane_width + WALL_GAP + WALL_THICK / 2.0),
             row_length + 2 * pad, WALL_THICK, row_angle),
        # Торцевые стены: heading повёрнут на 90° от ряда, значит их "length" (первый
        # размер) идёт вдоль V, а "width" (второй) - вдоль U. Перепутанные местами
        # размеры (было: WALL_THICK как length) превращали заглушки в гигантские стены
        # на много метров вдоль прохода - баг, из-за которого "не заедешь" (см. тест).
        Rect(*to_world(-row_length / 2.0 - pad, (depth + lane_width) / 2.0),
             depth + lane_width + 2 * WALL_GAP, WALL_THICK, row_angle + math.pi / 2.0),
        Rect(*to_world(row_length / 2.0 + pad, (depth + lane_width) / 2.0),
             depth + lane_width + 2 * WALL_GAP, WALL_THICK, row_angle + math.pi / 2.0),
    ]

    spawn_end = rng.choice([-1, 1])
    spawn_u = spawn_end * (row_length / 2.0 + rng.uniform(1.0, pad - wall_clear))
    spawn_x, spawn_y = to_world(spawn_u, aisle_v)
    spawn_heading = row_angle if spawn_end < 0 else row_angle + math.pi

    # Конусы никогда не должны залезать в полосу шириной "машина + запас", отведённую
    # у ВНЕШНЕЙ стены на всю длину прохода - иначе (баг из реального теста) конус мог
    # встать так, что между ним и стеной физически не проехать. Гарантированно
    # свободная полоса всегда существует по всей длине ряда, конусы теснятся только
    # к стороне препятствий.
    reserved_lane = W + 0.9
    cone_cv_hi = depth + lane_width - reserved_lane
    cone_cv_lo = depth + 0.5
    cone_count = int(round(lerp(0, 4, t))) if cone_cv_hi > cone_cv_lo else 0
    for _ in range(cone_count):
        cu = rng.uniform(-row_length / 2.0, row_length / 2.0)
        cv = rng.uniform(cone_cv_lo, cone_cv_hi)
        cx, cy = to_world(cu, cv)
        # не ставим конус впритык к целевой бухте (не запечатать въезд) и не поверх
        # точки спавна (иначе машина стартует уже во врезавшись - см. батч-тест на
        # 2280 сгенерированных уровнях, ловивший это ДО добавления этой проверки)
        if math.hypot(cx - spot.x, cy - spot.y) < max(infl_L, infl_W):
            continue
        if math.hypot(cx - spawn_x, cy - spawn_y) < L:
            continue
        obstacles.append(Obstacle(cx, cy, 0.35, 0.35, rng.uniform(0, math.pi), "#e0a020", kind="cone"))

    pattern_name = "parallel" if is_parallel_like else ("perpendicular" if abs(abs(spot_offset_deg) - 90) < 1 else "angled")
    level = Level(level_number, pattern_name, walls, obstacles, spot, (spawn_x, spawn_y, spawn_heading))
    # чисто для автотестов проходимости прохода (не используется геймплеем)
    level.debug_row_angle = row_angle
    level.debug_row_length = row_length
    level.debug_depth = depth
    level.debug_lane_width = lane_width
    level.debug_reserved_lane = reserved_lane
    level.debug_to_world = to_world
    return level


def reroll_parked_cars(level, rng=None, level_number=1):
    """Имитация "прошло какое-то время": машины вокруг сменились (новый цвет,
    другой размер), но геометрия уровня (стены, разметка, проход) та же самая -
    только соседи другие. Позиции/ориентация слотов не трогаем - только внешность.

    Разная степень "тесноты" каждый раз (не всегда одно и то же): случайный
    squeeze-фактор (растёт потолком с уровнем, но каждый раз разный) иногда
    делает соседей крупнее/теснее, иногда добавляет лишний конус на выезде -
    иногда почти ничего не меняется. Так выезд не превращается в рутину.
    """
    rng = rng or random.Random()
    t = difficulty_t(level_number)
    squeeze = rng.uniform(0.0, lerp(0.5, 1.0, t))

    # если игрок несколько раз перепарковывался на ОДНОМ уровне (столкнулся при
    # выезде -> рестарт -> заново припарковался), reroll вызывается заново каждый
    # раз - без этой чистки конусы от прошлых прогонов копились бы бесконечно
    level.obstacles = [o for o in level.obstacles if not getattr(o, "from_reroll", False)]

    for obs in level.obstacles:
        if obs.kind != "car":
            continue
        obs.length = rng.uniform(3.75 + squeeze * 0.9, 4.95)
        obs.width = obs.length * rng.uniform(0.38, 0.44)  # см. комментарий в generate_level
        obs.color = rng.choice(GENERIC_CAR_COLORS)
        obs.sprite_index = rng.randrange(N_CROWD_SPRITES)

    # иногда, во время "перестановки", на проезде появляется ещё один конус -
    # выезд труднее, но зарезервированная полоса у стены (см. generate_level)
    # по-прежнему никогда не перекрывается, так что выезд всегда физически возможен
    has_row_info = hasattr(level, "debug_to_world")
    if has_row_info and rng.random() < squeeze * 0.8:
        to_world = level.debug_to_world
        row_length = level.debug_row_length
        depth = level.debug_depth
        lane_width = level.debug_lane_width
        reserved = level.debug_reserved_lane
        cone_cv_hi = depth + lane_width - reserved
        cone_cv_lo = depth + 0.5
        if cone_cv_hi > cone_cv_lo:
            safe_radius = max(level.spot.length, level.spot.width)
            for _ in range(6):  # несколько попыток найти место не впритык к машине
                cu = rng.uniform(-row_length / 2.0, row_length / 2.0)
                cv = rng.uniform(cone_cv_lo, cone_cv_hi)
                cx, cy = to_world(cu, cv)
                if math.hypot(cx - level.spot.x, cy - level.spot.y) < safe_radius:
                    continue
                new_cone = Obstacle(cx, cy, 0.35, 0.35, rng.uniform(0, math.pi), "#e0a020", kind="cone")
                new_cone.from_reroll = True
                level.obstacles.append(new_cone)
                break
