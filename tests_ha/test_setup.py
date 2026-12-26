"""Setting the integration up, polling a charger and unloading it, on a real Home Assistant."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ev_charger.const import DOMAIN

from .conftest import AFYEEV_CHARGING, DEPOW_NO_STATE_STRING, QCCDZ_IDLE, FakeDevice


def _entry(profile: str, device_id: str = "bf0123456789abcdef") -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=device_id,
        data={
            "host": "192.168.1.50",
            "device_id": device_id,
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


_OFFLINE = {"Error": "Network Error: Unable to Connect", "Err": "901"}


def _switch_off(fake_charger: type[FakeDevice]) -> None:
    fake_charger.status = lambda self: dict(_OFFLINE)  # type: ignore[method-assign]


def _switch_on(fake_charger: type[FakeDevice], dps: dict[str, Any]) -> None:
    fake_charger.status = lambda self: {"dps": dict(dps)}  # type: ignore[method-assign]


async def test_a_charger_that_is_off_at_startup_loads_with_unavailable_entities(
    hass: HomeAssistant, fake_charger: type[FakeDevice], caplog: pytest.LogCaptureFixture
) -> None:
    """A charger switched off at the wall must not leave its entry to Home Assistant's own
    retry, which waits up to 10 minutes between attempts (#143)."""
    _switch_off(fake_charger)
    entry = _entry("afyeev_v1")
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    states = {
        e.unique_id.removeprefix(entry.data["device_id"] + "_"): hass.states.get(e.entity_id)
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.disabled_by is None
    }
    assert states
    # Every reading is unavailable, except the one that exists to say why.
    available = {key for key, state in states.items() if state.state != "unavailable"}
    assert available == {"connection_health"}
    # No entity choked on the missing reading while Home Assistant wrote its state.
    assert [
        r.getMessage()
        for r in caplog.records
        if r.name.startswith("homeassistant") and r.levelno >= logging.ERROR
    ] == []


async def test_a_charger_that_was_off_at_startup_is_picked_up_by_the_next_poll(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    _switch_off(fake_charger)
    entry = _entry("afyeev_v1")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    _switch_on(fake_charger, AFYEEV_CHARGING)
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()

    assert entry.runtime_data.coordinator.last_update_success
    states = {s.state for s in hass.states.async_all("sensor")}
    assert "charging" in states


def _disabled_by_integration(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    return {
        e.unique_id.removeprefix(entry.data["device_id"] + "_")
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    }


async def test_a_charger_set_up_while_off_ends_up_with_the_entities_it_would_have_had_on(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    """What the charger lacks (phases, data points) is only learnt from its first answer, so
    the clean-up that disables those entities has to wait for it."""
    _switch_on(fake_charger, QCCDZ_IDLE)
    online = _entry("qccdz_v1", device_id="bf0000000000000001")
    online.add_to_hass(hass)
    assert await hass.config_entries.async_setup(online.entry_id)
    await hass.async_block_till_done()
    expected = _disabled_by_integration(hass, online)
    assert expected  # this charger lacks things, or the test proves nothing

    _switch_off(fake_charger)
    late = _entry("qccdz_v1", device_id="bf0000000000000002")
    late.add_to_hass(hass)
    assert await hass.config_entries.async_setup(late.entry_id)
    await hass.async_block_till_done()

    _switch_on(fake_charger, QCCDZ_IDLE)
    await late.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()

    assert _disabled_by_integration(hass, late) == expected


async def test_a_charger_slow_to_answer_does_not_hold_the_entry_setup(
    hass: HomeAssistant, fake_charger: type[FakeDevice], monkeypatch: pytest.MonkeyPatch
) -> None:
    """#163: a charger that is off costs a long recovery at startup. The entry loads within the
    budget and takes the answer, and tidies its entities, whenever it comes."""
    import threading

    import custom_components.tuya_ev_charger as integration

    _switch_on(fake_charger, QCCDZ_IDLE)
    online = _entry("qccdz_v1", device_id="bf0000000000000001")
    online.add_to_hass(hass)
    assert await hass.config_entries.async_setup(online.entry_id)
    await hass.async_block_till_done()
    expected = _disabled_by_integration(hass, online)
    assert expected

    release = threading.Event()

    def _slow(self: FakeDevice) -> dict[str, Any]:
        release.wait(10)
        return {"dps": dict(QCCDZ_IDLE)}

    fake_charger.status = _slow  # type: ignore[method-assign]
    monkeypatch.setattr(integration, "FIRST_READ_BUDGET_S", 0.2)
    slow = _entry("qccdz_v1", device_id="bf0000000000000002")
    slow.add_to_hass(hass)

    try:
        assert await hass.config_entries.async_setup(slow.entry_id)
        assert slow.state is ConfigEntryState.LOADED
        assert slow.runtime_data.coordinator.data is None  # still waiting for the charger
    finally:
        release.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert slow.runtime_data.coordinator.data is not None
    assert _disabled_by_integration(hass, slow) == expected


async def test_reconnect_polls_a_charger_that_was_off_at_startup_without_waiting(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    """The ``reconnect`` action connects it as soon as it answers (#143)."""
    _switch_off(fake_charger)
    entry = _entry("afyeev_v1")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not entry.runtime_data.coordinator.last_update_success

    _switch_on(fake_charger, AFYEEV_CHARGING)
    await hass.services.async_call(DOMAIN, "reconnect", {}, blocking=True)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.coordinator.last_update_success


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


async def test_a_charge_whose_readings_do_not_move_is_reported_as_stale(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    """The module serving a cache (#35): the charger charges, the numbers do not change."""
    fake_charger.dps = dict(AFYEEV_CHARGING)
    entry = _entry("afyeev_v1")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator

    assert coordinator.connection_health["readings_stale"] is False

    # The same answer, ten minutes later.
    coordinator._readings_changed_at = hass.loop.time() - 600
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.connection_health["readings_stale"] is True
    (health_entry,) = [
        e
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.unique_id.endswith("_connection_health")
    ]
    health = hass.states.get(health_entry.entity_id)
    assert health is not None
    assert health.attributes["readings_stale"] is True
