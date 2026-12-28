"""Buy and sell prices around the end of Dutch net metering (1 January 2027)."""
from datetime import datetime, timedelta, timezone

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.zonneplan_peakdetect.const import (
    ACTION_BUY,
    ACTION_CONSUME,
    ACTION_SAVE,
    ACTION_SELL,
    ALGORITHM_HSWAS,
    ALGORITHM_MPES,
    ALGORITHM_WHSS,
    CONF_ALGORITHM,
    CONF_CHARGE_QUARTERS,
    CONF_DISCHARGE_QUARTERS,
    CONF_FORECAST_ENTITY,
    CONF_GREEDY_CHARGE,
    CONF_MIN_PROFIT,
    CONF_RTE_PERCENT,
    CONF_YEARLY_EXPORT_ENTITY,
    CONF_ZONNEPLAN_BATTERY,
    DOMAIN,
)
from custom_components.zonneplan_peakdetect.pricing import is_net_metered, slot_prices
from dry_run import calculate_action_schedule

ALGORITHMS = [ALGORITHM_WHSS, ALGORITHM_HSWAS, ALGORITHM_MPES]
ENERGY_TAX_INCL_VAT = 0.11
CET = timezone(timedelta(hours=1))
# Night valley, then an evening peak
NORMAL = [0.10, 0.08, 0.06, 0.05, 0.05, 0.12, 0.25, 0.28, 0.27, 0.20]
EXTREME = [0.10, 0.08, 0.06, 0.05, 0.05, 0.12, 0.60, 0.70, 0.65, 0.20]


def slot(start, epex, old_sensor=False):
    excluded = round((1.21 * epex + 0.02) * 10_000_000)
    included = excluded + round(ENERGY_TAX_INCL_VAT * 10_000_000)
    if old_sensor:
        return {
            "datetime": start.isoformat(),
            "electricity_price": included,
            "electricity_price_excl_tax": excluded,
        }
    return {
        "start_date": start.isoformat(),
        "price_tax_included": {"amount": included},
        "price_tax_excluded": {"amount": excluded},
    }


def forecast(start, epex_prices, **kwargs):
    return [slot(start + timedelta(hours=i), p, **kwargs) for i, p in enumerate(epex_prices)]


def prices(item, price, start, daylight=False, in_arbitrage=True, own_use=False):
    return slot_prices(item, price, start, daylight, 10.0, 0.02, in_arbitrage, own_use)


@pytest.mark.parametrize(
    ("start", "expected"),
    [
        ("2026-12-31T23:45:00+01:00", True),
        ("2027-01-01T00:00:00+01:00", False),
        ("2026-12-31T22:45:00+00:00", True),
        ("2026-12-31T23:00:00Z", False),
        ("2026-12-31T23:45:00", True),
        ("2027-01-01T00:00:00", False),
        (None, True),
    ],
)
def test_net_metering_ends_at_dutch_midnight(start, expected):
    assert is_net_metered(start) is expected


@pytest.mark.parametrize("old_sensor", [False, True])
@pytest.mark.parametrize(
    ("day", "daylight", "expected"),
    [
        (datetime(2026, 12, 31, 12, tzinfo=CET), False, 0.251),
        (datetime(2026, 12, 31, 12, tzinfo=CET), True, 0.251 + (0.141 + 0.02) * 1.1 - 0.141),
        (datetime(2027, 1, 1, 12, tzinfo=CET), False, 0.10),
        (datetime(2027, 1, 1, 12, tzinfo=CET), True, (0.10 + 0.02 / 1.21) * 1.1),
    ],
)
def test_export_price(day, daylight, expected, old_sensor):
    result = prices(slot(day, 0.10, old_sensor), 0.251, day, daylight)
    assert result["buy_price_eur_kwh"] == 0.251
    assert result["export_price_eur_kwh"] == pytest.approx(expected)
    assert result["sell_price_eur_kwh"] == pytest.approx(expected)


@pytest.mark.parametrize(("epex", "expected"), [(-0.01, (-0.01 + 0.02 / 1.21) * 1.1), (-0.017, -0.017 + 0.02 / 1.21), (-0.03, -0.03 + 0.02 / 1.21)])
def test_only_the_fee_is_refunded_when_market_price_plus_fee_is_negative(epex, expected):
    day = datetime(2027, 6, 1, 12, tzinfo=CET)
    result = prices(slot(day, epex), 0.10, day, daylight=True)
    assert result["export_price_eur_kwh"] == pytest.approx(expected, abs=1e-6)


def test_bonus_left_out_of_planning_is_still_reported():
    day = datetime(2027, 1, 1, 12, tzinfo=CET)
    result = prices(slot(day, 0.10), 0.251, day, daylight=True, in_arbitrage=False)
    assert result["sell_price_eur_kwh"] == pytest.approx(0.10)
    assert result["export_price_eur_kwh"] == pytest.approx((0.10 + 0.02 / 1.21) * 1.1)
    assert result["price_bonus_eur_kwh"] == pytest.approx((0.10 + 0.02 / 1.21) * 1.1 - 0.10, abs=1e-6)


@pytest.mark.parametrize("algorithm", ALGORITHMS)
@pytest.mark.parametrize(
    ("year", "epex", "greedy", "buys", "sells"),
    [
        (2026, NORMAL, False, True, True),
        (2027, NORMAL, False, False, False),  # the spread no longer covers the taxes
        (2027, NORMAL, True, True, False),  # own use still pays
        (2027, EXTREME, False, True, True),  # a high enough peak still pays
        (2027, EXTREME, True, True, True),
    ],
)
def test_schedule(algorithm, year, epex, greedy, buys, sells):
    schedule, _ = calculate_action_schedule(
        forecast(datetime(year, 1, 10, tzinfo=CET), epex),
        charge_quarters=2,
        discharge_quarters=2,
        algorithm_type=algorithm,
        greedy_charge=greedy,
    )
    actions = [item["action"] for item in schedule]
    assert (ACTION_BUY in actions) is buys
    assert (ACTION_SELL in actions) is sells
    if buys and not sells:
        assert [actions[7], actions[8]] == [ACTION_CONSUME] * 2
        assert actions.index(ACTION_BUY) < 7


def test_save_compares_the_import_price_saved_with_the_export_given_up():
    """A spread too small to store solar under net metering pays off in 2027."""
    epex = [0.11] * 9 + [0.10] * 6 + [0.13] * 5
    for year, saves in ((2026, False), (2027, True)):
        for greedy in (False, True):
            schedule, _ = calculate_action_schedule(
                forecast(datetime(year, 1, 10, tzinfo=CET), epex), greedy_charge=greedy
            )
            assert any(i["action"] == ACTION_SAVE for i in schedule) is saves


def test_own_use_slots_count_towards_consume_quarters():
    schedule, _ = calculate_action_schedule(
        forecast(datetime(2027, 1, 10, tzinfo=CET), NORMAL),
        charge_quarters=2,
        discharge_quarters=2,
        consume_quarters=2,
        greedy_charge=True,
    )
    assert sum(i["action"] == ACTION_CONSUME for i in schedule) == 2


def test_multiplier_does_not_drop_at_new_year():
    """Equal market prices give equal multipliers on both sides of midnight."""
    schedule, _ = calculate_action_schedule(
        forecast(datetime(2026, 12, 31, 20, tzinfo=CET), [0.10] * 8),
        solar_bonus_percent=0,
        solar_bonus_fixed_c_kwh=0,
    )
    assert {item["price_multiplier"] for item in schedule} == {1.0}
    assert [item["sell_price_eur_kwh"] for item in schedule] == pytest.approx([0.251] * 4 + [0.10] * 4)


def test_saved_schedule_replays_with_the_same_sell_prices():
    first, _ = calculate_action_schedule(forecast(datetime(2027, 1, 10, tzinfo=CET), EXTREME))
    again, _ = calculate_action_schedule(first)
    assert [i["sell_price_eur_kwh"] for i in again] == pytest.approx(
        [i["sell_price_eur_kwh"] for i in first], abs=1e-6
    )


async def setup_sensor(hass, data, **options):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_FORECAST_ENTITY: "sensor.test_forecast",
            CONF_CHARGE_QUARTERS: 8,
            CONF_DISCHARGE_QUARTERS: 8,
            CONF_RTE_PERCENT: 20,
            CONF_MIN_PROFIT: 6,
            **options,
        },
    )
    entry.add_to_hass(hass)
    hass.states.async_set("sensor.test_forecast", "0.10", {"forecast": data})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return hass.states.get("sensor.battery_optimizer_action").attributes["schedule"]


@pytest.mark.parametrize("algorithm", ALGORITHMS)
@pytest.mark.parametrize("greedy", [False, True])
async def test_live_sensor_2027(hass, freezer, algorithm, greedy):
    freezer.move_to("2027-01-09T23:00:00+00:00")
    schedule = await setup_sensor(
        hass,
        forecast(datetime(2027, 1, 10, tzinfo=CET), NORMAL),
        **{CONF_ALGORITHM: algorithm, CONF_GREEDY_CHARGE: greedy},
    )
    actions = [item["action"] for item in schedule]
    assert (ACTION_BUY in actions) is greedy
    assert ACTION_SELL not in actions
    for item, epex in zip(schedule, NORMAL):
        assert item["sell_price_eur_kwh"] - item["price_bonus_eur_kwh"] == pytest.approx(epex, abs=1e-6)


async def test_live_sensor_without_tax_excluded_price_never_sells(hass, freezer, caplog):
    freezer.move_to("2027-01-09T23:00:00+00:00")
    data = forecast(datetime(2027, 1, 10, tzinfo=CET), EXTREME)
    for item in data:
        del item["price_tax_excluded"]
    schedule = await setup_sensor(hass, data)
    assert ACTION_SELL not in [item["action"] for item in schedule]
    assert caplog.text.count("has no return price or tax-excluded price") == 1


def test_zonneplan_battery_gets_no_bonus_but_solar_does():
    day = datetime(2027, 6, 1, 12, tzinfo=CET)
    result = slot_prices(slot(day, 0.10), 0.251, day, True, 10.0, 0.02, True, False, True)
    assert result["sell_price_eur_kwh"] == pytest.approx(0.10)
    assert result["planned_export_price_eur_kwh"] == pytest.approx((0.10 + 0.02 / 1.21) * 1.1)


@pytest.mark.parametrize(
    ("state", "unit", "limited"),
    [
        ("7499", "kWh", False),
        ("7500", "kWh", True),
        ("7500000", "Wh", True),
        ("7.5", "MWh", True),
        ("unavailable", "kWh", False),
        ("9000", "W", False),
    ],
)
async def test_yearly_bonus_limit(hass, freezer, state, unit, limited):
    """The limit stops the bonus this year; slots in the next year get it again."""
    freezer.move_to("2026-12-30T23:00:00+00:00")
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    hass.config.latitude, hass.config.longitude = 52.1, 5.18
    hass.states.async_set("sensor.export", state, {"unit_of_measurement": unit})
    schedule = await setup_sensor(
        hass,
        forecast(datetime(2026, 12, 31, tzinfo=CET), [0.10] * 48),
        **{CONF_YEARLY_EXPORT_ENTITY: "sensor.export"},
    )
    assert schedule[12]["price_bonus_eur_kwh"] == (0 if limited else pytest.approx(0.0361))
    assert schedule[36]["price_bonus_eur_kwh"] == pytest.approx((0.10 + 0.02 / 1.21) * 1.1 - 0.10, abs=1e-6)
    attributes = hass.states.get("sensor.battery_optimizer_action").attributes
    assert attributes["solar_bonus_limit_reached"] is limited


async def test_bonus_settings_can_be_set_and_cleared(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_YEARLY_EXPORT_ENTITY: "sensor.export"})
    entry.add_to_hass(hass)
    for user_input in (
        {CONF_YEARLY_EXPORT_ENTITY: "sensor.other", CONF_ZONNEPLAN_BATTERY: True},
        {CONF_ZONNEPLAN_BATTERY: False},
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
        assert result["reason"] == "reconfigure_successful"
        assert entry.data.get(CONF_YEARLY_EXPORT_ENTITY) == user_input.get(CONF_YEARLY_EXPORT_ENTITY)
        assert entry.data[CONF_ZONNEPLAN_BATTERY] is user_input[CONF_ZONNEPLAN_BATTERY]


@pytest.mark.parametrize(
    ("year", "epex", "expected"),
    [
        (2027, 0.01, (0.01 + 0.02 / 1.21) / 2),  # raised to the minimum
        (2027, 0.05, 0.05),  # already above it
        (2027, -0.001, -0.001),  # no minimum at negative prices
        (2029, 0.01, (0.01 + 0.02 / 1.21) / 2),
        (2030, 0.01, 0.01),
    ],
)
def test_statutory_minimum(year, epex, expected):
    day = datetime(year, 1, 10, 2, tzinfo=CET)
    result = prices(slot(day, epex), 0.15, day)
    assert result["export_price_eur_kwh"] == pytest.approx(expected)


@pytest.mark.parametrize(
    ("bonus", "available", "battery", "export", "sell"),
    [
        ((10.0, 0.02), True, False, 0.13, 0.13),
        ((10.0, 0.02), True, True, 0.13, 0.09),
        ((10.0, 0.02), False, False, 0.09, 0.09),  # yearly limit reached
        ((0.0, 0.0), True, False, 0.09, 0.09),  # bonus switched off
    ],
)
def test_forecast_return_prices_take_precedence(bonus, available, battery, export, sell):
    """Also outside our own daylight window: Zonneplan ONE decides on the bonus."""
    day = datetime(2027, 1, 10, 12, tzinfo=CET)
    item = {**slot(day, 0.10), "return_price": 0.13, "return_price_base": 0.09}
    result = slot_prices(item, 0.251, day, False, *bonus, True, False, battery, available)
    assert result["export_price_eur_kwh"] == pytest.approx(export)
    assert result["sell_price_eur_kwh"] == pytest.approx(sell)


def test_forecast_return_prices_are_not_used_under_net_metering():
    day = datetime(2026, 12, 31, 12, tzinfo=CET)
    item = {**slot(day, 0.10), "return_price": 0.13, "return_price_base": 0.09}
    assert prices(item, 0.251, day)["export_price_eur_kwh"] == 0.251
