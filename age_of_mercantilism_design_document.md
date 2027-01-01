# Game Design Document: Untitled Age of Mercantilism Grand Strategy

*Status: Living Draft / Concept Phase*  
*Target Scope: ~1450–1750 (Tight early-modern timeline)*  
*Team: Small Indie / Friends + AI-Assisted Development*

---

## 1. High-Level Vision & Core Pitch
Most grand strategy games abstract food, trade, and money into floating global prices and teleporting pools of manpower. This game strips away those abstractions to model the **physical, logistical, and biological realities** that shaped early-modern European expansion:

* **Physical Conservation of Goods:** Real units (tons of grain, kg of silver, tons burthen) rather than floating price signals. *You cannot eat a price signal.*
* **Regional Stockpiles & Spoilage:** Every province/port holds a physical warehouse. Local populations eat locally first; famines happen when bins hit zero and ships/carts cannot arrive in time.
* **Meaningful Exploration:** A fixed historical Europe paired with a **semi-randomly generated outer world** driven by climate, ocean currents, and elevation rules so players must genuinely explore and adapt rather than memorizing optimal trade routes.

---

## 2. Procedural World Generation (The Outer World)

To keep exploration exciting without producing implausible sci-fi geography, the map uses a layered **heatmap + physical rule-set** pipeline:

1. **Fixed Anchor:** Europe, the Mediterranean, and the immediate Near East are fixed and historical to anchor starting rivalries and baseline yields.
2. **Macro-Heatmaps & Regional Quotas:** Instead of hard-coded continents, land is painted using probability masks and ecological budgets (e.g., *"ensure at least X% landmass in the tropical belt"* and *"at least one fragmented archipelago zone"*).
   * *Choke-Point Variance:* Isthmuses (like Central America) and southern capes roll probabilistically, organically determining whether a campaign becomes an east-route race, a west-route race, or a series of resupply *feitorias*.
3. **Wind, Current & Rainfall Pass:**
   * Generate trade winds (east-to-west near equator) and westerlies (west-to-east in mid-latitudes), deflecting them around landmasses to form ocean gyres.
   * Rainfall drops on windward coasts (lush tropics, timber, spice/sugar potential) and leaves leeward rain shadows (deserts).
4. **Harbors & Rivers (The Escarpment Rule):**
   * Natural harbor ratings = coastal shelter (bays/estuaries) minus wave/current energy. Straight, high-surf coastlines get poor port ratings.
   * Rivers check **elevation drop** in the final 1–2 tiles before the ocean: gentle drops yield navigable estuaries; steep plateau drop-offs trigger **Cataracts / Rapids**, blocking ocean-to-river transit and forcing costly overland portage.
5. **Connectivity, Disease & Fauna Pass:**
   * **Eurasian-Connected (Old World Analogue):** Has draft animals (horses, oxen), crowd diseases, heavy metallurgy, and dense cavalry empires (Mughal/China/Ottoman analogues). Tropical zones start with endemic malaria-like disease attrition.
   * **Disconnected (New World Analogue):** No Eurasian draft animals (no native cavalry or ox-drawn plows), no crowd diseases, and no native *falciparum* malaria or tsetse equivalents. Capable of large, complex native societies, but vulnerable to Old World plagues and early European livestock monopolies.
   * **The Tsetse Flood-Fill (Regional Wildcard):** Seed a tsetse-style livestock mortality flag in humid tropical/savanna tiles south of Europe and run a BFS flood-fill constrained by climate (stopped by deserts, cold, mountains, and wide straits). Where present, horses/oxen die off, collapsing overland logistics to human porters.

---

## 3. Agriculture, Land & Seasonal Labor

The map is tiled (inspired by *Gilded Destiny*) with **automated local farming** driven by geography and seasonal labor bottlenecks:

* **Soil & Marginal Land Creep:** Tiles have soil quality tiers (river deltas, volcanic loam, plains, hills, poor soil). Farmers automatically cultivate the highest-yield tiles first. As population grows, surplus labor spills onto **marginal land**, reducing per-capita output until new crops (e.g., potatoes, maize) or trade imports relieve pressure.
* **Seasonal Labor Curve:**
  * *Winter (Dormant, ~10–20% labor):* Pop eats from stockpiles; surplus rural labor shifts to cottage industry (spinning/weaving, timber hauling).
  * *Spring (Planting, ~70–90% labor):* Missing planting windows caps the entire year's maximum harvest.
  * *Summer (Tending, ~40–50% labor):* Traditional campaigning season for feudal levies.
  * *Autumn (Harvest, 100%+ labor):* Peak demand. Pulling levies or suffering raids here causes unharvested grain to **rot in the fields**, creating a winter/spring famine months later.
* **Land Tenure Regimes:**
  * *Serfs / Feudal Levies:* Cheap to call up short-term, low yield/innovation, direct starvation risk when levied.
  * *Freeholders:* Higher yields and responsive to local price spreads, harder to force into unpaid levies.
  * *Tenant Farmers / Commercial Estates:* Shift fertile land to cash crops (wool, dyes, sugar) when food imports look reliable—creating acute vulnerability to blockades.

---

## 4. Economy, Industry & Bullion Outflow

### Real-Unit & Bulk vs. High-Value Split
* **Transport Bottleneck:** Overland cart transport consumes massive grain/feed per mile, making inland bulk grain viable only over short distances or via navigable rivers. High-value-to-weight goods (spices, silver, silk, fine dyes) are easily profitable over oceans.
* **Core Industry Tiers (~12–18 core goods):**
  1. **Food & Preservation:** Bulk grain/fish/meat + **Salt** (required to turn perishable food into naval rations and winter stockpiles).
  2. **Textiles (3 Tiers):**
     * *Basic (Homespun):* Rural winter cottage industry using local wool/flax; domestic survival only.
     * *Manufactured (Guild Broadcloth):* Urban guilds + local dyes (woad/madder); warm, durable export/barter good.
     * *Luxury Cloth:* Requires imported **silk, indigo, or cochineal**; high profit margins for trade and elite demand.
  3. **Metalworking:** Iron/Ore + Charcoal → split into **Tools** (boost farm/mine output) and **Weapons/Artillery** (forces military expansion to compete directly with domestic productivity).
  4. **Naval & Timber:** Timber + Naval Stores (hemp, tar, pitch) → Ships.
  5. **Colonial/Luxury Sinks:** Spices, sugar, coffee/tea, porcelain, dyes.

### Physical Specie & The Bullion Drain
* **Bullion (Silver & Gold)** is tracked as a **physical, conserved stockpile** (in kg/tons), not a teleporting treasury number.
* Foreign trade deficits—such as buying spices/silk/porcelain from Asian markets that do not want heavy European wool—must be physically paid with **chests of silver** loaded onto ships.
* This naturally recreates the **Ottoman middleman squeeze** and the **European bullion famine**, pushing players toward three historic solutions:
  1. Finding New World silver veins (Spanish route).
  2. Building value-add manufactured exports and running intra-Asian carrying trade (Dutch/English route).
  3. Seizing choke points and *feitorias* to control terms of trade by naval force.

### Domestic Pricing & Trade Automation
* **Local "Weeks of Supply" Pricing:** Market hubs price goods locally based on their warehouse buffer relative to target weeks of consumption ($\text{Local Price} = \text{Base Price} \times \text{Target Stockpile Factor}$). Low bins spike prices sharply, automatically attracting neighboring merchants.
* **Automated Node-to-Node Routes:** Domestic caravans/barges trigger when `(Destination Price - Source Price) > (Transport Cost + Spoilage)`.

---

## 5. Progression of International Trade

To keep early-game exploration tactile while preventing late-game micromanagement hell, oceanic trade evolves through three phases:

1. **Phase 1: Crown-Sponsored Voyages (Manual)**  
   High-risk, one-off expeditions (1–3 caravels) funded by the crown and domestic investors, loaded with physical cargo and rations. Maps/rutters are valuable physical assets.
2. **Phase 2: Merchant Guilds & Private Ventures (Semi-Automated)**  
   Once a route and *feitoria* are established, domestic merchants automatically run seasonal voyages for profit, paying customs/tariffs back to the Crown.
3. **Phase 3: Chartered Companies (Autonomous Mega-Scale)**  
   Players grant a formal **Charter** (VOC / East India Company style) over a specific ocean basin. The company raises its own capital, builds fleets, runs automated triangle trade, and pays dividends—at the cost of giving up direct control to a semi-autonomous AI actor that can wage local wars or hoard silver overseas.

---

## 6. Technical Architecture & Tick Rate

* **Tick Rate (Real-Time, Split Cadence):**
  * *Movement, combat, and ship arrivals:* Semi-weekly (2 ticks/week, ~104 ticks/year) for responsive real-time feel without excessive CPU load.
  * *Economy, stockpiles, spoilage, production:* Weekly/bi-weekly, with agriculture tied to seasonal/monthly phase checks.
* **Tech Stack Strategy:**
  * **Prototyping:** **Python** (`numpy`, `matplotlib`/`Pillow`) to build the standalone **headless world generator visualizer** and sanity-check single-region stockpile/harvest math against historical yields.
  * **Production Simulation:** **Rust** (leveraging `rayon` or `bevy_ecs`) for native, data-race-free multi-threading across thousands of tiles and stockpiles.
  * **Parallel Safety (Two-Phase Tick):**
    1. *Parallel Read/Plan Phase:* All tiles/guilds inspect last tick's stockpiles and emit trade/production deltas concurrently.
    2. *Sequential Apply Phase:* Apply deltas in a single fast pass to guarantee strict physical conservation of goods.