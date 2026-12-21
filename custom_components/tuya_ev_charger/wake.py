"""Connect to a charger now instead of waiting for the next scheduled attempt (#143).

A charger that is switched off when idle leaves its entry waiting for a retry:
Home Assistant spaces them further apart after each failure: 5, 10, 20, 40 seconds
and on, up to 10 minutes on recent versions (measured on 2026.12; older ones stopped
at 80 s). The wait after the charger powers up can therefore be minutes. Something
that knows the charger just came to life (its DHCP request, or an automation watching its power line) can
skip that wait. Both paths use :func:`async_wake_charger`.
"""

from __future__ import annotations

from enum import StrEnum

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant


class WakeResult(StrEnum):
    RELOADING = "reloading"  # the entry was waiting for a retry: a reload is scheduled
    REFRESHING = "refreshing"  # the entry is loaded but its last poll failed: polling now
    NOTHING = "nothing"  # already connected, or not in a state that a wake can help


def async_wake_charger(hass: HomeAssistant, entry: ConfigEntry) -> WakeResult:
    """Try to reach the charger of ``entry`` right away; say what was done."""
    if getattr(entry, "state", None) is ConfigEntryState.SETUP_RETRY:
        hass.config_entries.async_schedule_reload(entry.entry_id)
        return WakeResult.RELOADING
    coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
    if coordinator is not None and not coordinator.last_update_success:
        hass.async_create_task(coordinator.async_request_refresh())
        return WakeResult.REFRESHING
    return WakeResult.NOTHING
