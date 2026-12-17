"""The comfort ceiling, end to end on a real Home Assistant (#137)."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ev_charger.const import DOMAIN

from .conftest import DEPOW_NO_STATE_STRING, FakeDevice

# A depow charger that reports 16 A as its own maximum and is set to 16 A.
DEPOW_AT_16A = {**DEPOW_NO_STATE_STRING, "150": 16}


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="bf0123456789abcdef",
        data={
            "host": "192.168.1.50",
            "device_id": "bf0123456789abcdef",
            "local_key": "0123456789abcdef",
            "protocol_version": "3.5",
            "charger_profile": "depow_v2",
        },
    )


def _entity_id(hass: HomeAssistant, entry: MockConfigEntry, suffix: str) -> str:
    (found,) = [
        e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.unique_id.endswith(suffix)
    ]
    return found


async def _set(hass: HomeAssistant, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )
    await hass.async_block_till_done()


async def test_the_comfort_ceiling_is_applied_live_and_lowers_the_running_current(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(DEPOW_AT_16A)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    comfort = _entity_id(hass, entry, "_max_comfort_current")
    setpoint = _entity_id(hass, entry, "_charge_current")
    runtime = entry.runtime_data

    # Out of the box: no extra limit, so it reads the top of the range.
    state = hass.states.get(comfort)
    assert state is not None
    assert (state.state, state.attributes["min"], state.attributes["max"]) == ("16.0", 6.0, 16.0)
    assert hass.states.get(setpoint).attributes["max"] == 16.0

    await _set(hass, comfort, 10)

    assert entry.options["max_comfort_current_a"] == 10
    assert hass.states.get(comfort).state == "10.0"
    # The same entry, not a reload: the charger's single connection stays up.
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is runtime
    # Everything that writes a current now stops at the ceiling...
    assert hass.states.get(setpoint).attributes["max"] == 10.0
    # ...the range the ceiling is chosen from does not shrink with it...
    assert hass.states.get(comfort).attributes["max"] == 16.0
    # ...and the running 16 A was brought down to it.
    assert fake_charger.dps["150"] == 10

    # Back at the top of the range, the extra limit is gone.
    await _set(hass, comfort, 16)
    assert "max_comfort_current_a" not in entry.options
    assert hass.states.get(setpoint).attributes["max"] == 16.0
    assert entry.runtime_data is runtime


async def test_the_comfort_ceiling_survives_a_restart(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(DEPOW_AT_16A)
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _set(hass, _entity_id(hass, entry, "_max_comfort_current"), 12)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    comfort = hass.states.get(_entity_id(hass, entry, "_max_comfort_current"))
    assert comfort is not None and comfort.state == "12.0"
    assert hass.states.get(_entity_id(hass, entry, "_charge_current")).attributes["max"] == 12.0


async def test_a_ceiling_above_the_circuit_rating_is_refused(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    import pytest
    from homeassistant.exceptions import HomeAssistantError

    fake_charger.dps = dict(DEPOW_AT_16A)
    entry = _entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={"max_charge_current_a": 12})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    comfort = _entity_id(hass, entry, "_max_comfort_current")

    assert hass.states.get(comfort).attributes["max"] == 12.0
    with pytest.raises(HomeAssistantError):
        await _set(hass, comfort, 16)
    assert "max_comfort_current_a" not in entry.options
