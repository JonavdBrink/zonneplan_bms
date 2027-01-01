"""What the sensor costs the recorder: rows, attribute size and state writes."""
from datetime import datetime, timedelta

import pytest
from homeassistant.components.recorder.db_schema import (
    MAX_STATE_ATTRS_BYTES,
    StateAttributes,
    States,
    StatesMeta,
)
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.json import json_bytes
from homeassistant.helpers.recorder import session_scope
from homeassistant.util.json import json_loads
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.zonneplan_peakdetect.const import (
    CONF_FORECAST_ENTITY,
    DOMAIN,
    SERVICE_GET_SCHEDULE,
)
from custom_components.zonneplan_peakdetect.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.zonneplan_peakdetect.sensor import BatteryOptimizerSensor

ENTITY = "sensor.battery_optimizer_action"
SOURCE = "sensor.test_forecast"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """Start the recorder before the custom integrations."""
    yield


@pytest.fixture
def forecast(october4_forecast):
    """Quarter-hour prices in Zonneplan ONE's own format."""
    return [
        {
            "start_date": datetime.fromisoformat(item["datetime"]),
            "price_tax_included": {"amount": round(item["price_eur_kwh"] * 10_000_000)},
            "price_tax_excluded": {"amount": round(item["price_tax_excluded"] * 10_000_000)},
        }
        for item in october4_forecast
    ]


@pytest.fixture
def calculations(monkeypatch):
    """Count how often the schedule is calculated."""
    calls = []
    original = BatteryOptimizerSensor._calculate_action_schedule

    def counted(self, data):
        calls.append(1)
        return original(self, data)

    monkeypatch.setattr(BatteryOptimizerSensor, "_calculate_action_schedule", counted)
    return calls


async def tick(hass, freezer, moment):
    """Move the clock to just after the moment, clear of the timer's own sub-second offset."""
    moment += timedelta(seconds=1)
    freezer.move_to(moment)
    async_fire_time_changed(hass, moment)
    await hass.async_block_till_done()


async def setup_entry(hass, freezer, forecast):
    freezer.move_to(forecast[0]["start_date"])
    hass.states.async_set(SOURCE, "0", {"forecast": forecast})
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_FORECAST_ENTITY: SOURCE})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_attributes_are_live_but_not_recorded(hass, freezer, forecast, caplog):
    await setup_entry(hass, freezer, forecast)
    await async_wait_recording_done(hass)

    live = hass.states.get(ENTITY).attributes
    assert len(live["schedule"]) == len(forecast)
    assert len(json_bytes(dict(live))) > MAX_STATE_ATTRS_BYTES

    with session_scope(hass=hass, read_only=True) as session:
        recorded = (
            session.query(States.state, StateAttributes.shared_attrs)
            .join(StateAttributes, States.attributes_id == StateAttributes.attributes_id)
            .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
            .filter(StatesMeta.entity_id == ENTITY)
            .all()
        )
    assert [state for state, _ in recorded] == [hass.states.get(ENTITY).state]
    assert json_loads(recorded[0].shared_attrs) == {"friendly_name": live["friendly_name"]}
    # The fake source is not Zonneplan ONE's sensor and may be too large itself
    too_large = [r.getMessage() for r in caplog.records if "exceed maximum size" in r.getMessage()]
    assert not [message for message in too_large if ENTITY in message]


async def test_fast_source_updates_do_not_write_states(hass, freezer, forecast, calculations):
    """The source's price may change every second; the plan depends on its forecast."""
    await setup_entry(hass, freezer, forecast)
    start = forecast[0]["start_date"]
    await tick(hass, freezer, start)  # the quarter that starts at setup
    calculations.clear()
    changes = []

    @callback
    def count(event):
        if event.data["entity_id"] == ENTITY:
            changes.append(event)

    hass.bus.async_listen("state_changed", count)

    for second in range(2, 300):
        freezer.move_to(start + timedelta(seconds=second))
        hass.states.async_set(SOURCE, str(second), {"forecast": list(forecast)})
        async_fire_time_changed(hass, start + timedelta(seconds=second))
        await hass.async_block_till_done()
    assert not calculations
    assert not changes

    hass.states.async_set(SOURCE, "0", {"forecast": forecast[:-1]})
    await hass.async_block_till_done()
    assert len(calculations) == 1
    assert len(changes) == 1


async def test_action_follows_the_schedule_every_quarter(hass, freezer, forecast, calculations):
    await setup_entry(hass, freezer, forecast)
    await tick(hass, freezer, forecast[0]["start_date"])
    calculations.clear()
    schedule = hass.states.get(ENTITY).attributes["schedule"]
    # The fixture has one slot twice; the sensor uses the first of the two
    slots = {}
    for item in schedule:
        slots.setdefault(item["datetime"], item)
    day = list(slots.values())[1:97]
    for count, item in enumerate(day, start=1):
        await tick(hass, freezer, item["datetime"])
        assert len(calculations) == count
        assert hass.states.get(ENTITY).state == item["action"]
    assert len({item["action"] for item in day}) > 1


async def test_recovers_when_the_forecast_returns(hass, freezer, forecast, calculations):
    await setup_entry(hass, freezer, forecast)
    hass.states.async_set(SOURCE, "unavailable")
    await hass.async_block_till_done()
    calculations.clear()
    hass.states.async_set(SOURCE, "0", {"forecast": forecast})
    await hass.async_block_till_done()
    assert len(calculations) == 1


@pytest.mark.parametrize("lost", ["unavailable", "removed", "empty", "past"])
async def test_stops_without_a_usable_forecast(hass, freezer, forecast, lost):
    """An earlier Sell or Buy must not keep running when the forecast is gone."""
    await setup_entry(hass, freezer, forecast)
    schedule = hass.states.get(ENTITY).attributes["schedule"]
    active = next(item for item in schedule if item["action"] == "Buy")
    await tick(hass, freezer, active["datetime"])
    assert hass.states.get(ENTITY).state == "Buy"

    if lost == "unavailable":
        hass.states.async_set(SOURCE, "unavailable")
    elif lost == "removed":
        hass.states.async_remove(SOURCE)
    elif lost == "empty":
        hass.states.async_set(SOURCE, "0", {"forecast": []})
    else:
        await tick(hass, freezer, forecast[-1]["start_date"] + timedelta(hours=1))
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.state == "Stop"
    if lost != "past":
        assert state.attributes["schedule"] == []
        assert state.attributes["intervals"] == 0

        await tick(hass, freezer, active["datetime"])
        hass.states.async_set(SOURCE, "0", {"forecast": forecast})
        await hass.async_block_till_done()
        assert hass.states.get(ENTITY).state == "Buy"


async def test_get_schedule_action(hass, freezer, forecast):
    await setup_entry(hass, freezer, forecast)
    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_GET_SCHEDULE,
        target={"entity_id": ENTITY},
        blocking=True,
        return_response=True,
    )
    result = response[ENTITY]
    assert result["action"] == hass.states.get(ENTITY).state
    assert len(result["schedule"]) == len(forecast)
    assert result["schedule"][0]["datetime"] == forecast[0]["start_date"].isoformat()
    assert json_loads(json_bytes(response)) == response


async def test_diagnostics(hass, freezer, forecast):
    entry = await setup_entry(hass, freezer, forecast)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["config"][CONF_FORECAST_ENTITY] == SOURCE
    assert result["states"][0]["attributes"]["schedule"]


async def test_only_one_entity_and_no_polling(hass, freezer, forecast):
    """A new entity needs its own look at what it costs the recorder."""
    entry = await setup_entry(hass, freezer, forecast)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert [entity.entity_id for entity in entities] == [ENTITY]
    assert hass.data["entity_components"]["sensor"].get_entity(ENTITY).should_poll is False
