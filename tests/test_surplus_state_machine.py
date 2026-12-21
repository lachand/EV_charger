"""Characterisation of the surplus state machine.

This is the safety net for extracting the decision layer. `solar_surplus.py` is
the most critical module and its state machine had no tests at all: the only file
importing it exercised the protection-cap helpers. The delays, ramp cooldowns and
battery hysteresis below are the subtlest logic in the integration and were
entirely uncovered.

These tests pin down *current* behaviour. They must pass unchanged before and
after the refactor — if one has to be edited to go green, that is a behaviour
change and must be treated as such rather than absorbed into the refactor.
"""

from __future__ import annotations

import asyncio
import types

import pytest


class _State:
    def __init__(self, value, unit="W"):
        self.state = str(value)
        self.attributes = {"unit_of_measurement": unit}


class _Hass:
    def __init__(self, sensors):
        self.scheduled: list = []
        self.states = types.SimpleNamespace(get=lambda entity_id: self._sensors.get(entity_id))
        self._sensors = {k: _State(v) for k, v in sensors.items()}

    def set(self, entity_id, value):
        self._sensors[entity_id] = _State(value)

    def add_job(self, target, *args):
        # The services schedule an evaluation through the event loop; tests drive
        # it explicitly with tick() instead, so this only needs to not blow up.
        self.scheduled.append(args[0] if args else None)


class _Client:
    """The whole client surface the evaluation path touches: two writes."""

    def __init__(self, *, set_current_ok=True, set_enabled_ok=True):
        self.writes: list[tuple[str, object]] = []
        self._set_current_ok = set_current_ok
        self._set_enabled_ok = set_enabled_ok

    async def async_set_charge_current(self, value):
        self.writes.append(("current", value))
        return self._set_current_ok

    async def async_set_charge_enabled(self, value):
        self.writes.append(("enabled", value))
        return self._set_enabled_ok


class _Coordinator:
    def __init__(self, data):
        self.data = data
        self.refreshes = 0

    async def async_request_refresh(self):
        self.refreshes += 1


def _metrics(
    *,
    charging=False,
    current_target=None,
    total_power_kw=0.0,
    max_current=32,
    phases=None,
    plugged=True,
):
    """Only the EVMetrics fields the evaluation path reads.

    Not charging means a car plugged in that does not draw; `plugged=False` is
    the empty socket, where no start is sent."""
    phases = phases or {}
    l1 = phases.get("L1")
    return types.SimpleNamespace(
        do_charge=charging,
        status="charging" if charging else ("plugged_in" if plugged else "idle"),
        work_state_debug="WORKING" if charging else ("IDLEINS" if plugged else "IDLE"),
        current_target=current_target,
        total_power=total_power_kw,
        power_l1=total_power_kw,
        max_current_cfg=max_current,
        adjust_current_options=[],
        session_energy_kwh=0.0,
        phases=phases,
        voltage_l1=l1.voltage if l1 else 0.0,
    )


BASE_OPTIONS = {
    "surplus_mode_enabled": True,
    "surplus_sensor_entity_id": "sensor.grid",
    "surplus_start_threshold_w": 1400,
    "surplus_stop_threshold_w": 1000,
    "continuous_current": True,
}


class Harness:
    """A controller wired to fakes, with an injected clock."""

    def __init__(self, monkeypatch, *, options=None, sensors=None, metrics=None, client=None):
        from tuya_ev_charger import solar_surplus

        self.now = 1000.0
        monkeypatch.setattr(solar_surplus, "monotonic", lambda: self.now)

        merged = {**BASE_OPTIONS, **(options or {})}
        self.hass = _Hass(sensors or {"sensor.grid": -3000})
        self.client = client or _Client()
        self.coordinator = _Coordinator(metrics if metrics is not None else _metrics())
        entry = types.SimpleNamespace(options=merged, title="test", entry_id="test")

        # Real __init__: it does no I/O, so every field is initialised properly
        # rather than guessed at.
        self.controller = solar_surplus.SolarSurplusController(
            hass=self.hass,
            entry=entry,
            client=self.client,
            coordinator=self.coordinator,
        )

    def tick(self, seconds=0.0):
        """Advance the clock, then run one evaluation."""
        self.now += seconds
        asyncio.run(self.controller._async_evaluate_once("test"))
        return self.controller._last_decision_reason

    @property
    def writes(self):
        return self.client.writes


# --- guards before any regulation ------------------------------------------


def test_no_coordinator_data(monkeypatch):
    h = Harness(monkeypatch, metrics=None)
    h.coordinator.data = None
    assert h.tick() == "no_coordinator_data"
    assert h.writes == []


def test_surplus_mode_off_does_nothing(monkeypatch):
    h = Harness(monkeypatch, options={"surplus_mode_enabled": False})
    assert h.tick() == "mode_disabled"
    assert h.writes == []


def test_missing_grid_sensor(monkeypatch):
    h = Harness(monkeypatch, options={"surplus_sensor_entity_id": ""})
    assert h.tick() == "missing_grid_sensor"


def test_unavailable_grid_sensor(monkeypatch):
    h = Harness(monkeypatch, sensors={"sensor.grid": "unavailable"})
    assert h.tick() == "grid_sensor_unavailable"


# --- external charge-allowed gate -------------------------------------------


def test_no_external_sensor_configured_never_blocks(monkeypatch):
    """Not configuring the sensor must never be why a charge fails to run."""
    h = Harness(monkeypatch)
    assert h.tick() != "external_charge_blocked"


def test_external_charge_allowed_sensor_blocks_an_active_charge(monkeypatch):
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "binary_sensor.on_grid": "off"},
        options={"external_charge_allowed_sensor_entity_id": "binary_sensor.on_grid"},
    )
    assert h.tick() == "external_charge_blocked"
    assert ("enabled", False) in h.writes


def test_external_charge_allowed_sensor_inverted(monkeypatch):
    """An off-grid indicator: 'on' means blocked, so the option inverts it."""
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "binary_sensor.off_grid": "on"},
        options={
            "external_charge_allowed_sensor_entity_id": "binary_sensor.off_grid",
            "external_charge_allowed_sensor_inverted": True,
        },
    )
    assert h.tick() == "external_charge_blocked"


def test_external_charge_allowed_sensor_unavailable_fails_closed(monkeypatch):
    """Unlike the power sensors, a gap in this reading is exactly when the
    safety veto matters most, so it must not fail open."""
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "binary_sensor.on_grid": "unavailable"},
        options={"external_charge_allowed_sensor_entity_id": "binary_sensor.on_grid"},
    )
    assert h.tick() == "external_charge_blocked"


def test_the_external_charge_allowed_sensor_is_watched_for_state_changes(monkeypatch):
    """Reacting the instant it switches is the entire point; without the
    subscription an off-grid transition would wait for the next poll."""
    h = Harness(
        monkeypatch,
        options={"external_charge_allowed_sensor_entity_id": "binary_sensor.on_grid"},
    )
    assert "binary_sensor.on_grid" in h.controller._inputs.tracked_sensor_entities()


# --- start path ------------------------------------------------------------


def test_below_start_threshold_never_starts(monkeypatch):
    # Exporting only 500 W, start threshold is 1400 W.
    h = Harness(monkeypatch, sensors={"sensor.grid": -500})
    assert h.tick() == "below_start_threshold"
    assert h.writes == []


def test_start_waits_for_the_start_delay(monkeypatch):
    from tuya_ev_charger.solar_surplus import FIXED_START_DELAY_S

    h = Harness(monkeypatch, sensors={"sensor.grid": -3000})

    # First sighting only arms the timer.
    assert h.tick() == "start_delay_pending"
    assert h.writes == []

    # Still inside the delay.
    assert h.tick(FIXED_START_DELAY_S - 1) == "start_delay_pending"
    assert h.writes == []

    # Delay elapsed: the charge starts at the minimum current.
    assert h.tick(2) == "surplus_start"
    assert ("enabled", True) in h.writes


def test_a_surplus_dip_disarms_the_start_timer(monkeypatch):
    """The delay exists to ride out transients; it must reset, not accumulate."""
    from tuya_ev_charger.solar_surplus import FIXED_START_DELAY_S

    h = Harness(monkeypatch, sensors={"sensor.grid": -3000})
    assert h.tick() == "start_delay_pending"

    h.hass.set("sensor.grid", -100)  # cloud
    assert h.tick(FIXED_START_DELAY_S - 5) == "below_start_threshold"
    assert h.controller._timers.start_candidate_since is None

    # Sun returns: the full delay must be served again from scratch.
    h.hass.set("sensor.grid", -3000)
    assert h.tick(1) == "start_delay_pending"
    assert h.tick(FIXED_START_DELAY_S - 1) == "start_delay_pending"


def test_a_failed_start_write_is_reported(monkeypatch):
    from tuya_ev_charger.solar_surplus import FIXED_START_DELAY_S

    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000},
        client=_Client(set_enabled_ok=False),
    )
    h.tick()
    assert h.tick(FIXED_START_DELAY_S + 1) == "failed_start_charge"


# --- stop path -------------------------------------------------------------


def _charging_harness(monkeypatch, **kwargs):
    """A controller already mid-session at 10 A."""
    options = kwargs.pop("options", {})
    h = Harness(
        monkeypatch,
        options=options,
        metrics=_metrics(charging=True, current_target=10, total_power_kw=2.3),
        **kwargs,
    )
    return h


def test_stop_waits_for_the_stop_delay(monkeypatch):
    from tuya_ev_charger.solar_surplus import FIXED_STOP_DELAY_S

    # Importing 2 kW: well below the stop threshold.
    h = _charging_harness(monkeypatch, sensors={"sensor.grid": 2000})

    assert h.tick() == "stop_delay_pending"
    assert h.writes == []

    assert h.tick(FIXED_STOP_DELAY_S - 1) == "stop_delay_pending"
    assert h.writes == []

    assert h.tick(2) == "below_stop_threshold"
    assert ("enabled", False) in h.writes


def test_recovering_surplus_disarms_the_stop_timer(monkeypatch):
    from tuya_ev_charger.solar_surplus import FIXED_STOP_DELAY_S

    h = _charging_harness(monkeypatch, sensors={"sensor.grid": 2000})
    assert h.tick() == "stop_delay_pending"

    h.hass.set("sensor.grid", -4000)
    h.tick(FIXED_STOP_DELAY_S - 5)
    assert h.controller._timers.stop_candidate_since is None
    assert ("enabled", False) not in h.writes


def test_a_failed_stop_write_does_not_end_the_tracked_session(monkeypatch):
    """Asymmetric with the start path (a failed start surfaces
    failed_start_charge explicitly): a failed stop write neither raises nor
    is reported, and -- checked here -- does not mark the session as ended,
    which would desync the integration's own bookkeeping from a charger that
    never actually stopped."""
    from tuya_ev_charger.solar_surplus import FIXED_STOP_DELAY_S

    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": 2000},
        client=_Client(set_enabled_ok=False),
    )
    h.controller._session_active = True

    assert h.tick() == "stop_delay_pending"
    assert h.tick(FIXED_STOP_DELAY_S) == "below_stop_threshold"
    assert ("enabled", False) in h.writes
    assert h.controller._session_active is True


# --- ramp and cooldowns ----------------------------------------------------


def test_ramp_moves_one_step_and_then_waits_for_the_cooldown(monkeypatch):
    # Charging at 10 A with plenty of surplus: target is above, so it ramps up.
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -5000},
        options={"surplus_adjust_up_cooldown_s": 60},
    )

    assert h.tick() == "adjust_current"
    stepped = [v for kind, v in h.writes if kind == "current"]
    assert stepped == [11], "must move a single 1 A step, not jump to the target"

    # The charger now reports 11 A; the cooldown blocks the next step.
    h.coordinator.data = _metrics(charging=True, current_target=11, total_power_kw=2.5)
    assert h.tick(10) == "adjust_cooldown_active"
    assert [v for kind, v in h.writes if kind == "current"] == [11]

    # Once elapsed, one more step.
    assert h.tick(60) == "adjust_current"
    assert [v for kind, v in h.writes if kind == "current"] == [11, 12]


def test_a_failed_ramp_write_is_surfaced_as_a_failure(monkeypatch):
    """A refused regulation write is reported like a refused start or force
    charge, not as the "adjust_current" that was decided (audit B2)."""
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -5000},
        client=_Client(set_current_ok=False),
    )
    assert h.tick() == "failed_set_current"
    assert [v for kind, v in h.writes if kind == "current"] == [11]


def test_up_and_down_cooldowns_are_independent(monkeypatch):
    """A long up-cooldown must not delay a reduction: they are separate timers."""
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -5000},
        options={
            "surplus_adjust_up_cooldown_s": 600,
            "surplus_adjust_down_cooldown_s": 0,
        },
    )
    assert h.tick() == "adjust_current"  # up, arms the up-cooldown

    # Surplus shrinks to ~2000 W (8 A) -- lower than the 11 A setpoint but still
    # comfortably above the stop threshold, so the target drops without stopping.
    h.coordinator.data = _metrics(charging=True, current_target=11, total_power_kw=2.5)
    h.hass.set("sensor.grid", 500)
    assert h.tick(1) == "adjust_current"
    assert [v for kind, v in h.writes if kind == "current"] == [11, 10]


def test_holding_when_target_matches(monkeypatch):
    # ~10 A of surplus while charging at 10 A.
    h = _charging_harness(monkeypatch, sensors={"sensor.grid": -2300})
    assert h.tick() in {"holding_current", "adjust_current", "target_already_reached"}


# --- battery hysteresis ----------------------------------------------------


def test_battery_hysteresis_blocks_below_high_then_allows_above(monkeypatch):
    """Below the high threshold on first sight, the battery may not contribute."""
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "sensor.soc": 50},
        options={
            "surplus_battery_soc_sensor_entity_id": "sensor.soc",
            "surplus_battery_soc_high_threshold_pct": 80,
            "surplus_battery_soc_low_threshold_pct": 60,
        },
    )
    assert h.tick() == "battery_soc_below_threshold"

    # Crossing the high threshold enables it.
    h.hass.set("sensor.soc", 85)
    assert h.tick(1) == "start_delay_pending"


def test_battery_hysteresis_holds_between_the_thresholds(monkeypatch):
    """Once enabled it stays enabled until the *low* threshold, not the high."""
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "sensor.soc": 85},
        options={
            "surplus_battery_soc_sensor_entity_id": "sensor.soc",
            "surplus_battery_soc_high_threshold_pct": 80,
            "surplus_battery_soc_low_threshold_pct": 60,
        },
    )
    h.tick()
    assert h.controller._inputs._battery_soc_hysteresis_enabled is True

    # 70 % is below high but above low: must stay enabled.
    h.hass.set("sensor.soc", 70)
    h.tick(1)
    assert h.controller._inputs._battery_soc_hysteresis_enabled is True

    # Below low: disabled again.
    h.hass.set("sensor.soc", 55)
    h.tick(1)
    assert h.controller._inputs._battery_soc_hysteresis_enabled is False


# --- battery-floor / off-peak fallback --------------------------------------


def test_battery_floor_starts_a_grid_charge_inside_the_off_peak_window(monkeypatch):
    from datetime import datetime

    from tuya_ev_charger import solar_surplus

    monkeypatch.setattr(solar_surplus.dt_util, "now", lambda: datetime(2024, 1, 1, 23, 0))
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "sensor.soc": 40},
        options={
            "surplus_battery_soc_sensor_entity_id": "sensor.soc",
            "surplus_battery_soc_high_threshold_pct": 80,
            "surplus_battery_soc_low_threshold_pct": 60,
            "off_peak_windows": "22:00-06:00",
        },
    )
    assert h.tick() == "battery_floor_off_peak_start"
    assert ("enabled", True) in h.writes


def test_off_peak_window_starts_the_charge_with_surplus_mode_off(monkeypatch):
    """#43: with surplus mode off, an off-peak window had no effect at all --
    the tariff gate never started a charge for the plain "off-peak, no
    deadline" case, so evaluation fell through to the mode-disabled gate.
    This reproduces nilsburg's report end to end through the real
    controller, not just the isolated gate."""
    from datetime import datetime

    from tuya_ev_charger import solar_surplus

    monkeypatch.setattr(solar_surplus.dt_util, "now", lambda: datetime(2024, 1, 1, 23, 0))
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000},
        options={
            "surplus_mode_enabled": False,
            "off_peak_windows": "22:00-06:00",
        },
    )
    assert h.tick() == "tariff_off_peak"
    assert ("enabled", True) in h.writes


def test_battery_floor_still_hard_stops_without_an_off_peak_window(monkeypatch):
    """Backward-compat pin at the state-machine level: nobody without an
    off-peak window configured may see any behavioural change."""
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "sensor.soc": 40},
        options={
            "surplus_battery_soc_sensor_entity_id": "sensor.soc",
            "surplus_battery_soc_high_threshold_pct": 80,
            "surplus_battery_soc_low_threshold_pct": 60,
        },
    )
    assert h.tick() == "battery_soc_below_threshold"
    assert h.writes == []


def test_battery_floor_grid_charge_stops_when_the_window_closes(monkeypatch):
    from datetime import datetime

    from tuya_ev_charger import solar_surplus
    from tuya_ev_charger.solar_surplus import FIXED_STOP_DELAY_S

    monkeypatch.setattr(solar_surplus.dt_util, "now", lambda: datetime(2024, 1, 1, 23, 0))
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "sensor.soc": 40},
        options={
            "surplus_battery_soc_sensor_entity_id": "sensor.soc",
            "surplus_battery_soc_high_threshold_pct": 80,
            "surplus_battery_soc_low_threshold_pct": 60,
            "off_peak_windows": "22:00-06:00",
        },
    )
    assert h.tick() == "battery_floor_off_peak_charging"

    # The window closes: the fallback hands control back to the ordinary
    # battery-floor stop, which must run its own stop delay from scratch --
    # the fallback reset the timer on every cycle it was in control.
    monkeypatch.setattr(solar_surplus.dt_util, "now", lambda: datetime(2024, 1, 1, 8, 0))
    assert h.tick() == "stop_delay_pending"
    assert h.tick(FIXED_STOP_DELAY_S + 1) == "battery_soc_below_threshold"
    assert ("enabled", False) in h.writes


def test_the_battery_floor_fallback_does_not_need_a_grid_sensor(monkeypatch):
    from datetime import datetime

    from tuya_ev_charger import solar_surplus

    monkeypatch.setattr(solar_surplus.dt_util, "now", lambda: datetime(2024, 1, 1, 23, 0))
    h = Harness(
        monkeypatch,
        sensors={"sensor.soc": 40},
        options={
            "surplus_sensor_entity_id": "",
            "surplus_battery_soc_sensor_entity_id": "sensor.soc",
            "surplus_battery_soc_high_threshold_pct": 80,
            "surplus_battery_soc_low_threshold_pct": 60,
            "off_peak_windows": "22:00-06:00",
        },
    )
    assert h.tick() == "battery_floor_off_peak_start"
    assert ("enabled", True) in h.writes


# --- off-peak sensor ---------------------------------------------------------


def test_no_off_peak_sensor_falls_back_to_windows(monkeypatch):
    from datetime import datetime

    from tuya_ev_charger import solar_surplus

    monkeypatch.setattr(solar_surplus.dt_util, "now", lambda: datetime(2024, 1, 1, 23, 0))
    h = Harness(monkeypatch, options={"off_peak_windows": "22:00-06:00"})
    assert h.controller._inputs.resolve_off_peak_now() is True


def test_off_peak_sensor_reports_on_as_off_peak(monkeypatch):
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "input_boolean.off_peak": "on"},
        options={"off_peak_sensor_entity_id": "input_boolean.off_peak"},
    )
    assert h.controller._inputs.resolve_off_peak_now() is True


def test_off_peak_sensor_inverted(monkeypatch):
    """A peak-hours indicator: 'on' means peak, so the option inverts it."""
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "input_boolean.peak": "on"},
        options={
            "off_peak_sensor_entity_id": "input_boolean.peak",
            "off_peak_sensor_inverted": True,
        },
    )
    assert h.controller._inputs.resolve_off_peak_now() is False


def test_off_peak_sensor_wins_over_windows(monkeypatch):
    """Configuring both: the sensor is authoritative, windows stop gating."""
    from datetime import datetime

    from tuya_ev_charger import solar_surplus

    # 23:00 falls inside the window, so a window-only reading would say True.
    monkeypatch.setattr(solar_surplus.dt_util, "now", lambda: datetime(2024, 1, 1, 23, 0))
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "input_boolean.off_peak": "off"},
        options={
            "off_peak_windows": "22:00-06:00",
            "off_peak_sensor_entity_id": "input_boolean.off_peak",
        },
    )
    assert h.controller._inputs.resolve_off_peak_now() is False


def test_off_peak_sensor_unavailable_fails_open_not_to_windows(monkeypatch):
    """Unlike the external charge-allowed veto, a gap here must not block --
    and must not silently fall back to windows either, since the sensor is
    supposed to be authoritative once configured."""
    from datetime import datetime

    from tuya_ev_charger import solar_surplus

    # Inside the window, so a fallback to windows would say True.
    monkeypatch.setattr(solar_surplus.dt_util, "now", lambda: datetime(2024, 1, 1, 23, 0))
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "input_boolean.off_peak": "unavailable"},
        options={
            "off_peak_windows": "22:00-06:00",
            "off_peak_sensor_entity_id": "input_boolean.off_peak",
        },
    )
    assert h.controller._inputs.resolve_off_peak_now() is None


def test_the_off_peak_sensor_is_watched_for_state_changes(monkeypatch):
    h = Harness(
        monkeypatch,
        options={"off_peak_sensor_entity_id": "input_boolean.off_peak"},
    )
    assert "input_boolean.off_peak" in h.controller._inputs.tracked_sensor_entities()


def test_off_peak_sensor_drives_the_battery_floor_fallback_like_a_window_would(monkeypatch):
    """End-to-end: the sensor's reading reaches
    `_gate_battery_floor_tariff_fallback` exactly the way an off-peak window
    already does (see `test_battery_floor_starts_a_grid_charge_inside_the_off_peak_window`)."""
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "sensor.soc": 40, "input_boolean.off_peak": "on"},
        options={
            "surplus_battery_soc_sensor_entity_id": "sensor.soc",
            "surplus_battery_soc_high_threshold_pct": 80,
            "surplus_battery_soc_low_threshold_pct": 60,
            "off_peak_sensor_entity_id": "input_boolean.off_peak",
        },
    )
    assert h.tick() == "battery_floor_off_peak_start"
    assert ("enabled", True) in h.writes


# --- critical peak (B10) ----------------------------------------------------


def _critical_peak_harness(monkeypatch, *, sensors=None, options=None):
    """20:00, peak hours, a deadline at 22:00 tight enough to normally
    override the wait -- see test_a_tight_deadline_overrides_the_tariff in
    test_charge_planner.py for the same numbers at the pure-planner level."""
    from datetime import datetime

    from tuya_ev_charger import solar_surplus

    monkeypatch.setattr(solar_surplus.dt_util, "now", lambda: datetime(2024, 1, 1, 20, 0))
    return Harness(
        monkeypatch,
        sensors=sensors or {},
        options={
            "surplus_mode_enabled": False,
            "off_peak_windows": "22:00-06:00",
            "departure_time": "22:00",
            "departure_energy_kwh": 20,
            **(options or {}),
        },
    )


def test_a_departure_deadline_still_overrides_peak_hours_without_a_critical_peak_sensor_configured(
    monkeypatch,
):
    """Baseline: nobody who has not configured the new sensor sees any
    change. Closes a pre-existing gap too -- this exact scenario was only
    ever tested at the pure planner level (test_a_tight_deadline_overrides_the_tariff),
    never end to end through the controller."""
    h = _critical_peak_harness(monkeypatch)
    assert h.tick() == "tariff_deadline"
    assert ("enabled", True) in h.writes


def test_a_critical_peak_sensor_suppresses_the_deadline_override_during_peak_hours(monkeypatch):
    h = _critical_peak_harness(
        monkeypatch,
        sensors={"input_boolean.critical_peak": "on"},
        options={"critical_peak_sensor_entity_id": "input_boolean.critical_peak"},
    )
    assert h.tick() == "tariff_critical_peak"
    assert ("enabled", True) not in h.writes


def test_critical_peak_sensor_off_does_not_suppress_the_deadline_override(monkeypatch):
    h = _critical_peak_harness(
        monkeypatch,
        sensors={"input_boolean.critical_peak": "off"},
        options={"critical_peak_sensor_entity_id": "input_boolean.critical_peak"},
    )
    assert h.tick() == "tariff_deadline"
    assert ("enabled", True) in h.writes


def test_the_critical_peak_sensor_can_be_inverted(monkeypatch):
    """A "normal pricing" indicator: 'off' means critical, so the option
    inverts it -- same shape as test_off_peak_sensor_inverted."""
    h = _critical_peak_harness(
        monkeypatch,
        sensors={"input_boolean.normal_pricing": "off"},
        options={
            "critical_peak_sensor_entity_id": "input_boolean.normal_pricing",
            "critical_peak_sensor_inverted": True,
        },
    )
    assert h.tick() == "tariff_critical_peak"
    assert ("enabled", True) not in h.writes


def test_a_critical_peak_reading_is_ignored_during_off_peak_hours(monkeypatch):
    """Off-peak pricing is untouched by this signal, so a critical reading
    must not block the ordinary off-peak charge."""
    from datetime import datetime

    from tuya_ev_charger import solar_surplus

    monkeypatch.setattr(solar_surplus.dt_util, "now", lambda: datetime(2024, 1, 1, 23, 0))
    h = Harness(
        monkeypatch,
        sensors={"input_boolean.critical_peak": "on"},
        options={
            "surplus_mode_enabled": False,
            "off_peak_windows": "22:00-06:00",
            "critical_peak_sensor_entity_id": "input_boolean.critical_peak",
        },
    )
    assert h.tick() == "tariff_off_peak"
    assert ("enabled", True) in h.writes


# --- protection caps ------------------------------------------------------


def test_cap_only_sends_no_start_until_vehicle_is_connected(monkeypatch):
    h = Harness(
        monkeypatch,
        options={
            "surplus_mode_enabled": False,
            "cap_only_regulation": True,
            "max_house_power_w": 5500,
        },
        sensors={"sensor.grid": 500},
        metrics=_metrics(plugged=False),
    )

    assert h.tick() == "cap_only_waiting_for_vehicle"
    assert h.tick(seconds=8) == "cap_only_waiting_for_vehicle"
    assert h.writes == []

    h.coordinator.data.status = "plugged_in"
    h.coordinator.data.work_state_debug = "IDLEINS"
    assert h.tick() == "cap_only_start"
    assert h.writes == [("current", 6), ("enabled", True)]


def test_protection_cap_writes_straight_down_without_ramping(monkeypatch):
    """An overload is not a passing cloud: no 1 A step, no cooldown."""
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -5000, "sensor.total_load": 7000},
        options={
            "max_inverter_power_w": 5500,
            "total_load_sensor_entity_id": "sensor.total_load",
        },
    )
    h.coordinator.data = _metrics(charging=True, current_target=32, total_power_kw=5.0)

    reason = h.tick()
    # Budget 5500 - (7000 - 5000) = 3500 W -> 15 A, written directly from 32 A.
    assert ("current", 15) in h.writes

    # One write per cycle. Continuing into surplus regulation after a protection
    # reduction wrote twice -- two beeps -- and the second write dropped the car
    # to 7 A, because the ramp did not recognise the 15 A it had just written and
    # restarted from the minimum. The cap says 15 A is fine; the car must get it.
    currents = [v for kind, v in h.writes if kind == "current"]
    assert currents == [15], f"protection reduction wrote more than once: {currents}"
    assert reason == "inverter_limit_reduced", (
        "the binding protection limit must be what the user sees, not the surplus "
        "action that ran afterwards"
    )


def test_protection_cap_stops_when_even_the_minimum_will_not_fit(monkeypatch):
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -5000, "sensor.total_load": 10000},
        options={
            "max_inverter_power_w": 5500,
            "total_load_sensor_entity_id": "sensor.total_load",
        },
    )
    assert h.tick() == "inverter_limit_no_headroom"
    assert ("enabled", False) in h.writes


# The charger refreshes its power reading (DP 102) about once a minute, so a
# session that has just started still reports 0 W while the grid meter already
# includes the car. Each test below starts from a charger seen idle, because the
# estimate only applies to a start this controller has watched happen.

LOAD_LIMIT_OPTS = {"max_house_power_w": 6000}


def _start_forced_charge(h, current_a):
    """One idle evaluation that starts a forced charge, then the charger reports
    the session with no power reading yet."""
    asyncio.run(h.controller.async_force_charge_for(duration_s=3600, current_a=current_a))
    h.tick()
    assert ("enabled", True) in h.writes
    h.coordinator.data = _metrics(charging=True, current_target=current_a, total_power_kw=0.0)


def test_a_charge_start_is_not_cut_while_the_power_reading_lags(monkeypatch):
    """The reported loop: 1159 W of house, a forced 16 A start, and 50 s later the
    grid meter reads 4649 W while the charger still says 0 W. Counting the car as
    household load left no headroom and stopped a charge that fits the limit."""
    h = Harness(monkeypatch, options=LOAD_LIMIT_OPTS, sensors={"sensor.grid": 1159})
    _start_forced_charge(h, 16)

    h.hass.set("sensor.grid", 4649)
    reason = h.tick(seconds=50)

    assert reason != "load_limit_no_headroom"
    assert ("enabled", False) not in h.writes
    assert ("current", 6) not in h.writes


def test_a_real_overload_still_stops_a_charge_that_just_started(monkeypatch):
    """The estimate only removes the car: a house that exceeds the limit on its
    own leaves no headroom whichever figure is used for the car."""
    h = Harness(monkeypatch, options=LOAD_LIMIT_OPTS, sensors={"sensor.grid": 1159})
    _start_forced_charge(h, 16)

    h.hass.set("sensor.grid", 10500)

    assert h.tick(seconds=50) == "load_limit_no_headroom"
    assert ("enabled", False) in h.writes


def test_the_measurement_rules_again_once_the_start_window_has_passed(monkeypatch):
    """A charger still reporting 0 W long after the start is not lagging: the car
    is not drawing, and the grid reading is all household load."""
    h = Harness(monkeypatch, options=LOAD_LIMIT_OPTS, sensors={"sensor.grid": 1159})
    _start_forced_charge(h, 16)

    h.hass.set("sensor.grid", 4649)
    assert h.tick(seconds=50) != "load_limit_no_headroom"

    assert h.tick(seconds=91) == "load_limit_no_headroom"
    assert ("enabled", False) in h.writes


def test_the_estimate_keeps_the_setpoint_but_never_raises_it(monkeypatch):
    """The grid meter lags too. Until it shows the car, removing the commanded
    power from it under-states the house and would widen the cap. The estimate
    may only keep the current that is already flowing."""
    ladder = tuple(range(6, 33))
    h = Harness(monkeypatch, options=LOAD_LIMIT_OPTS, sensors={"sensor.grid": 3000})
    _start_forced_charge(h, 12)

    # Grid still 3000 W, car not in it yet. Measured headroom 3000 W -> 13 A;
    # estimated headroom 6000 - (3000 - 2760) = 5760 W -> 25 A. The measured cap
    # already allows the setpoint, so it stands.
    h.tick(seconds=10)
    assert h.controller._caps.protection_cap(h.coordinator.data, ladder) == (13, "load_limit")

    # The house climbs to 3500 W: measured 2500 W -> 10 A, estimated 5260 W ->
    # 22 A. The 12 A setpoint is kept, and nothing above it is offered.
    h.hass.set("sensor.grid", 3500)
    h.tick(seconds=10)
    assert h.controller._caps.protection_cap(h.coordinator.data, ladder) == (12, "load_limit")
    assert [v for kind, v in h.writes if kind == "current"] == [12]


def test_a_partial_first_power_reading_is_topped_up_to_the_setpoint(monkeypatch):
    """The first reading after a start can catch the car mid-ramp (5.6 A seen
    for a 16 A setpoint); it is no more the car's real draw than 0 W was."""
    h = Harness(monkeypatch, options=LOAD_LIMIT_OPTS, sensors={"sensor.grid": 1159})
    _start_forced_charge(h, 16)
    h.coordinator.data = _metrics(charging=True, current_target=16, total_power_kw=1.288)

    h.hass.set("sensor.grid", 4649)
    reason = h.tick(seconds=50)

    # Measured: 6000 - (4649 - 1288) = 2639 W -> 11 A, which would cut 16 A to 11 A.
    assert reason != "load_limit_reduced"
    assert [v for kind, v in h.writes if kind == "current"] == [16]


# A raised setpoint is in the same position as a start: the grid meter shows the
# new current within seconds, the charger's power reading a minute later (#118).


def _a_charge_running_at(h, current_a, power_kw):
    h.coordinator.data = _metrics(charging=True, current_target=current_a, total_power_kw=power_kw)
    h.tick()


def test_a_raised_setpoint_is_not_cut_while_the_power_reading_lags(monkeypatch):
    """8 A with a 3400 W house, the ramp steps to 10 A, the meter shows 5700 W and
    the charger still says 1.84 kW (8 A). Counting the missing 2 A as household
    load left 9 A of headroom and cut the charge it had just raised."""
    h = Harness(monkeypatch, options=LOAD_LIMIT_OPTS, sensors={"sensor.grid": 5240})
    _a_charge_running_at(h, 8, 1.84)
    h.writes.clear()

    h.coordinator.data = _metrics(charging=True, current_target=10, total_power_kw=1.84)
    h.hass.set("sensor.grid", 5700)
    reason = h.tick(seconds=20)

    assert reason != "load_limit_reduced"
    assert [v for kind, v in h.writes if kind == "current"] == []


def test_the_measurement_rules_again_once_a_raise_has_had_time_to_show(monkeypatch):
    h = Harness(monkeypatch, options=LOAD_LIMIT_OPTS, sensors={"sensor.grid": 5240})
    _a_charge_running_at(h, 8, 1.84)
    h.coordinator.data = _metrics(charging=True, current_target=10, total_power_kw=1.84)
    h.hass.set("sensor.grid", 5700)
    h.tick(seconds=20)
    h.writes.clear()

    # Long after the raise the reading is no longer lagging: 1.84 kW is what the car
    # draws, and the rest of the meter is household load -> 9 A of headroom.
    assert h.tick(seconds=91) == "load_limit_reduced"
    assert [v for kind, v in h.writes if kind == "current"] == [9]


def test_a_lowered_setpoint_does_not_open_the_window(monkeypatch):
    h = Harness(monkeypatch, options=LOAD_LIMIT_OPTS, sensors={"sensor.grid": 5700})
    _a_charge_running_at(h, 10, 2.3)
    h.coordinator.data = _metrics(charging=True, current_target=8, total_power_kw=2.3)
    h.tick(seconds=20)

    assert h.controller._caps._target_raised_ts is None


def test_the_inverter_cap_does_not_cut_a_charge_start_either(monkeypatch):
    """Same lag, same arithmetic, read against total load instead of the grid."""
    h = Harness(
        monkeypatch,
        options={
            "max_inverter_power_w": 6000,
            "total_load_sensor_entity_id": "sensor.total_load",
        },
        sensors={"sensor.grid": 1159, "sensor.total_load": 1159},
    )
    _start_forced_charge(h, 16)

    h.hass.set("sensor.grid", 4649)
    h.hass.set("sensor.total_load", 4649)
    reason = h.tick(seconds=50)

    assert reason != "inverter_limit_no_headroom"
    assert ("enabled", False) not in h.writes


# --- three-phase installations (#41) ----------------------------------------


def test_installation_phases_defaults_to_one(monkeypatch):
    """Nobody who has not configured this sees any change -- the one thing
    every existing install implicitly assumed before this option existed."""
    h = Harness(monkeypatch)
    assert h.controller._settings.installation_phases == 1


def test_a_malformed_installation_phases_value_falls_back_to_one(monkeypatch):
    """A legacy or hand-edited options entry narrows to the safe default
    rather than dividing by a nonsensical phase count."""
    h = Harness(monkeypatch, options={"installation_phases": "2"})
    assert h.controller._settings.installation_phases == 1


def test_three_phase_surplus_target_matches_the_report(monkeypatch):
    """Reproduces #41 directly: ~4.5 kW of surplus on a 3-phase charger must
    target ~6 A, not up to whatever the ladder offers."""
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -4500},
        options={"installation_phases": "3"},
    )
    h.tick()
    assert h.controller.snapshot.target_current_a == 6


def test_three_phase_inverter_cap(monkeypatch):
    """The inverter-output cap uses the same watts<->amps conversion as the
    surplus target -- it was just as wrong on a 3-phase install, and this
    one is a protection limit, not just a comfort/cost setting."""
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -5000, "sensor.total_load": 7000},
        options={
            "max_inverter_power_w": 6140,
            "total_load_sensor_entity_id": "sensor.total_load",
            "installation_phases": "3",
        },
    )
    h.coordinator.data = _metrics(charging=True, current_target=32, total_power_kw=5.0)
    # Budget 6140 - (7000 - 5000) = 4140 W -> 6 A at 3 phases (230 V * 3 = 690 W/A).
    reason = h.tick()
    assert ("current", 6) in h.writes
    assert reason == "inverter_limit_reduced"


def test_three_phase_charge_power_estimate(monkeypatch):
    """The departure-deadline planning estimate has the same bug: a 3-phase
    charger's theoretical rating was computed as if single-phase."""
    h = Harness(monkeypatch, options={"surplus_mode_enabled": False, "installation_phases": "3"})
    ladder = tuple(range(6, 33))
    assert h.controller._estimate_charge_power_kw(_metrics(), ladder) == pytest.approx(22.08)


# --- measured line voltage ---------------------------------------------------


def test_line_voltage_falls_back_without_a_measurement():
    from tuya_ev_charger.surplus_metrics import FIXED_LINE_VOLTAGE_V, line_voltage

    assert line_voltage(None) == FIXED_LINE_VOLTAGE_V
    assert line_voltage(_metrics()) == FIXED_LINE_VOLTAGE_V  # phases is empty


def test_line_voltage_ignores_an_implausible_reading():
    """A charger that has never reported (or a genuinely disconnected supply)
    can leave L1's voltage at 0 -- must not become a division by zero, or by
    something meaninglessly small."""
    from tuya_ev_charger.surplus_metrics import FIXED_LINE_VOLTAGE_V, line_voltage

    data = _metrics(phases={"L1": types.SimpleNamespace(voltage=0.0)})
    assert line_voltage(data) == FIXED_LINE_VOLTAGE_V


def test_line_voltage_uses_the_real_reading():
    from tuya_ev_charger.surplus_metrics import line_voltage

    data = _metrics(phases={"L1": types.SimpleNamespace(voltage=253.4)})
    assert line_voltage(data) == 253


def test_a_measured_voltage_shifts_the_surplus_target(monkeypatch):
    """Not just the isolated helper -- the real evaluation path actually uses
    the reading. Solar-heavy grids commonly run above nominal, so this is the
    direction that matters for the protection caps: assuming 230 V when the
    grid is really higher lets them overshoot their configured limit."""
    h = Harness(monkeypatch, sensors={"sensor.grid": -4140})
    h.coordinator.data = _metrics(phases={"L1": types.SimpleNamespace(voltage=253.0, current=0.0)})
    h.tick()
    # 4140 W // 253 V = 16 A, vs 4140 // 230 = 18 A at the nominal voltage.
    assert h.controller.snapshot.target_current_a == 16


# --- installation-phases repair suggestion (#41) -----------------------------


def _tick_with_phases(h, phases, times=1):
    h.coordinator.data = _metrics(phases=phases)
    for _ in range(times):
        h.tick()


_MULTI_PHASE = {
    "L1": types.SimpleNamespace(voltage=230.0, current=10.0),
    "L2": types.SimpleNamespace(voltage=230.0, current=10.0),
}
_SINGLE_PHASE = {"L1": types.SimpleNamespace(voltage=230.0, current=10.0)}
# A single-phase wallbox that still reports a voltage on L2/L3 (#35, #57).
_VOLTAGE_ONLY_L2_L3 = {
    "L1": types.SimpleNamespace(voltage=230.0, current=10.0),
    "L2": types.SimpleNamespace(voltage=230.0, current=0.0),
    "L3": types.SimpleNamespace(voltage=230.0, current=0.0),
}


def test_config_problems_suggests_three_phases_after_enough_polls(monkeypatch):
    """One noisy reading must not be enough -- same reasoning as the grid-sign
    debounce, since an unconnected L2 pin can report a spurious voltage."""
    from tuya_ev_charger.config_diagnosis import REQUIRED_PHASE_SAMPLES

    h = Harness(monkeypatch)
    _tick_with_phases(h, _MULTI_PHASE, times=REQUIRED_PHASE_SAMPLES)
    assert "installation_phases_likely_three" in h.controller.config_problems()


def test_one_multi_phase_poll_is_not_enough(monkeypatch):
    h = Harness(monkeypatch)
    _tick_with_phases(h, _MULTI_PHASE, times=1)
    assert "installation_phases_likely_three" not in h.controller.config_problems()


def test_a_clean_poll_clears_earlier_multi_phase_suspicion(monkeypatch):
    """A charger settling after being polled mid-transient must not leave a
    stuck suggestion -- the count must track the latest reading, not latch."""
    from tuya_ev_charger.config_diagnosis import REQUIRED_PHASE_SAMPLES

    h = Harness(monkeypatch)
    _tick_with_phases(h, _MULTI_PHASE, times=REQUIRED_PHASE_SAMPLES - 1)
    _tick_with_phases(h, _SINGLE_PHASE, times=1)
    assert "installation_phases_likely_three" not in h.controller.config_problems()


def test_config_problems_does_not_suggest_when_already_configured(monkeypatch):
    from tuya_ev_charger.config_diagnosis import REQUIRED_PHASE_SAMPLES

    h = Harness(monkeypatch, options={"installation_phases": "3"})
    _tick_with_phases(h, _MULTI_PHASE, times=REQUIRED_PHASE_SAMPLES)
    assert "installation_phases_likely_three" not in h.controller.config_problems()


def test_a_voltage_on_unused_phases_is_not_a_three_phase_wiring(monkeypatch):
    """A 7.4 kW single-phase wallbox shows L2/L3 entities with a voltage and no
    current; that must not raise "set Installation phases to 3"."""
    from tuya_ev_charger.config_diagnosis import REQUIRED_PHASE_SAMPLES

    h = Harness(monkeypatch)
    _tick_with_phases(h, _VOLTAGE_ONLY_L2_L3, times=2 * REQUIRED_PHASE_SAMPLES)
    assert "installation_phases_likely_three" not in h.controller.config_problems()


def test_config_problems_does_not_suggest_on_single_phase_data(monkeypatch):
    from tuya_ev_charger.config_diagnosis import REQUIRED_PHASE_SAMPLES

    h = Harness(monkeypatch)
    _tick_with_phases(h, _SINGLE_PHASE, times=REQUIRED_PHASE_SAMPLES)
    assert "installation_phases_likely_three" not in h.controller.config_problems()


# --- pause and force charge ----------------------------------------------


def test_pause_suspends_regulation(monkeypatch):
    h = Harness(monkeypatch, sensors={"sensor.grid": -3000})
    asyncio.run(h.controller.async_pause_for(duration_s=600))
    assert h.tick() == "surplus_paused_active"


def test_force_charge_is_clamped_to_the_cap_not_dropped_to_the_minimum(monkeypatch):
    """Forcing a charge overrides scheduling, never the installation's limits --
    but it must still charge as fast as those limits allow.

    Requesting 32 A under a 15 A cap has to give 15 A. Falling back to the
    minimum would hand the user the slowest possible rate in response to an
    explicit request for the fastest.
    """
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -5000, "sensor.total_load": 7000},
        options={
            "max_inverter_power_w": 5500,
            "total_load_sensor_entity_id": "sensor.total_load",
        },
    )
    h.coordinator.data = _metrics(charging=True, current_target=32, total_power_kw=5.0)
    asyncio.run(h.controller.async_force_charge_for(duration_s=600, current_a=32))
    h.tick()

    written = [v for kind, v in h.writes if kind == "current"]
    assert written, "force charge should set a current"
    assert max(written) <= 15, f"force charge exceeded the 15 A cap: {written}"
    assert written[-1] == 15, f"force charge should use the whole cap, wrote {written}"


def test_a_failed_force_charge_current_write_is_reported(monkeypatch):
    """Force charge surfaces a refused write -- every existing force-charge
    test uses a client that always succeeds, so this path had never actually
    run. A plain ramp adjustment reports it too (see test_regressions.py)."""
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000},
        metrics=_metrics(charging=True, current_target=10, total_power_kw=2.3),
        client=_Client(set_current_ok=False),
    )
    asyncio.run(h.controller.async_force_charge_for(duration_s=600, current_a=32))
    assert h.tick() == "force_charge_failed_set_current"


def test_a_failed_force_charge_start_is_reported(monkeypatch):
    """The current is already at the requested target, so only the
    enable-charge write is exercised here -- the other untested force-charge
    failure branch."""
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000},
        metrics=_metrics(charging=False, current_target=32),
        client=_Client(set_enabled_ok=False),
    )
    asyncio.run(h.controller.async_force_charge_for(duration_s=600, current_a=32))
    assert h.tick() == "force_charge_failed_start"


# --- dry run and traceability ---------------------------------------------


def test_dry_run_reports_what_would_happen_without_writing(monkeypatch):
    h = Harness(monkeypatch, sensors={"sensor.grid": -3000})
    report = h.controller.async_dry_run()

    assert report["would_do"] == "idle"
    assert report["reason"] == "start_delay_pending"
    assert report["inputs"]["surplus_w"] == 3000
    assert h.writes == [], "a dry run must never touch the charger"


def test_dry_run_does_not_advance_the_real_timers(monkeypatch):
    """Asking the question must not change the answer.

    The gates arm the start timer as a side effect of being consulted, so the dry
    run is given a copy. Without that, calling the service would make the next
    real evaluation think the delay had already begun.
    """
    h = Harness(monkeypatch, sensors={"sensor.grid": -3000})

    h.controller.async_dry_run()
    assert h.controller._timers.start_candidate_since is None

    # Nor does it consume the delay: the real evaluation still has to serve it.
    assert h.tick() == "start_delay_pending"


def test_dry_run_does_not_disturb_the_forecast_state(monkeypatch):
    h = Harness(
        monkeypatch,
        sensors={"sensor.grid": -3000, "sensor.forecast": 4000},
        options={"surplus_forecast_sensor_entity_id": "sensor.forecast"},
    )
    h.tick()
    ema_before = h.controller._forecast_ema_surplus_w

    h.controller.async_dry_run()
    assert h.controller._forecast_ema_surplus_w == ema_before


def test_dry_run_without_data_says_so(monkeypatch):
    h = Harness(monkeypatch)
    h.coordinator.data = None
    assert "error" in h.controller.async_dry_run()


def test_the_decision_trace_names_the_gate_that_decided(monkeypatch):
    h = Harness(monkeypatch, sensors={"sensor.grid": -3000})
    h.tick()

    trace = h.controller.snapshot.decision_trace
    assert trace["decided_by"] == "start"
    # The gates that declined show how far evaluation got before deciding.
    assert "no_currents" in trace["gates_declined"]
    assert "mode_disabled" in trace["gates_declined"]
    assert trace["surplus_w"] == 3000
    assert trace["start_threshold_w"] == 1400


def test_the_trace_names_the_protection_limit_that_bound(monkeypatch):
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": -5000, "sensor.total_load": 7000},
        options={
            "max_inverter_power_w": 5500,
            "total_load_sensor_entity_id": "sensor.total_load",
        },
    )
    h.coordinator.data = _metrics(charging=True, current_target=32, total_power_kw=5.0)
    h.tick()

    trace = h.controller.snapshot.decision_trace
    assert trace["decided_by"] == "protection_reduce"
    assert trace["protection_cap_a"] == 15
    assert trace["protection_source"] == "inverter_limit"


# --- predictive pre-emption ------------------------------------------------


def test_an_announced_hob_cuts_the_car_before_the_meter_moves(monkeypatch):
    """The limitation documented in 2.13.1, addressed end to end.

    The inverter cap can only react as fast as its sensor. Here the hob switch
    turns on and the total-load reading has not budged yet -- the car must come
    down on the announcement alone.
    """
    h = _charging_harness(
        monkeypatch,
        sensors={
            "sensor.grid": -5000,
            "sensor.total_load": 5500,  # car 5 kW + 500 W baseline; hob not seen
            "switch.hob": "off",
        },
        options={
            "max_inverter_power_w": 5500,
            "total_load_sensor_entity_id": "sensor.total_load",
            "load_reservations": "switch.hob: 3000",
        },
    )
    h.coordinator.data = _metrics(charging=True, current_target=21, total_power_kw=5.0)

    # Nothing announced yet: 5500 - (5500 - 5000) = 5000 W of headroom, so the
    # 21 A setpoint stands and nothing is written.
    h.tick()
    assert ("current", 8) not in h.writes

    # The hob switch flips. The power sensor still reads 5500.
    h.hass.set("switch.hob", "on")
    reason = h.tick(1)

    # 5500 - 500 - 3000 = 2000 W -> 8 A, written straight away.
    assert reason == "inverter_limit_reduced"
    assert ("current", 8) in h.writes


def test_the_reservation_expires_so_the_car_is_not_held_down_twice(monkeypatch):
    """Once the sensor reports the hob, the reservation must stop applying, or
    the same 3 kW would be subtracted twice for as long as the hob was on."""
    from tuya_ev_charger.preemption import DEFAULT_RESERVATION_WINDOW_S

    h = _charging_harness(
        monkeypatch,
        sensors={
            "sensor.grid": -5000,
            "sensor.total_load": 5500,
            "switch.hob": "on",
        },
        options={
            "max_inverter_power_w": 5500,
            "total_load_sensor_entity_id": "sensor.total_load",
            "load_reservations": "switch.hob: 3000",
        },
    )
    h.coordinator.data = _metrics(charging=True, current_target=8, total_power_kw=1.8)
    h.tick()

    # The hob is now in the measurement: 1800 car + 500 base + 3000 hob.
    h.hass.set("sensor.total_load", 5300)
    ladder = tuple(range(6, 33))
    cap_during = h.controller._caps.inverter_limit_current(h.coordinator.data, ladder)

    h.now += DEFAULT_RESERVATION_WINDOW_S + 1
    cap_after = h.controller._caps.inverter_limit_current(h.coordinator.data, ladder)

    assert cap_after > cap_during, (
        "the reservation still applied after its window, double-counting the hob"
    )


def test_the_announcing_entity_is_watched_for_state_changes(monkeypatch):
    """Reacting the instant it switches is the entire point; without the
    subscription the cap would wait for the next 30 s poll."""
    h = Harness(
        monkeypatch,
        options={
            "max_inverter_power_w": 5500,
            "total_load_sensor_entity_id": "sensor.total_load",
            "load_reservations": "switch.hob: 3000, switch.oven: 2500",
        },
    )
    tracked = h.controller._inputs.tracked_sensor_entities()
    assert "switch.hob" in tracked
    assert "switch.oven" in tracked


# --- learned charge rate ---------------------------------------------------


def test_the_deadline_estimate_uses_what_the_car_has_achieved(monkeypatch):
    """A car slower than its charger must lengthen the plan, not keep the
    charger's rating and start hours too late."""
    h = Harness(monkeypatch, options={"surplus_mode_enabled": False})
    ladder = tuple(range(6, 33))

    # No history: the charger's rating stands, 32 A single-phase.
    assert h.controller._estimate_charge_power_kw(_metrics(), ladder) == pytest.approx(7.36)

    # Three sessions of 7.4 kWh over two hours: this car does 3.7 kW.
    h.coordinator.session_history = types.SimpleNamespace(
        sessions=[{"duration_s": 7200, "energy_kwh": 7.4, "vehicle": None}] * 3
    )
    h.coordinator.vehicle_tracker = None

    informed = h.controller._estimate_charge_power_kw(_metrics(), ladder)
    assert informed < 7.36, "learning must lower the assumed rate"
    assert informed == pytest.approx(3.7 * 0.95)


def test_a_measured_charge_beats_any_learned_rate(monkeypatch):
    """Nothing beats the reading from a charge in progress."""
    h = Harness(monkeypatch, options={"surplus_mode_enabled": False})
    h.coordinator.session_history = types.SimpleNamespace(
        sessions=[{"duration_s": 7200, "energy_kwh": 7.4, "vehicle": None}] * 3
    )
    h.coordinator.vehicle_tracker = None

    measured = h.controller._estimate_charge_power_kw(
        _metrics(charging=True, total_power_kw=6.9), tuple(range(6, 33))
    )
    assert measured == pytest.approx(6.9)


def test_a_broken_history_cannot_break_regulation(monkeypatch):
    """Estimating is an accounting nicety; the charge must go on regardless."""
    h = Harness(monkeypatch, options={"surplus_mode_enabled": False})

    class _Exploding:
        @property
        def sessions(self):
            raise RuntimeError("store unreadable")

    h.coordinator.session_history = _Exploding()
    h.coordinator.vehicle_tracker = None

    assert h.controller._estimate_charge_power_kw(_metrics(), tuple(range(6, 33))) == pytest.approx(
        7.36
    )


# --- the evaluation task belongs to the entry ---------------------------------


def test_evaluation_runs_as_a_background_task_of_the_entry(monkeypatch):
    """So that unloading the entry cancels it, instead of it outliving the entry."""
    h = Harness(monkeypatch)
    created: list[str] = []

    def _create(_hass, coro, name=None):
        created.append(name)
        coro.close()
        return types.SimpleNamespace(done=lambda: False, cancel=lambda: None)

    h.controller._entry.async_create_background_task = _create

    h.controller._async_schedule_evaluation("test")

    assert created == ["tuya_ev_charger_surplus_evaluation"]


def test_no_evaluation_is_scheduled_after_shutdown(monkeypatch):
    """A sensor callback already queued on the loop must not revive the controller."""
    h = Harness(monkeypatch)
    created: list[str] = []
    h.controller._entry.async_create_background_task = lambda *_a, **_k: created.append("x")

    asyncio.run(h.controller.async_shutdown())
    h.controller._async_schedule_evaluation("late_sensor_update")

    assert created == []


# --- battery hold (#50) -------------------------------------------------------

_HOLD_OPTIONS = {
    "surplus_hold_from_battery": True,
    "surplus_battery_soc_sensor_entity_id": "sensor.soc",
    "surplus_battery_soc_high_threshold_pct": 80,
    "surplus_battery_soc_low_threshold_pct": 60,
}


def test_battery_hold_keeps_charging_when_the_grid_meter_reports_no_surplus(monkeypatch):
    """The reporter's case: battery full, grid not zeroed, surplus says throttle."""
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": 800, "sensor.soc": 100},
        options=_HOLD_OPTIONS,
    )
    assert h.tick() == "battery_hold_charging"
    assert h.writes == [("current", 11)]


def test_without_the_option_the_same_readings_still_throttle(monkeypatch):
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": 800, "sensor.soc": 100},
        options={**_HOLD_OPTIONS, "surplus_hold_from_battery": False},
    )
    assert h.tick() != "battery_hold_charging"


def test_battery_hold_needs_a_battery_sensor(monkeypatch):
    """Without a SOC sensor "above the low threshold" is vacuous: the hold stays off."""
    options = {
        k: v for k, v in _HOLD_OPTIONS.items() if k != "surplus_battery_soc_sensor_entity_id"
    }
    h = _charging_harness(monkeypatch, sensors={"sensor.grid": 800}, options=options)
    assert h.tick() != "battery_hold_charging"


def test_battery_hold_stops_at_the_low_threshold(monkeypatch):
    from tuya_ev_charger.solar_surplus import FIXED_STOP_DELAY_S

    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": 800, "sensor.soc": 100},
        options=_HOLD_OPTIONS,
    )
    assert h.tick() == "battery_hold_charging"

    h.hass.set("sensor.soc", 55)
    assert h.tick() == "stop_delay_pending"
    assert h.tick(FIXED_STOP_DELAY_S + 1) == "battery_soc_below_threshold"
    assert ("enabled", False) in h.writes


def test_battery_hold_follows_the_discharge_budget(monkeypatch):
    """Car 2.3 kW, battery giving 2 kW, grid +300: the sun covers nothing, and a
    1 kW budget pays for ~1 kW, below the 6 A minimum, so the surplus rules decide."""
    options = {
        **_HOLD_OPTIONS,
        "surplus_battery_net_discharge_sensor_entity_id": "sensor.batt",
        "surplus_allow_battery_discharge_for_ev": True,
        "surplus_max_battery_discharge_for_ev_w": 1000,
    }
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": 300, "sensor.soc": 100, "sensor.batt": 2000},
        options=options,
    )
    assert h.tick() != "battery_hold_charging"

    # A 4 kW budget pays for 2300 - 300 - 2000 + 4000 = 4000 W = 17 A.
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": 300, "sensor.soc": 100, "sensor.batt": 2000},
        options={**options, "surplus_max_battery_discharge_for_ev_w": 4000},
    )
    assert h.tick() == "battery_hold_charging"
    assert h.writes == [("current", 11)]
    trace = h.controller._last_decision_trace
    assert trace["battery_hold_ceiling_a"] == 17


def test_battery_hold_is_off_while_the_budget_reading_is_missing(monkeypatch):
    """An unmeasured battery is not drawn on without limit."""
    options = {
        **_HOLD_OPTIONS,
        "surplus_battery_net_discharge_sensor_entity_id": "sensor.batt",
        "surplus_allow_battery_discharge_for_ev": True,
        "surplus_max_battery_discharge_for_ev_w": 4000,
    }
    h = _charging_harness(
        monkeypatch,
        sensors={"sensor.grid": 800, "sensor.soc": 100, "sensor.batt": "unavailable"},
        options=options,
    )
    assert h.tick() != "battery_hold_charging"


@pytest.mark.parametrize("grid_power,expected_current", [(500, 16), (3400, 9)])
def test_cap_only_fast_start_parks_once_and_starts_at_measured_headroom(
    monkeypatch, grid_power, expected_current
):
    h = Harness(
        monkeypatch,
        options={
            "surplus_mode_enabled": False,
            "cap_only_regulation": True,
            "cap_only_start_at_max_current": True,
            "max_house_power_w": 5500,
        },
        sensors={"sensor.grid": grid_power},
        metrics=_metrics(current_target=16, max_current=16, plugged=False),
    )
    assert h.tick() == "cap_only_waiting_for_vehicle"
    assert h.writes == [("current", 6)]
    h.coordinator.data.current_target = 6
    # Even without any remaining headroom, standby does not chase the meter.
    h.hass.set("sensor.grid", 6000)
    h.tick(seconds=10)
    h.tick(seconds=10)
    assert h.writes == [("current", 6)]

    h.hass.set("sensor.grid", grid_power)
    h.coordinator.data.status = "plugged_in"
    h.coordinator.data.work_state_debug = "IDLEINS"
    assert h.tick() == "cap_only_start"
    assert h.writes == [("current", 6), ("current", expected_current), ("enabled", True)]

    h.coordinator.data = _metrics(
        charging=True,
        current_target=expected_current,
        total_power_kw=expected_current * 0.23,
        max_current=16,
    )
    h.tick(seconds=10)
    assert h.writes[-1] == ("enabled", True)


def test_cap_only_fast_start_setting_defaults_to_off(monkeypatch):
    h = Harness(monkeypatch)
    assert h.controller._settings.cap_only_start_at_max_current is False


def test_cap_only_fast_start_can_restart_after_a_full_protection_stop(monkeypatch):
    h = Harness(
        monkeypatch,
        options={
            "surplus_mode_enabled": False,
            "cap_only_regulation": True,
            "cap_only_start_at_max_current": True,
            "max_house_power_w": 5500,
        },
        sensors={"sensor.grid": 500},
        metrics=_metrics(current_target=6, max_current=16, plugged=False),
    )
    h.coordinator.data.status = "plugged_in"
    h.coordinator.data.work_state_debug = "IDLEINS"
    assert h.tick() == "cap_only_start"
    h.coordinator.data = _metrics(
        charging=True, current_target=16, total_power_kw=3.68, max_current=16
    )
    h.hass.set("sensor.grid", 10000)
    assert h.tick(seconds=10) == "load_limit_no_headroom"
    assert h.writes[-1] == ("enabled", False)

    h.coordinator.data = _metrics(current_target=16, max_current=16)
    h.coordinator.data.status = "paused"
    h.coordinator.data.work_state_debug = "PAUSE"
    h.hass.set("sensor.grid", 3400)
    assert h.tick(seconds=10) == "load_limit_reduced"
    assert h.writes[-1] == ("current", 9)
    h.coordinator.data.current_target = 9
    # The existing 60-second hold keeps the immediate restart at the minimum.
    assert h.tick(seconds=1) == "cap_only_start"
    assert h.writes[-2:] == [("current", 6), ("enabled", True)]

    h.coordinator.data = _metrics(current_target=6, max_current=16, plugged=False)
    h.hass.set("sensor.grid", 500)
    assert h.tick(seconds=10) == "cap_only_waiting_for_vehicle"
    h.coordinator.data.status = "plugged_in"
    h.coordinator.data.work_state_debug = "IDLEINS"
    assert h.tick(seconds=60) == "cap_only_start"
    assert h.writes[-2:] == [("current", 16), ("enabled", True)]
