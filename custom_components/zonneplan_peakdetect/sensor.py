
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, MATCH_ALL, UnitOfEnergy
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_change
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter

from .const import (
    ACTION_SAVE,
    ACTION_CONSUME,
    ACTION_BUY,
    ACTION_SELL,
    ACTION_STOP,
    CONF_CHARGE_QUARTERS,
    CONF_DISCHARGE_QUARTERS,
    CONF_GREEDY_CHARGE,
    CONF_CONSUME_QUARTERS,
    CONF_SAVE_QUARTERS,
    DEFAULT_CONSUME_QUARTERS,
    DEFAULT_SAVE_QUARTERS,
    CONF_FORECAST_ENTITY,
    CONF_MIN_PROFIT,
    CONF_RTE_PERCENT,
    CONF_ALGORITHM,
    CONF_MULTIPLIER_ALGORITHM,
    CONF_SOLAR_BONUS_PERCENT,
    CONF_SOLAR_BONUS_FIXED_C_KWH,
    CONF_SOLAR_BONUS_IN_ARBITRAGE,
    CONF_ZONNEPLAN_BATTERY,
    CONF_YEARLY_EXPORT_ENTITY,
    DEFAULT_ZONNEPLAN_BATTERY,
    SOLAR_BONUS_YEARLY_LIMIT_KWH,
    CONF_CHARGE_QUANTILE,
    CONF_DISCHARGE_QUANTILE,
    DEFAULT_ALGORITHM,
    DEFAULT_GREEDY_CHARGE,
    DEFAULT_MULTIPLIER_ALGORITHM,
    DEFAULT_CENTS,
    DEFAULT_PERCENTAGE,
    DEFAULT_SOLAR_BONUS_PERCENT,
    DEFAULT_SOLAR_BONUS_FIXED_C_KWH,
    DEFAULT_SOLAR_BONUS_IN_ARBITRAGE,
    DEFAULT_CHARGE_QUANTILE,
    DEFAULT_DISCHARGE_QUANTILE,
    MULTIPLIER_CPWL,
    MULTIPLIER_BLOCK,
    DOMAIN,
    LOGGER,
)
from .pricing import sell_to_own_use, slot_prices
from .strategies import get_arbitrage_strategy

SENSOR_DESCRIPTION = SensorEntityDescription(
    key="Action",
    name="Battery Optimizer",
    icon="mdi:battery-sync",
)


async def async_setup_entry(hass: HomeAssistant, config_entry: Any, async_add_entities: Any) -> None:
    """Set up the Battery Optimizer Sensor."""
    config = config_entry.data
    
    forecast_entity_id = config.get(CONF_FORECAST_ENTITY)
    
    # Backwards compatibility fallback from charge_hours to charge_quarters
    charge_quarters = config.get(CONF_CHARGE_QUARTERS)
    if charge_quarters is None:
        charge_quarters = config.get("charge_hours", 2) * 4

    discharge_quarters = config.get(CONF_DISCHARGE_QUARTERS)
    if discharge_quarters is None:
        discharge_quarters = config.get("discharge_hours", 2) * 4

    consume_quarters = config.get(
        CONF_CONSUME_QUARTERS,
        config.get(CONF_DISCHARGE_QUARTERS, DEFAULT_CONSUME_QUARTERS)
    )
    save_quarters = config.get(CONF_SAVE_QUARTERS, DEFAULT_SAVE_QUARTERS)

    price_delta_percent = config.get(CONF_RTE_PERCENT)
    if price_delta_percent is None:
        price_delta_percent = config.get("price_delta_threshold_percent")
    if price_delta_percent is None:
        price_delta_percent = DEFAULT_PERCENTAGE

    min_profit_c_kwh = config.get(CONF_MIN_PROFIT)
    if min_profit_c_kwh is None:
        min_profit_c_kwh = DEFAULT_CENTS

    algorithm_type = config.get(CONF_ALGORITHM, DEFAULT_ALGORITHM)
    multiplier_type = config.get(CONF_MULTIPLIER_ALGORITHM, DEFAULT_MULTIPLIER_ALGORITHM)
    solar_bonus_percent = config.get(CONF_SOLAR_BONUS_PERCENT, DEFAULT_SOLAR_BONUS_PERCENT)
    solar_bonus_fixed_c_kwh = config.get(
        CONF_SOLAR_BONUS_FIXED_C_KWH,
        DEFAULT_SOLAR_BONUS_FIXED_C_KWH,
    )
    charge_multiplier_quantile = config.get(CONF_CHARGE_QUANTILE, DEFAULT_CHARGE_QUANTILE)
    discharge_multiplier_quantile = config.get(CONF_DISCHARGE_QUANTILE, DEFAULT_DISCHARGE_QUANTILE)
    solar_bonus_in_arbitrage = config.get(CONF_SOLAR_BONUS_IN_ARBITRAGE, DEFAULT_SOLAR_BONUS_IN_ARBITRAGE)

    async_add_entities([
        BatteryOptimizerSensor(
            config_entry.entry_id,
            forecast_entity_id,
            charge_quarters,
            discharge_quarters,
            price_delta_percent,
            min_profit_c_kwh,
            algorithm_type,
            multiplier_type,
            solar_bonus_percent,
            solar_bonus_fixed_c_kwh,
            charge_multiplier_quantile,
            discharge_multiplier_quantile,
            solar_bonus_in_arbitrage,
            consume_quarters,
            save_quarters,
            SENSOR_DESCRIPTION,
            greedy_charge=config.get(CONF_GREEDY_CHARGE, DEFAULT_GREEDY_CHARGE),
            zonneplan_battery=config.get(CONF_ZONNEPLAN_BATTERY, DEFAULT_ZONNEPLAN_BATTERY),
            yearly_export_entity_id=config.get(CONF_YEARLY_EXPORT_ENTITY),
        )
    ])


def _parse_datetime(val: Any) -> datetime | None:
    """Safely parse a datetime object or string."""
    if isinstance(val, datetime):
        return val
    if isinstance(val, str):
        return dt_util.parse_datetime(val)
    return None


class BatteryOptimizerSensor(SensorEntity):
    """Representation of the Battery Optimizer Sensor."""

    _attr_has_entity_name = True
    # Updated by the forecast and at the start of every quarter, never by polling
    _attr_should_poll = False
    # The attributes are for dashboards only: the schedule alone is about 40 KB,
    # more than the recorder's 16 KB limit. The action itself is still recorded.
    _unrecorded_attributes = frozenset({MATCH_ALL})
    _warned_unknown_export_price = False

    def __init__(
        self,
        entry_id: str,
        forecast_entity_id: str,
        charge_quarters: int,
        discharge_quarters: int,
        price_delta_percent: float,
        min_profit_c_kwh: float,
        algorithm_type: str,
        multiplier_type: str,
        solar_bonus_percent: float,
        solar_bonus_fixed_c_kwh: float,
        charge_multiplier_quantile: float,
        discharge_multiplier_quantile: float,
        solar_bonus_in_arbitrage: bool,
        consume_quarters: int = DEFAULT_CONSUME_QUARTERS,
        save_quarters: int = DEFAULT_SAVE_QUARTERS,
        description: SensorEntityDescription = SENSOR_DESCRIPTION,
        greedy_charge: bool = DEFAULT_GREEDY_CHARGE,
        zonneplan_battery: bool = DEFAULT_ZONNEPLAN_BATTERY,
        yearly_export_entity_id: str | None = None,
    ) -> None:
        """Initialize the sensor."""
        self.entity_description = description
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_name = description.key
        self._forecast_entity_id = forecast_entity_id
        self._charge_quarters = charge_quarters
        self._discharge_quarters = discharge_quarters
        self._greedy_charge = greedy_charge
        self._zonneplan_battery = zonneplan_battery
        self._yearly_export_entity_id = yearly_export_entity_id
        self._consume_quarters = consume_quarters
        self._save_quarters = save_quarters
        self._price_delta_percent = price_delta_percent
        self._algorithm_type = algorithm_type
        self._multiplier_type = multiplier_type
        self._solar_bonus_percent = solar_bonus_percent
        self._solar_bonus_fixed_eur_kwh = solar_bonus_fixed_c_kwh / 100.0
        self._solar_bonus_in_arbitrage = solar_bonus_in_arbitrage
        self._charge_multiplier_quantile = charge_multiplier_quantile
        self._discharge_multiplier_quantile = discharge_multiplier_quantile
        # Convert minimal profit from cents/kWh to €/kWh
        self._min_profit_eur_kwh = min_profit_c_kwh / 100.0
        self._attr_native_value = ACTION_STOP
        self._attr_extra_state_attributes: dict[str, Any] = {
            "schedule": [],
            "intervals": 0,
            "min_profit_required_eur_kwh": self._min_profit_eur_kwh,
            "charge_quarters": self._charge_quarters,
            "discharge_quarters": self._discharge_quarters,
            "greedy_charge": self._greedy_charge,
            "consume_quarters": self._consume_quarters,
            "save_quarters": self._save_quarters,
            "price_delta_threshold_percent": self._price_delta_percent,
            "algorithm_type": self._algorithm_type,
            "multiplier_type": self._multiplier_type,
            "solar_bonus_percent": self._solar_bonus_percent,
            "solar_bonus_fixed_c_kwh": solar_bonus_fixed_c_kwh,
            "solar_bonus_in_arbitrage": self._solar_bonus_in_arbitrage,
            "zonneplan_battery": self._zonneplan_battery,
            "solar_bonus_limit_reached": False,
            "charge_multiplier_quantile": self._charge_multiplier_quantile,
            "discharge_multiplier_quantile": self._discharge_multiplier_quantile,
            "current_price_multiplier": 1.0,
            "price_multiplier_quantiles": None,
        }
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name=description.name,
            manufacturer="Custom BESS Optimization",
            model="Energy Arbitrage Scheduler",
            entry_type=DeviceEntryType.SERVICE,
        )
    
    async def async_added_to_hass(self) -> None:
        """Register listeners when entity is added."""
        await super().async_added_to_hass()
        
        self.async_on_remove(
            async_track_state_change_event(self.hass, self._forecast_entity_id, self._handle_forecast_update)
        )
        # The current slot, and with it the action, only changes on the quarter
        self.async_on_remove(
            async_track_time_change(self.hass, self._handle_quarter, minute=range(0, 60, 15), second=0)
        )
        await self.async_update()

    @callback
    def _handle_forecast_update(self, event: Event[EventStateChangedData]) -> None:
        """Recalculate when the forecast itself changes, not only the current price."""
        old_state, new_state = event.data["old_state"], event.data["new_state"]
        if (
            old_state is not None
            and new_state is not None
            and old_state.attributes.get("forecast") == new_state.attributes.get("forecast")
        ):
            return
        self.async_schedule_update_ha_state(force_refresh=True)

    @callback
    def _handle_quarter(self, now: datetime) -> None:
        """Move to the slot that starts now."""
        self.async_schedule_update_ha_state(force_refresh=True)

    async def async_get_schedule(self) -> dict[str, Any]:
        """Return the schedule as the response of the get_schedule action."""
        return {
            "action": self._attr_native_value,
            "intervals": self._attr_extra_state_attributes["intervals"],
            "schedule": [
                {
                    **item,
                    "datetime": item["datetime"].isoformat()
                    if isinstance(item["datetime"], datetime)
                    else item["datetime"],
                }
                for item in self._attr_extra_state_attributes["schedule"]
            ],
        }

    def _convert_price(self, price_int: int) -> float:
        """
        Converts the raw integer price to €/kWh.
        
        The raw integer is typically in a scaled unit (e.g., deci-micro-euro)
        and must be divided by 10,000,000.0 to get the price in Euro/kWh (€/kWh).
        """
        return price_int / 10_000_000.0

    def _get_solar_bonus_windows(
        self, forecast_datetimes: list[datetime]
    ) -> list[tuple[datetime, datetime]]:
        """Return daylight windows covered by the forecast."""
        if not forecast_datetimes:
            return []

        first_date = min(item.date() for item in forecast_datetimes)
        last_date = max(item.date() for item in forecast_datetimes)
        windows: list[tuple[datetime, datetime]] = []
        current_date = first_date - timedelta(days=1)
        while current_date <= last_date + timedelta(days=1):
            try:
                sunrise = get_astral_event_date(self.hass, "sunrise", current_date)
                sunset = get_astral_event_date(self.hass, "sunset", current_date)
            except (TypeError, ValueError):
                sunrise = sunset = None
            if sunrise is not None and sunset is not None and sunrise < sunset:
                windows.append((sunrise, sunset))
            current_date += timedelta(days=1)
        return windows

    def _solar_bonus_applies(
        self, slot_time: datetime, solar_windows: list[tuple[datetime, datetime]]
    ) -> bool:
        """Check whether a forecast slot is between sunrise and sunset."""
        comparable_slot = dt_util.as_local(slot_time)
        for sunrise, sunset in solar_windows:
            if dt_util.as_local(sunrise) <= comparable_slot < dt_util.as_local(sunset):
                return True
        return False

    def _solar_bonus_limit_reached(self) -> bool:
        """Whether this calendar year's export has used up Zonneplan's bonus limit."""
        if not self._yearly_export_entity_id:
            return False
        state = self.hass.states.get(self._yearly_export_entity_id)
        if state is None:
            return False
        try:
            exported = EnergyConverter.convert(
                float(state.state),
                state.attributes.get(ATTR_UNIT_OF_MEASUREMENT, UnitOfEnergy.KILO_WATT_HOUR),
                UnitOfEnergy.KILO_WATT_HOUR,
            )
        except (ValueError, HomeAssistantError):  # unavailable, or not an energy sensor
            return False
        return exported >= SOLAR_BONUS_YEARLY_LIMIT_KWH

    def _get_quantile_value(self, multipliers: list[float], pct: float) -> float | None:
        """Safely calculate and return the price multiplier threshold value for a given percentile (0-100)."""
        if not multipliers:
            return None
        sorted_multipliers = sorted(multipliers)
        n = len(sorted_multipliers)
        if n == 1:
            return sorted_multipliers[0]
        
        idx = (pct / 100.0) * (n - 1)
        low = int(idx)
        high = min(n - 1, low + 1)
        weight = idx - low
        return round((1.0 - weight) * sorted_multipliers[low] + weight * sorted_multipliers[high], 2)

    def _calculate_action_schedule(self, forecast_data: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        """Main logic to segment and determine the optimal action schedule."""
        if not forecast_data:
            return []
        
        rte_factor = 1.0 - (self._price_delta_percent / 100.0)
        
        # 1. Prepare Data
        now = dt_util.now()
        prepared_data = []
        forecast_datetimes = [
            parsed_dt
            for item in forecast_data
            for parsed_dt in [_parse_datetime(item.get('start_date') or item.get('datetime'))]
            if parsed_dt is not None
        ]
        solar_bonus_windows = self._get_solar_bonus_windows(forecast_datetimes)
        bonus_limit_reached = self._solar_bonus_limit_reached()
        self._attr_extra_state_attributes['solar_bonus_limit_reached'] = bonus_limit_reached
        for idx, item in enumerate(forecast_data):
            # Backwards-compatible format extraction (supporting both old and new schema)
            raw_dt = item.get('start_date')
            if raw_dt is None:
                raw_dt = item.get('datetime')

            raw_price = None
            price_tax_included = item.get('price_tax_included')
            if isinstance(price_tax_included, dict):
                raw_price = price_tax_included.get('amount')
            if raw_price is None:
                raw_price = item.get('electricity_price')
            
            if raw_dt is None:
                LOGGER.warning("Incomplete forecast data (missing datetime) at index %d: %s", idx, item)
                continue
                
            if 'price_eur_kwh' in item:
                price = item['price_eur_kwh']
            elif raw_price is not None:
                price = self._convert_price(raw_price)
            else:
                LOGGER.warning("Incomplete forecast data (missing price) at index %d: %s", idx, item)
                continue

            dt = _parse_datetime(raw_dt)
            local_dt = dt_util.as_local(dt) if dt else None
            # The limit starts again every calendar year
            bonus_available = not (
                bonus_limit_reached and local_dt is not None and local_dt.year == now.year
            )
            prices = slot_prices(
                item,
                price,
                local_dt,
                bool(dt and self._solar_bonus_applies(dt, solar_bonus_windows)),
                self._solar_bonus_percent,
                self._solar_bonus_fixed_eur_kwh,
                self._solar_bonus_in_arbitrage,
                plan_own_use=self._greedy_charge,
                zonneplan_battery=self._zonneplan_battery,
                bonus_available=bonus_available,
            )
            if not prices['export_price_known'] and not self._warned_unknown_export_price:
                self._warned_unknown_export_price = True
                LOGGER.warning(
                    "%s has no return price or tax-excluded price, so the export price from 1 January 2027 "
                    "is unknown and counted as 0; no Sell is planned for those slots",
                    self._forecast_entity_id,
                )

            prepared_data.append({
                'datetime': raw_dt,
                **prices,
                'price_multiplier': 1.0,
                'action': ACTION_STOP,
                'interval_id': -1,
                'sort_index': idx
            })

        # 2. Determine interval duration and slot counts from configured quarters
        interval_minutes = 60
        if len(prepared_data) > 1:
            dt1 = _parse_datetime(prepared_data[0]['datetime'])
            dt2 = _parse_datetime(prepared_data[1]['datetime'])
            if dt1 and dt2:
                diff = (dt2 - dt1).total_seconds() / 60.0
                if diff > 0:
                    interval_minutes = int(diff)

        if self._charge_quarters > 0:
            charge_slots_count = max(1, int(round(self._charge_quarters * 15.0 / interval_minutes)))
        else:
            charge_slots_count = 0

        if self._discharge_quarters > 0:
            discharge_slots_count = max(1, int(round(self._discharge_quarters * 15.0 / interval_minutes)))
        else:
            discharge_slots_count = 0

        # Execute the chosen algorithm strategy polymorphically
        strategy = get_arbitrage_strategy(self._algorithm_type)
        schedule = strategy.calculate_schedule(
            prepared_data,
            charge_slots_count,
            discharge_slots_count,
            rte_factor,
            self._min_profit_eur_kwh,
            now,
            greedy_charge=self._greedy_charge,
        )
        
        # Recalculate price_multiplier using continuous linear interpolation of divisors between wave valleys
        n = len(schedule)
        if n > 0:
            # 1. Find the valley and peak index and price for each active wave (interval_id >= 0)
            valleys = {}
            peaks = {}
            for idx, item in enumerate(schedule):
                iid = item.get('interval_id', -1)
                if item.get('action') in (ACTION_BUY, ACTION_SELL):
                    if iid >= 0:
                        buy_price = item.get('buy_price_eur_kwh', item['price_eur_kwh'])
                        if iid not in valleys or buy_price < valleys[iid]['price']:
                            valleys[iid] = {'idx': idx, 'price': buy_price}
                        stored_value = item['stored_value_eur_kwh']
                        if iid not in peaks or stored_value > peaks[iid]['price']:
                            peaks[iid] = {'idx': idx, 'price': stored_value}
            
            # Sort waves to ensure correct chronological sequence
            active_wave_ids = sorted(valleys.keys())
            
            if not active_wave_ids:
                # Fallback to absolute minimum of the entire forecast if no active waves are found
                global_min = min(item.get('buy_price_eur_kwh', item['price_eur_kwh']) for item in schedule)
                for item in schedule:
                    p = item['stored_value_eur_kwh']
                    item['price_multiplier'] = round(p / global_min, 2) if global_min > 0 else round(1.0 + p / abs(global_min), 2) if global_min != 0 else 1.0
                    item['interval_id'] = -1
            else:
                # 2. Assign interval_id to passive items based on the closest active slot (protecting actual Buy/Sell)
                active_slots = [
                    (idx, item['interval_id'])
                    for idx, item in enumerate(schedule)
                    if item.get('action') in (ACTION_BUY, ACTION_SELL)
                ]
                
                for idx, item in enumerate(schedule):
                    if item.get('action') not in (ACTION_BUY, ACTION_SELL):
                        # Find the active slot with the minimum absolute distance
                        closest_iid = active_wave_ids[0]
                        min_dist = n
                        for active_idx, active_iid in active_slots:
                            dist = abs(idx - active_idx)
                            if dist < min_dist:
                                min_dist = dist
                                closest_iid = active_iid
                        item['interval_id'] = closest_iid

                # 3. Calculate divisor for each interval in the timeline
                if self._multiplier_type == MULTIPLIER_BLOCK:
                    # Partition into windows spanning between adjacent active wave segments
                    windows = []
                    prev_end = 0
                    for k in range(len(active_wave_ids)):
                        iid = active_wave_ids[k]
                        if k == len(active_wave_ids) - 1:
                            end_idx = n
                        else:
                            next_iid = active_wave_ids[k + 1]
                            curr_active = [idx for idx, item in enumerate(schedule) if item.get('interval_id', -1) == iid and item.get('action') in (ACTION_BUY, ACTION_SELL)]
                            next_active = [idx for idx, item in enumerate(schedule) if item.get('interval_id', -1) == next_iid and item.get('action') in (ACTION_BUY, ACTION_SELL)]
                            if curr_active and next_active:
                                end_idx = (max(curr_active) + min(next_active)) // 2
                            elif curr_active:
                                end_idx = max(curr_active) + 1
                            else:
                                end_idx = n
                        windows.append((prev_end, end_idx))
                        prev_end = end_idx

                    # For each window, find its minimum price and calculate multipliers using import price
                    for start, end in windows:
                        window_slice = schedule[start:end]
                        if window_slice:
                            window_min = min(item.get('buy_price_eur_kwh', item['price_eur_kwh']) for item in window_slice)
                            for item in window_slice:
                                p = item.get('buy_price_eur_kwh', item['price_eur_kwh'])
                                item['price_multiplier'] = round(p / window_min, 2) if window_min > 0 else round(1.0 + p / abs(window_min), 2) if window_min != 0 else 1.0
                else: # MULTIPLIER_CPWL
                    anchors = [(valleys[iid]['idx'], valleys[iid]['price']) for iid in active_wave_ids]
                    
                    for idx, item in enumerate(schedule):
                        p = item.get('buy_price_eur_kwh', item['price_eur_kwh'])
                        
                        # If before the first valley, lock to first valley price
                        if idx <= anchors[0][0]:
                            divisor = anchors[0][1]
                        # If after the last valley, lock to last valley price
                        elif idx >= anchors[-1][0]:
                            divisor = anchors[-1][1]
                        # If in between two valleys, linearly interpolate
                        else:
                            # Find the two bounding valleys
                            for k in range(len(anchors) - 1):
                                idx_a, price_a = anchors[k]
                                idx_b, price_b = anchors[k+1]
                                if idx_a <= idx <= idx_b:
                                    # Interpolation fraction
                                    f = (idx - idx_a) / (idx_b - idx_a)
                                    divisor = (1.0 - f) * price_a + f * price_b
                                    break
                        
                        # Compute multiplier
                        item['price_multiplier'] = round(p / divisor, 2) if divisor > 0 else round(1.0 + p / abs(divisor), 2) if divisor != 0 else 1.0

        # Without net metering, export rarely pays: keep Sell only where it does
        own_use_count = sell_to_own_use(schedule, rte_factor, self._min_profit_eur_kwh)

        # Apply Charge/Discharge logic based on multiplier quantiles with economic guardrails
        if n > 0:
            multipliers = [item.get('price_multiplier', 1.0) for item in schedule]
            charge_threshold = self._get_quantile_value(multipliers, self._charge_multiplier_quantile)
            discharge_threshold = self._get_quantile_value(multipliers, self._discharge_multiplier_quantile)
            global_min = min(item.get('buy_price_eur_kwh', item['price_eur_kwh']) for item in schedule)
            global_max = max(item['stored_value_eur_kwh'] for item in schedule)

            # 1. Identify Save slots (solar saving into battery)
            save_candidates = []
            for idx, item in enumerate(schedule):
                if item.get('action') == ACTION_STOP:
                    dt = _parse_datetime(item.get('datetime'))
                    sun_above_horizon = bool(
                        dt and self._solar_bonus_applies(dt, solar_bonus_windows)
                    )
                    mult = item.get('price_multiplier', 1.0)
                    iid = item.get('interval_id', -1)
                    peak_price = peaks[iid]['price'] if (iid >= 0 and iid in peaks) else global_max
                    sell_p = item['planned_export_price_eur_kwh']

                    can_save = (
                        sun_above_horizon
                        and charge_threshold is not None
                        and mult <= charge_threshold
                        and (peak_price * rte_factor - sell_p >= self._min_profit_eur_kwh)
                    )
                    if can_save:
                        save_candidates.append(idx)

            # Capacity-aware allocation for Save: sort by lowest opportunity cost first if save_quarters configured
            if self._save_quarters > 0 and len(save_candidates) > self._save_quarters:
                save_candidates.sort(
                    key=lambda i: (
                        schedule[i]['planned_export_price_eur_kwh'],
                        schedule[i].get('price_multiplier', 1.0)
                    )
                )
                save_candidates = save_candidates[:self._save_quarters]

            for idx in save_candidates:
                schedule[idx]['action'] = ACTION_SAVE

            # 2. Identify and rank Consume candidates (avoiding expensive grid import)
            consume_candidates = []
            for idx, item in enumerate(schedule):
                if item.get('action') == ACTION_STOP:
                    mult = item.get('price_multiplier', 1.0)
                    iid = item.get('interval_id', -1)
                    valley_price = valleys[iid]['price'] if (iid >= 0 and iid in valleys) else global_min
                    buy_p = item.get('buy_price_eur_kwh', item['price_eur_kwh'])

                    can_consume = (
                        discharge_threshold is not None
                        and mult >= discharge_threshold
                        and mult >= 1.30  # Absolute floor: avoid cycling on low-spread flat days
                        and (buy_p * rte_factor - valley_price >= self._min_profit_eur_kwh)
                    )
                    if can_consume:
                        consume_candidates.append(idx)

            # Sort Consume candidates by price descending to discharge during highest peaks first
            consume_candidates.sort(
                key=lambda i: (
                    schedule[i].get('buy_price_eur_kwh', schedule[i]['price_eur_kwh']),
                    schedule[i].get('price_multiplier', 1.0)
                ),
                reverse=True
            )

            # Capacity-aware allocation: discharge during top-impact hours
            max_consume_quarters = max(0, self._consume_quarters - own_use_count) if self._consume_quarters > 0 else len(consume_candidates)
            for idx in consume_candidates[:max_consume_quarters]:
                schedule[idx]['action'] = ACTION_CONSUME

        # Read total active interval count directly from scheduled data attributes
        intervals = len(set(h['interval_id'] for h in schedule if h.get('interval_id', -1) >= 0 and h.get('action') in (ACTION_BUY, ACTION_SELL)))
        self._attr_extra_state_attributes['intervals'] = intervals

        # Format output keys for Home Assistant attributes
        formatted_schedule = []
        for item in schedule:
            formatted_schedule.append({
                'datetime': item['datetime'],
                'price_eur_kwh': item['price_eur_kwh'],
                'sell_price_eur_kwh': round(item['export_price_eur_kwh'], 7),
                'price_bonus_eur_kwh': item['price_bonus_eur_kwh'],
                'price_multiplier': item['price_multiplier'],
                'action': item['action'],
                'interval_id': item['interval_id'],
            })
            
        return formatted_schedule

    async def async_update(self) -> None:
        """Get the latest forecast data and update the state."""
        LOGGER.debug("Updating BESS Optimizer Sensor from %s", self._forecast_entity_id)
        
        state = self.hass.states.get(self._forecast_entity_id)

        if not state or "forecast" not in state.attributes:
            LOGGER.warning(
                "Forecast entity %s or its forecast attribute not found; the action is Stop until it returns",
                self._forecast_entity_id,
            )
            forecast = None
        else:
            forecast = state.attributes["forecast"]

        schedule = self._calculate_action_schedule(forecast)
        self._attr_extra_state_attributes['schedule'] = schedule
        if not schedule:
            self._attr_extra_state_attributes['intervals'] = 0

        # Without a slot for this moment an earlier action must not keep running
        self._attr_native_value = ACTION_STOP

        now = dt_util.now()
        interval_minutes = 60
        if len(schedule) > 1:
            dt1 = _parse_datetime(schedule[0]["datetime"])
            dt2 = _parse_datetime(schedule[1]["datetime"])
            if dt1 and dt2:
                diff = (dt2 - dt1).total_seconds() / 60.0
                if diff > 0:
                    interval_minutes = int(diff)

        current_multiplier = 1.0
        for i in schedule:
            dt = _parse_datetime(i["datetime"])
            if dt and dt <= now < dt + timedelta(minutes=interval_minutes):
                self._attr_native_value = i['action']
                current_multiplier = i.get('price_multiplier', 1.0)
                break

        self._attr_extra_state_attributes['current_price_multiplier'] = current_multiplier

        # Expose the statistical quantiles of the price multipliers over the entire scheduled forecast
        multipliers = [i.get('price_multiplier', 1.0) for i in schedule]
        if multipliers:
            try:
                self._attr_extra_state_attributes['price_multiplier_quantiles'] = {
                    'min': self._get_quantile_value(multipliers, 0.0),
                    'q25': self._get_quantile_value(multipliers, 25.0),
                    'q50': self._get_quantile_value(multipliers, 50.0),
                    'q75': self._get_quantile_value(multipliers, 75.0),
                    'max': self._get_quantile_value(multipliers, 100.0)
                }
            except Exception as e:
                LOGGER.warning("Failed to calculate price multiplier quantiles: %s", e)
                self._attr_extra_state_attributes['price_multiplier_quantiles'] = None
        else:
            self._attr_extra_state_attributes['price_multiplier_quantiles'] = None

        LOGGER.debug("Current BESS action set to: %s", self._attr_native_value)
