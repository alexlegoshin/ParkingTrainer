"""Загрузка/масштабирование PNG-спрайтов машин и отрисовка на tkinter Canvas.

Конвенция спрайта: PNG с альфой, машина носом ВВЕРХ (к верхнему краю картинки),
любое разрешение - при загрузке масштабируется под реальные метры машины через
camera.ppm, так что итоговая ссылка на реальный ChatGPT-спрайт ничем не отличается
от плейсхолдера. Формула поворота под tkinter/PIL (y растёт вниз) проверена
эмпирически (см. историю сессии): image_angle_deg = -deg(heading) - 90.
"""
import math
import os
import queue
import sys
import threading
import numpy as np
from PIL import Image, ImageTk

from game.constants import PIXELS_PER_METER, OBSTACLE_HITBOX_CUT_FRAC

# В собранном PyInstaller-бандле реального дерева файлов game/ рядом нет (модули
# упакованы в архив) - путь от __file__ работать не будет. sys._MEIPASS - место,
# куда PyInstaller кладёт данные, добавленные через --add-data, есть и в onefile,
# и в onedir/.app сборке.
if getattr(sys, "frozen", False):
    _BASE_DIR = sys._MEIPASS
else:
    _BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(_BASE_DIR, "assets")


def _img_rotate_deg(theta_abs, camera):
    """Угол поворота PIL-спрайта (нос вверх картинки) так, чтобы объект с мировым
    углом theta_abs смотрел в верном направлении НА ЭКРАНЕ - с учётом того, что
    камера сама может быть повёрнута по heading машины (camera.heading, курс
    кузова - НЕ угол колёс/руля, иначе картинка дёргалась бы при подруливании)."""
    if camera.heading is None:
        phi = theta_abs
    else:
        phi = theta_abs - camera.heading - math.pi / 2.0
    return -math.degrees(phi) - 90.0


ROTATION_BUCKET_DEG = 0.5  # по просьбе - мельче шаг, память в этом месте не экономим

_PHOTO_CACHE = {}
_PHOTO_CACHE_MAX = 20000  # высокий потолок (не экономим память) - просто клапан от
                          # буквально неограниченного роста за очень долгую сессию

_bg_request_queue = queue.Queue()
_bg_result_queue = queue.Queue()
_bg_pending = set()
_bg_lock = threading.Lock()
_bg_thread = None


def _bg_rotation_worker():
    """Считает повороты (PIL.Image.rotate) в ФОНОВОМ потоке - чистый Python/C код
    без обращения к Tk, поэтому потокобезопасно само по себе. ImageTk.PhotoImage
    здесь НЕ создаётся - Tcl/Tk не потокобезопасен, PhotoImage можно делать только
    в главном потоке (см. drain_async_rotation_results)."""
    while True:
        item = _bg_request_queue.get()
        if item is None:
            return
        img, bucket, resample = item
        try:
            rotated = img.rotate(bucket, expand=True, resample=resample)
        except Exception:
            continue
        _bg_result_queue.put((id(img), bucket, rotated))


def _ensure_bg_thread():
    global _bg_thread
    if _bg_thread is None or not _bg_thread.is_alive():
        _bg_thread = threading.Thread(target=_bg_rotation_worker, daemon=True)
        _bg_thread.start()


def drain_async_rotation_results(max_items=200):
    """Забирает готовые повороты, посчитанные фоновым потоком, и оборачивает их в
    PhotoImage - это ОБЯЗАНО происходить в главном потоке. Вызывать каждый кадр из
    игрового цикла (см. game/app.py::_render_frame); без этого результаты фонового
    потока просто копились бы в очереди, никогда не попадая на экран."""
    n = 0
    while n < max_items:
        try:
            img_id, bucket, rotated = _bg_result_queue.get_nowait()
        except queue.Empty:
            break
        _PHOTO_CACHE[(img_id, bucket)] = ImageTk.PhotoImage(rotated)
        with _bg_lock:
            _bg_pending.discard((img_id, bucket))
        n += 1


def _find_nearest_photo(img_id, bucket, bucket_deg, max_steps=80):
    """Ближайший уже готовый угол ТОЙ ЖЕ картинки - показываем его немедленно, пока
    точный угол считается в фоне. При шаге 0.5° разница в несколько шагов визуально
    не видна, а кадр никогда не блокируется и не пустует."""
    for step in range(1, max_steps + 1):
        for cand in (bucket - step * bucket_deg, bucket + step * bucket_deg):
            photo = _PHOTO_CACHE.get((img_id, cand % 360.0))
            if photo is not None:
                return photo
    return None


def _get_photo_cached(img, angle_deg, bucket_deg=ROTATION_BUCKET_DEG, resample=Image.BILINEAR):
    """Асинхронный кэш поворотов: точный угол считается в ФОНОВОМ потоке, кадр его
    никогда не ждёт - вместо этого сразу возвращается ближайший уже готовый угол.
    Раньше промах кэша считался прямо внутри кадра и подтормаживал именно в момент
    поворота камеры (жалоба "всё дёргано"/"кеширование слишком резкое").

    Угол нормализован по модулю 360° ДО округления в бакет - без этого (heading
    машины/камеры растёт без переполнения на длинной сессии с частыми разворотами)
    ключи кэша росли бы без границ даже с мелким шагом бакета.
    """
    bucket = round((angle_deg % 360.0) / bucket_deg) * bucket_deg % 360.0
    key = (id(img), bucket)
    photo = _PHOTO_CACHE.get(key)
    if photo is not None:
        return photo

    _ensure_bg_thread()
    with _bg_lock:
        already_queued = key in _bg_pending
        if not already_queued:
            _bg_pending.add(key)
    if not already_queued:
        _bg_request_queue.put((img, bucket, resample))

    nearest = _find_nearest_photo(id(img), bucket, bucket_deg)
    if nearest is not None:
        return nearest

    # эта картинка вообще ни разу не встречалась ни под каким углом - считаем
    # синхронно один-единственный раз, иначе самый первый кадр был бы пустым
    rotated = img.rotate(bucket, expand=True, resample=resample)
    if len(_PHOTO_CACHE) > _PHOTO_CACHE_MAX:
        _PHOTO_CACHE.clear()
    photo = ImageTk.PhotoImage(rotated)
    _PHOTO_CACHE[key] = photo
    with _bg_lock:
        _bg_pending.discard(key)
    return photo


class Camera:
    """Камера сверху, центр на машине, по умолчанию повёрнута так, чтобы машина
    всегда смотрела "вверх" экрана (heading КУЗОВА - не угол колёс/руля, иначе
    камера дёргалась бы при каждом повороте руля, а не при развороте самой машины).
    heading=None - камера без вращения (мир всегда "как на карте")."""

    def __init__(self, x, y, ppm, canvas_w, canvas_h, heading=None):
        self.x, self.y, self.ppm = x, y, ppm
        self.canvas_w, self.canvas_h = canvas_w, canvas_h
        self.heading = heading
        if heading is None:
            self._cosA, self._sinA = 1.0, 0.0
        else:
            alpha = -math.pi / 2.0 - heading
            self._cosA, self._sinA = math.cos(alpha), math.sin(alpha)

    def to_screen(self, wx, wy):
        dx, dy = wx - self.x, wy - self.y
        rx = dx * self._cosA - dy * self._sinA
        ry = dx * self._sinA + dy * self._cosA
        return rx * self.ppm + self.canvas_w / 2.0, ry * self.ppm + self.canvas_h / 2.0

    def rotate_vector(self, dx, dy):
        """Поворачивает вектор (не точку - без переноса) в экранную ориентацию камеры,
        для отладочных стрелок скорости/ускорения при вращающейся камере."""
        return dx * self._cosA - dy * self._sinA, dx * self._sinA + dy * self._cosA


def _tight_crop_horizontal(im, lo_pct=3.0, hi_pct=97.0):
    """Обрезает лишние прозрачные поля по бокам, которые остаются от обычного
    getbbox(), когда силуэт на картинке слегка "дрейфует" по диагонали (перед и
    зад смещены в разные стороны, или диагональный блик/тень) - bbox в этом случае
    ловит крайние пиксели РЕДКИХ строк и получается сильно шире, чем типичный кузов.

    Измерено реальным тестом на 16 сгенерированных фоновых машинах: медиана ширины
    по строкам - всего 37-74% от ширины bbox (машины были визуально "пузатыми" не
    из-за пропорций рисовки, а из-за этого лишнего поля - баг, который сначала не
    заметил и принял за "так и задумано"). Берём устойчивые перцентили левого/
    правого края по строкам вместо крайних значений - несколько процентов самых
    широких строк (кончик зеркала, дрейф) могут чуть обрезаться, это лучше, чем
    тащить за собой пустое поле по всей высоте картинки.
    """
    arr = np.array(im)
    alpha = arr[:, :, 3]
    h, w = alpha.shape
    lefts, rights = [], []
    for y in range(h):
        xs = np.where(alpha[y] > 10)[0]
        if len(xs) > 0:
            lefts.append(xs[0])
            rights.append(xs[-1])
    if len(lefts) < 10:
        return im
    lo = int(np.percentile(lefts, lo_pct))
    hi = int(np.percentile(rights, hi_pct))
    if hi <= lo:
        return im
    cropped = im.crop((lo, 0, hi + 1, h))
    bbox = cropped.getbbox()
    return cropped.crop(bbox) if bbox else cropped


def _recenter_horizontally(im):
    """Симметрирует спрайт по левому/правому краю (не по переду/заду - машины и не
    должны быть симметричны нос-хвост).

    У сгенерированных ChatGPT спрайтов силуэт машины иногда сидит не строго по
    центру кадра (измерено: ~1.6-1.7% ширины) - одно зеркало/бок чуть шире
    другого в самой картинке. Раз колёса ставятся симметрично от физического
    центра машины, а кузов рисуется от геометрического центра картинки - несовпадение
    этих центров выглядит как "колёса с одной стороны торчат сильнее" (баг,
    пойманный реальным тестом). Лечится добавлением прозрачного паддинга с более
    "просторной" стороны, без обрезки контента - только паддинг, никогда crop.
    """
    arr = np.array(im)
    alpha = arr[:, :, 3]
    h, w = alpha.shape
    cols_with_content = np.where(alpha.max(axis=0) > 10)[0]
    if len(cols_with_content) == 0:
        return im
    row_centers = []
    for y in range(0, h, max(1, h // 200)):  # выборка строк, не все 1500+ подряд
        xs = np.where(alpha[y] > 10)[0]
        if len(xs) > 5:
            row_centers.append((xs[0] + xs[-1]) / 2.0)
    if not row_centers:
        return im
    true_center = float(np.median(row_centers))
    left_margin = true_center
    right_margin = w - true_center
    new_w = int(round(2 * max(left_margin, right_margin)))
    if new_w <= w:
        return im
    paste_x = int(round(new_w / 2.0 - true_center))
    new_im = Image.new("RGBA", (new_w, h), (0, 0, 0, 0))
    new_im.paste(im, (paste_x, 0), im)
    return new_im


class SpriteCache:
    """Кэш PIL-изображений, уже отмасштабированных под метры/масштаб конкретного кадра.

    Масштаб ОДИН (не разный по x/y) - иначе картинка растягивается/сплющивается
    и машина визуально "вытягивается" (жаловался пользователь после первой версии,
    где ширина насильно подгонялась под spec["width"], а высота - под spec["length"]
    независимо). Единый масштаб берём из ДЛИНЫ (надёжный габарит - от переднего до
    заднего бампера, без вылетающих в стороны деталей типа зеркал). Ширина получается
    из естественных пропорций картинки и у настоящего арта (с зеркалами) поэтому
    закономерно чуть больше "паспортной" ширины кузова - как и в жизни, зеркала
    у реальной машины тоже шире габарита кузова.
    """

    def __init__(self):
        self._raw = {}       # (путь, recenter) -> обрезанный по альфе PIL.Image (RGBA)
        self._resized = {}   # (путь, ..., recenter) -> отмасштабированный PIL.Image

    def _load_raw(self, path, recenter=True):
        """recenter=True выравнивает левый/правый край по РЕАЛЬНОМУ центру силуэта -
        нужно только машине ИГРОКА (чтобы отдельно рисуемые колёса совпадали с
        центром кузова). Для чужих/фоновых картинок (машины-массовка, конус, бордюр)
        это не нужно и только добавляет лишний прозрачный паддинг сбоку (иногда
        30%+ ширины!), от которого машина потом выглядит "сплющенной" при масштабе
        по длине - баг, пойманный реальным тестом ("статичные машины жмыхануло")."""
        key = (path, recenter)
        if key not in self._raw:
            im = Image.open(path).convert("RGBA")
            bbox = im.getbbox()
            if bbox:
                im = im.crop(bbox)
            im = _tight_crop_horizontal(im)
            if recenter:
                im = _recenter_horizontally(im)
            self._raw[key] = im
        return self._raw[key]

    def get_resized(self, path, length_m, ppm=PIXELS_PER_METER, recenter=True):
        """length_m - габарит вдоль (нос-хвост); ширина - по естественным пропорциям картинки."""
        raw = self._load_raw(path, recenter)
        py = max(1, round(length_m * ppm))
        px = max(1, round(raw.width * (py / raw.height)))
        key = (path, py, recenter)
        if key not in self._resized:
            self._resized[key] = raw.resize((px, py), Image.LANCZOS)
        return self._resized[key]

    def get_resized_exact(self, path, width_m, length_m, ppm=PIXELS_PER_METER, recenter=False):
        """Растягивает под ТОЧНЫЕ width_m x length_m независимо по осям - годится
        только для тайловых текстур (бордюр), не для фотографий машин (там от
        такого насильного растяжения "плывут" пропорции)."""
        raw = self._load_raw(path, recenter)
        px = max(1, round(width_m * ppm))
        py = max(1, round(length_m * ppm))
        key = (path, "exact", px, py, recenter)
        if key not in self._resized:
            self._resized[key] = raw.resize((px, py), Image.LANCZOS)
        return self._resized[key]



class CarRenderer:
    """Держит canvas-item'ы одной машины (кузов + 4 колеса) и переиспользует их кадр к кадру."""

    def __init__(self, canvas, sprite_cache, body_path, wheel_path, spec):
        self.canvas = canvas
        self.cache = sprite_cache
        self.body_path = body_path
        self.wheel_path = wheel_path
        self.spec = spec
        self._photo_refs = {}  # держим ссылки, иначе PhotoImage соберёт GC

        self.wheel_ids = [canvas.create_image(0, 0, anchor="center") for _ in range(4)]
        self.body_id = canvas.create_image(0, 0, anchor="center")

    def destroy(self):
        for iid in self.wheel_ids + [self.body_id]:
            self.canvas.delete(iid)

    def draw(self, car, camera):
        wheel_img = self.cache.get_resized(self.wheel_path, self.spec["wheel_length"], camera.ppm)
        for i, (wx, wy, wangle) in enumerate(car.wheel_positions()):
            rotated = wheel_img.rotate(_img_rotate_deg(wangle, camera), expand=True, resample=Image.BICUBIC)
            photo = ImageTk.PhotoImage(rotated)
            self._photo_refs[f"wheel{i}"] = photo
            sx, sy = camera.to_screen(wx, wy)
            self.canvas.coords(self.wheel_ids[i], sx, sy)
            self.canvas.itemconfig(self.wheel_ids[i], image=photo)

        body_img = self.cache.get_resized(self.body_path, self.spec["length"], camera.ppm)
        rotated_body = body_img.rotate(_img_rotate_deg(car.heading, camera), expand=True, resample=Image.BICUBIC)
        photo_body = ImageTk.PhotoImage(rotated_body)
        self._photo_refs["body"] = photo_body
        sx, sy = camera.to_screen(car.x, car.y)
        self.canvas.coords(self.body_id, sx, sy)
        self.canvas.itemconfig(self.body_id, image=photo_body)
        self.canvas.tag_raise(self.body_id)


def _octagon_local_points(length, width, cut_frac=0.25):
    hl, hw = length / 2.0, width / 2.0
    cut = min(hl, hw) * cut_frac
    return [
        (hl - cut, -hw), (hl, -hw + cut), (hl, hw - cut), (hl - cut, hw),
        (-hl + cut, hw), (-hl, hw - cut), (-hl, -hw + cut), (-hl + cut, -hw),
    ]


def _local_to_world(points, x, y, heading):
    c, s = math.cos(heading), math.sin(heading)
    return [(x + lx * c - ly * s, y + lx * s + ly * c) for lx, ly in points]


def draw_ground_grid(canvas, camera, spacing=6.0, extent=34.0, color="#565c65"):
    """Разметка асфальта - редкая сетка в МИРОВЫХ координатах (не экранных), поэтому
    она честно вращается/едет вместе с камерой, а не "приклеена" к экрану. Линии
    привязаны к абсолютным координатам мира (округление до ближайшего spacing),
    поэтому не "плавают" при движении камеры - выглядит как разметка реального
    двора, а не декорация, которая едет вместе с машиной."""
    ids = []
    cx, cy = camera.x, camera.y
    start_x = math.floor((cx - extent) / spacing) * spacing
    end_x = math.ceil((cx + extent) / spacing) * spacing
    start_y = math.floor((cy - extent) / spacing) * spacing
    end_y = math.ceil((cy + extent) / spacing) * spacing

    x = start_x
    while x <= end_x:
        p1 = camera.to_screen(x, cy - extent)
        p2 = camera.to_screen(x, cy + extent)
        ids.append(canvas.create_line(*p1, *p2, fill=color, width=1))
        x += spacing
    y = start_y
    while y <= end_y:
        p1 = camera.to_screen(cx - extent, y)
        p2 = camera.to_screen(cx + extent, y)
        ids.append(canvas.create_line(*p1, *p2, fill=color, width=1))
        y += spacing
    return ids


_CONE_SPRITE_PATH = "__unchecked__"


def get_cone_sprite_path():
    """assets/environment/cone.png (см. assets/CHATGPT_PROMPTS.md, промпт 5d) - если
    есть, конусы рисуются настоящей картинкой, а не жёлтым многоугольником."""
    global _CONE_SPRITE_PATH
    if _CONE_SPRITE_PATH == "__unchecked__":
        path = os.path.join(ASSETS_DIR, "environment", "cone.png")
        _CONE_SPRITE_PATH = path if os.path.isfile(path) else None
    return _CONE_SPRITE_PATH


_CROWD_SPRITE_PATHS = None


def list_crowd_sprite_paths():
    """Нарезанные assets/cars/crowd/car_NN.png (см. assets/slice_crowd_sheet.py) -
    настоящие картинки фоновых машин вместо плоских восьмиугольников, если есть."""
    global _CROWD_SPRITE_PATHS
    if _CROWD_SPRITE_PATHS is None:
        crowd_dir = os.path.join(ASSETS_DIR, "cars", "crowd")
        if os.path.isdir(crowd_dir):
            _CROWD_SPRITE_PATHS = sorted(
                os.path.join(crowd_dir, f) for f in os.listdir(crowd_dir) if f.lower().endswith(".png")
            )
        else:
            _CROWD_SPRITE_PATHS = []
    return _CROWD_SPRITE_PATHS


def _draw_octagon_car_fallback(canvas, obstacle, camera):
    """Плоский восьмиугольник + лобовое стекло - используется, только если
    crowd-спрайтов нет (см. list_crowd_sprite_paths)."""
    ids = []
    body_local = _octagon_local_points(obstacle.length, obstacle.width, cut_frac=OBSTACLE_HITBOX_CUT_FRAC)
    body_world = _local_to_world(body_local, obstacle.x, obstacle.y, obstacle.heading)
    pts = []
    for (wx, wy) in body_world:
        sx, sy = camera.to_screen(wx, wy)
        pts.extend([sx, sy])
    ids.append(canvas.create_polygon(*pts, fill=obstacle.color, outline="#1a1a1a", width=1))

    hl, hw = obstacle.length / 2.0, obstacle.width / 2.0
    windshield_local = [
        (hl * 0.55, -hw * 0.72), (hl * 0.05, -hw * 0.62),
        (hl * 0.05, hw * 0.62), (hl * 0.55, hw * 0.72),
    ]
    windshield_world = _local_to_world(windshield_local, obstacle.x, obstacle.y, obstacle.heading)
    pts2 = []
    for (wx, wy) in windshield_world:
        sx, sy = camera.to_screen(wx, wy)
        pts2.extend([sx, sy])
    ids.append(canvas.create_polygon(*pts2, fill="#20242b", outline=""))
    return ids


def draw_rect_obstacle(canvas, obstacle, camera, sprite_cache=None, photo_refs=None):
    """Конусы - простой полигон. Машины - настоящий спрайт (см. list_crowd_sprite_paths),
    если он доступен и передан sprite_cache/photo_refs; иначе восьмиугольник-заглушка."""
    if obstacle.kind == "cone":
        cone_path = get_cone_sprite_path()
        if sprite_cache is not None and photo_refs is not None and cone_path:
            img = sprite_cache.get_resized(cone_path, obstacle.length, camera.ppm, recenter=False)
            photo = _get_photo_cached(img, _img_rotate_deg(obstacle.heading, camera))
            sx, sy = camera.to_screen(obstacle.x, obstacle.y)
            return [canvas.create_image(sx, sy, image=photo, anchor="center")]
        corners = obstacle.corners()
        pts = []
        for (wx, wy) in corners:
            sx, sy = camera.to_screen(wx, wy)
            pts.extend([sx, sy])
        return [canvas.create_polygon(*pts, fill="#e0a020", outline="#8a5a00", width=1)]

    crowd_paths = list_crowd_sprite_paths()
    if sprite_cache is not None and photo_refs is not None and crowd_paths and obstacle.sprite_index is not None:
        path = crowd_paths[obstacle.sprite_index % len(crowd_paths)]
        # Точная подгонка под width x length ХИТБОКСА. Раньше это давало "сплющенных"
        # машин, но причиной было не само растяжение, а лишний паддинг от recenter
        # (см. _load_raw) - у этих 16 картинок он доходил до 30%+ ширины и вместе с
        # принудительным растяжением визуально сплющивал машину. recenter здесь
        # отключён (см. ниже), паддинга больше нет - подгонка под хитбокс сама по
        # себе смотрится нормально (проверено превью), а главное - визуал теперь
        # ровно совпадает с хитбоксом, а не "торчит сбоку" от него.
        img = sprite_cache.get_resized_exact(path, obstacle.width, obstacle.length, camera.ppm, recenter=False)
        photo = _get_photo_cached(img, _img_rotate_deg(obstacle.heading, camera))
        sx, sy = camera.to_screen(obstacle.x, obstacle.y)
        return [canvas.create_image(sx, sy, image=photo, anchor="center")]

    return _draw_octagon_car_fallback(canvas, obstacle, camera)


def draw_rect_wall(canvas, wall, camera, photo_refs=None, color="#787f88", edge_color="#a3a9b2"):
    """Стена/бордюр - обычный многоугольник с чуть более светлой окантовкой (лёгкий
    бортик). Раньше пробовали текстуру бордюра картинкой - убрали обратно по прямой
    просьбе (плюс текстура длинной стены при повороте были самым тяжёлым по
    времени/памяти элементом рендера). photo_refs больше не используется этой
    функцией, оставлен в сигнатуре только чтобы не трогать вызывающий код."""
    corners = wall.corners()
    pts = []
    for (wx, wy) in corners:
        sx, sy = camera.to_screen(wx, wy)
        pts.extend([sx, sy])
    return canvas.create_polygon(*pts, fill=color, outline=edge_color, width=2)


def draw_spot(canvas, spot, camera, color="#2ecc71"):
    corners = spot.corners()
    pts = []
    for (wx, wy) in corners:
        sx, sy = camera.to_screen(wx, wy)
        pts.extend([sx, sy])
    return [canvas.create_polygon(*pts, fill="", outline=color, width=3, dash=(6, 4))]


def draw_debug_vectors(canvas, car, camera):
    """Векторы скорости (жёлтый) и ускорения (красный) центра - для визуальной
    проверки физики (тумблер 'V' в игре)."""
    ids = []
    sx, sy = camera.to_screen(car.x, car.y)
    vx, vy = car.velocity_vector
    ax, ay = car.accel_vector
    vscale = 0.5 * camera.ppm
    ascale = 0.15 * camera.ppm
    svx, svy = camera.rotate_vector(vx, vy)
    sax, say = camera.rotate_vector(ax, ay)
    ids.append(canvas.create_line(sx, sy, sx + svx * vscale, sy + svy * vscale,
                                   fill="#f1c40f", width=2, arrow="last"))
    ids.append(canvas.create_line(sx, sy, sx + sax * ascale, sy + say * ascale,
                                   fill="#e74c3c", width=2, arrow="last"))
    for (wx, wy, _wa), (wvx, wvy) in zip(car.wheel_positions(), car.wheel_velocity_vectors):
        wsx, wsy = camera.to_screen(wx, wy)
        swvx, swvy = camera.rotate_vector(wvx, wvy)
        ids.append(canvas.create_line(wsx, wsy, wsx + swvx * vscale, wsy + swvy * vscale,
                                       fill="#1abc9c", width=1, arrow="last"))
    return ids
