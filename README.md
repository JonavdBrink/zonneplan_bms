[![HACS](https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge)](https://hacs.xyz/)
[![GitHub Release](https://img.shields.io/github/v/release/jonavdbrink/zonneplan_bms?style=for-the-badge&label=Release)](https://github.com/jonavdbrink/zonneplan_bms/releases)
![GitHub License](https://img.shields.io/github/license/jonavdbrink/zonneplan_bms?style=for-the-badge)
![stability-stable](https://img.shields.io/badge/stability-stable-red.svg?style=for-the-badge&color=red)

<p align="center">
  <img src="./images/logo.png" width="220" alt="Zonneplan Battery Optimizer">
  <h1 align="center">Zonneplan Battery Optimizer (BMS)</h1>
</p>

Repository based on: [fsaris/home-assistant-zonneplan-one](https://github.com/fsaris/home-assistant-zonneplan-one)

---

**Zonneplan Battery Optimizer** is a Home Assistant custom integration that implements an **Energy Arbitrage Scheduler** for your Battery Energy Storage System (BESS). It calculates an optimal battery charging and discharging schedule based on hourly or quarterly (15-minute) energy prices, maximizing profit by charging when prices are low (valleys) and discharging when prices are high (peaks).

---

## 🚀 Features

- **Optimal Action State**: Exposes a main sensor that dictates whether your battery should `Buy`, `Sell`, `Save`, `Consume`, or `Stop` in real-time.
- **Self-Consumption Modes**: Introduces customizable `Save` (saving solar during day) and `Consume` (consuming battery for local loads) modes on idle slots based on price multiplier percentile thresholds.
- **Native Quarterly (15-Minute) Support**: Built to dynamically detect and support both **hourly** (60-minute) and **quarter-hourly** (15-minute) price forecasts. It seamlessly scales your configuration settings (e.g. `charge_quarters` is adjusted dynamically depending on interval spacing) and evaluates state matches at exact interval resolutions.
- **Intelligent Wave-Segmentation Algorithm**: Divides the forecast into localized price "waves" to detect multiple profitable cycles within a single day.
- **Dynamic Energy Balancing**: WHSS and MPES constrain charge slots by profitable discharge slots by default. Optional **Greedy charge** allows extra grid charging for self-consumption.
- **Detailed Arbitrage Schedule**: Provides full access to the scheduled actions for every hour or quarter of the upcoming day via sensor attributes.
- **HASS UI Configuration**: Fully configurable and reconfigurable via the standard Home Assistant Integrations UI, with full backwards-compatibility.

---

## 🧠 Supported Optimization Algorithms

The Zonneplan Battery Optimizer supports two distinct optimization algorithms to schedule your home battery polymorphically. You can select your preferred algorithm directly from the Home Assistant Integration setup or reconfiguration panel.

### 1. Standard (WHSS) — Wave Heuristic Slot Scheduler (Default)
The **Standard (WHSS)** algorithm is the original and proven optimization engine of this integration. It segments the pricing timeline dynamically into distinct daily waves (cycles) and schedules slot-picking within those boundaries:

1. **Valley Detection**: Starting from the current slot, the algorithm tracks prices to find a local valley (dip). The search for a valley stops when prices recover by more than your configured minimum profit threshold (`min_profit_c_kwh`).
2. **Peak Detection**: After the local valley, the algorithm tracks prices to find a subsequent local peak (hump). This peak search stops when prices drop by more than the minimum profit threshold, indicating the end of the wave and the start of the next cycle.
3. **Threshold Check**: An interval is only deemed profitable if the maximum peak price minus the minimum valley price (after incorporating the battery's Round-Trip Efficiency) is greater than or equal to your configured minimum profit.
4. **Slot Selection (Balanced)**:
   - **Buy Slots (Grid Charging)**: Selects the cheapest slots *before* the valley within the current wave where the price is low enough to yield the required profit.
   - **Sell Slots (Grid Feeding)**: Selects the most expensive slots *after* the valley within the current wave where the price is high enough to yield the required profit.
   - By default, the scheduled charging slots are constrained by the number of available profitable discharging slots in that wave. Enable `greedy_charge` to allow extra charging for self-consumption.

---

### 2. Advanced (HSWAS) [β] — Hybrid SWA-Wave-Slot (Beta)
The **Advanced (HSWAS) [β]** algorithm is our cutting-edge, opt-in optimization solver designed for maximum resilience against high-frequency price fluctuations and extreme price volatility:

1. **Algorithm A (Chronological Wave Finder)**: Scans your price forecast sequentially using forward-sliding window moving averages (of lengths `charge_quarters` and `discharge_quarters`) to locate the most profitable wave segments. By comparing window averages instead of raw points, SWA is completely immune to transient, short-term evening spikes (eliminating wave-splitting errors) and mathematically guarantees strictly non-overlapping, chronologically correct (charge-then-discharge) cycles.
2. **Algorithm B (Slot Optimizer)**: Discards the rigid consecutive-window constraint within each SWA-demarcated wave boundary. It partitions each wave into a pre-discharge *charge pool* and a post-charge *discharge pool*, then independently schedules the absolute cheapest quarters to charge and most expensive quarters to discharge, allowing gaps (standby) in between for maximum yield.
3. **Independent (Unbalanced) Slot Quotas**: Unlike the Wave Heuristic, HSWAS does not force balancing limits (min of charge/discharge) on the selected slots, fully honoring your independent `charge_quarters` and `discharge_quarters` configuration.

---

### 3. Midpoint-Partition Extrema Strategy (MPES) [β]
The **Midpoint-Partition Extrema Strategy (MPES) [β]** is our premier, mathematically optimal optimization algorithm designed specifically to conquer "duck curve" solar price profiles and eliminate wave-splitting errors:

1. **Global Schmitt-Trigger Swing Filter**: Rather than stepping through the day chronologically, it applies a global swing filter with a hysteresis threshold (set at `1.2 * min_profit`) to detect major price valleys and peaks. Any minor midday fluctuations or high-frequency price "noise" are dynamically merged and smoothed out.
2. **Temporal Midpoint Partitioning**: Once true peaks and valleys are paired, it calculates the temporal midpoint between each pair. This midpoint acts as a clean, unbreakable chronological boundary between the charging phase (before midpoint) and the discharging phase (after midpoint).
3. **Extrema-Centered Slot Allocation**: Discards the artificial constraint of only charging *strictly before* the valley minimum. It centers slot-picking directly on the true valley (for charging) and the subsequent true peak (for discharging), picking the absolute cheapest and most expensive slots available in the segment. It is 100% chronologically safe, highly stable, and fully optimized for maximum yield on daily solar profiles.

---

## ⚙️ Configuration Parameters

During the integrations setup flow (or via **Configure**), you can customize the following settings:

| Parameter | Key / Config Name | Default | Description |
| :--- | :--- | :--- | :--- |
| **Algorithm** | `algorithm_type` | `Standard (WHSS)` | The arbitrage optimization algorithm to run. Choose between the **Standard (WHSS)** wave heuristic, the opt-in **Advanced (HSWAS) [β]** sliding-window solver, or the optimal **Midpoint Extrema (MPES) [β]** duck-curve optimizer. |
| **Forecast Entity** | `forecast_entity` | `sensor.zonneplan_current_quarter_hourly_electricity_tariff` | The Home Assistant entity that provides the electricity price forecast attribute. Supports both standard hourly and quarter-hourly formats. |
| **Minimum Profit** | `min_profit_c_kwh` | `6` | The minimum price difference (in cents per kWh) required between charge and discharge intervals to trigger an action. |
| **Charge Quarters** | `charge_quarters` | `8` | Maximum charging duration (in 15-minute quarters) allowed per price wave/interval (e.g., `8` quarters = 2 hours). |
| **Discharge Quarters** | `discharge_quarters` | `8` | Maximum discharging duration (in 15-minute quarters) allowed per price wave/interval (e.g., `8` quarters = 2 hours). |
| **Greedy Charge** | `greedy_charge` | `false` | For WHSS and MPES, allow up to the configured charge quarters even when fewer profitable discharge quarters are scheduled. Sell slots remain capped by both the discharge quota and available charge slots. HSWAS already uses independent quotas. From 2027 this option also plans charging that only pays through own use, with every algorithm (see below). |
| **Price Delta %** | `price_delta_percent` | `20` | Percentage threshold used for calculating price multipliers in attributes. This value acts as a technical guard band between your charge and discharge quantiles. |
| **Solar Bonus %** | `solar_bonus_percent` | `10` | Sell-price bonus applied between sunrise and sunset. Set to `0` to disable it. |
| **Fixed Solar Bonus** | `solar_bonus_fixed_c_kwh` | `2` | Fixed solar bonus added in cents/kWh around sunrise and sunset. Set to `0` to disable it. |
| **Zonneplan Home Battery** | `zonneplan_battery` | `false` | Your battery is Zonneplan's own: export from it gets no solar bonus. |
| **Yearly Export Sensor** | `yearly_export_entity` | – | Optional energy sensor with this calendar year's export, for the 7,500 kWh bonus limit. |
| **Charge Quantile** | `charge_multiplier_quantile` | `50.0` | Percentile (0 to 100) of the price multiplier below which solar energy is saved to the battery (`Save` action) during daytime. |
| **Discharge Quantile** | `discharge_multiplier_quantile` | `75.0` | Percentile (0 to 100) of the price multiplier above which the battery is discharged for own consumption (`Consume` action). Must be strictly higher than the Charge Quantile plus the Price Delta %. |

*Note: If you are upgrading from an older version, your existing `charge_hours` and `discharge_hours` settings are automatically converted to quarters (`hours * 4`) for seamless backwards compatibility.*

With **Greedy charge** enabled, `charge_quarters: 8` and `discharge_quarters: 4` can schedule 8 `Buy` quarters and 4 `Sell` quarters per wave instead of 4 and 4. The surplus energy can be used for household consumption; this option does not change the existing self-consumption controls or model battery capacity or household demand. Available slots, chronological boundaries, efficiency and minimum-profit conditions still apply, and a profitable discharge opportunity is still required (from 2027, own use counts as one). The option is off by default, including for existing installations.

### Buy and sell prices, before and after 1 January 2027

Dutch net metering (*salderen*) ends on 1 January 2027. The integration switches per forecast slot, on the slot's own date, so a forecast that spans New Year is planned correctly. Nothing needs to be configured.

| | Through 31 December 2026 | From 1 January 2027 |
| :--- | :--- | :--- |
| **Buy price** | All-in price | All-in price |
| **Sell price** | All-in price | Bare market price (EPEX), without VAT, energy tax and purchase fee |
| **Sell price in daylight** | All-in price plus the solar bonus, worked out on the tax-excluded price | `(EPEX + 1.65 cents) * 1.10`, without the 10% if `EPEX + 1.65 cents` is negative (1.65 cents is the 2 cents without VAT) |
| **A stored kWh is worth** | The sell price | The buy price it saves at home, or the sell price if higher. `Save` compares this with the sell price given up |

From 2027 the sell price comes from the first of these that the forecast has:

1. `return_price` and `return_price_base` (with and without the solar bonus), which the quarter-hourly sensor of Zonneplan ONE 2026.12.1 and later provides. The bonus settings then only turn the bonus on or off: set both to `0` to leave it out.
2. The tax-excluded price, using the formulas above with `EPEX = (price_tax_excluded - 0.02) / 1.21` and your bonus settings. The older hourly sensor's `electricity_price_excl_tax` works too.
3. Neither: the sell price is unknown and counts as `0`, so no `Sell` is planned; the log shows a warning.

Until 2030 the sell price is at least 50% of `EPEX + 1.65 cents`, the statutory minimum, unless EPEX is negative.

**What this means for the schedule:** selling grid energy back rarely covers the taxes paid on it, so `Sell`, and the `Buy` slots that depend on it, become rare from 2027. Charging cheaply for your own use can still pay. Enable **Greedy charge** to plan that: from 2027, with every algorithm, discharging then counts at the buy price it saves. Slots where only own use pays become `Consume`; slots where export itself earns the minimum profit stay `Sell`. Household demand is not modelled, so set `charge_quarters` to what your home uses during the expensive hours.

Zonneplan limits the solar bonus in two ways, each with its own setting:

- **7,500 kWh per calendar year**: pick a sensor with this year's export in **Yearly export sensor**, for example a Home Assistant utility meter on your export reading with a yearly cycle. Once it reaches 7,500 kWh, slots in that year get no bonus. Without a sensor the bonus has no limit.
- **No bonus on export from Zonneplan's own home battery**: turn on **Zonneplan home battery**. Discharging to the grid then counts without the bonus, while solar export still counts with it.

---

## 📊 Entity & Attributes

The integration registers a single sensor, `sensor.battery_optimizer_action` (Entity ID is dynamic based on setup).

### State
- **`Buy`**: Battery should be charging from the grid (dynamic pricing arbitrage).
- **`Sell`**: Battery should be exporting / feeding into the grid (dynamic pricing arbitrage).
- **`Save`**: Battery should be charging from own solar / saving solar (self-consumption).
- **`Consume`**: Battery should be powering the home / consuming battery (self-consumption).
- **`Stop`**: Battery should stand by (idle). Also used when the forecast is unavailable or has no slot for the current time.

### Attributes

Attributes are live only: dashboards and templates can read them, but they are not stored in the database. The state itself is. See [Keeping the Home Assistant database small](docs/recorder.md) for how to keep the history of one value, and for finding and cleaning up whatever else fills your database.

- **`intervals`**: The number of profitable arbitrage intervals/cycles currently scheduled.
- **`min_profit_required_eur_kwh`**: The configured minimum profit threshold, converted to €/kWh (e.g., `0.06`).
- **`charge_quarters`**: Configured maximum charging duration in quarters.
- **`discharge_quarters`**: Configured maximum discharging duration in quarters.
- **`greedy_charge`**: Whether extra grid charging for self-consumption is enabled (default `false`).
- **`schedule`**: A structured list mapping actions and details for each slot of the upcoming forecast:
  ```json
  [
    {
      "datetime": "2026-07-25T14:00:00+02:00",
      "price_eur_kwh": 0.28,
      "sell_price_eur_kwh": 0.33,
      "price_bonus_eur_kwh": 0.05,
      "price_multiplier": 1.15,
      "action": "Stop",
      "interval_id": 0
    },
    {
      "datetime": "2026-07-25T14:15:00+02:00",
      "price_eur_kwh": 0.18,
      "sell_price_eur_kwh": 0.22,
      "price_bonus_eur_kwh": 0.04,
      "price_multiplier": 0.74,
      "action": "Buy",
      "interval_id": 0
    }
  ]
  ```

  Each item in the `schedule` list contains:
  - **`datetime`**: The date and time of the forecast slot.
  - **`price_eur_kwh`**: The all-in price for buying electricity (€/kWh).
  - **`sell_price_eur_kwh`**: What exporting pays in this slot (€/kWh), including the solar bonus.
  - **`price_bonus_eur_kwh`**: The solar bonus included in the sell price (€/kWh), `0` outside daylight.
  - **`price_multiplier`**: Calculated price multiplier value relative to the interval's minimum.
  - **`action`**: The recommended battery action (`Buy`, `Sell`, `Save`, `Consume`, or `Stop`).
  - **`interval_id`**: The ID of the assigned chronological interval/cycle (`-1` for unassigned / gaps).

### Action: `zonneplan_peakdetect.get_schedule`

Returns the current `action`, the number of `intervals` and the full `schedule`, for use in scripts and automations:

```yaml
action: zonneplan_peakdetect.get_schedule
target:
  entity_id: sensor.battery_optimizer_action
response_variable: result
```

The schedule is then in `result['sensor.battery_optimizer_action'].schedule`.

### Diagnostics

Download the settings and the current schedule from the integration's page under **Settings → Devices & Services**, and attach the file when you report a problem.

---

## 🛠️ Requirements

1. **Home Assistant** 2025.10.1 or newer.
2. A forecast sensor (default: `sensor.zonneplan_current_quarter_hourly_electricity_tariff`) providing a `forecast` attribute containing hourly or quarterly electricity price data.
   - Supports both standard Day-Ahead schemas (`datetime` / `electricity_price`) and modern Zonneplan nested schemas (e.g., `start_date` / `price_tax_included.amount`).
   - *Example format expected in `forecast` attribute:*
     ```yaml
     forecast:
       - start_date: "2026-07-25T14:00:00+02:00"
         price_tax_included:
           amount: 2800000  # Raw integer in deci-micro-euro (€0.28/kWh)
         price_tax_excluded:
           amount: 1691600  # Used for the sell price from 2027
       - start_date: "2026-07-25T14:15:00+02:00"
         price_tax_included:
           amount: 1800000  # Automatically detects 15-minute spacing!
     ```

---

## 💾 Installation

### Method 1: HACS (Recommended)
[![Direct link to Zonneplan in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=JonavdBrink&repository=zonneplan_bms)

1. Ensure [HACS](https://hacs.xyz/) is installed.
2. Search for **Zonneplan Peak Detect** (or add `https://github.com/jonavdbrink/zonneplan_bms` as a Custom Repository under **Integration**).
3. Click **Download**.
4. **Restart** Home Assistant.
5. In Home Assistant, go to **Settings** -> **Devices & Services** -> **Add Integration**, and search for **Zonneplan Peak Detect** to configure it.

### Method 2: Manual Installation
1. Copy the `custom_components/zonneplan_peakdetect` directory from this repository into the `custom_components` directory in your Home Assistant configuration directory (e.g., `/config/custom_components/`).
2. **Restart** Home Assistant.
3. In Home Assistant, go to **Settings** -> **Devices & Services** -> **Add Integration**, search for **Zonneplan Peak Detect** and configure it.

---

## 🔄 Upgrading to 2027.1.0

Your settings, the sensor's name and its states stay the same. Dashboards and templates that read the current attributes keep working. Check these points:

- **Automations copied from the old README example:** replace `Charge` with `Save` and `Discharge` with `Consume`. The sensor never had the old two states, so those steps never ran.
- **Automations that act on `Stop`:** the sensor now also goes to `Stop` when the price forecast is lost, even briefly. To ignore short interruptions, add `for` to the trigger. This delays your reaction to every `Stop`, including planned ones:

  ```yaml
  triggers:
    - trigger: state
      entity_id: sensor.battery_optimizer_action
      to: "Stop"
      for: "00:05:00"
  ```

- **Removed attributes:** `current_price_bonus` and `current_solar_bonus_price` were always `0`. Use `price_bonus_eur_kwh` of the current slot in `schedule`; see the [example](docs/recorder.md#4-what-changed-in-202710).
- **Graphs of an attribute's history:** this history is no longer stored. A [template sensor](docs/recorder.md#4-what-changed-in-202710) can keep the history of one value.

---

## 📈 Lovelace Plotly Graph Visualization

<details>
  <summary><b>Click to expand Plotly Graph Configuration</b></summary>

You can visualize your current and upcoming BESS action schedule (with `Buy`, `Sell`, `Stop`, `Save`, and `Consume` states color-coded beautifully) over a rolling 36-hour window using the popular [Lovelace Plotly Graph Card](https://github.com/dbuezas/lovelace-plotly-graph-card).

Add the following custom card configuration to your Home Assistant dashboard:

```yaml
type: custom:plotly-graph
hours_to_show: 36
time_offset: 24h
refresh_interval: 10
disable_pinch_to_zoom: true
fn: |-
  $ex {
    /**
     * ---=== Configuration section ===---
     */
    vars.rowHeight = 50;
    vars.topMargin = 30;
    vars.bottomMargin = 95;
    vars.leftMargin = 60;
    vars.rightMargin = 20;
    vars.rowFillPercentage = 0.8;
    vars.barWidth = 40;
    vars.xAxisLineWidth = 2;
    vars.yAxisLineWidth = 2;
    vars.yGrid = false;

    vars.rowConfiigurations = {
      1: {
        'sensor': 'sensor.battery_optimizer_action',
        'displayName': 'Schedule',
      }
    };

    vars.rowValueColor = function(cv) {
      switch (cv) {
        case 1: return 'rgba(76, 175, 80, .6)';   // Buy (Green)
        case 2: return 'rgba(244, 67, 54, .6)';   // Sell (Red)
        case 3: return 'rgba(158, 158, 158, .6)'; // Stop (Grey)
        case 4: return 'rgba(255, 193, 7, .6)';   // Save (Yellow/Gold)
        case 5: return 'rgba(33, 150, 243, .6)';  // Consume (Blue)
      }
    };

    /**
     * ---=== End Configuration ===---
     */
    vars.row = 0;
    vars.yVisibility = {};

    vars.fillIntervalGaps = function (dataset, rowConfiigurations, row) {
      const xy = [];
      for (let i = 0; i < dataset.length; i++) {
        const currentEntry = dataset[i];
        xy.push([currentEntry[0], currentEntry[1]]);
        if (i < dataset.length - 1) {
          const nextEntry = dataset[i + 1];
          // Fill until next timestamp to create the "bar" effect
          xy.push([nextEntry[0], currentEntry[1]]);
        }
      }
      return xy;
    };

    vars.buildData = function (xs, ys, row, rowConfiigurations, rowValueIndex) {
      const actionMap = { 'Buy': 1, 'Sell': 2, 'Stop': 3, 'Save': 4, 'Consume': 5 };
      const displayName = rowConfiigurations[row].displayName;
      const mappedYs = ys.map((y) => (actionMap[y] !== rowValueIndex) ? null : displayName);
      const dataset = xs.map((x, i) => [x, mappedYs[i]]);
      const xy = vars.fillIntervalGaps(dataset, rowConfiigurations, row);
      return {
        xs: xy.map(item => item[0]),
        ys: xy.map(item => item[1])
      };
    };

    vars.calculateYDomain = function (layouty, row, yincrement) {
      return [((layouty - 1) * yincrement), (layouty * yincrement * vars.rowFillPercentage)];
    };
  }
entities:
  - entity: ''
    internal: true
    fn: |-
      $fn ({ vars }) => {
        vars.row++;
        vars.rowValueIndex = 0;
        vars.valueToPush = {};
      }
  - entity: sensor.battery_optimizer_action
    attribute: schedule
    fn: $fn ({ vars }) => { vars.rowValueIndex++; }
    name: Buy
    yaxis: y1
    filters:
      - fn: |-
          ({xs, ys, vars, meta, states, statistics, hass}) => {
            const entity = hass.states['sensor.battery_optimizer_action'];
            const s = entity?.attributes?.schedule || [];
            return vars.buildData(s.map(i => new Date(i.datetime).getTime()), s.map(i => i.action), vars.row, vars.rowConfiigurations, vars.rowValueIndex);
          }
      - fn: |-
          ({xs, ys, vars, meta, states, statistics, hass}) => {
            vars.valueToPush[vars.rowValueIndex] = ys.includes(vars.rowConfiigurations[vars.row].displayName);
          }
    line:
      width: $ex vars.barWidth
      color: $ex vars.rowValueColor(1)
  - entity: sensor.battery_optimizer_action
    attribute: schedule
    fn: $fn ({ vars }) => { vars.rowValueIndex++; }
    name: Sell
    yaxis: y1
    filters:
      - fn: |-
          ({xs, ys, vars, meta, states, statistics, hass}) => {
            const entity = hass.states["sensor.battery_optimizer_action"];
            const s = entity?.attributes?.schedule || [];
            return vars.buildData(s.map(i => new Date(i.datetime).getTime()), s.map(i => i.action), vars.row, vars.rowConfiigurations, vars.rowValueIndex);
          }
      - fn: |-
          ({xs, ys, vars, meta, states, statistics, hass}) => {
            vars.valueToPush[vars.rowValueIndex] = ys.includes(vars.rowConfiigurations[vars.row].displayName);
          }
    line:
      width: $ex vars.barWidth
      color: $ex vars.rowValueColor(2)
  - entity: sensor.battery_optimizer_action
    attribute: schedule
    fn: $fn ({ vars }) => { vars.rowValueIndex++; }
    name: Stop
    yaxis: y1
    filters:
      - fn: |-
          ({xs, ys, vars, meta, states, statistics, hass}) => {
            const entity = hass.states["sensor.battery_optimizer_action"];
            const s = entity?.attributes?.schedule || [];
            return vars.buildData(s.map(i => new Date(i.datetime).getTime()), s.map(i => i.action), vars.row, vars.rowConfiigurations, vars.rowValueIndex);
          }
      - fn: |-
          ({xs, ys, vars, meta, states, statistics, hass}) => {
            vars.valueToPush[vars.rowValueIndex] = ys.includes(vars.rowConfiigurations[vars.row].displayName);
          }
    line:
      width: $ex vars.barWidth
      color: $ex vars.rowValueColor(3)
  - entity: sensor.battery_optimizer_action
    attribute: schedule
    fn: $fn ({ vars }) => { vars.rowValueIndex++; }
    name: Save
    yaxis: y1
    filters:
      - fn: |-
          ({xs, ys, vars, meta, states, statistics, hass}) => {
            const entity = hass.states["sensor.battery_optimizer_action"];
            const s = entity?.attributes?.schedule || [];
            return vars.buildData(s.map(i => new Date(i.datetime).getTime()), s.map(i => i.action), vars.row, vars.rowConfiigurations, vars.rowValueIndex);
          }
      - fn: |-
          ({xs, ys, vars, meta, states, statistics, hass}) => {
            vars.valueToPush[vars.rowValueIndex] = ys.includes(vars.rowConfiigurations[vars.row].displayName);
          }
    line:
      width: $ex vars.barWidth
      color: $ex vars.rowValueColor(4)
  - entity: sensor.battery_optimizer_action
    attribute: schedule
    fn: $fn ({ vars }) => { vars.rowValueIndex++; }
    name: Consume
    yaxis: y1
    filters:
      - fn: |-
          ({xs, ys, vars, meta, states, statistics, hass}) => {
            const entity = hass.states["sensor.battery_optimizer_action"];
            const s = entity?.attributes?.schedule || [];
            return vars.buildData(s.map(i => new Date(i.datetime).getTime()), s.map(i => i.action), vars.row, vars.rowConfiigurations, vars.rowValueIndex);
          }
      - fn: |-
          ({xs, ys, vars, meta, states, statistics, hass}) => {
            vars.valueToPush[vars.rowValueIndex] = ys.includes(vars.rowConfiigurations[vars.row].displayName);
            vars.yVisibility[vars.row] = vars.valueToPush;
          }
    line:
      width: $ex vars.barWidth
      color: $ex vars.rowValueColor(5)
  - entity: ''
    name: Now
    yaxis: y2
    showlegend: false
    line:
      width: 1
      dash: dot
      color: white
    x: $ex [Date.now(), Date.now()]
    'y':
      - 0
      - 1
layout:
  fn: |-
    $fn({ vars }) => {
      vars.rowConfiigurationsVisible = 1;
      vars.rowVisibility = [true];
      vars.yincrement = 1;
      vars.rowDomain = [vars.calculateYDomain(1, 1, 1)];
    }
  margin:
    t: $ex vars.topMargin
    b: $ex vars.bottomMargin
    l: $ex vars.leftMargin
    r: $ex vars.rightMargin
  height: $ex (vars.rowHeight * 1) + vars.topMargin + vars.bottomMargin
  yaxis:
    fn: $fn ({ vars }) => { vars.layouty = 1; }
    domain: $ex vars.rowDomain[0]
    linewidth: $ex vars.yAxisLineWidth
    showgrid: $ex vars.yGrid
    tickvals:
      - 0
    fixedrange: true
  yaxis2:
    visible: false
    fixedrange: true
  xaxis:
    type: date
    linewidth: $ex vars.xaxisLineWidth
    dtick: 10800000
    tickangle: -45
grid_options:
  columns: full
```
</details>

---

## 🤖 Automation Example

<details>
  <summary><b>Click to expand Home Assistant Automation Example</b></summary>

Use the state of the Battery Optimizer sensor in your Home Assistant automations to automatically trigger battery controls (e.g. for Victron ESS, Solax, Growatt, Huawei BESS).

```yaml
alias: "Battery - Grid Arbitrage Control"
description: "Automatically charge, discharge, save solar, or idle the home battery based on Zonneplan BMS schedule"
trigger:
  - platform: state
    entity_id: sensor.battery_optimizer_action
    to: null # Only when the action changes, not when an attribute does
condition: []
action:
  - choose:
      - conditions:
          - condition: state
            entity_id: sensor.battery_optimizer_action
            state: "Buy"
        sequence:
          - service: number.set_value
            target:
              entity_id: number.battery_grid_charge_limit
            data:
              value: 100
          - service: select.select_option
            target:
              entity_id: select.battery_mode
            data:
              option: "Charge from grid"
              
      - conditions:
          - condition: state
            entity_id: sensor.battery_optimizer_action
            state: "Sell"
        sequence:
          - service: select.select_option
            target:
              entity_id: select.battery_mode
            data:
              option: "Export to grid"

      - conditions:
          - condition: state
            entity_id: sensor.battery_optimizer_action
            state: "Save"
        sequence:
          - service: select.select_option
            target:
              entity_id: select.battery_mode
            data:
              option: "Self-consumption" # Save solar in the battery

      - conditions:
          - condition: state
            entity_id: sensor.battery_optimizer_action
            state: "Consume"
        sequence:
          - service: select.select_option
            target:
              entity_id: select.battery_mode
            data:
              option: "Self-consumption" # Discharge to cover local household consumption
              
      - conditions:
          - condition: state
            entity_id: sensor.battery_optimizer_action
            state: "Stop"
        sequence:
          - service: select.select_option
            target:
              entity_id: select.battery_mode
            data:
              option: "Idle"
mode: restart
```
</details>

---

## 📄 License

This project is licensed under the MIT License - see the LICENSE file for details.
