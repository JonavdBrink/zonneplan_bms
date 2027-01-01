"""Diagnostics: the settings and everything the sensor currently shows."""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .data import ZonneplanBmsConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ZonneplanBmsConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    registry = er.async_get(hass)
    return {
        "config": dict(entry.data),
        "states": [
            state.as_dict()
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
            if (state := hass.states.get(entity.entity_id))
        ],
    }
