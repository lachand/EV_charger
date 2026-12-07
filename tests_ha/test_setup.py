"""Setting the integration up, polling a charger and unloading it, on a real Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ev_charger.const import DOMAIN

from .conftest import AFYEEV_CHARGING, QCCDZ_IDLE, FakeDevice


def _entry(profile: str) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="bf0123456789abcdef",
        data={
            "host": "192.168.1.50",
            "device_id": "bf0123456789abcdef",
            "local_key": "0123456789abcdef",
            "protocol_version": "3.5",
            "charger_profile": profile,
        },
    )


async def test_an_afyeev_charger_loads_and_reports_its_state(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(AFYEEV_CHARGING)
    entry = _entry("afyeev_v1")
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    states = {s.entity_id: s.state for s in hass.states.async_all("sensor")}
    # The decoded status and the coarse power both reach the entities.
    assert "charging" in states.values()
    assert "3.0" in states.values()
    assert er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


async def test_a_qccdz_charger_loads_and_unloads_cleanly(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(QCCDZ_IDLE)
    entry = _entry("qccdz_v1")
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert "idle" in {s.state for s in hass.states.async_all("sensor")}

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_the_total_energy_sensor_exists_only_where_the_charger_has_a_lifetime_counter(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(AFYEEV_CHARGING)
    afyeev = _entry("afyeev_v1")
    afyeev.add_to_hass(hass)
    assert await hass.config_entries.async_setup(afyeev.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    (total,) = [
        e
        for e in er.async_entries_for_config_entry(registry, afyeev.entry_id)
        if e.unique_id.endswith("_energy_total")
    ]
    assert total.disabled_by is None
    state = hass.states.get(total.entity_id)
    assert state is not None
    # DP 1 is 3910 hundredths of a kWh: the lifetime meter the Energy dashboard can use.
    assert state.state == "39.1"
    assert state.attributes["device_class"] == "energy"
    assert state.attributes["state_class"] == "total_increasing"


async def test_a_charger_with_no_lifetime_counter_gets_the_sensor_disabled(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(QCCDZ_IDLE)
    entry = _entry("qccdz_v1")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    (total,) = [
        e
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.unique_id.endswith("_energy_total")
    ]
    assert total.disabled_by is er.RegistryEntryDisabler.INTEGRATION
