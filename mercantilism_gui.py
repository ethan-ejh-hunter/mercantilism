"""Desktop view for the Lisbon simulation. Run with python mercantilism_gui.py."""

from collections import deque
from math import ceil

try:
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
    from PyQt6.QtWidgets import (
        QAbstractItemView, QApplication, QCheckBox, QFrame, QHBoxLayout,
        QHeaderView, QLabel, QPushButton, QTabWidget, QTableWidget,
        QTableWidgetItem, QVBoxLayout, QWidget,
    )
except ModuleNotFoundError as exc:
    if exc.name != "PyQt6":
        raise
    raise SystemExit("This window needs PyQt6. Install it with: python -m pip install PyQt6") from exc

from mercantilism_sim_v2 import (
    ANNUAL_CONSUMPTION_PER_POP, DEFAULT_LOG_DIR, Good, Simulation, Stratum, create_demo_slice,
)


STYLESHEET = """
QWidget { background: #172327; color: #eef0e7; font-size: 14px; }
QLabel#calendar { font-size: 25px; font-weight: bold; }
QLabel#muted { color: #bdccc6; }
QFrame#metrics, QFrame#chartPanel { background: #203136; border-radius: 8px; }
QFrame#metrics QLabel, QFrame#chartPanel QLabel, GrainChart { background: transparent; }
QLabel#metricValue { font-size: 20px; font-weight: bold; }
QPushButton { background: #2d4247; border: 1px solid #526a6c; border-radius: 5px; padding: 6px 12px; }
QPushButton#primary { background: #a5d5ad; color: #172b20; font-weight: bold; }
QPushButton:hover, QPushButton#primary:hover { border-color: #eef0e7; }
QPushButton:focus, QCheckBox:focus { outline: none; border: 1px solid #a5d5ad; }
QTabBar::tab { background: #223238; color: #bdccc6; padding: 7px 14px; }
QTabBar::tab:selected { background: #30484a; color: #fff; }
QHeaderView::section { background: #2d4146; color: #e4ece1; padding: 5px; border: 0; }
QTableWidget { background: #1c2b30; alternate-background-color: #233439; border: 0; }
"""


class GrainChart(QWidget):
    def __init__(self, weeks: int) -> None:
        super().__init__()
        self.weeks = weeks
        self.history = []
        self.elapsed = 0
        self.setMinimumHeight(160)

    def set_history(self, history, elapsed: int) -> None:
        self.history = list(history)
        self.elapsed = elapsed
        self.update()

    def paintEvent(self, _event) -> None:
        if not self.history:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, right, top, bottom = 56, self.width() - 26, 14, self.height() - 26
        ceiling = max(200, ceil(max(self.history) / 200) * 200)
        for fraction in (0, 0.25, 0.5, 0.75, 1):
            y = bottom - fraction * (bottom - top)
            painter.setPen(QColor("#3b5257"))
            painter.drawLine(QPointF(left, y), QPointF(right, y))
            label = f"{ceiling * fraction:,.0f}"
            painter.setPen(QColor("#bdccc6"))
            painter.drawText(QPointF(left - 9 - painter.fontMetrics().horizontalAdvance(label), y + 4), label)

        spacing = (right - left) / self.weeks
        points = [
            QPointF(left + index * spacing, bottom - stock / ceiling * (bottom - top))
            for index, stock in enumerate(self.history)
        ]
        if len(points) > 1:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#2d514b"))
            painter.drawPolygon(QPolygonF([QPointF(left, bottom), *points, QPointF(points[-1].x(), bottom)]))
            painter.setPen(QPen(QColor("#a5d5ad"), 2))
            painter.drawPolyline(QPolygonF(points))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#a5d5ad"))
        painter.drawEllipse(points[-1], 4, 4)

        start = self.elapsed - len(points) + 1
        painter.setPen(QColor("#bdccc6"))
        for offset in range(0, self.weeks + 1, self.weeks // 4):
            label = str(start + offset)
            x = left + offset * spacing - painter.fontMetrics().horizontalAdvance(label) / 2
            painter.drawText(QPointF(x, bottom + 19), label)


class SimulationWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Mercantilism · Lisbon")
        self.resize(950, 750)
        self.setMinimumSize(730, 650)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)

        self.calendar = QLabel(objectName="calendar")
        layout.addWidget(self.calendar)

        controls = QHBoxLayout()
        self.levy = QCheckBox("Raise levy")
        self.order = QCheckBox("Order 0.5 t of spices")
        self.step_buttons = []
        for text, weeks in (("Step 1 week", 1), ("Step 13 weeks", 13)):
            button = QPushButton(text)
            if weeks == 1:
                button.setObjectName("primary")
            button.clicked.connect(lambda _checked, count=weeks: self.advance(count))
            controls.addWidget(button)
            self.step_buttons.append(button)
        controls.addWidget(self.levy)
        controls.addWidget(self.order)
        controls.addStretch()
        reset = QPushButton("Reset")
        reset.clicked.connect(self.reset)
        controls.addWidget(reset)
        layout.addLayout(controls)

        metrics = QFrame(objectName="metrics")
        metric_layout = QHBoxLayout(metrics)
        metric_layout.setContentsMargins(16, 8, 16, 8)
        self.metrics = []
        for heading in ("Grain", "Silver", "Spices", "Silver sent east"):
            column = QVBoxLayout()
            column.setSpacing(1)
            column.addWidget(QLabel(heading, objectName="muted"))
            value = QLabel(objectName="metricValue")
            column.addWidget(value)
            self.metrics.append(value)
            metric_layout.addLayout(column, 1)
        layout.addWidget(metrics)

        chart_panel = QFrame(objectName="chartPanel")
        chart_layout = QVBoxLayout(chart_panel)
        chart_layout.addWidget(QLabel("Grain stockpile (t) by elapsed week", objectName="muted"))
        self.chart = GrainChart(Simulation.WEEKS_PER_YEAR)
        chart_layout.addWidget(self.chart)
        layout.addWidget(chart_panel, 1)

        tabs = QTabWidget()
        self.population = self.make_table(tabs, "Population", ("Class", "People", "Assigned", "Satisfaction", "Unrest"))
        self.workplaces = self.make_table(tabs, "Workplaces", ("Workplace", "Status", "Workers assigned by class"))
        self.warehouse = self.make_table(tabs, "Stockpile", ("Good", "Quantity", "Local price (kg silver per t)"))
        layout.addWidget(tabs, 1)

        self.harvest = QLabel(objectName="muted")
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.log_location = QLabel(objectName="muted")
        self.log_location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.harvest)
        layout.addWidget(self.status)
        layout.addWidget(self.log_location)
        self.reset()

    @staticmethod
    def make_table(tabs: QTabWidget, name: str, headings: tuple[str, ...]) -> QTableWidget:
        table = QTableWidget(0, len(headings))
        table.setHorizontalHeaderLabels(headings)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tabs.addTab(table, name)
        return table

    def reset(self) -> None:
        try:
            self.sim = create_demo_slice(log_dir=DEFAULT_LOG_DIR)
        except OSError as exc:
            self.show_log_error(exc)
            return

        self.tile = self.sim.tiles[0]
        self.history = deque([self.tile.get_stock(Good.GRAIN)], maxlen=self.sim.WEEKS_PER_YEAR + 1)
        self.levy.setChecked(False)
        self.order.setChecked(False)
        for button in self.step_buttons:
            button.setEnabled(True)
        self.refresh()
        self.status.setText(f"A 0.5 t spice order costs {0.5 * self.sim.SPICE_IMPORT_PRICE:.2f} kg silver.")
        self.log_location.setText(f"Log  {DEFAULT_LOG_DIR / self.sim.log_path.name}")
        self.log_location.setToolTip(str(self.sim.log_path))

    def show_log_error(self, error: OSError) -> None:
        for button in self.step_buttons:
            button.setEnabled(False)
        self.status.setText(f"Could not write the run log. {error}. Reset to start a new run.")

    def advance(self, weeks: int) -> None:
        levy = next(wp for wp in self.tile.workplaces if wp.kind == "levy")
        levy.active = self.levy.isChecked()
        ordered = self.order.isChecked()
        silver_before = self.sim.silver_drained_to_east
        try:
            for week in range(weeks):
                self.sim.step_week(buy_spices_tons=0.5 if ordered and week == 0 else 0.0)
                self.history.append(self.tile.get_stock(Good.GRAIN))
        except OSError as exc:
            self.show_log_error(exc)
            return
        self.order.setChecked(False)
        self.refresh()

        paid = self.sim.silver_drained_to_east - silver_before
        if ordered and paid:
            message = f"Imported 0.5 t of spices for {paid:.2f} kg silver."
        elif ordered:
            message = "Spice order declined. Lisbon has too little silver."
        else:
            message = "Advanced one week." if weeks == 1 else f"Advanced {weeks} weeks."
        self.status.setText(message)

    @staticmethod
    def fill_table(table: QTableWidget, rows: list[tuple[str, ...]]) -> None:
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                table.setItem(i, j, QTableWidgetItem(value))

    def refresh(self) -> None:
        sim, tile = self.sim, self.tile
        self.calendar.setText(f"Lisbon  ·  {sim.year}, week {sim.week}  ·  {sim.season.value}")
        values = (
            f"{tile.get_stock(Good.GRAIN):,.1f} t",
            f"{tile.get_stock(Good.SILVER):,.1f} kg",
            f"{tile.get_stock(Good.SPICES):,.2f} t",
            f"{sim.silver_drained_to_east:,.1f} kg",
        )
        for label, value in zip(self.metrics, values):
            label.setText(value)
        self.chart.set_history(self.history, sim.tick_count // sim.TICKS_PER_WEEK)

        self.fill_table(self.population, [
            (stratum.value, f"{pop.count:,}",
             f"{sum(wp.assigned_workers.get(stratum, 0) for wp in tile.workplaces):,}",
             f"{pop.satisfaction:.0%}", f"{pop.unrest:.0%}")
            for stratum, pop in tile.pops.items()
        ])
        self.fill_table(self.workplaces, [
            (wp.name, "Active" if wp.active else "Idle",
             ", ".join(f"{wp.assigned_workers[stratum]:,} {stratum.value.lower()}"
                       for stratum in Stratum if wp.assigned_workers.get(stratum)) or "—")
            for wp in tile.workplaces
        ])
        stock_rows = []
        for good in Good:
            demand = sum(pop.count * ANNUAL_CONSUMPTION_PER_POP[stratum].get(good, 0.0)
                         for stratum, pop in tile.pops.items()) / sim.WEEKS_PER_YEAR
            price = "—" if good == Good.SILVER else f"{tile.local_price(good, demand):.2f}"
            stock_rows.append((good.value, f"{tile.get_stock(good):,.2f}", price))
        self.fill_table(self.warehouse, stock_rows)

        self.harvest.setText(
            f"Crop in fields  {tile.pending_harvest_grain:,.1f} t    ·    "
            f"This year  {tile.harvested_this_year:,.1f} t gathered / {tile.harvest_lost_this_year:,.1f} t lost\n"
            f"Last harvest  {tile.last_harvest_grain:,.1f} t gathered / {tile.last_harvest_lost_grain:,.1f} t lost"
        )


def main() -> int:
    app = QApplication([])
    app.setStyleSheet(STYLESHEET)
    window = SimulationWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
