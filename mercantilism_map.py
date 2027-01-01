"""Hex map for the two settlements in the V3 demo."""

from math import cos, pi, sin, sqrt

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

from mercantilism_sim_v3 import Good, Simulation


# Rows are staggered to the east on odd rows. L and I are the two V3 economies.
TERRAIN_ROWS = (
    "~~~chf^ff",
    "~~cfhh^^h",
    "~~~cfppfh",
    "~~chppIpf",
    "~~~Lppfhh",
    "~~~cpffh^",
    "~~~~ccphh",
)
TERRAIN = {
    "~": ("Atlantic", "#20414d", "#2e5762"),
    "c": ("Coast", "#77764e", "#a29a65"),
    "p": ("Plains", "#626d40", "#8a9158"),
    "f": ("Forest", "#395747", "#577761"),
    "h": ("Hills", "#65674e", "#8a8866"),
    "^": ("Mountains", "#575d55", "#8c8e7c"),
    "L": ("Port", "#6f7850", "#7f8d57"),
    "I": ("Farmland", "#727145", "#9b9258"),
}
SETTLEMENTS = {"L": "Lisbon (Port & Capital)", "I": "Interior Plains (Farmstead)"}
LISBON_ROAD = ((3, 4), (4, 4), (4, 3), (5, 3), (6, 3))


class HexMap(QWidget):
    tile_selected = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self.sim: Simulation | None = None
        self.selected = ""
        self.hovered = ""
        self.setMinimumSize(370, 360)
        self.setMouseTracking(True)
        self.setAccessibleName("Iberia hex map")
        self.setAccessibleDescription("Select Lisbon or Interior Plains. The town menu also selects a tile.")
        self.cells = {(col, row): code for row, line in enumerate(TERRAIN_ROWS) for col, code in enumerate(line)}
        self.locations = {SETTLEMENTS[code]: coord for coord, code in self.cells.items() if code in SETTLEMENTS}

    def show_simulation(self, sim: Simulation, selected: str) -> None:
        self.sim = sim
        self.selected = selected
        self.update()

    @staticmethod
    def axial(col: int, row: int) -> tuple[int, int]:
        return col - row // 2, row

    def geometry_for_map(self) -> tuple[float, dict[tuple[int, int], QPointF]]:
        unit_centers = {}
        for coord in self.cells:
            q, r = self.axial(*coord)
            unit_centers[coord] = QPointF(sqrt(3) * (q + r / 2), 1.5 * r)
        left = min(p.x() for p in unit_centers.values()) - sqrt(3) / 2
        right = max(p.x() for p in unit_centers.values()) + sqrt(3) / 2
        top = min(p.y() for p in unit_centers.values()) - 1
        bottom = max(p.y() for p in unit_centers.values()) + 1
        radius = min((self.width() - 24) / (right - left), (self.height() - 34) / (bottom - top))
        origin = QPointF((self.width() - radius * (right + left)) / 2,
                         (self.height() - radius * (bottom + top)) / 2)
        return radius, {coord: origin + point * radius for coord, point in unit_centers.items()}

    @staticmethod
    def hexagon(center: QPointF, radius: float) -> QPolygonF:
        return QPolygonF([center + QPointF(cos(angle), sin(angle)) * radius
                          for angle in (pi * (index / 3 - 0.5) for index in range(6))])

    def road_paths(self, centers: dict[tuple[int, int], QPointF]) -> dict[tuple[str, str], QPainterPath]:
        paths = {}
        if self.sim is None:
            return paths
        for route in self.sim.routes:
            start, end = self.locations.get(route.source), self.locations.get(route.dest)
            if start is None or end is None:
                continue
            if (start, end) == (LISBON_ROAD[0], LISBON_ROAD[-1]):
                coords = LISBON_ROAD
            elif (end, start) == (LISBON_ROAD[0], LISBON_ROAD[-1]):
                coords = LISBON_ROAD[::-1]
            else:
                coords = (start, end)
            path = QPainterPath(centers[start])
            for coord in coords[1:]:
                path.lineTo(centers[coord])
            paths[route.source, route.dest] = path
        return paths

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#172d35"))
        radius, centers = self.geometry_for_map()
        for coord, code in self.cells.items():
            _, fill, accent = TERRAIN[code]
            center = centers[coord]
            painter.setBrush(QColor(fill))
            painter.setPen(QPen(QColor("#385764" if code == "~" else "#313e34"), 1))
            painter.drawPolygon(self.hexagon(center, radius))
            self.draw_terrain(painter, center, radius, code, accent)

        roads = self.road_paths(centers)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for (source, dest), path in roads.items():
            if source > dest and (dest, source) in roads:
                continue
            painter.setPen(QPen(QColor("#39352a"), 5, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(path)
            painter.setPen(QPen(QColor("#ceb183"), 2, Qt.PenStyle.DashLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(path)

        if self.sim is None:
            return
        for name, coord in self.locations.items():
            if name in self.sim.tiles:
                self.draw_settlement(painter, centers[coord], radius, name, self.cells[coord])

        duration = {(route.source, route.dest): route.travel_ticks for route in self.sim.routes}
        for caravan in self.sim.caravans:
            key = (caravan.source.name, caravan.dest.name)
            if key not in roads or not duration[key]:
                continue
            path = roads[key]
            progress = 1 - caravan.ticks_remaining / duration[key]
            percent = path.percentAtLength(path.length() * (0.18 + 0.64 * progress))
            painter.save()
            painter.translate(path.pointAtPercent(percent))
            painter.rotate(-path.angleAtPercent(percent))
            painter.translate(0, 5)
            painter.setPen(QPen(QColor("#302721"), 1.5))
            painter.setBrush(QColor("#f2bb76"))
            painter.drawPolygon(QPolygonF([QPointF(-6, -5), QPointF(2, -5), QPointF(8, 0),
                                           QPointF(2, 5), QPointF(-6, 5)]))
            painter.restore()

    @staticmethod
    def draw_terrain(painter: QPainter, center: QPointF, radius: float, code: str, color: str) -> None:
        if code in SETTLEMENTS:
            return
        painter.save()
        painter.translate(center)
        painter.scale(radius, radius)
        pen = QPen(QColor(color))
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if code in ("~", "c"):
            painter.drawArc(QRectF(-0.38, -0.16, 0.43, 0.18), 180 * 16, 180 * 16)
            painter.drawArc(QRectF(0.02, -0.16, 0.43, 0.18), 180 * 16, 180 * 16)
            painter.drawArc(QRectF(-0.22, 0.04, 0.43, 0.18), 180 * 16, 180 * 16)
        elif code == "f":
            painter.setBrush(QColor(color))
            for x, y in ((-0.28, 0.02), (0.05, -0.13), (0.30, 0.08)):
                painter.drawPolygon(QPolygonF([QPointF(x, y - 0.23), QPointF(x + 0.13, y + 0.17),
                                               QPointF(x - 0.13, y + 0.17)]))
        elif code == "p":
            for y in (-0.16, 0.01, 0.18):
                painter.drawLine(QPointF(-0.35, y + 0.10), QPointF(0.35, y - 0.10))
        else:
            peak = 0.47 if code == "^" else 0.23
            painter.drawPolyline(QPolygonF([QPointF(-0.50, 0.20), QPointF(-0.20, -0.13),
                                             QPointF(-0.04, 0.03), QPointF(0.22, -peak), QPointF(0.52, 0.20)]))
        painter.restore()

    def draw_settlement(self, painter: QPainter, center: QPointF, radius: float, name: str, code: str) -> None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        color = "#ffe7af" if name == self.selected else "#f0cb85" if name == self.hovered else "#c7ae79"
        painter.setPen(QPen(QColor(color), 3 if name == self.selected else 1.8))
        painter.drawPolygon(self.hexagon(center, radius - 2))

        marker = center - QPointF(0, 5)
        painter.setPen(QPen(QColor("#26362d"), 1.5))
        painter.setBrush(QColor("#f0ce8d"))
        if code == "L":
            painter.drawRect(QRectF(marker.x() - 8, marker.y() - 10, 16, 17))
            for x in (-8, -2, 4):
                painter.drawRect(QRectF(marker.x() + x, marker.y() - 14, 4, 5))
        else:
            painter.drawPolygon(QPolygonF([marker + QPointF(-10, 7), marker + QPointF(-10, -3),
                                           marker + QPointF(0, -12), marker + QPointF(10, -3),
                                           marker + QPointF(10, 7)]))

        label, title, font = self.settlement_label(center, radius, name)
        painter.setFont(font)
        painter.setBrush(QColor("#25362e"))
        painter.setPen(QPen(QColor(color), 1))
        painter.drawRoundedRect(label, 4, 4)
        painter.setPen(QColor("#f7edce"))
        painter.drawText(label, Qt.AlignmentFlag.AlignCenter, title)

    def settlement_label(self, center: QPointF, radius: float, name: str) -> tuple[QRectF, str, QFont]:
        title = name.partition(" (")[0]
        font = QFont(self.font())
        font.setPixelSize(14)
        font.setBold(True)
        width = QFontMetrics(font).horizontalAdvance(title) + 16
        label = QRectF(center.x() - width / 2, center.y() + radius * 0.41, width, 22)
        return label, title, font

    def tile_at(self, position: QPointF) -> tuple[tuple[int, int], str] | None:
        radius, centers = self.geometry_for_map()
        if self.sim is not None:
            for name, coord in self.locations.items():
                if name in self.sim.tiles and self.settlement_label(centers[coord], radius, name)[0].contains(position):
                    return coord, self.cells[coord]
        for coord, center in centers.items():
            if self.hexagon(center, radius).containsPoint(position, Qt.FillRule.OddEvenFill):
                return coord, self.cells[coord]
        return None

    def mouseMoveEvent(self, event) -> None:
        hit = self.tile_at(event.position())
        name = SETTLEMENTS.get(hit[1], "") if hit else ""
        self.setCursor(Qt.CursorShape.PointingHandCursor if name else Qt.CursorShape.ArrowCursor)
        if name != self.hovered:
            self.hovered = name
            self.update()
        if hit:
            coord, code = hit
            q, r = self.axial(*coord)
            label = TERRAIN[code][0]
            if self.sim is not None and name in self.sim.tiles:
                tile = self.sim.tiles[name]
                label = f"{name}\nPrivate grain {tile.get_private(Good.GRAIN):,.1f} t · Crown grain {tile.get_crown(Good.GRAIN):,.1f} t"
            self.setToolTip(f"{label}\nHex ({q}, {r})")
        else:
            self.setToolTip("")

    def leaveEvent(self, _event) -> None:
        self.hovered = ""
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.sim is not None:
            hit = self.tile_at(event.position())
            name = SETTLEMENTS.get(hit[1]) if hit else None
            if name in self.sim.tiles:
                self.tile_selected.emit(name)
