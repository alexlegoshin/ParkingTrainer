# Промпт 5 — текстуры окружения (асфальт/трава/бордюр/конус)

Четыре отдельные генерации (каждая - свой промпт ниже), все бесшовные/плиточные
там, где это текстура поверхности, вид строго сверху. Сейчас вместо этого голая
заливка цветом + простая линейная сетка - эти текстуры её заменят.

### 5a. Асфальт (бесшовная текстура)

```
A seamless, tileable top-down texture of worn asphalt pavement, dark neutral
grey, subtle mottled variation in tone, fine grain/speckle noise, a few faint
hairline cracks, no lane markings, no objects, no shadows, uniform lighting
(no vignette, no directional light), square image, edges must tile seamlessly
(the right edge continues into the left edge, the top edge continues into the
bottom edge).
```

### 5b. Трава (бесшовная текстура)

```
A seamless, tileable top-down texture of short green lawn grass, viewed
straight down, natural color variation between blades, no dirt patches, no
objects, no shadows, uniform flat lighting, square image, edges must tile
seamlessly (the right edge continues into the left edge, the top edge
continues into the bottom edge).
```

### 5c. Бордюр (короткий прямой сегмент, не бесшовный - тайл-сегмент)

```
A single straight concrete curb segment viewed from directly above, running
horizontally across the image, light grey weathered concrete top surface with
a subtly darker edge line where it drops off, no surrounding grass or asphalt
(transparent background outside the curb shape itself), PNG with alpha
channel, wide and short aspect ratio (like a long thin horizontal strip),
designed so multiple copies placed edge-to-edge horizontally form one
continuous curb line.
```

### 5d. Дорожный конус / столбик (два варианта на одном изображении)

```
Two different top-down parking-lot obstacle markers side by side on a
transparent background: on the left, an orange-and-white traffic cone viewed
from directly above (concentric circles: white base ring, orange cone body,
white reflective stripe ring near the top); on the right, a short yellow
parking bollard/post viewed from directly above (a simple circle with a
slightly darker circular rim shading). Flat-shaded illustration style, soft
ambient occlusion only, no cast shadows, no ground. PNG, transparent
background (alpha channel), generous empty padding between the two objects so
they can be cropped apart separately.
```

Как использовать: асфальт/траву - как повторяющийся фон вместо текущей плоской
заливки+сетки; бордюр - вдоль стен уровня; конус/столбик - вместо текущей
рисованной жёлтой фигуры. Подключение в код тоже пока не сделано - как будут
картинки, скажи, заведу под них рендер.

---

# Промпт 4 — лист случайных машин-соседей (для фона парковки)

Одним изображением сразу много разных простых машин сверху - потом нарезаются
на отдельные картинки и используются как визуально разнообразные "чужие"
машины на парковке (сейчас там просто цветные восьмиугольники). К реальным
Auris/Lancer отношения не имеют - это фон/массовка, точность не критична.

```
A flat-lay grid of 16 different generic passenger cars, each viewed from
directly above (top-down orthographic, bird's eye), each car facing straight
UP within its own cell, arranged in a clean 4x4 grid with visible empty
spacing between cars (at least one car-width of gap on all sides of each car -
important, so each one can be cropped out separately without touching its
neighbors).

Vary body style across the grid: hatchbacks, sedans, small SUVs/crossovers, a
pickup truck, a van/minivan, a coupe, a station wagon. Vary paint color widely
across the grid (white, black, silver, red, dark blue, dark green, yellow,
grey, beige, maroon) so no two adjacent cars share a color.

Style: clean flat-shaded illustration (not photoreal), soft ambient occlusion
shading only, simple window/windshield shapes, no wheels visible (implied
underneath), no cast shadows, no ground, no grid lines, no labels or text
anywhere in the image.

Output: transparent background (alpha channel) for the whole canvas, PNG,
square canvas, cars evenly sized relative to each other (don't make one car
tiny and another huge - keep them roughly the same scale as each other, like a
real parking lot of ordinary cars, not a mix of toy and giant vehicles).
```

Как использовать результат: скачать картинку, положить, например, в
`assets/cars/crowd_sheet.png`, дальше нарезка на отдельные машинки и подключение
к рендеру фоновых препятствий - отдельная задача в коде (пока не сделана,
скажи, когда картинка будет готова - подключу).

---

# Промпты для ChatGPT: спрайты машин вид сверху

Игра сама умеет накладывать нужный масштаб на любую картинку (по реальным
длине/ширине машины), поэтому разрешение и точный размер файла не важны -
важна геометрия (вид точно сверху, нос вверх картинки) и чистая альфа.

## Как использовать

1. Дать ChatGPT (или любому image-модели с поддержкой референсов) фото машины
   из `assets/reference/` вместе с промптом ниже.
2. Скачать результат, положить в `assets/cars/` **под тем же именем файла**,
   что уже лежит там сейчас (плейсхолдер) - движок подхватит замену сам,
   ничего в коде трогать не надо:
   - `auris_body.png`
   - `lancer_body.png`
   - `wheel.png`
3. Проверить на прозрачном фоне, что картинка не "светится" по краям (это
   растекание непредумноженной альфы у некоторых генераторов) - свести на
   белый и чёрный фон и посмотреть глазами, что контур одинаково чистый на
   обоих:

   ```python
   from PIL import Image
   im = Image.open("assets/cars/auris_body.png").convert("RGBA")
   Image.alpha_composite(Image.new("RGBA", im.size, (255,255,255,255)), im).save("/tmp/on_white.png")
   Image.alpha_composite(Image.new("RGBA", im.size, (0,0,0,255)), im).save("/tmp/on_black.png")
   ```

## Важно: кузов БЕЗ колёс

Колёса рисуются движком отдельно (общий спрайт `wheel.png`, который крутится
при повороте руля и торчит немного за габарит кузова вбок). Если на спрайте
кузова тоже нарисованы колёса - будет задвоение. В промптах ниже это явно
оговорено ("без колёс, они добавляются отдельным слоем").

---

## Промпт 1 — Toyota Auris II (кузов, бронзовый)

```
Top-down (bird's eye, orthographic, camera pointing straight down) illustration
of a Toyota Auris II hatchback (2013), viewed from directly above, car facing
UP in the frame (nose at the top edge, rear at the bottom edge).

Use the attached reference photo for correct proportions, roofline, greenhouse
shape and bronze/champagne metallic paint color - match that exact color.

Style: clean flat-shaded illustration (not photoreal), soft ambient occlusion
shading only, no cast shadows, no ground/floor, no background of any kind.

Show: hood, windshield, roof, rear windshield, trunk, side mirrors, headlight
and taillight shapes, subtle body line details. Do NOT show wheels, tires, or
wheel wells with wheels in them - the car sits on an implied flat plane, wheel
cutouts can be subtly visible as dark negative space at the four corners but
no wheel/tire graphic itself (wheels are a separate asset layered in later).

Output: transparent background (alpha channel), PNG, car tightly cropped with
only a few pixels of padding around the silhouette, no drop shadow baked into
the alpha. Vertical (portrait) framing, car fills the frame edge to edge along
its length.
```

## Промпт 2 — Mitsubishi Lancer X Ralliart (кузов, тёмно-синий)

```
Top-down (bird's eye, orthographic, camera pointing straight down) illustration
of a Mitsubishi Lancer X Ralliart sedan, viewed from directly above, car facing
UP in the frame (nose at the top edge, rear at the bottom edge).

Use the attached reference photo for correct proportions, aggressive front
fascia shape, rear trunk/spoiler area and deep navy/dark blue metallic paint
color - match that exact color.

Style: clean flat-shaded illustration (not photoreal), soft ambient occlusion
shading only, no cast shadows, no ground/floor, no background of any kind.

Show: hood with subtle vents, windshield, roof, rear windshield, trunk with a
modest lip spoiler if visible in the reference, side mirrors, headlight and
taillight shapes, subtle body line details. Do NOT show wheels, tires, or
wheel wells with wheels in them - wheels are a separate asset layered in later,
only faint dark negative space at the four corners is fine.

Output: transparent background (alpha channel), PNG, car tightly cropped with
only a few pixels of padding around the silhouette, no drop shadow baked into
the alpha. Vertical (portrait) framing, car fills the frame edge to edge along
its length.
```

## Промпт 3 — универсальное колесо (одно на обе машины)

```
Top-down (bird's eye, orthographic) illustration of a single car wheel and
tire, viewed from directly above, as if looking straight down at a wheel that
is pointing "forward" (rolling direction is straight up in the frame).

Dark rubber tire with visible tread texture (a few horizontal-ish tread lines
across the width), a hint of a metallic/alloy rim visible in the center as a
small circle, subtle soft shading, no background, no ground contact shadow.

Output: transparent background (alpha channel), PNG, tightly cropped, narrow
vertical rectangle proportions (tire is much longer top-to-bottom than it is
wide left-to-right) - roughly a 1:3 width:height ratio. No text, no branding,
no tire model name.
```

---

## Если хочется разных колёс под каждую машину (опционально)

По умолчанию используется один `wheel.png` на обе машины (движок сам
масштабирует его под `wheel_length`/`wheel_width` каждой машины из
`game/constants.py`). Если хочется визуально разные диски/шины - сгенерировать
ещё два файла по тому же промпту 3 (можно упомянуть "sportier multi-spoke
alloy rim" для Lancer и "simple 5-spoke alloy rim" для Auris), сохранить как
`auris_wheel.png` / `lancer_wheel.png` и поправить в `game/constants.py` поле
`"body_sprite"` по аналогии добавить `"wheel_sprite"` на каждую машину, плюс
маленькая правка в `game/app.py` (сейчас там жёстко один `wheel.png` на всех -
строка с `wheel_path = os.path.join(ASSETS_DIR, "cars", "wheel.png")`).
