"""Режет assets/cars/crowd_sheet.png (лист 4x4 разных машин сверху, см.
CHATGPT_PROMPTS.md, промпт 5) на 16 отдельных PNG с плотной обрезкой по альфе.

Сетка на листе НЕ идеально равномерная (сгенерированный ИИ лист) - поэтому границы
ячеек ищутся по настоящим прозрачным промежуткам между машинами (проекция альфы
на оси X/Y, поиск нулевых участков рядом с ожидаемой границей 4x4), а не берутся
равным делением - иначе у части машин обрезает "корму" (баг, пойманный реальным
тестом: "у машин почти у всех обрезаны жопы").

Запуск: python assets/slice_crowd_sheet.py
"""
import os
import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
SHEET_PATH = os.path.join(HERE, "cars", "crowd_sheet.png")
OUT_DIR = os.path.join(HERE, "cars", "crowd")
GRID = 4
SEARCH_WINDOW = 60  # пикселей в обе стороны от ожидаемой границы, где ищем просвет


def _find_gap_boundaries(content, size, n):
    """content - 1D-массив (сумма непрозрачных пикселей по каждой координате).
    Возвращает n-1 границ, каждая - середина ближайшего к ожидаемой позиции
    участка с content==0 (настоящий промежуток между машинами)."""
    cell = size // n
    boundaries = []
    for i in range(1, n):
        expect = i * cell
        lo = max(0, expect - SEARCH_WINDOW)
        hi = min(size, expect + SEARCH_WINDOW)
        window = content[lo:hi]
        zero_idx = np.where(window == 0)[0]
        if len(zero_idx) == 0:
            boundaries.append(expect)  # запасной вариант - как было, равное деление
            continue
        # середина участка нулей, ближайшего к expect
        gap_center = lo + int(round(zero_idx.mean()))
        boundaries.append(gap_center)
    return boundaries


def main():
    sheet = Image.open(SHEET_PATH).convert("RGBA")
    arr = np.array(sheet)
    alpha = arr[:, :, 3]
    H, W = alpha.shape

    col_content = (alpha > 10).sum(axis=0)
    row_content = (alpha > 10).sum(axis=1)

    col_bounds = [0] + _find_gap_boundaries(col_content, W, GRID) + [W]
    row_bounds = [0] + _find_gap_boundaries(row_content, H, GRID) + [H]
    print("границы столбцов:", col_bounds)
    print("границы строк:", row_bounds)

    os.makedirs(OUT_DIR, exist_ok=True)
    count = 0
    for row in range(GRID):
        for col in range(GRID):
            box = (col_bounds[col], row_bounds[row], col_bounds[col + 1], row_bounds[row + 1])
            cell = sheet.crop(box)
            bbox = cell.getbbox()
            if bbox is None:
                continue
            cropped = cell.crop(bbox)
            out_path = os.path.join(OUT_DIR, f"car_{count:02d}.png")
            cropped.save(out_path)
            print(f"OK {out_path}  {cropped.size}")
            count += 1
    print(f"Готово: {count} машин нарезано в {OUT_DIR}")


if __name__ == "__main__":
    main()
