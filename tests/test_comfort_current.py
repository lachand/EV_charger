"""The comfort ceiling under the circuit rating (#137).

A user wants a slower overnight charge, or room for other heavy loads, without opening
the options flow and without switching the regulation off. The circuit rating
(`max_charge_current_a`) stays the safety limit; the comfort ceiling is a second,
runtime limit that can only narrow it. Both reach the charger through one funnel,
`allowed_currents()`, so the regulation, the number entity and force charge are
tested here against that funnel *and* end to end.
"""

from __future__ import annotations

import asyncio
import types

import pytest


class _Metrics:
    def __init__(self, max_current_cfg=32, adjust_current_options=None):
        self.max_current_cfg = max_current_cfg
        self.adjust_current_options = adjust_current_options or []


def _currents(options=None, **kwargs):
    from tuya_ev_charger.helpers import allowed_currents

    comfort_limit = kwargs.pop("comfort_limit", True)
    return allowed_currents(_Metrics(**kwargs), options or {}, comfort_limit=comfort_limit)


# --- the funnel ---------------------------------------------------------------


def test_the_comfort_ceiling_narrows_the_offered_currents():
    assert _currents({"max_comfort_current_a": 12}) == tuple(range(6, 13))


def test_without_a_comfort_ceiling_nothing_changes():
    assert _currents({}) == tuple(range(6, 33))


@pytest.mark.parametrize("value", [0, None, "", "abc", -5])
def test_a_missing_or_junk_comfort_ceiling_is_ignored(value):
    assert _currents({"max_comfort_current_a": value}) == tuple(range(6, 33))


def test_the_comfort_ceiling_cannot_widen_the_circuit_rating():
    """The point of keeping two limits: a dashboard slider must never offer more than
    the breaker's rating."""
    limited = _currents({"max_charge_current_a": 16, "max_comfort_current_a": 30})
    assert max(limited) == 16


def test_a_stale_comfort_ceiling_is_harmless_after_the_rating_is_lowered():
    """Comfort was 20 A, then the circuit rating is lowered to 16 A in the options."""
    assert max(_currents({"max_charge_current_a": 16, "max_comfort_current_a": 20})) == 16


def test_the_comfort_ceiling_cannot_widen_the_charger_maximum():
    assert max(_currents({"max_comfort_current_a": 30}, max_current_cfg=16)) == 16


def test_the_lower_of_the_two_limits_wins():
    assert max(_currents({"max_charge_current_a": 20, "max_comfort_current_a": 12})) == 12


def test_the_floor_still_applies_under_the_comfort_ceiling():
    assert _currents({"min_charge_current_a": 8, "max_comfort_current_a": 12}) == tuple(
        range(8, 13)
    )


def test_a_comfort_ceiling_below_the_charger_minimum_still_offers_one_current():
    assert _currents({"max_comfort_current_a": 3}) == (6,)


def test_the_comfort_ceiling_applies_to_the_discrete_ladder_too():
    limited = _currents(
        {"continuous_current": False, "max_comfort_current_a": 11},
        adjust_current_options=[6, 8, 10, 13, 16],
    )
    assert limited == (6, 8, 10)


def test_the_range_the_ceiling_is_chosen_from_leaves_it_out():
    assert _currents({"max_comfort_current_a": 12}, comfort_limit=False) == tuple(range(6, 33))
    assert (
        max(
            _currents(
                {"max_charge_current_a": 20, "max_comfort_current_a": 12}, comfort_limit=False
            )
        )
        == 20
    )


# --- the option is applied without a reload ------------------------------------


def test_the_comfort_ceiling_is_applied_in_place_not_by_a_reload():
    """A reload drops the charger's single local connection (#36)."""
    from tuya_ev_charger.const import LIVE_APPLIABLE_OPTION_KEYS

    assert "max_comfort_current_a" in LIVE_APPLIABLE_OPTION_KEYS
    assert "max_charge_current_a" not in LIVE_APPLIABLE_OPTION_KEYS, (
        "the circuit rating is a safety limit: it keeps going through the options flow"
    )


def test_the_options_flow_keeps_the_comfort_ceiling():
    """Saving the options form must not drop a key the form does not show."""
    import inspect

    from tuya_ev_charger import options_flow

    source = inspect.getsource(options_flow)
    assert "cleaned_input = dict(self._config_entry.options)" in source


# --- the number entity ---------------------------------------------------------


class _Client:
    def __init__(self, ok=True):
        self.calls: list[tuple[int, object]] = []
        self._ok = ok

    async def async_set_charge_current(self, amperage, max_current=None):
        self.calls.append((amperage, max_current))
        return self._ok


def _data(current_target=16, max_current=32):
    return types.SimpleNamespace(
        current_target=current_target, max_current_cfg=max_current, adjust_current_options=[]
    )


def _entity(*, options=None, data=None, client=None):
    from tuya_ev_charger.number import TuyaEVChargerMaxComfortCurrentNumber

    entity = TuyaEVChargerMaxComfortCurrentNumber.__new__(TuyaEVChargerMaxComfortCurrentNumber)
    entry = types.SimpleNamespace(options=dict(options or {}))
    updates: list[dict] = []

    def _update(target, *, options):
        target.options = options
        updates.append(dict(options))

    refreshes: list[int] = []

    async def _refresh():
        refreshes.append(1)

    entity._entry = entry
    entity.hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_update_entry=_update)
    )
    entity.coordinator = types.SimpleNamespace(
        data=data if data is not None else _data(), async_request_refresh=_refresh
    )
    entity._runtime_data = types.SimpleNamespace(client=client or _Client())
    entity.async_write_ha_state = lambda: None
    entity.updates = updates
    entity.refreshes = refreshes
    return entity


def _set(entity, value):
    asyncio.run(entity.async_set_native_value(value))


def test_the_range_runs_from_the_charger_minimum_to_the_circuit_rating():
    entity = _entity(options={"max_charge_current_a": 20})
    assert (entity.native_min_value, entity.native_max_value) == (6.0, 20.0)


def test_the_range_ignores_the_comfort_ceiling_itself():
    """Otherwise lowering it once would make it impossible to raise it again."""
    entity = _entity(options={"max_comfort_current_a": 10})
    assert entity.native_max_value == 32.0


def test_without_a_ceiling_the_entity_reads_the_top_of_the_range():
    assert _entity(options={"max_charge_current_a": 16}).native_value == 16.0


def test_the_entity_reads_the_stored_ceiling():
    assert _entity(options={"max_comfort_current_a": 12}).native_value == 12.0


def test_a_stored_ceiling_above_a_lowered_rating_reads_as_the_rating():
    entity = _entity(options={"max_charge_current_a": 16, "max_comfort_current_a": 20})
    assert entity.native_value == 16.0


def test_setting_a_ceiling_stores_it_and_lowers_a_current_above_it():
    client = _Client()
    entity = _entity(data=_data(current_target=16), client=client)

    _set(entity, 12)

    assert entity.updates == [{"max_comfort_current_a": 12}]
    assert client.calls == [(12, 32)], "a running 16 A must come down to the new ceiling"
    assert entity.refreshes == [1]


def test_setting_a_ceiling_leaves_a_current_already_below_it_alone():
    client = _Client()
    entity = _entity(data=_data(current_target=8), client=client)

    _set(entity, 12)

    assert entity.updates == [{"max_comfort_current_a": 12}]
    assert client.calls == []


def test_setting_a_ceiling_with_no_reported_current_writes_nothing_to_the_charger():
    client = _Client()
    entity = _entity(data=_data(current_target=None), client=client)

    _set(entity, 12)

    assert entity.updates == [{"max_comfort_current_a": 12}]
    assert client.calls == []


def test_the_top_of_the_range_clears_the_ceiling():
    """ "No extra limit" is the absence of the key, so a rating raised later also raises
    the ceiling instead of leaving it stuck at the old value."""
    entity = _entity(options={"max_comfort_current_a": 12, "max_charge_current_a": 20})

    _set(entity, 20)

    assert entity.updates == [{"max_charge_current_a": 20}]


def test_setting_the_value_already_held_changes_nothing():
    client = _Client()
    entity = _entity(options={"max_comfort_current_a": 12}, data=_data(current_target=10))

    _set(entity, 12)

    assert entity.updates == []
    assert client.calls == []


def test_a_value_above_the_circuit_rating_is_refused():
    from homeassistant.exceptions import HomeAssistantError

    entity = _entity(options={"max_charge_current_a": 16})

    with pytest.raises(HomeAssistantError, match="unsupported_current"):
        _set(entity, 20)
    assert entity.updates == []


def test_a_value_below_the_charger_minimum_is_refused():
    from homeassistant.exceptions import HomeAssistantError

    entity = _entity()
    with pytest.raises(HomeAssistantError):
        _set(entity, 3)
    assert entity.updates == []


def test_a_failed_write_to_the_charger_is_reported():
    from homeassistant.exceptions import HomeAssistantError

    entity = _entity(data=_data(current_target=16), client=_Client(ok=False))

    with pytest.raises(HomeAssistantError, match="set_current_failed"):
        _set(entity, 12)


def test_the_number_entity_is_registered_with_the_platform():
    from tuya_ev_charger import number

    assert number.TuyaEVChargerMaxComfortCurrentNumber.entity_description.key == (
        "max_comfort_current"
    )
    assert number.MAX_COMFORT_CURRENT_DESCRIPTION.entity_category is not None


# --- end to end through the regulation ------------------------------------------


def test_surplus_regulation_never_exceeds_the_comfort_ceiling(monkeypatch):
    """A surplus big enough for 32 A: the ramp climbs, and stops at the ceiling."""
    from test_surplus_state_machine import _charging_harness, _metrics

    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -9000},
        options={"max_comfort_current_a": 12, "surplus_adjust_up_cooldown_s": 0},
    )
    h.coordinator.data = _metrics(charging=True, current_target=11, total_power_kw=2.5)

    assert h.tick() == "adjust_current"
    h.coordinator.data = _metrics(charging=True, current_target=12, total_power_kw=2.8)
    h.tick(10)
    h.tick(10)

    written = [v for kind, v in h.writes if kind == "current"]
    assert written == [12], f"the regulation must stop at the ceiling, wrote {written}"


def test_regulation_brings_a_current_above_the_ceiling_straight_down(monkeypatch):
    """After the ceiling is lowered mid-charge (or at a restart), a 16 A setpoint is
    above it: the protection path writes it down in one step, no 1 A ramp."""
    from test_surplus_state_machine import _charging_harness, _metrics

    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -9000},
        options={"max_comfort_current_a": 12},
    )
    h.coordinator.data = _metrics(charging=True, current_target=16, total_power_kw=3.5)
    h.tick()

    written = [v for kind, v in h.writes if kind == "current"]
    assert written and max(written) <= 12, f"wrote {written}"


def test_force_charge_stays_under_the_comfort_ceiling(monkeypatch):
    """ "As fast as you can" means as fast as the ceiling allows."""
    from test_surplus_state_machine import Harness, _metrics

    h = Harness(
        monkeypatch,
        metrics=_metrics(charging=False),
        options={"max_comfort_current_a": 12},
    )
    asyncio.run(h.controller.async_force_charge_for(3600))
    for _ in range(3):
        h.tick(10)
        h.coordinator.data = _metrics(charging=True, current_target=12, total_power_kw=2.8)

    written = [v for kind, v in h.writes if kind == "current"]
    assert all(v <= 12 for v in written), f"force charge wrote {written}"


def test_force_charge_with_a_requested_current_above_the_ceiling_is_clamped(monkeypatch):
    from test_surplus_state_machine import Harness, _metrics

    h = Harness(
        monkeypatch,
        metrics=_metrics(charging=True, current_target=6, total_power_kw=1.4),
        options={"max_comfort_current_a": 12},
    )
    asyncio.run(h.controller.async_force_charge_for(3600, 16))
    for _ in range(4):
        h.tick(10)

    written = [v for kind, v in h.writes if kind == "current"]
    assert written, "force charge should raise the current"
    assert all(v <= 12 for v in written), f"force charge wrote {written}"
