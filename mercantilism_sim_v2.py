"""
Early Modern Logistics & Mercantilism Simulation Prototype (v0.2)
----------------------------------------------------------------
Updates in v0.2:
- 3-tier Land Quality array inside each Tile: Prime (1.2x), Standard (1.0x),
  and Marginal (0.55x) with fixed plot capacities. Labor fills best-first
  (Prime -> Standard -> Marginal), naturally creating diminishing returns
  (Malthusian pressure) as population grows.
- Household Subsistence & Cottage Industry drip on farms: steady year-round
  output of minor food (garden crops/hunting/fishing), homespun cloth, and
  basic timber/furniture equivalent alongside the major seasonal harvest spike.

Run this file for the terminal demo or run mercantilism_gui.py for the desktop view.
Both write a JSON Lines file to simulation_logs/ in the working directory. Each
run starts with units and opening balances, followed by one record per half week.
Signed stockpile deltas sum to the change in inventory. Planting and field losses
track potential grain in the fields and have zero stockpile delta.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Dict, List


DEFAULT_LOG_DIR = Path("simulation_logs")


# ---------------------------------------------------------------------------
# 1. Core Enums: Goods, Pop Strata, Seasons, Land Tiers
# ---------------------------------------------------------------------------

class Good(Enum):
    # Basic / Bulk
    GRAIN = "Grain (t)"
    SALT = "Salt (t)"
    PRESERVED_FOOD = "Preserved Food (t)"
    TIMBER = "Timber (t)"
    WOOL = "Wool (t)"
    IRON = "Iron (t)"
    HOMESPUN = "Homespun Cloth (t)"

    # Manufactured
    BROADCLOTH = "Broadcloth (t)"
    TOOLS = "Tools (t)"
    ARMS = "Arms (t)"

    # Luxury & Bullion
    SPICES = "Spices (t)"
    SILVER = "Silver (kg)"


class Stratum(Enum):
    PEASANT = "Peasantry"
    ARTISAN = "Artisans/Soldiers"
    BURGHER = "Burghers"
    NOBILITY = "Nobility"


class Season(Enum):
    WINTER = "Winter"   # Low farm demand
    SPRING = "Spring"   # Planting
    SUMMER = "Summer"   # Tending
    AUTUMN = "Autumn"   # Harvest


SEASON_FARM_LABOR_WEIGHT = {
    Season.WINTER: 0.15,
    Season.SPRING: 0.80,
    Season.SUMMER: 0.45,
    Season.AUTUMN: 1.00,
}

# Base prices in kg of Silver per unit (metric ton, except Silver itself)
BASE_PRICES: Dict[Good, float] = {
    Good.GRAIN: 1.2,
    Good.SALT: 2.0,
    Good.PRESERVED_FOOD: 2.8,
    Good.TIMBER: 1.5,
    Good.WOOL: 4.0,
    Good.IRON: 6.0,
    Good.HOMESPUN: 5.0,
    Good.BROADCLOTH: 18.0,
    Good.TOOLS: 14.0,
    Good.ARMS: 22.0,
    Good.SPICES: 65.0,
    Good.SILVER: 1.0,
}

# Spoilage rate per semi-weekly tick (~104 ticks/year)
SPOILAGE_RATE: Dict[Good, float] = {
    Good.GRAIN: 0.0025,          # ~23% annual loss without preservation/good storage
    Good.PRESERVED_FOOD: 0.0004, # ~4% annual loss
}


# ---------------------------------------------------------------------------
# 2. Land Tiers (Fixed 3-tier array per tile for best-first cultivation)
# ---------------------------------------------------------------------------

@dataclass
class LandTier:
    name: str
    capacity_workers: int  # Max peasants that can work this tier at full intensity
    yield_multiplier: float


# ---------------------------------------------------------------------------
# 3. Pop Groups (Fixed 4 buckets per tile for cache-friendly Rust parity)
# ---------------------------------------------------------------------------

@dataclass
class PopGroup:
    stratum: Stratum
    count: int
    satisfaction: float = 1.0  # 0.0 (starving/unrest) to 1.0 (fully supplied)
    unrest: float = 0.0        # 0.0 to 1.0


ANNUAL_CONSUMPTION_PER_POP: Dict[Stratum, Dict[Good, float]] = {
    Stratum.PEASANT: {
        Good.GRAIN: 0.22,       # ~220 kg grain-equivalent/person/year
        Good.SALT: 0.004,
        Good.HOMESPUN: 0.005,
    },
    Stratum.ARTISAN: {
        Good.GRAIN: 0.24,
        Good.SALT: 0.006,
        Good.HOMESPUN: 0.004,
        Good.BROADCLOTH: 0.002,
        Good.TOOLS: 0.001,
    },
    Stratum.BURGHER: {
        Good.GRAIN: 0.26,
        Good.SALT: 0.008,
        Good.BROADCLOTH: 0.012,
        Good.SPICES: 0.002,
    },
    Stratum.NOBILITY: {
        Good.GRAIN: 0.30,
        Good.SALT: 0.012,
        Good.BROADCLOTH: 0.030,
        Good.SPICES: 0.012,
    },
}


# ---------------------------------------------------------------------------
# 4. Workplaces (Generalized Buildings: Farms, Guilds, Admin, Levies, etc.)
# ---------------------------------------------------------------------------

@dataclass
class Workplace:
    name: str
    kind: str  # "farm", "extraction", "guild", "admin", "levy"
    labor_requirements: Dict[Stratum, int]       # Max workers needed
    inputs_per_tick: Dict[Good, float] = field(default_factory=dict)
    outputs_per_tick: Dict[Good, float] = field(default_factory=dict)
    # Small steady year-round household output for farms (scaled by assigned labor)
    subsistence_outputs_per_1000_workers: Dict[Good, float] = field(default_factory=dict)
    efficiency: float = 1.0                      # Modified by tools, tech, etc.
    active: bool = True
    assigned_workers: Dict[Stratum, int] = field(default_factory=dict)
    planted_grain: float = 0.0                   # Tonnes set by spring planting


# ---------------------------------------------------------------------------
# 5. Tile & Stockpile Model
# ---------------------------------------------------------------------------

@dataclass
class Tile:
    name: str
    land_tiers: List[LandTier]  # Ordered best-first: Prime -> Standard -> Marginal
    stockpile: Dict[Good, float] = field(default_factory=dict)
    target_weeks_supply: float = 12.0
    pops: Dict[Stratum, PopGroup] = field(default_factory=dict)
    workplaces: List[Workplace] = field(default_factory=list)
    tax_efficiency: float = 0.70  # Boosted by Administration workplaces

    # Tracking for harvest & diagnostics
    pending_harvest_grain: float = 0.0
    last_harvest_grain: float = 0.0
    harvested_this_year: float = 0.0
    harvest_lost_this_year: float = 0.0
    last_harvest_lost_grain: float = 0.0
    effective_soil_yield: float = 1.0  # Weighted avg yield of currently farmed land

    def get_stock(self, good: Good) -> float:
        return self.stockpile.get(good, 0.0)

    def add_stock(self, good: Good, amount: float) -> None:
        self.stockpile[good] = max(0.0, self.stockpile.get(good, 0.0) + amount)

    def calculate_land_yield(self, workers: int) -> float:
        """
        Assigns farm workers best-first across Prime -> Standard -> Marginal land.
        Returns the effective weighted yield multiplier for the assigned workforce.
        """
        if workers <= 0:
            return 0.0
        remaining = workers
        weighted_sum = 0.0
        total_used = 0
        for tier in self.land_tiers:
            if remaining <= 0:
                break
            used = min(remaining, tier.capacity_workers)
            weighted_sum += used * tier.yield_multiplier
            total_used += used
            remaining -= used
        # Any overflow beyond all land tiers yields very little (overcrowded marginal land)
        if remaining > 0:
            weighted_sum += remaining * 0.25
            total_used += remaining
        return weighted_sum / total_used

    def local_price(self, good: Good, weekly_demand: float) -> float:
        base = BASE_PRICES[good]
        if good == Good.SILVER:
            return 1.0
        target = max(0.1, weekly_demand * self.target_weeks_supply)
        ratio = self.get_stock(good) / target
        if ratio >= 1.5:
            return base * 0.75
        elif ratio >= 1.0:
            return base * (1.0 - 0.5 * (ratio - 1.0))
        else:
            return base * min(5.0, 1.0 + 4.0 * (1.0 - ratio) ** 2)


# ---------------------------------------------------------------------------
# 6. Simulation Engine (Semi-Weekly Two-Phase Tick)
# ---------------------------------------------------------------------------

class Simulation:
    TICKS_PER_WEEK = 2
    WEEKS_PER_YEAR = 52
    TICKS_PER_YEAR = TICKS_PER_WEEK * WEEKS_PER_YEAR
    TICKS_PER_SEASON = TICKS_PER_YEAR // len(Season)
    SPICE_IMPORT_PRICE = BASE_PRICES[Good.SPICES] * 1.5

    def __init__(self, tiles: List[Tile], *, log_dir: Path | None = None):
        self.tiles = tiles
        self.tick_count = 0
        self.year = 1492
        self.silver_drained_to_east = 0.0
        self.log_path: Path | None = None
        self._flows: list[dict] = []

        if log_dir is not None:
            log_dir = log_dir.resolve()
            log_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=log_dir,
                                    prefix=f"run-{timestamp}-", suffix=".jsonl", delete=False) as log:
                self.log_path = Path(log.name)
                start = {"record": "start", "schema_version": 1, "tick": 0, "year": self.year,
                         "units": {good.name.lower(): "kg" if good == Good.SILVER else "t" for good in Good},
                         "tiles": self._tile_snapshots()}
                log.write(json.dumps(start) + "\n")

    def _tile_snapshots(self) -> list[dict]:
        return [
            {
                "tile": tile.name,
                "stockpile": {good.name.lower(): tile.get_stock(good) for good in Good},
                "crop_in_fields_t": tile.pending_harvest_grain,
                "gathered_this_year_t": tile.harvested_this_year,
                "lost_this_year_t": tile.harvest_lost_this_year,
                "population": {s.name.lower(): {"people": pop.count, "satisfaction": pop.satisfaction,
                                                 "unrest": pop.unrest} for s, pop in tile.pops.items()},
                "workplaces": [
                    {"name": wp.name, "kind": wp.kind, "active": wp.active,
                     "workers": {s.name.lower(): wp.assigned_workers.get(s, 0) for s in Stratum}}
                    for wp in tile.workplaces
                ],
            }
            for tile in self.tiles
        ]

    def _record_flow(self, tile: Tile, good: Good, quantity: float, *, kind: str,
                     source: str | None, destination: str | None, stockpile_delta: float = 0.0) -> None:
        if self.log_path is not None and quantity > 0:
            self._flows.append({
                "kind": kind, "tile": tile.name, "good": good.name.lower(), "quantity": quantity,
                "source": source, "destination": destination, "stockpile_delta": stockpile_delta,
            })

    def _move_stock(self, tile: Tile, good: Good, amount: float, *, kind: str, counterparty: str) -> None:
        if self.log_path is None:
            tile.add_stock(good, amount)
            return

        before = tile.get_stock(good)
        tile.add_stock(good, amount)
        delta = tile.get_stock(good) - before
        stockpile = f"{tile.name} stockpile"
        source, destination = (counterparty, stockpile) if delta > 0 else (stockpile, counterparty)
        self._record_flow(tile, good, abs(delta), kind=kind, source=source,
                          destination=destination, stockpile_delta=delta)

    @property
    def tick_in_year(self) -> int:
        return self.tick_count % self.TICKS_PER_YEAR

    @property
    def week(self) -> int:
        """One-based week containing the next tick."""
        return self.tick_in_year // self.TICKS_PER_WEEK + 1

    @property
    def season(self) -> Season:
        return tuple(Season)[self.tick_in_year // self.TICKS_PER_SEASON]

    def step_week(self, buy_spices_tons: float = 0.0) -> None:
        """Advance both ticks and place the optional spice order once."""
        self.step(buy_spices_tons=buy_spices_tons)
        for _ in range(self.TICKS_PER_WEEK - 1):
            self.step()

    def step(self, buy_spices_tons: float = 0.0) -> None:
        season = self.season
        farm_weight = SEASON_FARM_LABOR_WEIGHT[season]
        self._flows.clear()

        for tile in self.tiles:
            self._allocate_labor(tile, season, farm_weight)
            self._run_workplaces(tile, season, farm_weight)
            self._consume_and_update_pops(tile)
            self._apply_spoilage(tile)

        spice_order = None
        if buy_spices_tons > 0:
            port = self.tiles[0]
            filled = self._import_spices_from_middleman(port, buy_spices_tons)
            spice_order = {"tile": port.name, "requested_t": buy_spices_tons,
                           "price_kg": buy_spices_tons * self.SPICE_IMPORT_PRICE, "filled": filled}

        if self.log_path is not None:
            tick_record = {
                "record": "tick", "tick": self.tick_count + 1, "year": self.year, "week": self.week,
                "tick_in_week": self.tick_count % self.TICKS_PER_WEEK + 1, "season": season.value,
                "flows": self._flows, "tiles": self._tile_snapshots(), "spice_order": spice_order,
                "silver_sent_east_kg": self.silver_drained_to_east,
            }

        if self.tick_in_year == self.TICKS_PER_YEAR - 1:
            for tile in self.tiles:
                tile.last_harvest_grain = tile.harvested_this_year
                tile.last_harvest_lost_grain = tile.harvest_lost_this_year
                tile.harvested_this_year = 0.0
                tile.harvest_lost_this_year = 0.0
                tile.pending_harvest_grain = 0.0
                for wp in tile.workplaces:
                    wp.planted_grain = 0.0

        self.tick_count += 1
        if self.tick_in_year == 0:
            self.year += 1

        if self.log_path is not None:
            with self.log_path.open("a", encoding="utf-8") as log:
                log.write(json.dumps(tick_record) + "\n")

    def _allocate_labor(self, tile: Tile, season: Season, farm_weight: float) -> None:
        available = {s: pop.count for s, pop in tile.pops.items()}
        # Levies draw from the same local labor pool before civilian workplaces.
        for wp in sorted(tile.workplaces, key=lambda wp: wp.kind != "levy"):
            wp.assigned_workers = {s: 0 for s in Stratum}
            if not wp.active:
                continue

            for stratum, req in wp.labor_requirements.items():
                if wp.kind == "farm":
                    needed = int(req * farm_weight)
                else:
                    needed = req
                assigned = min(needed, available.get(stratum, 0))
                wp.assigned_workers[stratum] = assigned
                available[stratum] = available.get(stratum, 0) - assigned

    def _run_workplaces(self, tile: Tile, season: Season, farm_weight: float) -> None:
        admin_coverage = 0.0
        for wp in tile.workplaces:
            if wp.kind == "admin" and wp.active:
                req = sum(wp.labor_requirements.values()) or 1
                got = sum(wp.assigned_workers.values())
                admin_coverage += got / req
        tile.tax_efficiency = min(0.95, 0.50 + 0.40 * admin_coverage)

        for wp in tile.workplaces:
            total_req = sum(wp.labor_requirements.values()) or 1
            if wp.kind == "farm":
                self._run_farm(tile, wp, season, farm_weight)
                continue
            if not wp.active or wp.kind == "admin":
                continue

            assigned_total = sum(wp.assigned_workers.values())
            staff_ratio = min(1.0, assigned_total / total_req)
            if staff_ratio <= 0:
                continue

            input_factor = 1.0
            for good, amt in wp.inputs_per_tick.items():
                needed = amt * staff_ratio
                if needed > 0:
                    have = tile.get_stock(good)
                    input_factor = min(input_factor, have / needed)

            run_factor = staff_ratio * input_factor
            if run_factor <= 0:
                continue

            for good, amt in wp.inputs_per_tick.items():
                self._move_stock(tile, good, -amt * run_factor, kind="workplace_input", counterparty=wp.name)
            for good, amt in wp.outputs_per_tick.items():
                self._move_stock(tile, good, amt * run_factor * wp.efficiency,
                                 kind="workplace_output", counterparty=wp.name)

    def _run_farm(self, tile: Tile, wp: Workplace, season: Season, farm_weight: float) -> None:
        assigned = sum(wp.assigned_workers.values())
        needed = sum(int(req * farm_weight) for req in wp.labor_requirements.values())
        staff_ratio = min(1.0, assigned / max(1, needed))
        tile.effective_soil_yield = tile.calculate_land_yield(assigned)

        for good, per_1k in wp.subsistence_outputs_per_1000_workers.items():
            self._move_stock(tile, good, per_1k * assigned / 1000.0,
                             kind="subsistence_output", counterparty=wp.name)

        fields = f"{wp.name} fields"
        if season == Season.SPRING:
            # Carry over the original combined 1.4 + 0.6 + 1.0 crop multiplier.
            planted = (wp.outputs_per_tick.get(Good.GRAIN, 0.0) * 3.0
                       * tile.effective_soil_yield * wp.efficiency * staff_ratio)
            wp.planted_grain += planted
            tile.pending_harvest_grain += planted
            self._record_flow(tile, Good.GRAIN, planted, kind="planting", source=None, destination=fields)
        elif season == Season.AUTUMN:
            ripe = wp.planted_grain / self.TICKS_PER_SEASON
            gathered = ripe * staff_ratio
            lost = ripe - gathered
            self._move_stock(tile, Good.GRAIN, gathered, kind="harvest", counterparty=fields)
            tile.pending_harvest_grain = max(0.0, tile.pending_harvest_grain - ripe)
            tile.harvested_this_year += gathered
            tile.harvest_lost_this_year += lost
            self._record_flow(tile, Good.GRAIN, lost, kind="field_loss", source=fields, destination=None)
        elif season == Season.WINTER:
            wool_used = min(tile.get_stock(Good.WOOL), 0.15 * staff_ratio)
            self._move_stock(tile, Good.WOOL, -wool_used, kind="cottage_input", counterparty=wp.name)
            self._move_stock(tile, Good.HOMESPUN, wool_used * 0.9, kind="cottage_output", counterparty=wp.name)

    def _consume_and_update_pops(self, tile: Tile) -> None:
        for stratum, pop in tile.pops.items():
            basket = ANNUAL_CONSUMPTION_PER_POP[stratum]
            total_req = 0.0
            total_got = 0.0
            for good, annual_per_cap in basket.items():
                needed = (annual_per_cap / self.TICKS_PER_YEAR) * pop.count
                have = tile.get_stock(good)
                taken = min(needed, have)
                self._move_stock(tile, good, -taken, kind="household_consumption",
                                 counterparty=f"{stratum.value} households")
                total_req += needed
                total_got += taken

            pop.satisfaction = (total_got / total_req) if total_req > 0 else 1.0
            if pop.satisfaction < 0.85:
                pop.unrest = min(1.0, pop.unrest + 0.02 * (1.0 - pop.satisfaction))
            else:
                pop.unrest = max(0.0, pop.unrest - 0.005)

    def _apply_spoilage(self, tile: Tile) -> None:
        for good, rate in SPOILAGE_RATE.items():
            curr = tile.get_stock(good)
            if curr > 0:
                self._move_stock(tile, good, -curr * rate, kind="spoilage", counterparty="Storage loss")

    def _import_spices_from_middleman(self, port_tile: Tile, tons: float) -> bool:
        silver_cost = tons * self.SPICE_IMPORT_PRICE
        if port_tile.get_stock(Good.SILVER) < silver_cost:
            return False
        middleman = "Middleman port"
        self._move_stock(port_tile, Good.SILVER, -silver_cost, kind="trade_payment", counterparty=middleman)
        self._move_stock(port_tile, Good.SPICES, tons, kind="trade_import", counterparty=middleman)
        self.silver_drained_to_east += silver_cost
        return True


# ---------------------------------------------------------------------------
# 7. Build the "Lisbon / Iberia Vertical Slice" & Run a 1-Year Demo
# ---------------------------------------------------------------------------

def create_demo_slice(peasant_count: int = 4000, *, log_dir: Path | None = None) -> Simulation:
    lisbon = Tile(
        name="Lisbon (Port & Capital)",
        land_tiers=[
            LandTier("Prime Riverbank", capacity_workers=1200, yield_multiplier=1.20),
            LandTier("Standard Plains", capacity_workers=1400, yield_multiplier=1.00),
            LandTier("Marginal Hills", capacity_workers=2000, yield_multiplier=0.55),
        ],
        stockpile={
            Good.GRAIN: 1400.0,
            Good.SALT: 120.0,
            Good.WOOL: 90.0,
            Good.IRON: 45.0,
            Good.TIMBER: 200.0,
            Good.HOMESPUN: 40.0,
            Good.BROADCLOTH: 18.0,
            Good.TOOLS: 12.0,
            Good.ARMS: 8.0,
            Good.SPICES: 2.0,
            Good.SILVER: 500.0,
        },
        pops={
            Stratum.PEASANT: PopGroup(Stratum.PEASANT, peasant_count),
            Stratum.ARTISAN: PopGroup(Stratum.ARTISAN, 600),
            Stratum.BURGHER: PopGroup(Stratum.BURGHER, 150),
            Stratum.NOBILITY: PopGroup(Stratum.NOBILITY, 50),
        },
        workplaces=[
            Workplace(
                name="Tagus Valley Farms",
                kind="farm",
                labor_requirements={Stratum.PEASANT: 3200},
                outputs_per_tick={Good.GRAIN: 18.0},
                subsistence_outputs_per_1000_workers={
                    Good.GRAIN: 0.45,     # Kitchen gardens, hunting, fishing
                    Good.TIMBER: 0.12,    # Firewood, basic mending/furniture
                    Good.HOMESPUN: 0.04,  # Year-round household mending/spinning
                },
                efficiency=1.0,
            ),
            Workplace(
                name="Coastal Saltworks",
                kind="extraction",
                labor_requirements={Stratum.PEASANT: 250},
                outputs_per_tick={Good.SALT: 1.5},
            ),
            Workplace(
                name="Royal Weaving Guild",
                kind="guild",
                labor_requirements={Stratum.ARTISAN: 220},
                inputs_per_tick={Good.WOOL: 1.2},
                outputs_per_tick={Good.BROADCLOTH: 0.5},
            ),
            Workplace(
                name="Royal Smithy (Tools)",
                kind="guild",
                labor_requirements={Stratum.ARTISAN: 100},
                inputs_per_tick={Good.IRON: 0.4, Good.TIMBER: 0.5},
                outputs_per_tick={Good.TOOLS: 0.35},
            ),
            Workplace(
                name="Crown Administration",
                kind="admin",
                labor_requirements={Stratum.NOBILITY: 25, Stratum.BURGHER: 30},
            ),
            Workplace(
                name="Royal Feudal Levy",
                kind="levy",
                labor_requirements={Stratum.PEASANT: 1800, Stratum.NOBILITY: 15},
                inputs_per_tick={Good.GRAIN: 4.5, Good.ARMS: 0.05},
                active=False,
            ),
        ],
    )
    return Simulation([lisbon], log_dir=log_dir)


if __name__ == "__main__":
    sim = create_demo_slice(log_dir=DEFAULT_LOG_DIR)
    lisbon = sim.tiles[0]

    print("=== Early Modern Logistics Prototype v0.2: 1-Year Demo (Lisbon) ===")
    print(f"Start: Grain={lisbon.get_stock(Good.GRAIN):.1f}t | Silver={lisbon.get_stock(Good.SILVER):.1f}kg | Spices={lisbon.get_stock(Good.SPICES):.1f}t")

    levy_wp = next(wp for wp in lisbon.workplaces if wp.kind == "levy")
    for _ in range(Simulation.WEEKS_PER_YEAR):
        week, season = sim.week, sim.season
        levy_wp.active = season == Season.AUTUMN
        buy_spices = 0.5 if week in (7, 20, 33, 46) else 0.0
        sim.step_week(buy_spices_tons=buy_spices)

        if sim.season != season:
            print(
                f"End of {season.value:6s} | "
                f"Grain={lisbon.get_stock(Good.GRAIN):7.1f}t | "
                f"EffSoil={lisbon.effective_soil_yield:.2f}x | "
                f"Silver={lisbon.get_stock(Good.SILVER):6.1f}kg | "
                f"Homespun={lisbon.get_stock(Good.HOMESPUN):5.1f}t | "
                f"PeasantSat={lisbon.pops[Stratum.PEASANT].satisfaction:.0%}"
            )

    print(f"\nLast Harvest Brought In: {lisbon.last_harvest_grain:.1f}t")
    print(f"Last Harvest Lost in Fields: {lisbon.last_harvest_lost_grain:.1f}t")
    print(f"Total Silver Drained to Middleman: {sim.silver_drained_to_east:.1f}kg")
    print(f"Simulation log: {sim.log_path}")
