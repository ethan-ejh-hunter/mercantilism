"""
Early Modern Logistics & Mercantilism Simulation Prototype (v0.3)
----------------------------------------------------------------
Updates in v0.3:
- Split Stockpiles: Each Tile now maintains a `private_stockpile` (where farms,
  guilds, and extraction deposit goods and pops consume from) and a
  `crown_stockpile` (filled via taxation scaled by `tax_efficiency`, tariffs,
  and direct Crown purchases; used for levies and royal expeditions).
- Draft Animals & Horses: Added `DRAFT_ANIMALS` (oxen/mules for plows & heavy
  bulk wagons) and `HORSES` (fast mounts, cavalry, high-value couriers).
- Merchant Houses (`kind="merchant"`): Special workplaces staffed by Burghers
  with their own `silver_treasury`. They compare local "Weeks of Supply" prices
  across connected tiles and automatically launch `Caravan` entities when the
  price spread exceeds transport + feed costs.
- Two-Tile Overland Network: Connects `Lisbon (Port & Capital)` to
  `Interior Plains (Farmstead)` via a land route with real transit ticks.

Run this file for the terminal demo or mercantilism_gui.py for the desktop view.
Both write JSON Lines to simulation_logs/. Each tick records end balances and
positive-quantity transfers between named accounts, producers, and sinks.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
from math import ceil
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Dict, List


DEFAULT_LOG_DIR = Path("simulation_logs")


# ---------------------------------------------------------------------------
# 1. Core Enums: Goods, Pop Strata, Seasons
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

    # Livestock / Transport
    DRAFT_ANIMALS = "Draft Animals (head)"  # Oxen/mules: plowing & bulk wagons
    HORSES = "Horses (head)"                # Cavalry, couriers, fast trade

    # Manufactured
    BROADCLOTH = "Broadcloth (t)"
    TOOLS = "Tools (t)"
    ARMS = "Arms (t)"

    # Luxury & Bullion
    SPICES = "Spices (t)"
    SILVER = "Silver (kg)"

    @property
    def unit(self) -> str:
        return self.value.rsplit("(", 1)[1].removesuffix(")")


class Stratum(Enum):
    PEASANT = "Peasantry"
    ARTISAN = "Artisans/Soldiers"
    BURGHER = "Burghers"
    NOBILITY = "Nobility"


class Season(Enum):
    WINTER = "Winter"   # Ticks 0..25   (low farm demand ~15%)
    SPRING = "Spring"   # Ticks 26..51  (planting demand ~80%)
    SUMMER = "Summer"   # Ticks 52..77  (tending demand ~45%, ideal campaign season)
    AUTUMN = "Autumn"   # Ticks 78..103 (harvest peak ~100%)


SEASON_FARM_LABOR_WEIGHT = {
    Season.WINTER: 0.15,
    Season.SPRING: 0.80,
    Season.SUMMER: 0.45,
    Season.AUTUMN: 1.00,
}

# Base prices in kg of Silver per unit
BASE_PRICES: Dict[Good, float] = {
    Good.GRAIN: 1.2,
    Good.SALT: 2.0,
    Good.PRESERVED_FOOD: 2.8,
    Good.TIMBER: 1.5,
    Good.WOOL: 4.0,
    Good.IRON: 6.0,
    Good.HOMESPUN: 5.0,
    Good.DRAFT_ANIMALS: 8.0,
    Good.HORSES: 25.0,
    Good.BROADCLOTH: 18.0,
    Good.TOOLS: 14.0,
    Good.ARMS: 22.0,
    Good.SPICES: 65.0,
    Good.SILVER: 1.0,
}

SPOILAGE_RATE: Dict[Good, float] = {
    Good.GRAIN: 0.0025,
    Good.PRESERVED_FOOD: 0.0004,
}


# ---------------------------------------------------------------------------
# 2. Land Tiers, Pop Groups, Workplaces & Caravans
# ---------------------------------------------------------------------------

@dataclass
class LandTier:
    name: str
    capacity_workers: int
    yield_multiplier: float


@dataclass
class PopGroup:
    stratum: Stratum
    count: int
    satisfaction: float = 1.0
    unrest: float = 0.0


ANNUAL_CONSUMPTION_PER_POP: Dict[Stratum, Dict[Good, float]] = {
    Stratum.PEASANT: {
        Good.GRAIN: 0.22,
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


@dataclass
class Workplace:
    name: str
    kind: str  # "farm", "extraction", "guild", "admin", "levy", "merchant", "pasture"
    labor_requirements: Dict[Stratum, int]
    inputs_per_tick: Dict[Good, float] = field(default_factory=dict)
    outputs_per_tick: Dict[Good, float] = field(default_factory=dict)
    subsistence_outputs_per_1000_workers: Dict[Good, float] = field(default_factory=dict)
    efficiency: float = 1.0
    active: bool = True
    assigned_workers: Dict[Stratum, int] = field(default_factory=dict)
    planted_grain: float = 0.0

    # Merchant-specific state
    silver_treasury: float = 0.0
    total_profit: float = 0.0


@dataclass
class TradeRoute:
    source: str
    dest: str
    travel_ticks: int
    cost_per_unit: float  # Base transport/feed overhead in silver per unit


@dataclass
class Caravan:
    id: int
    merchant_wp: Workplace
    source: Tile
    dest: Tile
    good: Good
    quantity: float
    ticks_remaining: int
    draft_animals_used: int
    expected_sale_price: float
    purchase_cost: float
    transport_cost: float
    buyer_silver: float

    @property
    def account(self) -> str:
        return f"Caravan {self.id}"

    @property
    def buyer_reserve_account(self) -> str:
        return f"{self.dest.name} / Caravan {self.id} buyer reserve"


# ---------------------------------------------------------------------------
# 3. Tile Model (Split Private vs. Crown Stockpiles)
# ---------------------------------------------------------------------------

@dataclass
class Tile:
    name: str
    land_tiers: List[LandTier]
    private_stockpile: Dict[Good, float] = field(default_factory=dict)
    crown_stockpile: Dict[Good, float] = field(default_factory=dict)
    target_weeks_supply: float = 12.0
    tax_rate: float = 0.10  # Player lever: fraction of farm/guild output taken by Crown
    tax_efficiency: float = 0.70
    pops: Dict[Stratum, PopGroup] = field(default_factory=dict)
    workplaces: List[Workplace] = field(default_factory=list)

    pending_harvest_grain: float = 0.0
    last_harvest_grain: float = 0.0
    harvested_this_year: float = 0.0
    harvest_lost_this_year: float = 0.0
    last_harvest_lost_grain: float = 0.0
    effective_soil_yield: float = 1.0

    def get_private(self, good: Good) -> float:
        return self.private_stockpile.get(good, 0.0)

    def add_private(self, good: Good, amount: float) -> None:
        self.private_stockpile[good] = max(0.0, self.private_stockpile.get(good, 0.0) + amount)

    def get_crown(self, good: Good) -> float:
        return self.crown_stockpile.get(good, 0.0)

    def add_crown(self, good: Good, amount: float) -> None:
        self.crown_stockpile[good] = max(0.0, self.crown_stockpile.get(good, 0.0) + amount)

    def stock_account(self, *, crown: bool = False) -> str:
        return f"{self.name} / {'Crown' if crown else 'private'}"

    def merchant_account(self, wp: Workplace) -> str:
        return f"{self.name} / {wp.name} treasury"

    def deposit_production(self, good: Good, amount: float) -> float:
        """Route production to private stockpile, with a taxed slice going to the Crown."""
        if amount <= 0:
            return 0.0
        crown_share = amount * max(0.0, min(1.0, self.tax_rate * self.tax_efficiency))
        self.add_crown(good, crown_share)
        self.add_private(good, amount - crown_share)
        return crown_share

    def weekly_demand(self, good: Good) -> float:
        annual = 0.0
        for stratum, pop in self.pops.items():
            annual += ANNUAL_CONSUMPTION_PER_POP[stratum].get(good, 0.0) * pop.count
        return annual / 52.0

    def local_price(self, good: Good) -> float:
        base = BASE_PRICES[good]
        if good == Good.SILVER:
            return 1.0
        w_dem = self.weekly_demand(good)
        # Ensure non-zero reference target for raw inputs like wool/iron/animals
        target = max(10.0, w_dem * self.target_weeks_supply)
        ratio = self.get_private(good) / target
        if ratio >= 1.5:
            return base * 0.75
        elif ratio >= 1.0:
            return base * (1.0 - 0.5 * (ratio - 1.0))
        else:
            return base * min(5.0, 1.0 + 4.0 * (1.0 - ratio) ** 2)

    def calculate_land_yield(self, workers: int) -> float:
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
        if remaining > 0:
            weighted_sum += remaining * 0.25
            total_used += remaining
        return weighted_sum / total_used


# ---------------------------------------------------------------------------
# 4. Simulation Engine
# ---------------------------------------------------------------------------

class Simulation:
    TICKS_PER_WEEK = 2
    WEEKS_PER_YEAR = 52
    TICKS_PER_YEAR = TICKS_PER_WEEK * WEEKS_PER_YEAR
    TICKS_PER_SEASON = TICKS_PER_YEAR // len(Season)
    SPICE_IMPORT_PRICE = BASE_PRICES[Good.SPICES] * 1.5
    CARAVAN_TARIFF = 0.05

    def __init__(self, tiles: List[Tile], routes: List[TradeRoute], *, log_dir: Path | None = None):
        self.tiles = {t.name: t for t in tiles}
        self.tile_list = tiles
        self.routes = routes
        self.caravans: List[Caravan] = []
        self.recent_deliveries: deque[Caravan] = deque(maxlen=20)
        self.tick_count = 0
        self.year = 1492
        self.silver_drained_to_east = 0.0
        self.caravans_completed = 0
        self._next_caravan_id = 1
        self.log_path: Path | None = None
        self._flows: list[dict] = []
        if log_dir is not None:
            log_dir = log_dir.resolve()
            log_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=log_dir,
                                    prefix=f"v3-{timestamp}-", suffix=".jsonl", delete=False) as log:
                self.log_path = Path(log.name)
                start = {"record": "start", "schema_version": 2, "model": "v3", "tick": 0, "year": self.year,
                         "units": {good.name.lower(): good.unit for good in Good},
                         "routes": [{"source": route.source, "destination": route.dest,
                                     "travel_ticks": route.travel_ticks, "cost_per_unit_kg": route.cost_per_unit}
                                    for route in routes], **self._snapshot()}
                log.write(json.dumps(start) + "\n")

    def _snapshot(self) -> dict:
        balances = {}
        tiles = []
        for tile in self.tile_list:
            private = tile.stock_account()
            crown = tile.stock_account(crown=True)
            balances[private] = {good.name.lower(): tile.get_private(good) for good in Good}
            balances[crown] = {good.name.lower(): tile.get_crown(good) for good in Good}
            workplaces = []
            for wp in tile.workplaces:
                work = {"name": wp.name, "kind": wp.kind, "active": wp.active,
                        "workers": {s.name.lower(): wp.assigned_workers.get(s, 0) for s in Stratum}}
                if wp.kind == "merchant":
                    account = tile.merchant_account(wp)
                    balances[account] = {"silver": wp.silver_treasury}
                    work.update(treasury_account=account, profit_kg=wp.total_profit)
                workplaces.append(work)
            tiles.append({
                "tile": tile.name, "private_account": private, "crown_account": crown,
                "tax_rate": tile.tax_rate, "tax_efficiency": tile.tax_efficiency,
                "crop_in_fields_t": tile.pending_harvest_grain, "gathered_this_year_t": tile.harvested_this_year,
                "lost_this_year_t": tile.harvest_lost_this_year,
                "population": {s.name.lower(): {"people": pop.count, "satisfaction": pop.satisfaction,
                                                 "unrest": pop.unrest} for s, pop in tile.pops.items()},
                "workplaces": workplaces,
            })

        caravans = []
        for caravan in self.caravans:
            good = caravan.good.name.lower()
            balances[caravan.account] = {good: caravan.quantity, "draft_animals": caravan.draft_animals_used}
            balances[caravan.buyer_reserve_account] = {"silver": caravan.buyer_silver}
            caravans.append({
                "id": caravan.id, "account": caravan.account, "buyer_reserve_account": caravan.buyer_reserve_account,
                "merchant": caravan.merchant_wp.name,
                "source": caravan.source.name, "destination": caravan.dest.name,
                "ticks_remaining": caravan.ticks_remaining, "cargo_good": good,
                "sale_price": caravan.expected_sale_price,
            })
        return {"balances": balances, "tiles": tiles, "caravans": caravans,
                "caravans_completed": self.caravans_completed, "silver_sent_east_kg": self.silver_drained_to_east}

    def _flow(self, kind: str, good: Good, quantity: float, source: str | None, destination: str | None,
              *, caravan: Caravan | None = None) -> None:
        if self.log_path is not None and quantity > 0:
            flow = {"kind": kind, "good": good.name.lower(), "quantity": quantity,
                    "source": source, "destination": destination}
            if caravan is not None:
                flow["caravan_id"] = caravan.id
            self._flows.append(flow)

    def _use_stock(self, tile: Tile, good: Good, amount: float, kind: str, destination: str,
                   *, crown: bool = False) -> None:
        get, add = (tile.get_crown, tile.add_crown) if crown else (tile.get_private, tile.add_private)
        before = get(good)
        add(good, -amount)
        self._flow(kind, good, before - get(good), tile.stock_account(crown=crown), destination)

    def _produce(self, tile: Tile, wp: Workplace, good: Good, amount: float, kind: str,
                 *, source: str | None = None) -> None:
        taxed = tile.deposit_production(good, amount)
        origin = source if source is not None else f"{tile.name} / {wp.name}"
        self._flow(kind, good, amount - taxed, origin, tile.stock_account())
        self._flow("production_tax", good, taxed, origin, tile.stock_account(crown=True))

    @property
    def tick_in_year(self) -> int:
        return self.tick_count % self.TICKS_PER_YEAR

    @property
    def week(self) -> int:
        return self.tick_in_year // self.TICKS_PER_WEEK + 1

    @property
    def season(self) -> Season:
        return tuple(Season)[self.tick_in_year // self.TICKS_PER_SEASON]

    def step_week(self, buy_spices_tons: float = 0.0) -> None:
        """Advance the two half week ticks and place at most one spice order."""
        self.step(buy_spices_tons=buy_spices_tons)
        self.step()

    def step(self, buy_spices_tons: float = 0.0) -> None:
        season = self.season
        farm_weight = SEASON_FARM_LABOR_WEIGHT[season]
        self._flows.clear()

        # 1. Advance active caravans
        self._process_caravans()

        # 2. Run local tile simulations
        for tile in self.tile_list:
            self._allocate_labor(tile, farm_weight)
            self._run_workplaces(tile, season, farm_weight)
            self._consume_and_update_pops(tile)
            self._apply_spoilage(tile)

        # 3. Merchant houses check for profitable overland arbitrage
        self._run_merchants()

        # 4. Crown middleman spice import (Silver Drain demo)
        spice_order = None
        if buy_spices_tons > 0:
            port = self.tile_list[0]
            filled = self._import_spices_from_middleman(port, buy_spices_tons)
            spice_order = {"tile": port.name, "requested_t": buy_spices_tons,
                           "price_kg": buy_spices_tons * self.SPICE_IMPORT_PRICE, "filled": filled}

        tick_record = None
        if self.log_path is not None:
            tick_record = {
                "record": "tick", "tick": self.tick_count + 1, "year": self.year, "week": self.week,
                "tick_in_week": self.tick_count % self.TICKS_PER_WEEK + 1, "season": season.value,
                "flows": self._flows, "spice_order": spice_order, **self._snapshot(),
            }

        if self.tick_in_year == self.TICKS_PER_YEAR - 1:
            for tile in self.tile_list:
                tile.last_harvest_grain = tile.harvested_this_year
                tile.last_harvest_lost_grain = tile.harvest_lost_this_year
                tile.pending_harvest_grain = 0.0
                tile.harvested_this_year = 0.0
                tile.harvest_lost_this_year = 0.0
                for wp in tile.workplaces:
                    wp.planted_grain = 0.0

        self.tick_count += 1
        if self.tick_in_year == 0:
            self.year += 1

        if self.log_path is not None:
            with self.log_path.open("a", encoding="utf-8") as log:
                log.write(json.dumps(tick_record) + "\n")

    def _allocate_labor(self, tile: Tile, farm_weight: float) -> None:
        available = {s: pop.count for s, pop in tile.pops.items()}
        for wp in sorted(tile.workplaces, key=lambda wp: wp.kind != "levy"):
            wp.assigned_workers = {s: 0 for s in Stratum}
            if not wp.active:
                continue
            for stratum, req in wp.labor_requirements.items():
                needed = int(req * farm_weight) if wp.kind == "farm" else req
                assigned = min(needed, available.get(stratum, 0))
                wp.assigned_workers[stratum] = assigned
                available[stratum] = available.get(stratum, 0) - assigned

    def _run_workplaces(self, tile: Tile, season: Season, farm_weight: float) -> None:
        admin_coverage = 0.0
        for wp in tile.workplaces:
            if wp.kind == "admin" and wp.active:
                req = sum(wp.labor_requirements.values()) or 1
                admin_coverage += sum(wp.assigned_workers.values()) / req
        tile.tax_efficiency = min(0.95, 0.50 + 0.40 * admin_coverage)

        for wp in tile.workplaces:
            if wp.kind == "farm":
                self._run_farm(tile, wp, season, farm_weight)
                continue
            if not wp.active or wp.kind in ("admin", "merchant"):
                continue

            total_req = sum(wp.labor_requirements.values()) or 1
            assigned_total = sum(wp.assigned_workers.values())
            staff_ratio = min(1.0, assigned_total / total_req)

            if staff_ratio <= 0:
                continue

            # Levies draw from the CROWN stockpile; everything else uses PRIVATE stockpile
            is_levy = (wp.kind == "levy")
            input_factor = 1.0
            for good, amt in wp.inputs_per_tick.items():
                needed = amt * staff_ratio
                if needed > 0:
                    have = tile.get_crown(good) if is_levy else tile.get_private(good)
                    input_factor = min(input_factor, have / needed)

            run_factor = staff_ratio * input_factor
            if run_factor <= 0:
                continue

            for good, amt in wp.inputs_per_tick.items():
                self._use_stock(tile, good, amt * run_factor, "workplace_input",
                                f"{tile.name} / {wp.name}", crown=is_levy)
            for good, amt in wp.outputs_per_tick.items():
                self._produce(tile, wp, good, amt * run_factor * wp.efficiency, "workplace_output")

    def _run_farm(self, tile: Tile, wp: Workplace, season: Season, farm_weight: float) -> None:
        assigned = sum(wp.assigned_workers.values())
        needed = sum(int(req * farm_weight) for req in wp.labor_requirements.values())
        staff_ratio = min(1.0, assigned / max(1, needed))
        tile.effective_soil_yield = tile.calculate_land_yield(assigned)
        fields = f"{tile.name} / {wp.name} fields"
        for good, per_1k in wp.subsistence_outputs_per_1000_workers.items():
            self._produce(tile, wp, good, per_1k * assigned / 1000.0, "subsistence_output")

        if season == Season.SPRING:
            draft_bonus = 1.0 + min(0.25, tile.get_private(Good.DRAFT_ANIMALS) / 200.0 * 0.25)
            # Preserve the old combined yield multiplier, with spring setting the crop ceiling.
            planted = (wp.outputs_per_tick.get(Good.GRAIN, 0.0) * 3.0 * tile.effective_soil_yield
                       * wp.efficiency * draft_bonus * staff_ratio)
            wp.planted_grain += planted
            tile.pending_harvest_grain += planted
            self._flow("planting", Good.GRAIN, planted, None, fields)
        elif season == Season.AUTUMN:
            ripe = wp.planted_grain / self.TICKS_PER_SEASON
            gathered = ripe * staff_ratio
            lost = ripe - gathered
            self._produce(tile, wp, Good.GRAIN, gathered, "harvest", source=fields)
            tile.pending_harvest_grain = max(0.0, tile.pending_harvest_grain - ripe)
            tile.harvested_this_year += gathered
            tile.harvest_lost_this_year += lost
            self._flow("field_loss", Good.GRAIN, lost, fields, None)
        elif season == Season.WINTER:
            wool_used = min(tile.get_private(Good.WOOL), 0.15 * staff_ratio)
            self._use_stock(tile, Good.WOOL, wool_used, "cottage_input", f"{tile.name} / {wp.name}")
            self._produce(tile, wp, Good.HOMESPUN, wool_used * 0.9, "cottage_output")

    def _run_merchants(self) -> None:
        for tile in self.tile_list:
            for wp in tile.workplaces:
                if (wp.kind == "merchant" and wp.active and sum(wp.assigned_workers.values()) > 0
                        and wp.silver_treasury >= 15.0):
                    self._dispatch_caravan(tile, wp)

    def _dispatch_caravan(self, tile: Tile, wp: Workplace) -> None:
        tradeable_goods = (Good.GRAIN, Good.WOOL, Good.BROADCLOTH, Good.TIMBER, Good.TOOLS)
        for route in self.routes:
            if route.source != tile.name:
                continue
            dest = self.tiles[route.dest]
            for good in tradeable_goods:
                stock = tile.get_private(good)
                src_price = tile.local_price(good)
                dst_price = dest.local_price(good)
                unit_cost = src_price + route.cost_per_unit
                margin = dst_price * (1 - self.CARAVAN_TARIFF) - unit_cost
                if stock < 20.0 or margin <= 0.5:
                    continue

                quantity = min(15.0, stock * 0.2, wp.silver_treasury / unit_cost,
                               dest.get_private(Good.SILVER) / dst_price,
                               5.0 * int(tile.get_private(Good.DRAFT_ANIMALS)))
                if quantity < 2.0:
                    continue

                # The buyer commits existing silver at departure. Settle the quoted price on arrival.
                caravan = Caravan(
                    id=self._next_caravan_id, merchant_wp=wp, source=tile, dest=dest, good=good, quantity=quantity,
                    ticks_remaining=route.travel_ticks, draft_animals_used=ceil(quantity / 5.0),
                    expected_sale_price=dst_price, purchase_cost=quantity * src_price,
                    transport_cost=quantity * route.cost_per_unit, buyer_silver=quantity * dst_price,
                )
                self.caravans.append(caravan)
                self._next_caravan_id += 1
                wp.silver_treasury = max(0.0, wp.silver_treasury - caravan.purchase_cost - caravan.transport_cost)
                tile.add_private(Good.SILVER, caravan.purchase_cost + caravan.transport_cost)
                dest.add_private(Good.SILVER, -caravan.buyer_silver)
                tile.add_private(good, -quantity)
                tile.add_private(Good.DRAFT_ANIMALS, -caravan.draft_animals_used)

                origin, buyer = tile.stock_account(), dest.stock_account()
                merchant = tile.merchant_account(wp)
                self._flow("caravan_purchase", Good.SILVER, caravan.purchase_cost, merchant, origin, caravan=caravan)
                self._flow("caravan_transport", Good.SILVER, caravan.transport_cost, merchant, origin, caravan=caravan)
                self._flow("buyer_reserves_silver", Good.SILVER, caravan.buyer_silver,
                           buyer, caravan.buyer_reserve_account, caravan=caravan)
                self._flow("caravan_departure", good, quantity, origin, caravan.account, caravan=caravan)
                self._flow("caravan_hitches_animals", Good.DRAFT_ANIMALS, caravan.draft_animals_used,
                           origin, caravan.account, caravan=caravan)
                return  # One caravan per merchant per tick.

    def _process_caravans(self) -> None:
        still_moving: List[Caravan] = []
        for c in self.caravans:
            c.ticks_remaining -= 1
            if c.ticks_remaining <= 0:
                tariff = c.buyer_silver * self.CARAVAN_TARIFF
                proceeds = c.buyer_silver - tariff
                c.dest.add_crown(Good.SILVER, tariff)
                c.dest.add_private(c.good, c.quantity)
                c.source.add_private(Good.DRAFT_ANIMALS, c.draft_animals_used)
                c.merchant_wp.silver_treasury += proceeds
                c.merchant_wp.total_profit += proceeds - c.purchase_cost - c.transport_cost
                self.caravans_completed += 1
                self.recent_deliveries.append(c)
                self._flow("caravan_arrival", c.good, c.quantity, c.account, c.dest.stock_account(), caravan=c)
                self._flow("caravan_animals_return", Good.DRAFT_ANIMALS, c.draft_animals_used,
                           c.account, c.source.stock_account(), caravan=c)
                self._flow("caravan_tariff", Good.SILVER, tariff,
                           c.buyer_reserve_account, c.dest.stock_account(crown=True), caravan=c)
                self._flow("caravan_sale", Good.SILVER, proceeds,
                           c.buyer_reserve_account, c.source.merchant_account(c.merchant_wp), caravan=c)
            else:
                still_moving.append(c)
        self.caravans = still_moving

    def _consume_and_update_pops(self, tile: Tile) -> None:
        for stratum, pop in tile.pops.items():
            basket = ANNUAL_CONSUMPTION_PER_POP[stratum]
            total_req = 0.0
            total_got = 0.0
            for good, annual_per_cap in basket.items():
                needed = (annual_per_cap / self.TICKS_PER_YEAR) * pop.count
                have = tile.get_private(good)
                taken = min(needed, have)
                self._use_stock(tile, good, taken, "household_consumption", f"{tile.name} / {stratum.value} households")
                total_req += needed
                total_got += taken
            pop.satisfaction = (total_got / total_req) if total_req > 0 else 1.0
            if pop.satisfaction < 0.85:
                pop.unrest = min(1.0, pop.unrest + 0.02 * (1.0 - pop.satisfaction))
            else:
                pop.unrest = max(0.0, pop.unrest - 0.005)

    def _apply_spoilage(self, tile: Tile) -> None:
        for good, rate in SPOILAGE_RATE.items():
            if tile.get_private(good) > 0:
                self._use_stock(tile, good, tile.get_private(good) * rate, "spoilage", "Storage loss")
            if tile.get_crown(good) > 0:
                self._use_stock(tile, good, tile.get_crown(good) * rate, "spoilage", "Storage loss", crown=True)

    def _import_spices_from_middleman(self, port_tile: Tile, tons: float) -> bool:
        silver_cost = tons * self.SPICE_IMPORT_PRICE
        if port_tile.get_crown(Good.SILVER) < silver_cost:
            return False
        middleman = "Middleman port"
        self._use_stock(port_tile, Good.SILVER, silver_cost, "trade_payment", middleman, crown=True)
        port_tile.add_private(Good.SPICES, tons)
        self._flow("trade_import", Good.SPICES, tons, middleman, port_tile.stock_account())
        self.silver_drained_to_east += silver_cost
        return True


# ---------------------------------------------------------------------------
# 5. Build Two-Tile Demo & Run 1 Year
# ---------------------------------------------------------------------------

def create_demo_slice(*, log_dir: Path | None = None) -> Simulation:
    lisbon = Tile(
        name="Lisbon (Port & Capital)",
        land_tiers=[
            LandTier("Prime Riverbank", 1000, 1.20),
            LandTier("Standard Plains", 1200, 1.00),
            LandTier("Marginal Hills", 1500, 0.55),
        ],
        private_stockpile={
            Good.GRAIN: 1100.0,
            Good.SALT: 120.0,
            Good.WOOL: 40.0,
            Good.IRON: 45.0,
            Good.TIMBER: 180.0,
            Good.HOMESPUN: 40.0,
            Good.BROADCLOTH: 18.0,
            Good.TOOLS: 12.0,
            Good.DRAFT_ANIMALS: 60.0,
            Good.HORSES: 15.0,
            Good.SPICES: 2.0,
            Good.SILVER: 180.0,
        },
        crown_stockpile={
            Good.GRAIN: 250.0,
            Good.ARMS: 12.0,
            Good.SILVER: 500.0,
        },
        pops={
            Stratum.PEASANT: PopGroup(Stratum.PEASANT, 3500),
            Stratum.ARTISAN: PopGroup(Stratum.ARTISAN, 600),
            Stratum.BURGHER: PopGroup(Stratum.BURGHER, 180),
            Stratum.NOBILITY: PopGroup(Stratum.NOBILITY, 50),
        },
        workplaces=[
            Workplace("Tagus Farms", "farm", {Stratum.PEASANT: 2400},
                      outputs_per_tick={Good.GRAIN: 14.0},
                      subsistence_outputs_per_1000_workers={Good.GRAIN: 0.45, Good.TIMBER: 0.12, Good.HOMESPUN: 0.04}),
            Workplace("Coastal Saltworks", "extraction", {Stratum.PEASANT: 200}, outputs_per_tick={Good.SALT: 1.5}),
            Workplace("Royal Weaving Guild", "guild", {Stratum.ARTISAN: 220},
                      inputs_per_tick={Good.WOOL: 1.2}, outputs_per_tick={Good.BROADCLOTH: 0.5}),
            Workplace("Crown Administration", "admin", {Stratum.NOBILITY: 25, Stratum.BURGHER: 30}),
            Workplace("Lisbon Merchant House", "merchant", {Stratum.BURGHER: 40}, silver_treasury=120.0),
            Workplace("Royal Feudal Levy", "levy", {Stratum.PEASANT: 1500, Stratum.NOBILITY: 15},
                      inputs_per_tick={Good.GRAIN: 4.0, Good.ARMS: 0.05}, active=False),
        ],
    )

    plains = Tile(
        name="Interior Plains (Farmstead)",
        land_tiers=[
            LandTier("Prime Bottomland", 1500, 1.25),
            LandTier("Standard Plains", 2000, 1.00),
            LandTier("Marginal Scrub", 1500, 0.60),
        ],
        private_stockpile={
            Good.GRAIN: 1800.0,
            Good.SALT: 40.0,
            Good.WOOL: 180.0,
            Good.TIMBER: 120.0,
            Good.HOMESPUN: 35.0,
            Good.BROADCLOTH: 2.0,
            Good.DRAFT_ANIMALS: 140.0,
            Good.HORSES: 30.0,
            Good.SILVER: 180.0,
        },
        crown_stockpile={
            Good.GRAIN: 100.0,
            Good.SILVER: 50.0,
        },
        pops={
            Stratum.PEASANT: PopGroup(Stratum.PEASANT, 4200),
            Stratum.ARTISAN: PopGroup(Stratum.ARTISAN, 150),
            Stratum.BURGHER: PopGroup(Stratum.BURGHER, 60),
            Stratum.NOBILITY: PopGroup(Stratum.NOBILITY, 30),
        },
        workplaces=[
            Workplace("Interior Grain Estates", "farm", {Stratum.PEASANT: 3000},
                      outputs_per_tick={Good.GRAIN: 22.0},
                      subsistence_outputs_per_1000_workers={Good.GRAIN: 0.50, Good.WOOL: 0.08}),
            Workplace("Highland Pastures", "pasture", {Stratum.PEASANT: 400},
                      outputs_per_tick={Good.WOOL: 1.8, Good.DRAFT_ANIMALS: 0.25, Good.HORSES: 0.05}),
            Workplace("Provincial Merchant Co.", "merchant", {Stratum.BURGHER: 25}, silver_treasury=90.0),
        ],
    )

    routes = [
        TradeRoute(source="Interior Plains (Farmstead)", dest="Lisbon (Port & Capital)", travel_ticks=4, cost_per_unit=0.35),
        TradeRoute(source="Lisbon (Port & Capital)", dest="Interior Plains (Farmstead)", travel_ticks=4, cost_per_unit=0.35),
    ]
    return Simulation([lisbon, plains], routes, log_dir=log_dir)


if __name__ == "__main__":
    sim = create_demo_slice(log_dir=DEFAULT_LOG_DIR)
    lisbon, plains = sim.tile_list
    levy = next(wp for wp in lisbon.workplaces if wp.kind == "levy")

    print("=== Early Modern Logistics Prototype v0.3: Two-Tile + Merchants ===")
    for _ in range(Simulation.WEEKS_PER_YEAR):
        week, season = sim.week, sim.season
        levy.active = season == Season.AUTUMN
        buy_spices = 0.5 if week in (7, 20, 33, 46) else 0.0
        sim.step_week(buy_spices_tons=buy_spices)

        if sim.season != season:
            print(
                f"End of {season.value:6s} | "
                f"Lisbon PrivGrain={lisbon.get_private(Good.GRAIN):6.1f}t | "
                f"CrownSilver={lisbon.get_crown(Good.SILVER):5.1f}kg | "
                f"Wool={lisbon.get_private(Good.WOOL):5.1f}t | "
                f"CaravansDone={sim.caravans_completed:2d}"
            )

    print(f"\nSilver Drained to Middleman: {sim.silver_drained_to_east:.1f}kg")
    for tile in (lisbon, plains):
        print(f"{tile.name}: {tile.last_harvest_grain:.1f}t harvested, {tile.last_harvest_lost_grain:.1f}t lost")
        for wp in tile.workplaces:
            if wp.kind == "merchant":
                print(f"{wp.name}: {wp.silver_treasury:.1f}kg in treasury, {wp.total_profit:.1f}kg net profit")
    print(f"Simulation log: {sim.log_path}")
