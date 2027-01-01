"""Desktop view for the V3 simulation. Run with python mercantilism_gui.py."""

from collections import deque
from math import ceil

try:
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
    from PyQt6.QtWidgets import (
        QAbstractItemView, QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout,
        QHeaderView, QLabel, QPushButton, QSplitter, QTabWidget, QTableWidget,
        QTableWidgetItem, QVBoxLayout, QWidget,
    )
except ModuleNotFoundError as exc:
    if exc.name != "PyQt6":
        raise
    raise SystemExit("This window needs PyQt6. Install it with: python -m pip install PyQt6") from exc

from mercantilism_sim_v3 import (
    DEFAULT_LOG_DIR, Good, Simulation, Stratum, create_demo_slice,
)
from mercantilism_map import HexMap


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
QTabBar::tab { background: #223238; color: #bdccc6; padding: 7px 7px; }
QTabBar::tab:selected { background: #30484a; color: #fff; }
QHeaderView::section { background: #2d4146; color: #e4ece1; padding: 5px; border: 0; }
QTableWidget { background: #1c2b30; alternate-background-color: #233439; border: 0; }
QSplitter::handle { background: #263b40; }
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
        ceiling = max(200, ceil(max(max(stocks) for stocks in self.history) / 200) * 200)
        for fraction in (0, 0.25, 0.5, 0.75, 1):
            y = bottom - fraction * (bottom - top)
            painter.setPen(QColor("#3b5257"))
            painter.drawLine(QPointF(left, y), QPointF(right, y))
            label = f"{ceiling * fraction:,.0f}"
            painter.setPen(QColor("#bdccc6"))
            painter.drawText(QPointF(left - 9 - painter.fontMetrics().horizontalAdvance(label), y + 4), label)

        spacing = (right - left) / self.weeks
        for stock_index, color in enumerate(("#a5d5ad", "#edc78d")):
            points = [QPointF(left + index * spacing, bottom - stocks[stock_index] / ceiling * (bottom - top))
                      for index, stocks in enumerate(self.history)]
            painter.setPen(QPen(QColor(color), 2))
            painter.drawPolyline(QPolygonF(points))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(points[-1], 4, 4)

        start = self.elapsed - len(self.history) + 1
        painter.setPen(QColor("#bdccc6"))
        for offset in range(0, self.weeks + 1, self.weeks // 4):
            label = str(start + offset)
            x = left + offset * spacing - painter.fontMetrics().horizontalAdvance(label) / 2
            painter.drawText(QPointF(x, bottom + 19), label)


class SimulationWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Mercantilism · V3")
        self.resize(1280, 790)
        self.setMinimumSize(930, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)

        self.calendar = QLabel(objectName="calendar")
        self.network = QLabel(objectName="muted")
        header = QHBoxLayout()
        header.addWidget(self.calendar)
        header.addStretch()
        header.addWidget(self.network)
        layout.addLayout(header)

        controls = QHBoxLayout()
        self.levy = QCheckBox("Raise Lisbon levy")
        self.order = QCheckBox("Order 0.5 t of spices in Lisbon")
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

        content = QSplitter(Qt.Orientation.Horizontal)
        content.setChildrenCollapsible(False)
        layout.addWidget(content, 1)

        map_panel = QWidget()
        map_layout = QVBoxLayout(map_panel)
        map_layout.setContentsMargins(0, 0, 8, 0)
        self.map = HexMap()
        self.map.tile_selected.connect(self.select_tile)
        map_layout.addWidget(self.map, 1)
        map_layout.addWidget(QLabel(
            '<span style="color:#ffe7af">⬡</span> Settlement &nbsp;&nbsp;'
            '<span style="color:#ceb183">┄</span> Trade road &nbsp;&nbsp;'
            '<span style="color:#f2bb76">▸</span> Caravan', objectName="muted"))
        content.addWidget(map_panel)

        inspector = QWidget()
        inspector.setMinimumWidth(415)
        details = QVBoxLayout(inspector)
        details.setContentsMargins(8, 0, 0, 0)
        details.setSpacing(10)
        content.addWidget(inspector)
        content.setStretchFactor(0, 3)
        content.setStretchFactor(1, 2)
        content.setSizes([720, 485])

        location = QHBoxLayout()
        location_label = QLabel("Town")
        self.town = QComboBox()
        location_label.setBuddy(self.town)
        location.addWidget(location_label)
        location.addWidget(self.town, 1)
        details.addLayout(location)

        metrics = QFrame(objectName="metrics")
        metric_layout = QGridLayout(metrics)
        metric_layout.setContentsMargins(16, 8, 16, 8)
        self.metrics = []
        for index, heading in enumerate(("Private grain", "Crown grain", "Crown silver", "Production tax")):
            column = QVBoxLayout()
            column.setSpacing(1)
            column.addWidget(QLabel(heading, objectName="muted"))
            value = QLabel(objectName="metricValue")
            column.addWidget(value)
            self.metrics.append(value)
            metric_layout.addLayout(column, index // 2, index % 2)
        metric_layout.setColumnStretch(0, 1)
        metric_layout.setColumnStretch(1, 1)
        details.addWidget(metrics)

        chart_panel = QFrame(objectName="chartPanel")
        chart_layout = QVBoxLayout(chart_panel)
        chart_layout.addWidget(QLabel(
            'Grain stockpile (t) by elapsed week &nbsp;·&nbsp; '
            '<span style="color:#a5d5ad">Private</span> &nbsp; '
            '<span style="color:#edc78d">Crown</span>', objectName="muted"))
        self.chart = GrainChart(Simulation.WEEKS_PER_YEAR)
        chart_layout.addWidget(self.chart)

        tabs = QTabWidget()
        self.warehouse = self.make_table(tabs, "Stocks", ("Good", "Private", "Crown", "Price"))
        self.warehouse.horizontalHeaderItem(3).setToolTip("Private price in kg of silver per unit")
        self.warehouse.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.population = self.make_table(tabs, "Population", ("Class", "People", "Assigned", "Satisfaction", "Unrest"))
        self.population.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.workplaces = self.make_table(tabs, "Workplaces", ("Workplace", "Status", "Assigned workers"))
        self.workplaces.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.workplaces.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        tabs.addTab(chart_panel, "Grain")
        self.merchants = self.make_table(tabs, "Merchants", ("Merchant house", "Town", "Silver (kg)", "Profit (kg)"))
        self.caravans = self.make_table(tabs, "Caravans", ("ID", "Route", "Cargo", "Animals", "Sale (kg)", "Status"))
        self.caravans.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        details.addWidget(tabs, 1)

        self.harvest = QLabel(objectName="muted")
        self.harvest.setWordWrap(True)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.log_location = QLabel(objectName="muted")
        self.log_location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        details.addWidget(self.harvest)
        layout.addWidget(self.status)
        layout.addWidget(self.log_location)
        self.town.currentIndexChanged.connect(self.refresh)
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

        self.port = self.sim.tile_list[0]
        self.history = {
            tile.name: deque([self.grain_stocks(tile)], maxlen=self.sim.WEEKS_PER_YEAR + 1)
            for tile in self.sim.tile_list
        }
        self.town.blockSignals(True)
        self.town.clear()
        self.town.addItems(self.sim.tiles)
        self.town.blockSignals(False)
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
        levy = next(wp for wp in self.port.workplaces if wp.kind == "levy")
        levy.active = self.levy.isChecked()
        ordered = self.order.isChecked()
        silver_before = self.sim.silver_drained_to_east
        try:
            for week in range(weeks):
                self.sim.step_week(buy_spices_tons=0.5 if ordered and week == 0 else 0.0)
                for tile in self.sim.tile_list:
                    self.history[tile.name].append(self.grain_stocks(tile))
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
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                table.setItem(i, j, item)

    @staticmethod
    def grain_stocks(tile) -> tuple[float, float]:
        return tile.get_private(Good.GRAIN), tile.get_crown(Good.GRAIN)

    def select_tile(self, name: str) -> None:
        self.town.setCurrentText(name)

    def refresh(self) -> None:
        sim = self.sim
        tile = sim.tiles[self.town.currentText()]
        self.map.show_simulation(sim, tile.name)
        self.calendar.setText(f"Iberia  ·  {sim.year}, week {sim.week}  ·  {sim.season.value}")
        self.network.setText(f"Caravans  {len(sim.caravans)} traveling / {sim.caravans_completed} delivered"
                             f"   ·   Silver sent east  {sim.silver_drained_to_east:,.1f} kg")
        values = (
            f"{tile.get_private(Good.GRAIN):,.1f} t",
            f"{tile.get_crown(Good.GRAIN):,.1f} t",
            f"{tile.get_crown(Good.SILVER):,.1f} kg",
            f"{tile.tax_rate * tile.tax_efficiency:.1%} collected",
        )
        for label, value in zip(self.metrics, values):
            label.setText(value)
        self.chart.set_history(self.history[tile.name], sim.tick_count // sim.TICKS_PER_WEEK)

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
        self.fill_table(self.warehouse, [
            (good.value, f"{tile.get_private(good):,.2f}", f"{tile.get_crown(good):,.2f}",
             "—" if good == Good.SILVER else f"{tile.local_price(good):.2f}")
            for good in Good
        ])
        self.fill_table(self.merchants, [
            (wp.name, town.name, f"{wp.silver_treasury:,.2f}", f"{wp.total_profit:,.2f}")
            for town in sim.tile_list for wp in town.workplaces if wp.kind == "merchant"
        ])
        self.fill_table(self.caravans, [
            (str(caravan.id), f"{caravan.source.name.split(' (')[0]} → {caravan.dest.name.split(' (')[0]}",
             f"{caravan.quantity:.1f} {caravan.good.unit} {caravan.good.name.lower()}",
             str(caravan.draft_animals_used), f"{caravan.buyer_silver:,.2f}",
             f"{caravan.ticks_remaining / sim.TICKS_PER_WEEK:g} wk to arrival" if caravan.ticks_remaining else "Delivered")
            for caravan in (*sim.caravans, *reversed(sim.recent_deliveries))
        ])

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
