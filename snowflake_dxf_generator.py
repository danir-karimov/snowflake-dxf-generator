import math
import random
import sys
from dataclasses import dataclass, field
from typing import Optional

import ezdxf
from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)
from shapely.affinity import rotate
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union


# =============================================================================
# Модель параметров и результата генерации
# =============================================================================

@dataclass
class SnowflakeParams:
    diameter: float = 250.0          # Внешний диаметр Ø, мм
    beam_width: float = 10.0         # Ширина основного луча W, мм
    branch_width_pct: int = 100      # Ширина веток в % от W (100% = под LED-ленту)
    min_gap: float = 10.0            # Минимальный гарантированный зазор, мм
    rays: int = 6                    # Количество лучей (4..12)
    tiers: int = 3                   # Желаемое количество ярусов веток (0..7)
    branch_angle: float = 60.0       # Угол веток к лучу, градусы
    branch_length_pct: int = 92      # Длина веток в % от безопасного максимума
    profile: str = "diamond"         # diamond | tree | crown | equal | random
    cap_style: str = "flat"          # flat | bevel | round
    hub_style: str = "wire_hole"     # none | solid | ring | wire_hole
    hub_size_pct: int = 24           # Радиус центра в % от R
    add_ring: bool = False           # Кольцо жёсткости между лучами
    ring_pos_pct: int = 38           # Положение кольца в % от R
    fillet_r: float = 0.0            # Скругление внутренних углов, мм
    add_hole: bool = True            # Отверстие для подвеса
    hole_diameter: float = 5.0       # Диаметр отверстия подвеса, мм
    seed: int = 4201


@dataclass
class SnowflakeResult:
    polygon: Polygon
    centerlines: list[tuple[tuple[float, float], tuple[float, float]]] = field(default_factory=list)
    actual_tiers: int = 0
    requested_tiers: int = 0
    recommended_min_diameter: Optional[float] = None
    warnings: list[str] = field(default_factory=list)
    total_track_mm: float = 0.0


PRESETS: dict[str, dict] = {
    "LED лента 10 мм (Ø 250 мм)": dict(
        diameter=250.0, beam_width=10.0, branch_width_pct=100, min_gap=10.0,
        rays=6, tiers=3, branch_angle=60.0, branch_length_pct=92,
        profile="diamond", cap_style="flat", hub_style="wire_hole", hub_size_pct=24,
        add_ring=False, ring_pos_pct=38, fillet_r=0.0, add_hole=True, hole_diameter=5.0,
    ),
    "LED лента 10 мм (Ø 200 мм, компакт)": dict(
        diameter=200.0, beam_width=10.0, branch_width_pct=100, min_gap=8.0,
        rays=6, tiers=2, branch_angle=60.0, branch_length_pct=95,
        profile="diamond", cap_style="flat", hub_style="none", hub_size_pct=20,
        add_ring=False, ring_pos_pct=36, fillet_r=0.0, add_hole=True, hole_diameter=5.0,
    ),
    "LED лента 10 мм (Ø 350 мм, 8 лучей)": dict(
        diameter=350.0, beam_width=10.0, branch_width_pct=100, min_gap=10.0,
        rays=8, tiers=3, branch_angle=50.0, branch_length_pct=90,
        profile="tree", cap_style="flat", hub_style="ring", hub_size_pct=26,
        add_ring=False, ring_pos_pct=40, fillet_r=1.0, add_hole=True, hole_diameter=6.0,
    ),
    "Ажурная классика (Ø 150 мм)": dict(
        diameter=150.0, beam_width=4.0, branch_width_pct=85, min_gap=4.5,
        rays=6, tiers=4, branch_angle=60.0, branch_length_pct=92,
        profile="diamond", cap_style="bevel", hub_style="ring", hub_size_pct=22,
        add_ring=True, ring_pos_pct=36, fillet_r=0.6, add_hole=True, hole_diameter=3.5,
    ),
    "Минимализм / Скруглённая (Ø 120 мм)": dict(
        diameter=120.0, beam_width=5.0, branch_width_pct=100, min_gap=6.0,
        rays=6, tiers=2, branch_angle=60.0, branch_length_pct=88,
        profile="equal", cap_style="round", hub_style="solid", hub_size_pct=20,
        add_ring=False, ring_pos_pct=38, fillet_r=1.5, add_hole=True, hole_diameter=3.5,
    ),
}


# =============================================================================
# Геометрическое ядро (без склеивания и артефактов)
# =============================================================================

def make_beam(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    width: float,
    cap_style: str = "flat",
) -> Optional[Polygon]:
    """Создает чистый луч постоянной ширины с выбранным оформлением торца."""
    dx = x2 - x1
    dy = y2 - y1
    length = math.hypot(dx, dy)
    if length < 1e-4 or width <= 0:
        return None

    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux
    hw = width / 2.0

    if cap_style == "flat":
        pts = [
            (x1 - nx * hw, y1 - ny * hw),
            (x2 - nx * hw, y2 - ny * hw),
            (x2 + nx * hw, y2 + ny * hw),
            (x1 + nx * hw, y1 + ny * hw),
        ]
        return Polygon(pts)

    if cap_style == "bevel":
        tip_len = min(hw / math.sqrt(3.0), length * 0.45)
        ex = x2 - ux * tip_len
        ey = y2 - uy * tip_len
        pts = [
            (x1 - nx * hw, y1 - ny * hw),
            (ex - nx * hw, ey - ny * hw),
            (x2, y2),
            (ex + nx * hw, ey + ny * hw),
            (x1 + nx * hw, y1 + ny * hw),
        ]
        return Polygon(pts)

    # cap_style == "round": прямоугольник + полукруглый торец ровно до (x2, y2)
    cap_r = min(hw, length * 0.48)
    cx = x2 - ux * cap_r
    cy = y2 - uy * cap_r
    pts = [(x1 - nx * hw, y1 - ny * hw)]
    base_angle = math.atan2(uy, ux)
    steps = 10
    for k in range(steps + 1):
        # от -90° (-n) через 0° (+u) до +90° (+n)
        ang = base_angle - math.pi / 2.0 + math.pi * (k / steps)
        pts.append((cx + math.cos(ang) * hw, cy + math.sin(ang) * hw))
    pts.append((x1 + nx * hw, y1 + ny * hw))
    return Polygon(pts)


def make_regular_ngon(cx: float, cy: float, radius: float, sides: int, angle_deg: float = 0.0) -> Polygon:
    """Создает правильный N-угольник, вписанный в окружность радиуса radius."""
    pts = []
    step = 360.0 / sides
    for k in range(sides):
        a = math.radians(angle_deg + k * step)
        pts.append((cx + radius * math.sin(a), cy + radius * math.cos(a)))
    return Polygon(pts)


def rotate_point(x: float, y: float, angle_deg: float) -> tuple[float, float]:
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    # Соответствует shapely.affinity.rotate (против часовой стрелки)
    return (x * c - y * s, x * s + y * c)


def generate_snowflake(params: SnowflakeParams) -> SnowflakeResult:
    """
    Генерирует CAD-валидный замкнутый контур снежинки с математически
    гарантированным минимальным зазором между всеми ветками и лучами.
    """
    rng = random.Random(params.seed)
    warnings: list[str] = []

    radius = params.diameter / 2.0
    n_rays = max(4, min(12, params.rays))
    phi = math.pi / n_rays
    sin_phi = math.sin(phi)
    cos_phi = math.cos(phi)

    w = min(params.beam_width, radius * 0.45)
    wb = max(0.6, w * (params.branch_width_pct / 100.0))
    gap = max(0.5, params.min_gap)

    alpha = math.radians(max(25.0, min(80.0, params.branch_angle)))
    sin_a = math.sin(alpha)
    cos_a = math.cos(alpha)
    tan_a = math.tan(alpha)

    # 1. Вычисляем геометрию основного луча (строго вписан в Ø D)
    if params.cap_style == "flat":
        arm_end_y = math.sqrt(max(1.0, radius * radius - (w / 2.0) ** 2))
        arm_shoulder_y = arm_end_y
    elif params.cap_style == "bevel":
        arm_end_y = radius
        arm_shoulder_y = radius - (w / 2.0) / math.sqrt(3.0)
    else:  # round
        arm_end_y = radius
        arm_shoulder_y = radius - w / 2.0

    # 2. Вычисляем параметры центрального ядра
    hub_r = 0.0
    wire_hole_r = 0.0
    if params.hub_style != "none":
        hub_r = max(w * 1.15, radius * (params.hub_size_pct / 100.0))
        hub_r = min(hub_r, radius * 0.45)

    # 3. Кольцо жёсткости (располагается снаружи ядра с чистым зазором)
    ring_outer_r = 0.0
    ring_inner_r = 0.0
    ring_active = False
    if params.add_ring:
        ring_wall_radial = wb / cos_phi
        min_ring_outer = (hub_r + gap + ring_wall_radial) if hub_r > 0 else (w / sin_phi + ring_wall_radial)
        target_ring_outer = radius * (params.ring_pos_pct / 100.0)
        ring_outer_r = max(min_ring_outer, target_ring_outer)
        ring_inner_r = ring_outer_r - ring_wall_radial
        if ring_outer_r < radius * 0.72 and ring_inner_r > w * 0.5:
            ring_active = True
        else:
            warnings.append("Кольцо жёсткости не поместилось при текущем диаметре.")

    # 4. Параметры отверстия подвеса (аккуратный прилив без наплыва на ветки)
    hole_y = 0.0
    boss_r = 0.0
    hole_d = params.hole_diameter if params.add_hole else 0.0
    if params.add_hole and hole_d > 0:
        wall = max(1.8, min(w * 0.35, 3.5))
        boss_r = hole_d / 2.0 + wall
        if boss_r <= w / 2.0:
            # Отверстие полностью помещается внутри тела луча!
            hole_y = arm_shoulder_y - (hole_d / 2.0 + wall)
            boss_r = 0.0  # Дополнительный наплыв не требуется
        else:
            hole_y = radius - boss_r

    # 5. Функция безопасной максимальной длины ветки из точки (0, y0)
    t_exit = (w / 2.0) / sin_a
    l_vis_min = max(wb * 0.55, 3.5)
    l_min_total = t_exit + l_vis_min

    # Эффективный радиус для концов веток (с запасом под ширину торца)
    r_eff = radius - wb / 2.0
    sin_diff = math.sin(alpha - phi)
    margin_bis = (wb + gap) / 2.0

    def max_safe_branch_len(y0: float) -> float:
        # Ограничение внешней окружностью Ø D
        radicand = r_eff * r_eff - (y0 * sin_a) ** 2
        if radicand <= 0.0:
            return 0.0
        l_circle = -y0 * cos_a + math.sqrt(radicand)

        # Ограничение биссектрисой до соседнего луча (гарантированный зазор Gap)
        d_start = y0 * sin_phi
        if d_start <= margin_bis:
            return 0.0
        if sin_diff > 1e-6:
            l_bis = (d_start - margin_bis) / sin_diff
        else:
            l_bis = float("inf")

        return max(0.0, min(l_circle, l_bis))

    # 6. Границы допустимой зоны [y_min_lim, y_max_lim] вдоль основного луча
    y_sep_spines = (w * cos_phi + gap) / (2.0 * sin_phi)
    y_bis_clear = (wb + gap) / (2.0 * sin_phi)
    y_hub_clear = 0.0
    if ring_active:
        y_hub_clear = ring_outer_r + (wb / 2.0) / sin_a + gap * 0.7
    elif hub_r > 0:
        y_hub_clear = hub_r + (wb / 2.0) / sin_a + gap * 0.7

    y_min_lim = max(y_sep_spines, y_bis_clear, y_hub_clear, w * 0.8)

    # Верхняя граница (чтобы ветка не залезала на скос кончика и на отверстие подвеса)
    top_clearance = max(gap * 0.45, w * 0.35)
    y_top_barrier = arm_shoulder_y - top_clearance
    if params.add_hole and hole_d > 0:
        hole_bottom = (hole_y - boss_r) if boss_r > 0 else (hole_y - hole_d / 2.0 - max(1.8, w * 0.25))
        y_top_barrier = min(y_top_barrier, hole_bottom - gap * 0.35)

    y_max_lim = y_top_barrier - (w / 2.0) / tan_a - (wb / 2.0) / sin_a

    # Находим точный интервал [y_valid_min, y_valid_max], где длина ветки >= l_min_total
    y_valid_min: Optional[float] = None
    y_valid_max: Optional[float] = None
    if y_max_lim >= y_min_lim:
        steps = max(20, int((y_max_lim - y_min_lim) * 2))
        for k in range(steps + 1):
            y_test = y_min_lim + (y_max_lim - y_min_lim) * (k / steps)
            if max_safe_branch_len(y_test) >= l_min_total:
                if y_valid_min is None:
                    y_valid_min = y_test
                y_valid_max = y_test

    # Минимальный шаг вдоль оси для строгого соблюдения зазора Gap между ветками
    dy_min = (wb + gap) / sin_a

    actual_tiers = 0
    tier_y_positions: list[float] = []
    recommended_min_d: Optional[float] = None

    if params.tiers > 0:
        if y_valid_min is not None and y_valid_max is not None and y_valid_max >= y_valid_min:
            span = y_valid_max - y_valid_min
            max_fit = 1 + int(math.floor((span + 1e-6) / dy_min))
            actual_tiers = min(params.tiers, max_fit)

            if actual_tiers == 1:
                mid = (y_valid_min + y_valid_max) / 2.0
                if params.profile == "random":
                    jitter = min(span * 0.3, dy_min * 0.3)
                    mid += rng.uniform(-jitter, jitter)
                tier_y_positions = [mid]
            else:
                step = span / (actual_tiers - 1)
                slack = max(0.0, step - dy_min)
                for i in range(actual_tiers):
                    y_pos = y_valid_min + i * step
                    if params.profile == "random" and slack > 0.5:
                        y_pos += rng.uniform(-slack * 0.35, slack * 0.35)
                    tier_y_positions.append(max(y_valid_min, min(y_valid_max, y_pos)))
        else:
            actual_tiers = 0

        if actual_tiers < params.tiers:
            # Оценка минимального диаметра, при котором поместятся все запрошенные ярусы
            need_span = max(0, params.tiers - 1) * dy_min
            est_r = y_min_lim + need_span + (w / 2.0) / tan_a + (wb / 2.0) / sin_a + l_min_total * cos_a + w
            recommended_min_d = math.ceil((est_r * 2.0) / 10.0) * 10.0
            warnings.append(
                f"Поместилось ярусов: {actual_tiers} из {params.tiers} "
                f"(для {params.tiers} ярусов при W={w:g} и зазоре {gap:g} нужен Ø ≥ {recommended_min_d:g} мм)"
            )

    # 7. Строим один базовый луч + сохраняем осевые линии (трасса LED)
    arm_parts: list[Polygon] = []
    arm_centerlines: list[tuple[tuple[float, float], tuple[float, float]]] = []

    spine = make_beam(0.0, 0.0, 0.0, arm_end_y, w, cap_style=params.cap_style)
    if spine:
        arm_parts.append(spine)

    # Осевая линия основного луча (от центра/края отверстия до конца)
    spine_track_start = 0.0
    if params.hub_style == "wire_hole" and hub_r > 0:
        wire_hole_r = max(2.0, hub_r * cos_phi - w * 0.9)
        if wire_hole_r < 2.0:
            wire_hole_r = 0.0
        else:
            spine_track_start = wire_hole_r + w * 0.3
    arm_centerlines.append(((0.0, spine_track_start), (0.0, arm_end_y)))

    len_scale = params.branch_length_pct / 100.0
    for idx, y0 in enumerate(tier_y_positions):
        l_max = max_safe_branch_len(y0)
        if l_max < l_min_total:
            continue

        u = idx / (actual_tiers - 1) if actual_tiers > 1 else 0.5
        if params.profile == "diamond":
            prof = 0.68 + 0.32 * (1.0 - abs(2.0 * u - 1.0))
        elif params.profile == "tree":
            prof = 1.0 - 0.42 * u
        elif params.profile == "crown":
            prof = 0.58 + 0.42 * u
        elif params.profile == "equal":
            prof = 1.0
        else:  # random
            prof = rng.uniform(0.55, 1.0)

        branch_len = l_max * len_scale * prof
        branch_len = max(l_min_total, min(l_max, branch_len))

        for sign in (-1.0, 1.0):
            bx = sign * sin_a * branch_len
            by = y0 + cos_a * branch_len
            beam = make_beam(0.0, y0, bx, by, wb, cap_style=params.cap_style)
            if beam:
                arm_parts.append(beam)
                # Осевая линия ветки начинается от края основного луча
                sx = sign * (w / 2.0)
                sy = y0 + (w / 2.0) / tan_a
                arm_centerlines.append(((sx, sy), (bx, by)))

    # 8. Размножаем луч на N направлений симметрии
    single_arm = unary_union(arm_parts)
    all_parts: list[Polygon] = []
    all_centerlines: list[tuple[tuple[float, float], tuple[float, float]]] = []

    step_deg = 360.0 / n_rays
    for k in range(n_rays):
        ang = k * step_deg
        all_parts.append(rotate(single_arm, ang, origin=(0.0, 0.0)))
        for p1, p2 in arm_centerlines:
            all_centerlines.append((rotate_point(p1[0], p1[1], ang), rotate_point(p2[0], p2[1], ang)))

    # 9. Добавляем центральное ядро
    if params.hub_style == "solid" and hub_r > 0:
        all_parts.append(make_regular_ngon(0.0, 0.0, hub_r, n_rays, angle_deg=0.0))
    elif params.hub_style == "ring" and hub_r > 0:
        outer_h = make_regular_ngon(0.0, 0.0, hub_r, n_rays, angle_deg=0.0)
        inner_r = hub_r - w / cos_phi
        if inner_r > gap * 0.8:
            all_parts.append(outer_h.difference(make_regular_ngon(0.0, 0.0, inner_r, n_rays, angle_deg=0.0)))
        else:
            all_parts.append(outer_h)
    elif params.hub_style == "wire_hole" and hub_r > 0:
        all_parts.append(make_regular_ngon(0.0, 0.0, hub_r, n_rays, angle_deg=0.0))

    # 10. Кольцо жёсткости (правильный N-угольный контур с шириной стенки wb)
    if ring_active:
        outer_ring = make_regular_ngon(0.0, 0.0, ring_outer_r, n_rays, angle_deg=0.0)
        inner_ring = make_regular_ngon(0.0, 0.0, ring_inner_r, n_rays, angle_deg=0.0)
        all_parts.append(outer_ring.difference(inner_ring))
        # Осевые линии кольца
        mid_r = (ring_outer_r + ring_inner_r) / 2.0
        for k in range(n_rays):
            a1 = math.radians(k * step_deg)
            a2 = math.radians((k + 1) * step_deg)
            all_centerlines.append((
                (mid_r * math.sin(a1), mid_r * math.cos(a1)),
                (mid_r * math.sin(a2), mid_r * math.cos(a2)),
            ))

    # 11. Прилив под подвес (если отверстие со стенкой шире луча)
    if params.add_hole and hole_d > 0 and boss_r > 0:
        all_parts.append(Point(0.0, hole_y).buffer(boss_r, quad_segs=20))

    # 12. Булево объединение
    merged = unary_union(all_parts).buffer(0)
    if isinstance(merged, MultiPolygon):
        merged = max(merged.geoms, key=lambda g: g.area)

    # Удаляем случайные микро-вырезы
    min_hole_area = max(1.0, (gap * 0.45) ** 2)
    valid_interiors = [ring for ring in merged.interiors if Polygon(ring).area >= min_hole_area]
    cleaned = Polygon(merged.exterior, valid_interiors)

    # 13. Скругление внутренних углов (безопасный морфологический филлет без слипания)
    if params.fillet_r > 0.05:
        r_fillet = min(params.fillet_r, gap * 0.40, wb * 0.45)
        if r_fillet > 0.05:
            filleted = cleaned.buffer(r_fillet, join_style=1, quad_segs=8).buffer(
                -r_fillet, join_style=1, quad_segs=8
            )
            if isinstance(filleted, MultiPolygon):
                filleted = max(filleted.geoms, key=lambda g: g.area)
            if filleted.is_valid and not filleted.is_empty:
                cleaned = filleted

    # 14. Вырезаем точные круглые отверстия ПОСЛЕ скругления углов
    if params.hub_style == "wire_hole" and wire_hole_r >= 2.0:
        cleaned = cleaned.difference(Point(0.0, 0.0).buffer(wire_hole_r, quad_segs=24))
        if isinstance(cleaned, MultiPolygon):
            cleaned = max(cleaned.geoms, key=lambda g: g.area)

    if params.add_hole and hole_d > 0:
        cleaned = cleaned.difference(Point(0.0, hole_y).buffer(hole_d / 2.0, quad_segs=20))
        if isinstance(cleaned, MultiPolygon):
            cleaned = max(cleaned.geoms, key=lambda g: g.area)

    cleaned = cleaned.simplify(0.01, preserve_topology=True)
    cleaned = orient(cleaned, sign=1.0)

    total_track = sum(
        math.hypot(p2[0] - p1[0], p2[1] - p1[1]) for p1, p2 in all_centerlines
    )

    return SnowflakeResult(
        polygon=cleaned,
        centerlines=all_centerlines,
        actual_tiers=actual_tiers,
        requested_tiers=params.tiers,
        recommended_min_diameter=recommended_min_d,
        warnings=warnings,
        total_track_mm=total_track,
    )


def export_to_dxf(
    result: SnowflakeResult,
    filepath: str,
    include_centerlines: bool = False,
) -> None:
    """Сохраняет замкнутый контур в DXF R2010 (мм). Опционально добавляет слой осей LED."""
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.MM
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1

    doc.layers.add("CONTOUR", color=4)  # Cyan
    msp = doc.modelspace()

    poly = result.polygon
    ext_pts = list(poly.exterior.coords)[:-1]
    msp.add_lwpolyline(ext_pts, close=True, dxfattribs={"layer": "CONTOUR"})

    for interior in poly.interiors:
        int_pts = list(interior.coords)[:-1]
        msp.add_lwpolyline(int_pts, close=True, dxfattribs={"layer": "CONTOUR"})

    if include_centerlines and result.centerlines:
        doc.layers.add("CENTERLINE_LED", color=2)  # Yellow
        for p1, p2 in result.centerlines:
            msp.add_line(p1, p2, dxfattribs={"layer": "CENTERLINE_LED"})

    doc.saveas(filepath)


# =============================================================================
# Виджет визуализации с размерной сеткой (мм) и осями LED
# =============================================================================

class SnowflakeCanvas(QWidget):
    cursorMoved = pyqtSignal(float, float)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(520, 520)

        self.result: Optional[SnowflakeResult] = None
        self.painter_path: Optional[QPainterPath] = None
        self.diameter: float = 250.0
        self.show_centerlines: bool = False

        self.scale: float = 2.0
        self.offset_x: float = 0.0
        self.offset_y: float = 0.0
        self._dragging: bool = False
        self._last_pos: QPointF = QPointF()
        self._initialized: bool = False

    def set_geometry(
        self,
        result: SnowflakeResult,
        diameter: float,
        auto_fit: bool = False,
    ) -> None:
        self.result = result
        self.diameter = diameter
        self.painter_path = self._build_path(result.polygon)
        if auto_fit or not self._initialized:
            self.fit_to_view()
            self._initialized = True
        self.update()

    def set_show_centerlines(self, enabled: bool) -> None:
        self.show_centerlines = enabled
        self.update()

    @staticmethod
    def _build_path(poly: Polygon) -> QPainterPath:
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        ext = list(poly.exterior.coords)
        if ext:
            path.addPolygon(QPolygonF([QPointF(x, y) for x, y in ext]))
        for interior in poly.interiors:
            pts = list(interior.coords)
            if pts:
                path.addPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        return path

    def fit_to_view(self) -> None:
        w = max(self.width(), 100)
        h = max(self.height(), 100)
        usable = min(w - 75, h - 75)
        self.scale = max(0.1, (usable * 0.84) / max(self.diameter, 1.0))
        self.offset_x = 0.0
        self.offset_y = 0.0
        self.update()

    def world_to_screen(self, wx: float, wy: float) -> QPointF:
        sx = self.width() / 2.0 + self.offset_x + wx * self.scale
        sy = self.height() / 2.0 + self.offset_y - wy * self.scale
        return QPointF(sx, sy)

    def screen_to_world(self, sx: float, sy: float) -> tuple[float, float]:
        wx = (sx - self.width() / 2.0 - self.offset_x) / self.scale
        wy = -(sy - self.height() / 2.0 - self.offset_y) / self.scale
        return wx, wy

    def _choose_grid_step(self) -> tuple[float, float]:
        target_px = 75.0
        raw_step = target_px / self.scale
        candidates = [0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 25.0, 50.0, 100.0, 200.0, 500.0]
        major = candidates[-1]
        for step in candidates:
            if step >= raw_step:
                major = step
                break
        minor = major / 5.0 if major in (5.0, 10.0, 50.0, 100.0, 500.0) else major / 2.0
        return major, minor

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._initialized and self.result is not None:
            self.fit_to_view()
            self._initialized = True

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        pos = event.position()
        wx, wy = self.screen_to_world(pos.x(), pos.y())

        factor = 1.15 if delta > 0 else 1.0 / 1.15
        self.scale = max(0.1, min(250.0, self.scale * factor))

        self.offset_x = pos.x() - self.width() / 2.0 - wx * self.scale
        self.offset_y = pos.y() - self.height() / 2.0 + wy * self.scale
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self._dragging = True
            self._last_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        wx, wy = self.screen_to_world(pos.x(), pos.y())
        self.cursorMoved.emit(wx, wy)

        if self._dragging:
            diff = pos - self._last_pos
            self.offset_x += diff.x()
            self.offset_y += diff.y()
            self._last_pos = pos
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._dragging = False
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self.fit_to_view()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w, h = self.width(), self.height()
        painter.fillRect(0, 0, w, h, QColor("#11161d"))

        major_step, minor_step = self._choose_grid_step()
        x_min, y_max = self.screen_to_world(0, 0)
        x_max, y_min = self.screen_to_world(w, h)

        # Мелкая сетка
        painter.setPen(QPen(QColor("#1a222d"), 1.0))
        x = math.floor(x_min / minor_step) * minor_step
        while x <= x_max:
            sx = self.world_to_screen(x, 0).x()
            painter.drawLine(QLineF(sx, 0, sx, h))
            x += minor_step
        y = math.floor(y_min / minor_step) * minor_step
        while y <= y_max:
            sy = self.world_to_screen(0, y).y()
            painter.drawLine(QLineF(0, sy, w, sy))
            y += minor_step

        # Основная сетка
        painter.setPen(QPen(QColor("#273244"), 1.0))
        x = math.floor(x_min / major_step) * major_step
        while x <= x_max:
            sx = self.world_to_screen(x, 0).x()
            painter.drawLine(QLineF(sx, 0, sx, h))
            x += major_step
        y = math.floor(y_min / major_step) * major_step
        while y <= y_max:
            sy = self.world_to_screen(0, y).y()
            painter.drawLine(QLineF(0, sy, w, sy))
            y += major_step

        # Оси координат
        origin = self.world_to_screen(0.0, 0.0)
        painter.setPen(QPen(QColor("#7f3b3b"), 1.2))
        painter.drawLine(QLineF(0, origin.y(), w, origin.y()))
        painter.setPen(QPen(QColor("#366c49"), 1.2))
        painter.drawLine(QLineF(origin.x(), 0, origin.x(), h))

        # Снежинка и габаритная окружность
        if self.painter_path is not None:
            painter.save()
            painter.translate(w / 2.0 + self.offset_x, h / 2.0 + self.offset_y)
            painter.scale(self.scale, -self.scale)

            r = self.diameter / 2.0
            ref_pen = QPen(QColor("#4b5d78"), 1.0, Qt.PenStyle.DashLine)
            ref_pen.setCosmetic(True)
            painter.setPen(ref_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(-r, -r, self.diameter, self.diameter))

            contour_pen = QPen(QColor("#38bdf8"), 1.8)
            contour_pen.setCosmetic(True)
            painter.setPen(contour_pen)
            painter.setBrush(QBrush(QColor(56, 189, 248, 45)))
            painter.drawPath(self.painter_path)

            # Осевые линии трассы LED-ленты
            if self.show_centerlines and self.result is not None:
                led_pen = QPen(QColor("#f59e0b"), 1.3, Qt.PenStyle.DashDotLine)
                led_pen.setCosmetic(True)
                painter.setPen(led_pen)
                for p1, p2 in self.result.centerlines:
                    painter.drawLine(QLineF(p1[0], p1[1], p2[0], p2[1]))

            painter.restore()

        self._draw_rulers(painter, w, h, x_min, x_max, y_min, y_max, major_step)

        font = QFont("Consolas", 9)
        painter.setFont(font)
        painter.setPen(QColor("#94a3b8"))
        painter.drawText(
            QRectF(w - 240, 10, 228, 22),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"Сетка: {major_step:g} мм  |  Ø {self.diameter:g} мм",
        )

    def _draw_rulers(
        self,
        painter: QPainter,
        w: int,
        h: int,
        x_min: float,
        x_max: float,
        y_min: float,
        y_max: float,
        major_step: float,
    ) -> None:
        ruler_h = 22
        ruler_w = 48

        painter.fillRect(0, h - ruler_h, w, ruler_h, QColor(15, 20, 27, 225))
        painter.fillRect(0, 0, ruler_w, h - ruler_h, QColor(15, 20, 27, 225))

        painter.setPen(QPen(QColor("#2c384a"), 1.0))
        painter.drawLine(ruler_w, 0, ruler_w, h - ruler_h)
        painter.drawLine(ruler_w, h - ruler_h, w, h - ruler_h)

        painter.setFont(QFont("Consolas", 8))
        painter.setPen(QColor("#94a3b8"))

        x = math.floor(x_min / major_step) * major_step
        while x <= x_max:
            sx = self.world_to_screen(x, 0).x()
            if ruler_w + 14 < sx < w - 14:
                val = 0.0 if abs(x) < 1e-6 else x
                painter.drawLine(QLineF(sx, h - ruler_h, sx, h - ruler_h + 4))
                painter.drawText(
                    QRectF(sx - 30, h - ruler_h + 4, 60, ruler_h - 4),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                    f"{val:g}",
                )
            x += major_step

        y = math.floor(y_min / major_step) * major_step
        while y <= y_max:
            sy = self.world_to_screen(0, y).y()
            if 12 < sy < h - ruler_h - 12:
                val = 0.0 if abs(y) < 1e-6 else y
                painter.drawLine(QLineF(ruler_w - 4, sy, ruler_w, sy))
                painter.drawText(
                    QRectF(2, sy - 8, ruler_w - 8, 16),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    f"{val:g}",
                )
            y += major_step

        painter.setPen(QColor("#64748b"))
        painter.drawText(QRectF(0, h - ruler_h, ruler_w, ruler_h), Qt.AlignmentFlag.AlignCenter, "мм")


# =============================================================================
# Главное окно приложения
# =============================================================================

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Генератор снежинок DXF (3D CAD / LED)")
        self.resize(1120, 760)

        self.current_result: Optional[SnowflakeResult] = None
        self._updating_ui: bool = False

        self._init_ui()
        self._apply_dark_style()
        self._apply_preset(self.combo_preset.currentText(), auto_fit=True)

    def _init_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        # --- Левая колонка (прокручиваемые параметры + закреплённые кнопки) ---
        left_col = QWidget()
        left_col.setFixedWidth(330)
        left_layout = QVBoxLayout(left_col)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)

        # Пресеты
        grp_preset = QGroupBox("Быстрый старт (пресет)")
        preset_layout = QVBoxLayout(grp_preset)
        preset_layout.setContentsMargins(8, 8, 8, 8)
        self.combo_preset = QComboBox()
        self.combo_preset.addItems(list(PRESETS.keys()))
        self.combo_preset.currentTextChanged.connect(lambda name: self._apply_preset(name, auto_fit=True))
        preset_layout.addWidget(self.combo_preset)
        left_layout.addWidget(grp_preset)

        # Прокручиваемая область с настройками
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setContentsMargins(0, 0, 4, 0)
        scroll_layout.setSpacing(8)

        # 1. Основные габариты и зазоры
        grp_dims = QGroupBox("Габариты и зазоры (под LED / 3D)")
        form_dims = QFormLayout(grp_dims)
        form_dims.setSpacing(6)

        self.spin_diameter = QDoubleSpinBox()
        self.spin_diameter.setRange(30.0, 1000.0)
        self.spin_diameter.setSingleStep(10.0)
        self.spin_diameter.setSuffix(" мм")
        self.spin_diameter.valueChanged.connect(lambda: self._rebuild(auto_fit=True))

        self.spin_width = QDoubleSpinBox()
        self.spin_width.setRange(1.0, 30.0)
        self.spin_width.setSingleStep(0.5)
        self.spin_width.setSuffix(" мм")
        self.spin_width.valueChanged.connect(lambda: self._rebuild())

        self.spin_branch_w_pct = QSpinBox()
        self.spin_branch_w_pct.setRange(50, 100)
        self.spin_branch_w_pct.setSingleStep(5)
        self.spin_branch_w_pct.setSuffix(" %")
        self.spin_branch_w_pct.setToolTip("100% — ветки точно равны ширине основного луча (удобно для LED-ленты)")
        self.spin_branch_w_pct.valueChanged.connect(lambda: self._rebuild())

        self.spin_gap = QDoubleSpinBox()
        self.spin_gap.setRange(1.0, 40.0)
        self.spin_gap.setSingleStep(1.0)
        self.spin_gap.setSuffix(" мм")
        self.spin_gap.setToolTip("Минимальное расстояние между любыми ветками и соседними лучами")
        self.spin_gap.valueChanged.connect(lambda: self._rebuild())

        form_dims.addRow("Диаметр (Ø):", self.spin_diameter)
        form_dims.addRow("Ширина луча (W):", self.spin_width)
        form_dims.addRow("Ширина веток:", self.spin_branch_w_pct)
        form_dims.addRow("Мин. зазор (Gap):", self.spin_gap)
        scroll_layout.addWidget(grp_dims)

        # 2. Структура узора
        grp_shape = QGroupBox("Форма и ветвление")
        form_shape = QFormLayout(grp_shape)
        form_shape.setSpacing(6)

        self.spin_rays = QSpinBox()
        self.spin_rays.setRange(4, 12)
        self.spin_rays.valueChanged.connect(lambda: self._rebuild())

        self.spin_tiers = QSpinBox()
        self.spin_tiers.setRange(0, 7)
        self.spin_tiers.valueChanged.connect(lambda: self._rebuild())

        self.spin_angle = QDoubleSpinBox()
        self.spin_angle.setRange(30.0, 75.0)
        self.spin_angle.setSingleStep(5.0)
        self.spin_angle.setSuffix("°")
        self.spin_angle.valueChanged.connect(lambda: self._rebuild())

        self.spin_len_pct = QSpinBox()
        self.spin_len_pct.setRange(25, 100)
        self.spin_len_pct.setSingleStep(5)
        self.spin_len_pct.setSuffix(" %")
        self.spin_len_pct.valueChanged.connect(lambda: self._rebuild())

        self.combo_profile = QComboBox()
        self.combo_profile.addItem("Ромб (классика)", "diamond")
        self.combo_profile.addItem("Ёлочка (сужение к краю)", "tree")
        self.combo_profile.addItem("Крона (шире к краю)", "crown")
        self.combo_profile.addItem("Равные (максимум)", "equal")
        self.combo_profile.addItem("Случайный (Seed)", "random")
        self.combo_profile.currentIndexChanged.connect(lambda: self._rebuild())

        self.combo_cap = QComboBox()
        self.combo_cap.addItem("Прямой срез (под LED)", "flat")
        self.combo_cap.addItem("Кристалл (скос 120°)", "bevel")
        self.combo_cap.addItem("Скругление", "round")
        self.combo_cap.currentIndexChanged.connect(lambda: self._rebuild())

        self.spin_fillet = QDoubleSpinBox()
        self.spin_fillet.setRange(0.0, 10.0)
        self.spin_fillet.setSingleStep(0.5)
        self.spin_fillet.setSuffix(" мм")
        self.spin_fillet.setToolTip("Сглаживает острые внутренние стыки без сужения лучей")
        self.spin_fillet.valueChanged.connect(lambda: self._rebuild())

        form_shape.addRow("Лучей (N):", self.spin_rays)
        form_shape.addRow("Ярусов веток:", self.spin_tiers)
        form_shape.addRow("Угол веток:", self.spin_angle)
        form_shape.addRow("Длина веток:", self.spin_len_pct)
        form_shape.addRow("Профиль:", self.combo_profile)
        form_shape.addRow("Концы лучей:", self.combo_cap)
        form_shape.addRow("Скругление стыков:", self.spin_fillet)
        scroll_layout.addWidget(grp_shape)

        # 3. Центр, каркас и подвес
        grp_extra = QGroupBox("Центр, жёсткость и подвес")
        form_extra = QFormLayout(grp_extra)
        form_extra.setSpacing(6)

        self.combo_hub = QComboBox()
        self.combo_hub.addItem("Чистый стык (без ядра)", "none")
        self.combo_hub.addItem("Сплошной центр", "solid")
        self.combo_hub.addItem("Кольцо в центре", "ring")
        self.combo_hub.addItem("Отверстие (под провода)", "wire_hole")
        self.combo_hub.currentIndexChanged.connect(self._on_hub_changed)

        self.spin_hub_pct = QSpinBox()
        self.spin_hub_pct.setRange(12, 42)
        self.spin_hub_pct.setSingleStep(2)
        self.spin_hub_pct.setSuffix(" %")
        self.spin_hub_pct.valueChanged.connect(lambda: self._rebuild())

        self.chk_ring = QCheckBox("Кольцо жёсткости")
        self.chk_ring.toggled.connect(self._on_ring_toggled)

        self.spin_ring_pct = QSpinBox()
        self.spin_ring_pct.setRange(22, 65)
        self.spin_ring_pct.setSingleStep(2)
        self.spin_ring_pct.setSuffix(" %")
        self.spin_ring_pct.valueChanged.connect(lambda: self._rebuild())

        self.chk_hole = QCheckBox("Отверстие для подвеса")
        self.chk_hole.toggled.connect(self._on_hole_toggled)

        self.spin_hole_d = QDoubleSpinBox()
        self.spin_hole_d.setRange(1.5, 16.0)
        self.spin_hole_d.setSingleStep(0.5)
        self.spin_hole_d.setSuffix(" мм")
        self.spin_hole_d.valueChanged.connect(lambda: self._rebuild())

        self.spin_seed = QSpinBox()
        self.spin_seed.setRange(1, 999999)
        self.spin_seed.setValue(4201)
        self.spin_seed.valueChanged.connect(lambda: self._rebuild())

        form_extra.addRow("Центр:", self.combo_hub)
        form_extra.addRow("Размер центра:", self.spin_hub_pct)
        form_extra.addRow(self.chk_ring)
        form_extra.addRow("Радиус кольца:", self.spin_ring_pct)
        form_extra.addRow(self.chk_hole)
        form_extra.addRow("Диаметр отв.:", self.spin_hole_d)
        form_extra.addRow("Seed:", self.spin_seed)
        scroll_layout.addWidget(grp_extra)

        scroll_layout.addStretch()
        scroll.setWidget(scroll_content)
        left_layout.addWidget(scroll, stretch=1)

        # --- Закреплённые кнопки и инфо-панель ---
        btn_row = QHBoxLayout()
        self.btn_generate = QPushButton("Генерировать")
        self.btn_generate.setObjectName("primaryBtn")
        self.btn_generate.setMinimumHeight(38)
        self.btn_generate.setToolTip("Создаёт новый узор с сохранением ваших Ø, ширины луча и зазора")
        self.btn_generate.clicked.connect(self.on_random_generate)

        self.btn_save = QPushButton("Сохранить DXF...")
        self.btn_save.setObjectName("saveBtn")
        self.btn_save.setMinimumHeight(38)
        self.btn_save.clicked.connect(self.on_save_dxf)

        btn_row.addWidget(self.btn_generate)
        btn_row.addWidget(self.btn_save)
        left_layout.addLayout(btn_row)

        aux_row = QHBoxLayout()
        self.chk_show_led = QCheckBox("Оси LED")
        self.chk_show_led.setChecked(True)
        self.chk_show_led.toggled.connect(lambda checked: self.canvas.set_show_centerlines(checked))

        self.chk_export_led = QCheckBox("Оси в DXF")
        self.chk_export_led.setChecked(False)
        self.chk_export_led.setToolTip("Добавит слой CENTERLINE_LED в DXF (отключите для чистого вытягивания)")

        self.btn_fit = QPushButton("По центру")
        self.btn_fit.setMaximumWidth(95)

        aux_row.addWidget(self.chk_show_led)
        aux_row.addWidget(self.chk_export_led)
        aux_row.addStretch()
        aux_row.addWidget(self.btn_fit)
        left_layout.addLayout(aux_row)

        grp_info = QGroupBox("Контур (CAD / LED)")
        info_layout = QVBoxLayout(grp_info)
        info_layout.setContentsMargins(8, 6, 8, 6)
        self.lbl_info = QLabel("—")
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setFont(QFont("Consolas", 9))
        self.lbl_warn = QLabel("")
        self.lbl_warn.setWordWrap(True)
        self.lbl_warn.setStyleSheet("color: #f59e0b; font-size: 11px;")
        self.lbl_warn.hide()
        info_layout.addWidget(self.lbl_info)
        info_layout.addWidget(self.lbl_warn)
        left_layout.addWidget(grp_info)

        # --- Правая область визуализации ---
        self.canvas = SnowflakeCanvas()
        self.canvas.set_show_centerlines(True)
        self.btn_fit.clicked.connect(self.canvas.fit_to_view)

        canvas_frame = QFrame()
        canvas_frame.setObjectName("canvasFrame")
        canvas_layout = QVBoxLayout(canvas_frame)
        canvas_layout.setContentsMargins(1, 1, 1, 1)
        canvas_layout.addWidget(self.canvas)

        main_layout.addWidget(left_col)
        main_layout.addWidget(canvas_frame, stretch=1)

        status = QStatusBar()
        self.setStatusBar(status)
        self.lbl_hint = QLabel("Колесо — масштаб | ЛКМ — сдвиг | Двойной клик — по центру")
        self.lbl_hint.setStyleSheet("color: #64748b; font-size: 11px;")
        self.lbl_coords = QLabel("X:    0.00 мм   Y:    0.00 мм")
        self.lbl_coords.setFont(QFont("Consolas", 9))
        status.addWidget(self.lbl_hint)
        status.addPermanentWidget(self.lbl_coords)
        self.canvas.cursorMoved.connect(
            lambda x, y: self.lbl_coords.setText(f"X: {x:7.2f} мм   Y: {y:7.2f} мм")
        )

    def _apply_dark_style(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow, QWidget {
                background-color: #161b22;
                color: #e2e8f0;
                font-family: "Segoe UI", Arial, sans-serif;
                font-size: 12px;
            }
            QGroupBox {
                border: 1px solid #2b3442;
                border-radius: 6px;
                margin-top: 9px;
                padding-top: 9px;
                font-weight: bold;
                color: #94a3b8;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
            }
            QDoubleSpinBox, QSpinBox, QComboBox {
                background-color: #0d1117;
                border: 1px solid #334155;
                border-radius: 4px;
                padding: 4px 6px;
                color: #f8fafc;
            }
            QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus {
                border-color: #38bdf8;
            }
            QDoubleSpinBox:disabled, QSpinBox:disabled {
                background-color: #161b22;
                color: #475569;
                border-color: #232b36;
            }
            QComboBox QAbstractItemView {
                background-color: #0d1117;
                color: #f8fafc;
                selection-background-color: #0284c7;
                border: 1px solid #334155;
            }
            QPushButton {
                background-color: #212834;
                border: 1px solid #334155;
                border-radius: 5px;
                padding: 5px 10px;
                color: #e2e8f0;
            }
            QPushButton:hover {
                background-color: #2c3545;
            }
            QPushButton#primaryBtn {
                background-color: #0284c7;
                border-color: #0ea5e9;
                color: #ffffff;
                font-weight: bold;
            }
            QPushButton#primaryBtn:hover {
                background-color: #0369a1;
            }
            QPushButton#saveBtn {
                background-color: #15803d;
                border-color: #22c55e;
                color: #ffffff;
                font-weight: bold;
            }
            QPushButton#saveBtn:hover {
                background-color: #166534;
            }
            QFrame#canvasFrame {
                border: 1px solid #2b3442;
                border-radius: 6px;
            }
            QStatusBar {
                background-color: #0d1117;
                border-top: 1px solid #2b3442;
                color: #94a3b8;
            }
            QScrollBar:vertical {
                background: #0d1117;
                width: 8px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: #334155;
                border-radius: 4px;
            }
            """
        )

    def _set_combo_by_data(self, combo: QComboBox, value: str) -> None:
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _apply_preset(self, preset_name: str, auto_fit: bool = True) -> None:
        cfg = PRESETS.get(preset_name)
        if not cfg:
            return
        self._updating_ui = True
        try:
            self.spin_diameter.setValue(cfg["diameter"])
            self.spin_width.setValue(cfg["beam_width"])
            self.spin_branch_w_pct.setValue(cfg["branch_width_pct"])
            self.spin_gap.setValue(cfg["min_gap"])
            self.spin_rays.setValue(cfg["rays"])
            self.spin_tiers.setValue(cfg["tiers"])
            self.spin_angle.setValue(cfg["branch_angle"])
            self.spin_len_pct.setValue(cfg["branch_length_pct"])
            self._set_combo_by_data(self.combo_profile, cfg["profile"])
            self._set_combo_by_data(self.combo_cap, cfg["cap_style"])
            self._set_combo_by_data(self.combo_hub, cfg["hub_style"])
            self.spin_hub_pct.setValue(cfg["hub_size_pct"])
            self.chk_ring.setChecked(cfg["add_ring"])
            self.spin_ring_pct.setValue(cfg["ring_pos_pct"])
            self.spin_fillet.setValue(cfg["fillet_r"])
            self.chk_hole.setChecked(cfg["add_hole"])
            self.spin_hole_d.setValue(cfg["hole_diameter"])
            self._sync_enabled_states()
        finally:
            self._updating_ui = False
        self._rebuild(auto_fit=auto_fit)

    def _sync_enabled_states(self) -> None:
        self.spin_hub_pct.setEnabled(self.combo_hub.currentData() != "none")
        self.spin_ring_pct.setEnabled(self.chk_ring.isChecked())
        self.spin_hole_d.setEnabled(self.chk_hole.isChecked())

    def _on_hub_changed(self) -> None:
        self._sync_enabled_states()
        self._rebuild()

    def _on_ring_toggled(self, _checked: bool) -> None:
        self._sync_enabled_states()
        self._rebuild()

    def _on_hole_toggled(self, _checked: bool) -> None:
        self._sync_enabled_states()
        self._rebuild()

    def _read_params(self) -> SnowflakeParams:
        return SnowflakeParams(
            diameter=self.spin_diameter.value(),
            beam_width=self.spin_width.value(),
            branch_width_pct=self.spin_branch_w_pct.value(),
            min_gap=self.spin_gap.value(),
            rays=self.spin_rays.value(),
            tiers=self.spin_tiers.value(),
            branch_angle=self.spin_angle.value(),
            branch_length_pct=self.spin_len_pct.value(),
            profile=self.combo_profile.currentData(),
            cap_style=self.combo_cap.currentData(),
            hub_style=self.combo_hub.currentData(),
            hub_size_pct=self.spin_hub_pct.value(),
            add_ring=self.chk_ring.isChecked(),
            ring_pos_pct=self.spin_ring_pct.value(),
            fillet_r=self.spin_fillet.value(),
            add_hole=self.chk_hole.isChecked(),
            hole_diameter=self.spin_hole_d.value(),
            seed=self.spin_seed.value(),
        )

    def on_random_generate(self) -> None:
        """
        Подбирает гармоничную вариацию узора, НЕ нарушая заданные пользователем
        физические ограничения (диаметр, ширину под LED и минимальный зазор).
        """
        self._updating_ui = True
        try:
            self.spin_seed.setValue(random.randint(1, 999999))
            self._set_combo_by_data(
                self.combo_profile,
                random.choice(["diamond", "tree", "crown", "equal", "random"]),
            )
            self._set_combo_by_data(
                self.combo_hub,
                random.choice(["none", "solid", "ring", "wire_hole"]),
            )
            self.spin_hub_pct.setValue(random.choice([18, 22, 26, 30]))
            self.spin_angle.setValue(random.choice([45.0, 50.0, 55.0, 60.0]))
            self.spin_len_pct.setValue(random.choice([75, 85, 92, 100]))
            self.chk_ring.setChecked(random.random() < 0.30)
            self.spin_ring_pct.setValue(random.choice([34, 38, 42]))
            self._sync_enabled_states()
        finally:
            self._updating_ui = False
        self._rebuild(auto_fit=False)

    def _rebuild(self, auto_fit: bool = False) -> None:
        if self._updating_ui:
            return
        params = self._read_params()
        result = generate_snowflake(params)
        self.current_result = result
        self.canvas.set_geometry(result, params.diameter, auto_fit=auto_fit)
        self._update_info(result)

    def _update_info(self, res: SnowflakeResult) -> None:
        poly = res.polygon
        minx, miny, maxx, maxy = poly.bounds
        w_mm = maxx - minx
        h_mm = maxy - miny
        holes = len(poly.interiors)
        verts = (len(poly.exterior.coords) - 1) + sum(
            len(r.coords) - 1 for r in poly.interiors
        )
        status = "OK (замкнут)" if poly.is_valid and poly.is_simple else "Требует проверки"
        track_m = res.total_track_mm / 1000.0
        leds_60 = int(round(track_m * 60))

        self.lbl_info.setText(
            f"Габариты: {w_mm:.1f} × {h_mm:.1f} мм\n"
            f"Ярусов:   {res.actual_tiers} из {res.requested_tiers}  |  Вырезов: {holes}\n"
            f"Площадь:  {poly.area:.0f} мм²  |  Вершин: {verts}\n"
            f"Трасса:   {track_m:.2f} м (~{leds_60} LED @ 60/м)\n"
            f"Статус:   {status}"
        )

        if res.warnings:
            self.lbl_warn.setText("⚠ " + "\n⚠ ".join(res.warnings))
            self.lbl_warn.show()
        else:
            self.lbl_warn.hide()

    def on_save_dxf(self) -> None:
        if self.current_result is None:
            return

        default_name = (
            f"snowflake_D{int(round(self.spin_diameter.value()))}"
            f"_W{self.spin_width.value():g}"
            f"_N{self.spin_rays.value()}.dxf"
        )
        filepath, _ = QFileDialog.getSaveFileName(
            self,
            "Сохранить контур снежинки в DXF",
            default_name,
            "DXF Files (*.dxf)",
        )
        if not filepath:
            return
        if not filepath.lower().endswith(".dxf"):
            filepath += ".dxf"

        try:
            export_to_dxf(
                self.current_result,
                filepath,
                include_centerlines=self.chk_export_led.isChecked(),
            )
            self.statusBar().showMessage(f"Сохранено: {filepath}", 5000)
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка сохранения", f"Не удалось сохранить DXF:\n{exc}")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())