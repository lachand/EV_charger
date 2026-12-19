"""Setting the integration up, polling a charger and unloading it, on a real Home Assistant."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ev_charger.const import DOMAIN

from .conftest import AFYEEV_CHARGING, DEPOW_NO_STATE_STRING, QCCDZ_IDLE, FakeDevice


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


async def test_a_depow_without_dp_109_still_reports_a_status(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(DEPOW_NO_STATE_STRING)
    entry = _entry("depow_v2")
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert "paused" in {s.state for s in hass.states.async_all("sensor")}


async def test_the_alarm_sensor_keeps_the_last_alarm_with_its_reason(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    alarm = '{"t":"2026-12-01 09:00:32","v":400}'
    fake_charger.dps = {**DEPOW_NO_STATE_STRING, "104": alarm}
    entry = _entry("depow_v2")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    (sensor,) = [
        e
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.unique_id.endswith("_alarm")
    ]
    state = hass.states.get(sensor.entity_id)
    assert state is not None
    assert state.state == alarm
    assert state.attributes["code"] == 400
    assert state.attributes["reason"] == "overcurrent_protection"
    assert state.attributes["last_alarm"] == alarm


async def test_reconnect_wakes_an_entry_that_waits_for_its_charger(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    """A charger switched off at the wall leaves its entry waiting for a retry (#143);
    the ``reconnect`` action connects it as soon as it answers, without a reload by hand."""
    fake_charger.status = lambda self: {  # type: ignore[method-assign]
        "Error": "Network Error: Unable to Connect",
        "Err": "901",
    }
    entry = _entry("afyeev_v1")
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY

    # The charger powers up.
    fake_charger.status = lambda self: {"dps": dict(AFYEEV_CHARGING)}  # type: ignore[method-assign]
    await hass.services.async_call(DOMAIN, "reconnect", {}, blocking=True)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED


ANDALUNG_CHARGING: dict[str, Any] = {
    "3": "charger_charging",
    "4": 10,
    "9": 0,
    "10": 0,
    "13": "controlpi_6v_pwm",
    "14": "charge_now",
    "18": True,
    "23": "HW:1.0, SW:1.6.6",
    "24": 25,
    "27": "online",
}


async def _total_power(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    (sensor,) = [
        e
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.unique_id.endswith("_power_total")
    ]
    state = hass.states.get(sensor.entity_id)
    assert state is not None
    return state


async def test_an_andalung_reports_no_power_unless_the_estimate_is_on(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    """The charger's power DP stays at 0 while the car draws the setpoint (#139)."""
    fake_charger.dps = dict(ANDALUNG_CHARGING)
    entry = _entry("afyeev_v1")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = await _total_power(hass, entry)
    assert state.state == "0.0"
    assert "estimated" not in state.attributes


async def test_the_estimate_option_gives_setpoint_times_230_v_and_says_so(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(ANDALUNG_CHARGING)
    entry = _entry("afyeev_v1")
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={"estimate_power_from_setpoint": True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    state = await _total_power(hass, entry)
    assert state.state == "2.3"
    assert state.attributes["estimated"] is True
