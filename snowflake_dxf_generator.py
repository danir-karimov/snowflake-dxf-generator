import math
import random
import sys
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
# Генератор CAD-совместимой геометрии снежинки
# =============================================================================

def make_strut(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    width: float,
    extend_start: float = 0.0,
) -> Optional[Polygon]:
    """Создает 5-угольный кристаллический луч со скошенным 120° наконечником."""
    dx = x2 - x1
    dy = y2 - y1
    length = math.hypot(dx, dy)
    if length < 1e-4 or width <= 0:
        return None

    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux
    hw = width / 2.0

    # Небольшое заглубление основания гарантирует надежное булево слияние
    sx = x1 - ux * extend_start
    sy = y1 - uy * extend_start

    # Длина скоса наконечника (120° вершина — без слишком тонких иголок)
    tip_len = min(hw / math.sqrt(3.0), length * 0.45)
    ex = x2 - ux * tip_len
    ey = y2 - uy * tip_len

    pts = [
        (sx - nx * hw, sy - ny * hw),
        (ex - nx * hw, ey - ny * hw),
        (x2, y2),
        (ex + nx * hw, ey + ny * hw),
        (sx + nx * hw, sy + ny * hw),
    ]
    return Polygon(pts)


def make_hexagon(cx: float, cy: float, radius: float, angle_deg: float = 0.0) -> Polygon:
    """Создает правильный шестиугольник с центром (cx, cy)."""
    pts = []
    for k in range(6):
        a = math.radians(angle_deg + k * 60.0)
        pts.append((cx + radius * math.sin(a), cy + radius * math.cos(a)))
    return Polygon(pts)


def make_diamond(cx: float, cy: float, rx: float, ry: float, angle_deg: float = 0.0) -> Polygon:
    """Создает ромбическую кристаллическую пластину."""
    raw = [(0.0, ry), (rx, 0.0), (0.0, -ry), (-rx, 0.0)]
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    pts = [(cx + x * c + y * s, cy - x * s + y * c) for x, y in raw]
    return Polygon(pts)


def generate_snowflake(
    diameter: float,
    beam_width: float,
    complexity: int,
    seed: int,
    add_hole: bool = False,
    hole_diameter: float = 3.0,
) -> Polygon:
    """
    Генерирует единый валидный полигон снежинки (1 внешний контур + N вырезов),
    пригодный для прямого вытягивания в 3D CAD.
    """
    rng = random.Random(seed)
    radius = diameter / 2.0
    w = min(beam_width, radius * 0.35)

    arm_parts: list[Polygon] = []

    # 1. Основной центральный луч (строго до радиуса R)
    spine = make_strut(0.0, 0.0, 0.0, radius, w, extend_start=w * 0.5)
    if spine:
        arm_parts.append(spine)

    # 2. Опциональное кристаллическое утолщение на кончике или ближе к центру
    if rng.random() < 0.55:
        tip_plate_y = radius * rng.uniform(0.76, 0.88)
        plate_rx = w * rng.uniform(0.85, 1.35)
        plate_ry = min(radius - tip_plate_y, plate_rx * rng.uniform(1.1, 1.6))
        if plate_ry > w * 0.5:
            arm_parts.append(make_diamond(0.0, tip_plate_y, plate_rx, plate_ry))

    # 3. Боковые ответвления под классическим углом 60°
    y_min = radius * 0.22
    y_max = radius * 0.82
    slot_step = (y_max - y_min) / max(complexity, 1)

    sin60 = math.sqrt(3.0) / 2.0
    cos60 = 0.5
    r_limit = radius - w * 0.45

    for i in range(complexity):
        base_y = y_min + (i + 0.5) * slot_step
        y0 = base_y + rng.uniform(-0.22, 0.22) * slot_step
        y0 = max(radius * 0.18, min(radius * 0.86, y0))

        # Максимальная длина ветки до окружности R
        disc = max(0.0, 4.0 * (r_limit ** 2) - 3.0 * (y0 ** 2))
        t_max_circle = (-y0 + math.sqrt(disc)) / 2.0

        # Расстояние вдоль луча 60° до линии симметрии соседнего луча (30°) равно y0
        t_bridge = y0
        can_bridge = (y0 * math.sqrt(3.0) <= radius * 0.86) and (i < complexity - 1)

        if can_bridge and rng.random() < 0.32:
            # Осознанное смыкание с соседним лучом в жесткую ажурную перемычку
            branch_len = t_bridge + w * 0.45
        else:
            # Гарантированный зазор до соседа (без микрозазоров)
            safe_limit = min(t_max_circle, t_bridge - w * 1.15)
            if safe_limit < w * 1.1:
                continue
            # Профиль длины: ветки длиннее в середине и короче к кончику
            profile = 1.0 - abs((y0 / radius) - 0.5) * 0.7
            branch_len = safe_limit * rng.uniform(0.45, 0.96) * max(0.55, profile)
            branch_len = min(branch_len, safe_limit)

        if branch_len < w * 0.9:
            continue

        bw = w * rng.uniform(0.75, 0.98)
        for sign in (-1.0, 1.0):
            bx = sign * sin60 * branch_len
            by = y0 + cos60 * branch_len
            strut = make_strut(0.0, y0, bx, by, bw, extend_start=w * 0.4)
            if strut:
                arm_parts.append(strut)

            # Вторичные мелкие отростки на длинных ветках
            if branch_len > w * 3.4 and rng.random() < 0.5:
                sub_t = branch_len * rng.uniform(0.42, 0.62)
                sx0 = sign * sin60 * sub_t
                sy0 = y0 + cos60 * sub_t
                sub_len = min(branch_len * rng.uniform(0.28, 0.45), (branch_len - sub_t) * 0.95)
                sub_w = max(w * 0.72, bw * 0.82)

                # Отросток параллельно основному лучу (+Y)
                sx1, sy1 = sx0, sy0 + sub_len
                if math.hypot(sx1, sy1) <= r_limit:
                    sub_strut = make_strut(sx0, sy0, sx1, sy1, sub_w, extend_start=sub_w * 0.4)
                    if sub_strut:
                        arm_parts.append(sub_strut)

            # Кристаллический ромб на конце ветки
            if rng.random() < 0.25 and math.hypot(bx, by) + bw < radius:
                arm_parts.append(
                    make_hexagon(bx, by, bw * rng.uniform(0.65, 0.95), angle_deg=0.0)
                )

    # 4. Собираем 6 симметричных лучей
    single_arm = unary_union(arm_parts)
    all_parts: list[Polygon] = [
        rotate(single_arm, angle, origin=(0.0, 0.0)) for angle in range(0, 360, 60)
    ]

    # 5. Центральное ядро (сплошной шестиугольник, кольцо или звезда)
    hub_style = rng.choice(["solid_hex", "hollow_hex", "star_ring"])
    hub_r = max(w * 1.4, radius * rng.uniform(0.14, 0.24))
    hub_angle = rng.choice([0.0, 30.0])

    if hub_style == "solid_hex":
        all_parts.append(make_hexagon(0.0, 0.0, hub_r, hub_angle))
    elif hub_style == "hollow_hex":
        outer_h = make_hexagon(0.0, 0.0, hub_r * 1.15, hub_angle)
        inner_r = hub_r * 1.15 - w * rng.uniform(1.05, 1.4)
        if inner_r > w * 0.7:
            all_parts.append(outer_h.difference(make_hexagon(0.0, 0.0, inner_r, hub_angle)))
        else:
            all_parts.append(outer_h)
    else:
        ring_r = max(w * 1.8, radius * rng.uniform(0.18, 0.27))
        outer_h = make_hexagon(0.0, 0.0, ring_r, 0.0)
        inner_h = make_hexagon(0.0, 0.0, max(w * 0.6, ring_r - w), 0.0)
        all_parts.append(outer_h.difference(inner_h))
        all_parts.append(make_hexagon(0.0, 0.0, w * 1.1, 30.0))

    # 6. Опциональный прилив под отверстие для подвеса (вписан в габарит D)
    hole_center_y = 0.0
    if add_hole and hole_diameter > 0:
        wall = max(1.2, w * 0.65)
        boss_r = hole_diameter / 2.0 + wall
        hole_center_y = radius - boss_r
        boss = Point(0.0, hole_center_y).buffer(boss_r, quad_segs=16)
        all_parts.append(boss)

    # 7. Булево объединение и очистка топологии
    merged = unary_union(all_parts).buffer(0)

    if isinstance(merged, MultiPolygon):
        merged = max(merged.geoms, key=lambda g: g.area)

    # Удаляем микро-вырезы (слишком мелкие для печати/фрезеровки артефакты пересечений)
    min_hole_area = max(0.8, (w * 0.55) ** 2)
    valid_interiors = [
        ring for ring in merged.interiors if Polygon(ring).area >= min_hole_area
    ]
    cleaned = Polygon(merged.exterior, valid_interiors)

    # Вырезаем отверстие под подвес после очистки микро-вырезов
    if add_hole and hole_diameter > 0:
        hole_poly = Point(0.0, hole_center_y).buffer(hole_diameter / 2.0, quad_segs=16)
        cleaned = cleaned.difference(hole_poly)
        if isinstance(cleaned, MultiPolygon):
            cleaned = max(cleaned.geoms, key=lambda g: g.area)

    # Упрощение коллинеарных микро-сегментов с сохранением геометрии и правильной ориентацией
    cleaned = cleaned.simplify(0.01, preserve_topology=True)
    cleaned = orient(cleaned, sign=1.0)
    return cleaned


def export_to_dxf(polygon: Polygon, filepath: str) -> None:
    """Сохраняет замкнутый контур (внешний + внутренние вырезы) в DXF R2010 в мм."""
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.MM
    doc.header["$INSUNITS"] = 4  # Миллиметры
    doc.header["$MEASUREMENT"] = 1  # Метрическая система

    doc.layers.add("CONTOUR", color=4)  # Cyan
    msp = doc.modelspace()

    # Внешний контур
    ext_pts = list(polygon.exterior.coords)[:-1]
    msp.add_lwpolyline(ext_pts, close=True, dxfattribs={"layer": "CONTOUR"})

    # Внутренние вырезы
    for interior in polygon.interiors:
        int_pts = list(interior.coords)[:-1]
        msp.add_lwpolyline(int_pts, close=True, dxfattribs={"layer": "CONTOUR"})

    doc.saveas(filepath)


# =============================================================================
# Виджет визуализации с размерной сеткой (мм), зумом и панорамированием
# =============================================================================

class SnowflakeCanvas(QWidget):
    cursorMoved = pyqtSignal(float, float)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(520, 520)

        self.polygon: Optional[Polygon] = None
        self.painter_path: Optional[QPainterPath] = None
        self.diameter: float = 100.0

        self.scale: float = 4.0  # пикселей на 1 мм
        self.offset_x: float = 0.0
        self.offset_y: float = 0.0
        self._dragging: bool = False
        self._last_pos: QPointF = QPointF()
        self._initialized: bool = False

    def set_geometry(self, polygon: Polygon, diameter: float, auto_fit: bool = False) -> None:
        self.polygon = polygon
        self.diameter = diameter
        self.painter_path = self._build_path(polygon)
        if auto_fit or not self._initialized:
            self.fit_to_view()
            self._initialized = True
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
        usable = min(w - 70, h - 70)
        self.scale = max(0.2, (usable * 0.82) / max(self.diameter, 1.0))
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
        """Подбирает адаптивный шаг основной и вспомогательной сетки (мм)."""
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
        if not self._initialized and self.polygon is not None:
            self.fit_to_view()
            self._initialized = True

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        pos = event.position()
        wx, wy = self.screen_to_world(pos.x(), pos.y())

        factor = 1.15 if delta > 0 else 1.0 / 1.15
        self.scale = max(0.15, min(250.0, self.scale * factor))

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

        # 1. Мелкая сетка
        minor_pen = QPen(QColor("#1a222d"), 1.0)
        painter.setPen(minor_pen)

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

        # 2. Основная сетка
        major_pen = QPen(QColor("#273244"), 1.0)
        painter.setPen(major_pen)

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

        # 3. Оси координат X / Y (0, 0)
        origin = self.world_to_screen(0.0, 0.0)
        painter.setPen(QPen(QColor("#7f3b3b"), 1.2))
        painter.drawLine(QLineF(0, origin.y(), w, origin.y()))
        painter.setPen(QPen(QColor("#366c49"), 1.2))
        painter.drawLine(QLineF(origin.x(), 0, origin.x(), h))

        # 4. Габаритная окружность (Ø D) и контур снежинки в мировых координатах
        if self.painter_path is not None:
            painter.save()
            painter.translate(w / 2.0 + self.offset_x, h / 2.0 + self.offset_y)
            painter.scale(self.scale, -self.scale)

            # Габаритная окружность
            r = self.diameter / 2.0
            ref_pen = QPen(QColor("#4b5d78"), 1.0, Qt.PenStyle.DashLine)
            ref_pen.setCosmetic(True)
            painter.setPen(ref_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(-r, -r, self.diameter, self.diameter))

            # Заливка и контур снежинки
            contour_pen = QPen(QColor("#38bdf8"), 1.8)
            contour_pen.setCosmetic(True)
            painter.setPen(contour_pen)
            painter.setBrush(QBrush(QColor(56, 189, 248, 45)))
            painter.drawPath(self.painter_path)
            painter.restore()

        # 5. Размерная шкала (подписи сетки в мм по нижнему и левому краю)
        self._draw_rulers(painter, w, h, x_min, x_max, y_min, y_max, major_step)

        # Подпись шага сетки в правом верхнем углу
        font = QFont("Consolas", 9)
        painter.setFont(font)
        painter.setPen(QColor("#94a3b8"))
        step_str = f"{major_step:g}"
        painter.drawText(
            QRectF(w - 220, 10, 208, 22),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"Сетка: {step_str} мм  |  Ø {self.diameter:g} мм",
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
        ruler_w = 46

        painter.fillRect(0, h - ruler_h, w, ruler_h, QColor(15, 20, 27, 220))
        painter.fillRect(0, 0, ruler_w, h - ruler_h, QColor(15, 20, 27, 220))

        painter.setPen(QPen(QColor("#2c384a"), 1.0))
        painter.drawLine(ruler_w, 0, ruler_w, h - ruler_h)
        painter.drawLine(ruler_w, h - ruler_h, w, h - ruler_h)

        font = QFont("Consolas", 8)
        painter.setFont(font)
        painter.setPen(QColor("#94a3b8"))

        # Шкала X (снизу)
        x = math.floor(x_min / major_step) * major_step
        while x <= x_max:
            sx = self.world_to_screen(x, 0).x()
            if sx > ruler_w + 12 and sx < w - 12:
                val = 0.0 if abs(x) < 1e-6 else x
                painter.drawLine(QLineF(sx, h - ruler_h, sx, h - ruler_h + 4))
                painter.drawText(
                    QRectF(sx - 28, h - ruler_h + 4, 56, ruler_h - 4),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                    f"{val:g}",
                )
            x += major_step

        # Шкала Y (слева)
        y = math.floor(y_min / major_step) * major_step
        while y <= y_max:
            sy = self.world_to_screen(0, y).y()
            if sy > 12 and sy < h - ruler_h - 12:
                val = 0.0 if abs(y) < 1e-6 else y
                painter.drawLine(QLineF(ruler_w - 4, sy, ruler_w, sy))
                painter.drawText(
                    QRectF(2, sy - 8, ruler_w - 8, 16),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    f"{val:g}",
                )
            y += major_step

        # Единицы измерения в углу
        painter.setPen(QColor("#64748b"))
        painter.drawText(
            QRectF(0, h - ruler_h, ruler_w, ruler_h),
            Qt.AlignmentFlag.AlignCenter,
            "мм",
        )


# =============================================================================
# Главное окно приложения
# =============================================================================

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Генератор снежинок DXF (3D CAD)")
        self.resize(980, 680)

        self.current_polygon: Optional[Polygon] = None
        self._init_ui()
        self._apply_dark_style()
        self.on_generate(new_seed=False, auto_fit=True)

    def _init_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        # --- Левая панель управления ---
        panel = QWidget()
        panel.setFixedWidth(285)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(10)

        # Группа параметров размеров
        grp_params = QGroupBox("Размеры и геометрия")
        form = QFormLayout(grp_params)
        form.setSpacing(8)

        self.spin_diameter = QDoubleSpinBox()
        self.spin_diameter.setRange(15.0, 500.0)
        self.spin_diameter.setValue(100.0)
        self.spin_diameter.setSingleStep(5.0)
        self.spin_diameter.setSuffix(" мм")
        self.spin_diameter.valueChanged.connect(lambda: self.on_generate(new_seed=False, auto_fit=True))

        self.spin_width = QDoubleSpinBox()
        self.spin_width.setRange(0.8, 25.0)
        self.spin_width.setValue(3.2)
        self.spin_width.setSingleStep(0.2)
        self.spin_width.setSuffix(" мм")
        self.spin_width.valueChanged.connect(lambda: self.on_generate(new_seed=False))

        self.spin_complexity = QSpinBox()
        self.spin_complexity.setRange(2, 7)
        self.spin_complexity.setValue(4)
        self.spin_complexity.valueChanged.connect(lambda: self.on_generate(new_seed=False))

        self.spin_seed = QSpinBox()
        self.spin_seed.setRange(1, 999999)
        self.spin_seed.setValue(random.randint(1000, 99999))
        self.spin_seed.valueChanged.connect(lambda: self.on_generate(new_seed=False))

        self.chk_hole = QCheckBox("Отверстие для подвеса")
        self.chk_hole.setChecked(False)
        self.chk_hole.toggled.connect(self._on_hole_toggled)

        self.spin_hole_d = QDoubleSpinBox()
        self.spin_hole_d.setRange(1.2, 15.0)
        self.spin_hole_d.setValue(3.0)
        self.spin_hole_d.setSingleStep(0.5)
        self.spin_hole_d.setSuffix(" мм")
        self.spin_hole_d.setEnabled(False)
        self.spin_hole_d.valueChanged.connect(lambda: self.on_generate(new_seed=False))

        form.addRow("Диаметр (Ø):", self.spin_diameter)
        form.addRow("Толщина лучей:", self.spin_width)
        form.addRow("Сложность (ветки):", self.spin_complexity)
        form.addRow("Зерно (Seed):", self.spin_seed)
        form.addRow(self.chk_hole)
        form.addRow("Диаметр отв.:", self.spin_hole_d)

        panel_layout.addWidget(grp_params)

        # Кнопки управления
        self.btn_generate = QPushButton("Генерировать")
        self.btn_generate.setObjectName("primaryBtn")
        self.btn_generate.setMinimumHeight(38)
        self.btn_generate.clicked.connect(lambda: self.on_generate(new_seed=True))

        self.btn_save = QPushButton("Сохранить в DXF...")
        self.btn_save.setObjectName("saveBtn")
        self.btn_save.setMinimumHeight(38)
        self.btn_save.clicked.connect(self.on_save_dxf)

        self.btn_fit = QPushButton("Сбросить масштаб")
        self.btn_fit.setMinimumHeight(30)

        panel_layout.addWidget(self.btn_generate)
        panel_layout.addWidget(self.btn_save)
        panel_layout.addWidget(self.btn_fit)

        # Информационная карточка CAD
        grp_info = QGroupBox("Контур (проверка для 3D)")
        info_layout = QVBoxLayout(grp_info)
        self.lbl_info = QLabel("—")
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setFont(QFont("Consolas", 9))
        info_layout.addWidget(self.lbl_info)
        panel_layout.addWidget(grp_info)

        # Подсказка по навигации
        hint = QLabel("Колесо мыши — масштаб\nЛКМ + перетаскивание — сдвиг\nДвойной клик — по центру")
        hint.setStyleSheet("color: #64748b; font-size: 11px;")
        panel_layout.addWidget(hint)
        panel_layout.addStretch()

        # --- Правая область визуализации ---
        self.canvas = SnowflakeCanvas()
        self.btn_fit.clicked.connect(self.canvas.fit_to_view)

        canvas_frame = QFrame()
        canvas_frame.setObjectName("canvasFrame")
        canvas_layout = QVBoxLayout(canvas_frame)
        canvas_layout.setContentsMargins(1, 1, 1, 1)
        canvas_layout.addWidget(self.canvas)

        main_layout.addWidget(panel)
        main_layout.addWidget(canvas_frame, stretch=1)

        # Строка состояния с координатами курсора
        status = QStatusBar()
        self.setStatusBar(status)
        self.lbl_coords = QLabel("X: 0.0 мм   Y: 0.0 мм")
        self.lbl_coords.setFont(QFont("Consolas", 9))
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
                font-size: 13px;
            }
            QGroupBox {
                border: 1px solid #2b3442;
                border-radius: 6px;
                margin-top: 10px;
                padding-top: 10px;
                font-weight: bold;
                color: #94a3b8;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
            }
            QDoubleSpinBox, QSpinBox {
                background-color: #0d1117;
                border: 1px solid #303a49;
                border-radius: 4px;
                padding: 4px 6px;
                color: #f8fafc;
            }
            QDoubleSpinBox:focus, QSpinBox:focus {
                border-color: #38bdf8;
            }
            QPushButton {
                background-color: #212834;
                border: 1px solid #334155;
                border-radius: 5px;
                padding: 6px 12px;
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
            """
        )

    def _on_hole_toggled(self, checked: bool) -> None:
        self.spin_hole_d.setEnabled(checked)
        self.on_generate(new_seed=False)

    def on_generate(self, new_seed: bool = True, auto_fit: bool = False) -> None:
        if new_seed:
            self.spin_seed.blockSignals(True)
            self.spin_seed.setValue(random.randint(1, 999999))
            self.spin_seed.blockSignals(False)

        diameter = self.spin_diameter.value()
        width = self.spin_width.value()
        complexity = self.spin_complexity.value()
        seed = self.spin_seed.value()
        add_hole = self.chk_hole.isChecked()
        hole_d = self.spin_hole_d.value()

        poly = generate_snowflake(
            diameter=diameter,
            beam_width=width,
            complexity=complexity,
            seed=seed,
            add_hole=add_hole,
            hole_diameter=hole_d,
        )
        self.current_polygon = poly
        self.canvas.set_geometry(poly, diameter, auto_fit=auto_fit)
        self._update_info(poly)

    def _update_info(self, poly: Polygon) -> None:
        minx, miny, maxx, maxy = poly.bounds
        w_mm = maxx - minx
        h_mm = maxy - miny
        holes = len(poly.interiors)
        verts = (len(poly.exterior.coords) - 1) + sum(
            len(r.coords) - 1 for r in poly.interiors
        )
        status = "OK (замкнут)" if poly.is_valid and poly.is_simple else "Требует проверки"
        self.lbl_info.setText(
            f"Габариты: {w_mm:.2f} × {h_mm:.2f} мм\n"
            f"Площадь:  {poly.area:.1f} мм²\n"
            f"Вырезов:  {holes}\n"
            f"Вершин:   {verts}\n"
            f"Статус:   {status}"
        )

    def on_save_dxf(self) -> None:
        if self.current_polygon is None:
            return

        default_name = (
            f"snowflake_D{int(round(self.spin_diameter.value()))}"
            f"_seed{self.spin_seed.value()}.dxf"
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
            export_to_dxf(self.current_polygon, filepath)
            self.statusBar().showMessage(f"Сохранено: {filepath}", 5000)
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка сохранения", f"Не удалось сохранить DXF:\n{exc}")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())