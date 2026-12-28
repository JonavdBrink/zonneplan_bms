"""Import and export prices per forecast slot, before and after Dutch net metering."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .const import ACTION_BUY, ACTION_CONSUME, ACTION_SELL

# Net metering (salderen) ends on 1 January 2027, 00:00 Dutch time (CET).
NET_METERING_END = datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc)
NET_METERING_END_LOCAL = datetime(2027, 1, 1)
MINIMUM_END_YEAR = 2030  # until then export pays at least half the bare import price

VAT_RATE = 0.21
PURCHASE_FEE_EUR_KWH = 0.02  # Zonneplan's inkoopvergoeding, VAT included
PRICE_SCALE = 10_000_000.0


def is_net_metered(slot_start: datetime | str | None) -> bool:
    """Whether export in this slot is still credited at the import price."""
    if isinstance(slot_start, str):
        slot_start = datetime.fromisoformat(slot_start)
    if slot_start is None:
        return True
    if slot_start.tzinfo is None:
        return slot_start < NET_METERING_END_LOCAL
    return slot_start < NET_METERING_END


def tax_excluded_price(item: dict[str, Any]) -> float | None:
    """Return the forecast price without energy tax (€/kWh), or None if unknown."""
    excluded = item.get("price_tax_excluded")
    if isinstance(excluded, dict):
        amount = excluded.get("amount")
        return None if amount is None else amount / PRICE_SCALE
    if excluded is not None:
        return float(excluded)
    if item.get("price_tax_excluded_eur_kwh") is not None:
        return float(item["price_tax_excluded_eur_kwh"])
    if item.get("electricity_price_excl_tax") is not None:  # older hourly sensor
        return item["electricity_price_excl_tax"] / PRICE_SCALE
    return None


def _with_minimum(export_price: float, market_price: float, year: int) -> float:
    """Apply the statutory 50% minimum, which negative market prices do not get."""
    if year >= MINIMUM_END_YEAR or market_price < 0:
        return export_price
    return max(export_price, 0.5 * (market_price + PURCHASE_FEE_EUR_KWH / (1.0 + VAT_RATE)))


def _export_prices_2027(
    item: dict[str, Any],
    year: int,
    is_daylight: bool,
    bonus_percent: float,
    bonus_fixed_eur_kwh: float,
) -> tuple[float, float] | None:
    """Return the export price without and with the solar bonus, or None if unknown.

    All amounts are without VAT and energy tax.
    """
    # Zonneplan ONE 2026.12.1 and later works both out per quarter hour
    if item.get("return_price") is not None and item.get("return_price_base") is not None:
        return item["return_price_base"], item["return_price"]
    if "sell_price_eur_kwh" in item:  # a saved schedule, replayed by dry_run.py
        sell_price = item["sell_price_eur_kwh"]
        return sell_price - item.get("price_bonus_eur_kwh", 0.0), sell_price

    excluded = tax_excluded_price(item)
    if excluded is None:
        return None
    # The tax-excluded price leaves out the energy tax only; it still holds VAT
    # and the purchase fee: 1.21 * EPEX + 0.02.
    market_price = (excluded - PURCHASE_FEE_EUR_KWH) / (1.0 + VAT_RATE)
    with_bonus = market_price
    # The bonus setting is VAT-inclusive, like Zonneplan's 2 cents
    eligible = market_price + bonus_fixed_eur_kwh / (1.0 + VAT_RATE)
    if is_daylight:
        # The fee is always refunded, the percentage only on a positive amount
        with_bonus = eligible * (1.0 + bonus_percent / 100.0) if eligible > 0 else eligible
    return (
        _with_minimum(market_price, market_price, year),
        _with_minimum(with_bonus, market_price, year),
    )


def slot_prices(
    item: dict[str, Any],
    price: float,
    slot_start: datetime | str | None,
    is_daylight: bool,
    bonus_percent: float,
    bonus_fixed_eur_kwh: float,
    bonus_in_arbitrage: bool,
    plan_own_use: bool,
    zonneplan_battery: bool = False,
    bonus_available: bool = True,
) -> dict[str, Any]:
    """Work out every price the planner needs for one slot.

    - buy_price_eur_kwh: what importing costs.
    - export_price_eur_kwh: what exporting really pays, solar bonus included.
    - planned_export_price_eur_kwh: the same, as far as the planning counts it.
    - battery_export_price_eur_kwh: the same for export from the battery; Zonneplan
      pays no bonus on export from its own home battery.
    - stored_value_eur_kwh: the most a stored kWh is worth in this slot.
    - sell_price_eur_kwh: what the strategies count for a discharged kWh.
    """
    bonus_available = bonus_available and (bonus_percent > 0 or bonus_fixed_eur_kwh > 0)
    net_metered = is_net_metered(slot_start)
    bonus = 0.0
    known = True
    if net_metered:
        base = price
        excluded = tax_excluded_price(item)
        bonus_base = price if excluded is None else excluded
        # Zonneplan pays no bonus when price plus fee is not positive.
        if bonus_available and is_daylight and bonus_base + bonus_fixed_eur_kwh > 0:
            bonus = round(
                (bonus_base + bonus_fixed_eur_kwh) * (1.0 + bonus_percent / 100.0) - bonus_base, 7
            )
    else:
        year = int(str(slot_start)[:4])
        export = _export_prices_2027(item, year, is_daylight, bonus_percent, bonus_fixed_eur_kwh)
        known = export is not None
        # Without a known price, 0 keeps the planner from selling at a loss.
        base, with_bonus = export or (0.0, 0.0)
        if bonus_available:
            bonus = round(with_bonus - base, 7)

    planned_export = base + bonus if bonus_in_arbitrage else base
    battery_export = base if zonneplan_battery else planned_export
    # Without net metering, a kWh used at home saves the import price, which is
    # more than exporting it pays.
    stored_value = battery_export if net_metered else max(price, battery_export)

    return {
        "price_eur_kwh": price,
        "buy_price_eur_kwh": price,
        "export_price_eur_kwh": base + bonus,
        "planned_export_price_eur_kwh": planned_export,
        "battery_export_price_eur_kwh": battery_export,
        "stored_value_eur_kwh": stored_value,
        "sell_price_eur_kwh": stored_value if plan_own_use else battery_export,
        "price_bonus_eur_kwh": bonus,
        "export_price_known": known,
    }


def sell_to_own_use(
    schedule: list[dict[str, Any]], rte_factor: float, min_profit_eur_kwh: float
) -> int:
    """Turn Sell into Consume where only own use, not export, earns the margin.

    Returns how many slots were changed.
    """
    valleys: dict[int, float] = {}
    for item in schedule:
        if item["action"] == ACTION_BUY:
            iid = item["interval_id"]
            valleys[iid] = min(item["buy_price_eur_kwh"], valleys.get(iid, float("inf")))

    changed = 0
    for item in schedule:
        if item["action"] != ACTION_SELL or (
            item["sell_price_eur_kwh"] <= item["battery_export_price_eur_kwh"]
        ):
            continue
        valley = valleys.get(item["interval_id"], float("inf"))
        if item["battery_export_price_eur_kwh"] * rte_factor - valley < min_profit_eur_kwh:
            item["action"] = ACTION_CONSUME
            changed += 1
    return changed
