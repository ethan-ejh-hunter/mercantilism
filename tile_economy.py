#!/usr/bin/env python3

"""Tiny hex-tile economy sandbox for the Age of Mercantilism prototype.

Run with ``python tile_economy.py``. Goods are physical quantities; trade moves
inventories between places and the middleman port consumes silver as payment.
Coordinates use the standard axial hex system (q, r).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Terrain(str, Enum):
    DELTA = "delta"
    PLAIN = "plain"
    HILLS = "hills"
    FOREST = "forest"
    COAST = "coast"
    PORT = "port"
    SEA = "sea"


@dataclass
class Tile:
    q: int
    r: int
    terrain: Terrain
    owner: str | None = None
    name: str = ""
    goods: dict[str, float] = field(default_factory=dict)
    buildings: list[str] = field(default_factory=list)

    @property
    def coord(self) -> tuple[int, int]:
        return self.q, self.r

    def add(self, good: str, amount: float) -> None:
        self.goods[good] = self.goods.get(good, 0.0) + amount

    def take(self, good: str, amount: float) -> float:
        taken = min(self.goods.get(good, 0.0), amount)
        self.goods[good] = self.goods.get(good, 0.0) - taken
        return taken


HEX_DIRECTIONS = ((1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1))


def hex_distance(a: Tile, b: Tile) -> int:
    dq, dr = a.q - b.q, a.r - b.r
    return (abs(dq) + abs(dr) + abs(dq + dr)) // 2


@dataclass
class World:
    tiles: dict[tuple[int, int], Tile]

    def neighbors(self, tile: Tile) -> list[Tile]:
        return [self.tiles[(tile.q + dq, tile.r + dr)] for dq, dr in HEX_DIRECTIONS
                if (tile.q + dq, tile.r + dr) in self.tiles]

    def border_pairs(self, owner_a: str, owner_b: str) -> list[tuple[Tile, Tile]]:
        pairs = []
        for tile in self.tiles.values():
            if tile.owner != owner_a:
                continue
            pairs.extend((tile, other) for other in self.neighbors(tile) if other.owner == owner_b)
        return pairs


def make_world() -> World:
    # 12 home tiles, 4 rival tiles, and an offshore middleman port.
    specs = [
        (0, 0, Terrain.PORT, "Crownport", ["weaving guild", "shipyard"]),
        (1, 0, Terrain.DELTA, "North Delta", []), (0, 1, Terrain.DELTA, "South Delta", []),
        (-1, 1, Terrain.PLAIN, "River March", []), (-1, 0, Terrain.PLAIN, "Westfield", []),
        (0, -1, Terrain.HILLS, "Slate Hills", []), (1, -1, Terrain.HILLS, "High Downs", []),
        (2, -1, Terrain.FOREST, "King's Wood", []), (2, 0, Terrain.PLAIN, "Eastfield", []),
        (1, 1, Terrain.COAST, "Salt Coast", ["saltworks"]), (-1, 2, Terrain.PLAIN, "South March", []),
        (-2, 1, Terrain.HILLS, "Old Ridge", []),
        (3, 0, Terrain.PLAIN, "Rival Border", []), (4, 0, Terrain.PLAIN, "Rival Heartland", []),
        (3, -1, Terrain.FOREST, "Rival Wood", []), (4, -1, Terrain.COAST, "Rival Coast", []),
        (0, -2, Terrain.SEA, "Open Water", []),
    ]
    tiles: dict[tuple[int, int], Tile] = {}
    for q, r, terrain, name, buildings in specs:
        owner = "Crown" if (q, r) in {(0, 0), (1, 0), (0, 1), (-1, 1), (-1, 0), (0, -1), (1, -1), (2, -1), (2, 0), (1, 1), (-1, 2), (-2, 1)} else None
        if name.startswith("Rival"):
            owner = "Rival"
        tile = Tile(q, r, terrain, owner, name, buildings=buildings)
        tiles[tile.coord] = tile
    # Seed modest inventories and yields in physical units (tonnes, except kg silver).
    initial = {
        "Crownport": {"grain": 22, "silver_kg": 120},
        "North Delta": {"grain": 12}, "South Delta": {"grain": 10},
        "River March": {"grain": 5}, "King's Wood": {"timber": 18},
        "Salt Coast": {"salt": 8}, "Rival Border": {"grain": 8},
        "Rival Heartland": {"grain": 14}, "Rival Wood": {"timber": 10},
    }
    for tile in tiles.values():
        tile.goods.update(initial.get(tile.name, {}))
    return World(tiles)


def annual_harvest(world: World, autumn_levies: int = 0) -> float:
    """Produce grain; autumn levies reduce harvest labor and leave crop unharvested."""
    harvested = 0.0
    for tile in world.tiles.values():
        if tile.owner != "Crown" or tile.terrain not in (Terrain.DELTA, Terrain.PLAIN, Terrain.HILLS):
            continue
        base = {Terrain.DELTA: 18, Terrain.PLAIN: 10, Terrain.HILLS: 4}[tile.terrain]
        loss = min(0.75, autumn_levies * 0.05)
        amount = base * (1 - loss)
        tile.add("grain", amount)
        harvested += amount
    return harvested


def buy_spices(world: World, amount: float = 6.0, price_per_ton_kg: float = 8.0) -> tuple[float, float]:
    """Purchase spices at an off-map middleman port using physical silver."""
    port = world.tiles[(0, -2)]
    port.name = "Middleman Port (off-map edge)"
    port.owner = "Middleman"
    port.add("spices", 30.0)
    crown_port = world.tiles[(0, 0)]
    affordable = crown_port.goods.get("silver_kg", 0.0) / price_per_ton_kg
    bought = min(amount, port.goods["spices"], affordable)
    paid = bought * price_per_ton_kg
    port.take("spices", bought)
    crown_port.take("silver_kg", paid)
    crown_port.add("spices", bought)
    return bought, paid


def render(world: World) -> str:
    symbols = {Terrain.DELTA: "D", Terrain.PLAIN: "P", Terrain.HILLS: "H", Terrain.FOREST: "F", Terrain.COAST: "C", Terrain.PORT: "⚓", Terrain.SEA: "~"}
    lines = ["Hex map (axial q,r; labels show owner initial + terrain):"]
    for r in range(-2, 3):
        row = [t for t in world.tiles.values() if t.r == r]
        if not row:
            continue
        row.sort(key=lambda t: t.q)
        lines.append(" " * (2 - r) + "  ".join(f"{t.owner[0] if t.owner else '-'}{symbols[t.terrain]}({t.q},{t.r})" for t in row))
    return "\n".join(lines)


def main() -> None:
    world = make_world()
    print(render(world))
    print(f"\nCrown tiles: {sum(t.owner == 'Crown' for t in world.tiles.values())}")
    print(f"Shared Crown/Rival border edges: {len(world.border_pairs('Crown', 'Rival'))}")
    before = sum(t.goods.get("grain", 0) for t in world.tiles.values() if t.owner == "Crown")
    harvest = annual_harvest(world, autumn_levies=2)
    after = sum(t.goods.get("grain", 0) for t in world.tiles.values() if t.owner == "Crown")
    bought, paid = buy_spices(world)
    print(f"\nHarvest with 2 levy units pulled in autumn: {harvest:.1f} t (25% field loss)")
    print(f"Crown grain stock: {before:.1f} -> {after:.1f} t")
    print(f"Middleman purchase: {bought:.1f} t spices for {paid:.0f} kg silver")
    print(f"Crownport silver remaining: {world.tiles[(0, 0)].goods['silver_kg']:.0f} kg")


if __name__ == "__main__":
    main()
