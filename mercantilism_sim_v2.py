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
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List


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
    TICKS_PER_YEAR = 104  # 2 ticks per week

    def __init__(self, tiles: List[Tile]):
        self.tiles = tiles
        self.tick_count = 0
        self.year = 1492
        self.silver_drained_to_east = 0.0

    @property
    def tick_in_year(self) -> int:
        return self.tick_count % self.TICKS_PER_YEAR

    @property
    def season(self) -> Season:
        t = self.tick_in_year
        if t < 26:
            return Season.WINTER
        elif t < 52:
            return Season.SPRING
        elif t < 78:
            return Season.SUMMER
        else:
            return Season.AUTUMN

    def step(self, buy_spices_tons: float = 0.0) -> None:
        season = self.season
        farm_weight = SEASON_FARM_LABOR_WEIGHT[season]

        for tile in self.tiles:
            self._allocate_labor(tile, season, farm_weight)
            self._run_workplaces(tile, season, farm_weight)
            self._consume_and_update_pops(tile)
            self._apply_spoilage(tile)

        if buy_spices_tons > 0:
            self._import_spices_from_middleman(self.tiles[0], buy_spices_tons)

        # Trigger Autumn Harvest at end of Autumn (tick 103)
        if self.tick_in_year == 103:
            for tile in self.tiles:
                tile.last_harvest_grain = tile.pending_harvest_grain
                tile.add_stock(Good.GRAIN, tile.pending_harvest_grain)
                tile.pending_harvest_grain = 0.0

        self.tick_count += 1
        if self.tick_in_year == 0:
            self.year += 1

    def _allocate_labor(self, tile: Tile, season: Season, farm_weight: float) -> None:
        available = {s: pop.count for s, pop in tile.pops.items()}
        for wp in tile.workplaces:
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
            if not wp.active or wp.kind == "admin":
                continue

            total_req = sum(wp.labor_requirements.values()) or 1
            if wp.kind == "farm":
                eff_req = max(1, int(total_req * farm_weight))
            else:
                eff_req = total_req
            assigned_total = sum(wp.assigned_workers.values())
            staff_ratio = min(1.0, assigned_total / eff_req)

            if wp.kind == "farm":
                # 1. Best-first land tier yield (Prime -> Standard -> Marginal)
                tile.effective_soil_yield = tile.calculate_land_yield(assigned_total)

                # 2. Steady year-round household subsistence drip
                #    (kitchen gardens, hunting/fishing, basic timber/furniture, etc.)
                labor_scale = assigned_total / 1000.0
                for good, per_1k in wp.subsistence_outputs_per_1000_workers.items():
                    tile.add_stock(good, per_1k * labor_scale)

                # 3. Major seasonal harvest accumulator
                base_grain_yield = (
                    wp.outputs_per_tick.get(Good.GRAIN, 0.0)
                    * tile.effective_soil_yield
                    * wp.efficiency
                )
                if season == Season.SPRING:
                    tile.pending_harvest_grain += base_grain_yield * staff_ratio * 1.4
                elif season == Season.SUMMER:
                    tile.pending_harvest_grain += base_grain_yield * staff_ratio * 0.6
                elif season == Season.AUTUMN:
                    harvest_penalty = 0.4 + 0.6 * staff_ratio
                    tile.pending_harvest_grain *= harvest_penalty
                    tile.pending_harvest_grain += base_grain_yield * staff_ratio * 1.0
                elif season == Season.WINTER:
                    # Extra cottage spinning when fields are dormant
                    wool_used = min(tile.get_stock(Good.WOOL), 0.15)
                    if wool_used > 0:
                        tile.add_stock(Good.WOOL, -wool_used)
                        tile.add_stock(Good.HOMESPUN, wool_used * 0.9)
                continue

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
                tile.add_stock(good, -amt * run_factor)
            for good, amt in wp.outputs_per_tick.items():
                tile.add_stock(good, amt * run_factor * wp.efficiency)

    def _consume_and_update_pops(self, tile: Tile) -> None:
        for stratum, pop in tile.pops.items():
            basket = ANNUAL_CONSUMPTION_PER_POP[stratum]
            total_req = 0.0
            total_got = 0.0
            for good, annual_per_cap in basket.items():
                needed = (annual_per_cap / self.TICKS_PER_YEAR) * pop.count
                have = tile.get_stock(good)
                taken = min(needed, have)
                tile.add_stock(good, -taken)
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
                tile.add_stock(good, -curr * rate)

    def _import_spices_from_middleman(self, port_tile: Tile, tons: float) -> None:
        silver_cost = tons * BASE_PRICES[Good.SPICES] * 1.5
        if port_tile.get_stock(Good.SILVER) >= silver_cost:
            port_tile.add_stock(Good.SILVER, -silver_cost)
            port_tile.add_stock(Good.SPICES, tons)
            self.silver_drained_to_east += silver_cost


# ---------------------------------------------------------------------------
# 7. Build the "Lisbon / Iberia Vertical Slice" & Run a 1-Year Demo
# ---------------------------------------------------------------------------

def create_demo_slice(peasant_count: int = 4000) -> Simulation:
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
    return Simulation([lisbon])


if __name__ == "__main__":
    sim = create_demo_slice()
    lisbon = sim.tiles[0]

    print("=== Early Modern Logistics Prototype v0.2: 1-Year Demo (Lisbon) ===")
    print(f"Start: Grain={lisbon.get_stock(Good.GRAIN):.1f}t | Silver={lisbon.get_stock(Good.SILVER):.1f}kg | Spices={lisbon.get_stock(Good.SPICES):.1f}t")

    for t in range(Simulation.TICKS_PER_YEAR):
        levy_wp = next(wp for wp in lisbon.workplaces if wp.kind == "levy")
        levy_wp.active = (sim.season == Season.AUTUMN)

        buy_spices = 0.5 if sim.tick_in_year in (12, 38, 64, 90) else 0.0
        sim.step(buy_spices_tons=buy_spices)

        if sim.tick_in_year in (25, 51, 77, 103):
            print(
                f"End of {sim.season.value:6s} | "
                f"Grain={lisbon.get_stock(Good.GRAIN):7.1f}t | "
                f"EffSoil={lisbon.effective_soil_yield:.2f}x | "
                f"Silver={lisbon.get_stock(Good.SILVER):6.1f}kg | "
                f"Homespun={lisbon.get_stock(Good.HOMESPUN):5.1f}t | "
                f"PeasantSat={lisbon.pops[Stratum.PEASANT].satisfaction:.0%}"
            )

    print(f"\nLast Harvest Brought In: {lisbon.last_harvest_grain:.1f}t")
    print(f"Total Silver Drained to Middleman: {sim.silver_drained_to_east:.1f}kg")
