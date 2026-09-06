"""Численная проверка физики: нет проскальзывания, векторы согласованы,
кузов/колёса не расходятся с центром масс."""
import math
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from game.constants import CAR_SPECS
from game.physics import Car, polygons_overlap


def run_scenario(spec_name, steer_input, throttle_frames, dt=1 / 60):
    spec = CAR_SPECS[spec_name]
    car = Car(spec, x=0.0, y=0.0, heading=0.0)
    max_rigid_err = 0.0
    max_slip_err = 0.0
    for i in range(throttle_frames):
        car.update(dt, throttle=True, brake=False, steer_input=steer_input)
        if i > 2:  # первые кадры - конечные разности ещё не устаканились
            res = car.verify_rigid_body()
            max_rigid_err = max(max_rigid_err, res["rigid_body_error"])
            max_slip_err = max(max_slip_err, res["lateral_slip"])
    return car, max_rigid_err, max_slip_err


def test_straight_line_no_lateral_drift():
    car, rigid_err, slip_err = run_scenario("auris", steer_input=0.0, throttle_frames=120)
    assert abs(car.y) < 1e-6, f"машину повело вбок на прямой: y={car.y}"
    assert rigid_err < 1e-6, f"кузов/колёса рассинхронизировались: {rigid_err}"
    assert slip_err < 1e-6, f"боковое проскальзывание на прямой: {slip_err}"
    print(f"[OK] прямая линия, auris: y={car.y:.6f} м, rigid_err={rigid_err:.2e}, slip={slip_err:.2e}")


def test_full_lock_turn_geometry_consistent():
    # На игровом dt=1/60 численная проверка (конечные разности по КРИВОЙ траектории)
    # сама вносит шум порядка O(dt) - это не физическая ошибка модели, а погрешность
    # измерения. Доказываем это сходимостью: при уменьшении dt в 10 раз ошибка должна
    # упасть примерно в 10 раз (линейная сходимость), иначе в модели реальный баг.
    car60, rigid60, slip60 = run_scenario("lancer", steer_input=1.0, throttle_frames=180, dt=1 / 60)
    car600, rigid600, slip600 = run_scenario("lancer", steer_input=1.0, throttle_frames=1800, dt=1 / 600)

    assert rigid60 < 0.15, f"кузов/колёса рассинхронизировались сильнее шума дискретизации: {rigid60}"
    assert slip60 < 0.15, f"боковой занос сильнее шума дискретизации: {slip60}"
    assert rigid600 < rigid60 / 5.0, "ошибка не убывает при уменьшении шага - вероятен баг, не просто шум"
    assert slip600 < slip60 / 5.0, "занос не убывает при уменьшении шага - вероятен реальный занос, а не шум"

    corners = car60.obb_corners()  # восьмиугольник (срезанные углы) - не 4, а 8 точек
    cx = sum(p[0] for p in corners) / len(corners)
    cy = sum(p[1] for p in corners) / len(corners)
    assert math.hypot(cx - car60.x, cy - car60.y) < 1e-9, "центр хитбокса разъехался с центром машины"
    print(f"[OK] полный вывод руля, lancer: heading={math.degrees(car60.heading):.1f}°, "
          f"dt=1/60: rigid={rigid60:.4f} slip={slip60:.4f}  |  dt=1/600: rigid={rigid600:.5f} slip={slip600:.5f} "
          f"(оба падают ~10x -> это шум дискретизации, не занос)")


def test_negative_steer_no_wheel_flip():
    # Реальный баг из теста пользователем: "колёса разворачиваются... по вертикали
    # инвертируются" при повороте в одну из сторон (и на заднем ходу). Причина была
    # в atan2(L, R∓half_track) с R=L/tan(delta) - при delta<0 R меняет знак и atan2
    # даёт угол ~180°-что-то вместо маленького отрицательного (colёсо визуально
    # "переворачивалось"). Проверяем ОТРИЦАТЕЛЬНЫЙ руль отдельно - старый тест гонял
    # только steer_input=+1.0 и бага не ловил.
    car, rigid_err, slip_err = run_scenario("lancer", steer_input=-1.0, throttle_frames=120)
    assert rigid_err < 0.15, f"кузов/колёса рассинхронизировались на отрицательном руле: {rigid_err}"
    assert slip_err < 0.15, f"занос на отрицательном руле: {slip_err}"
    fl_angle_deg = math.degrees(car.wheel_positions()[0][2] - car.heading)
    assert abs(fl_angle_deg) < 90, (
        f"переднее колесо развёрнуто почти на 180° от ожидаемого - тот самый баг "
        f"с потерей знака в Ackermann-формуле: fl_relative_angle={fl_angle_deg:.1f}°")
    print(f"[OK] отрицательный руль, lancer: fl_relative_angle={fl_angle_deg:.1f}° "
          f"(в разумных пределах, без разворота на ~180°)")


def test_reverse_with_steer_no_wheel_flip():
    # То же самое, но именно "на заднем ходу" - как конкретно описал пользователь.
    spec = CAR_SPECS["auris"]
    car = Car(spec)
    dt = 1 / 60
    for _ in range(90):
        car.update(dt, throttle=False, brake=True, steer_input=0.0)  # тормозим и уходим в R
    assert car.gear == "R" and car.speed < -0.5, f"должны быть в R и катиться назад, speed={car.speed}"
    for _ in range(60):
        car.update(dt, throttle=False, brake=True, steer_input=-1.0)  # едем назад с рулём влево
        fl_angle_deg = math.degrees(car.wheel_positions()[0][2] - car.heading)
        assert abs(fl_angle_deg) < 90, (
            f"на заднем ходу переднее колесо развернулось на баговые ~180°: {fl_angle_deg:.1f}°")
    print("[OK] задний ход с рулём: колёса не переворачиваются")


def test_reverse_gear_delay():
    spec = CAR_SPECS["auris"]
    car = Car(spec)
    dt = 1 / 60
    for _ in range(90):
        car.update(dt, throttle=True, brake=False, steer_input=0.0)
    assert car.speed > 1.0
    for _ in range(30):
        car.update(dt, throttle=False, brake=True, steer_input=0.0)
    assert abs(car.speed) < 1.0, f"машина должна была заметно затормозить, speed={car.speed}"
    assert car.gear == "D", "передача не должна переключаться раньше остановки"
    stopped_frames = 0
    while car.gear == "D" and stopped_frames < 120:
        car.update(dt, throttle=False, brake=True, steer_input=0.0)
        stopped_frames += 1
    assert car.gear == "R", "после остановки и удержания S должна включиться задняя передача"
    print(f"[OK] задержка реверса: сработало через {stopped_frames} кадров "
          f"(~{stopped_frames/60:.2f}с, ожидалось ~0.45с)")


def test_reverse_coast_decelerates_to_zero():
    # Баг из реального теста пользователем: "когда я нажимаю на s машина бесконечно
    # разгоняется назад" - на R без нажатых педалей знак наката был перепутан
    # (copysign БЕЗ минуса), и машина сама разгонялась назад вместо торможения.
    spec = CAR_SPECS["auris"]
    car = Car(spec)
    dt = 1 / 60
    for _ in range(90):
        car.update(dt, throttle=False, brake=True, steer_input=0.0)
    assert car.gear == "R" and car.speed < -1.0, f"должны быть в R и разгоняться назад, speed={car.speed}"

    prev_abs = abs(car.speed)
    for i in range(180):
        car.update(dt, throttle=False, brake=False, steer_input=0.0)
        assert abs(car.speed) <= prev_abs + 1e-9, (
            f"накат УВЕЛИЧИЛ скорость на кадре {i}: {prev_abs:.4f} -> {abs(car.speed):.4f} "
            f"(должна монотонно убывать к нулю)")
        prev_abs = abs(car.speed)
    assert car.speed == 0.0, f"машина должна была докатиться до полной остановки, speed={car.speed}"
    print("[OK] накат на задней передаче гасит скорость к нулю (не разгоняет её дальше)")


def test_collision_detection_sane():
    corners_a = [(0, 0), (2, 0), (2, 1), (0, 1)]
    corners_b_overlap = [(1, 0.5), (3, 0.5), (3, 1.5), (1, 1.5)]
    corners_b_far = [(10, 10), (12, 10), (12, 11), (10, 11)]
    assert polygons_overlap(corners_a, corners_b_overlap) is True
    assert polygons_overlap(corners_a, corners_b_far) is False
    print("[OK] SAT-коллизия: пересекающиеся/непересекающиеся прямоугольники определены верно")


if __name__ == "__main__":
    test_straight_line_no_lateral_drift()
    test_full_lock_turn_geometry_consistent()
    test_negative_steer_no_wheel_flip()
    test_reverse_with_steer_no_wheel_flip()
    test_reverse_gear_delay()
    test_reverse_coast_decelerates_to_zero()
    test_collision_detection_sane()
    print("\nВсе проверки физики пройдены.")
