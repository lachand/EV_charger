"""The decision layer, tested without Home Assistant.

This is what the extraction bought: the ordering between gates and the timing
logic — start and stop delays, ramp cooldowns, battery hysteresis — are now plain
values that can be asserted directly. Before, the order lived inside a 300-line
method and could only be checked by grepping its source text.
"""

from __future__ import annotations

import pytest


def _ctx(**kwargs):
    from tuya_ev_charger.charge_gates import GateContext

    base = {
        "now": 1000.0,
        "is_charging": False,
        "session_active": False,
        "current_target": None,
        "available_currents": tuple(range(6, 33)),
        "surplus_mode_enabled": True,
        "grid_sensor_configured": True,
        "grid_power_w": -3000.0,
        "start_threshold_w": 1400.0,
        "stop_threshold_w": 1000.0,
        "start_delay_s": 30.0,
        "stop_delay_s": 60.0,
    }
    base.update(kwargs)
    return GateContext(**base)


def _timers(**kwargs):
    from tuya_ev_charger.charge_gates import TimerState

    return TimerState(**kwargs)


def _run(ctx, timers=None):
    from tuya_ev_charger.charge_gates import evaluate

    return evaluate(ctx, timers if timers is not None else _timers())


# --- the order is data -----------------------------------------------------


def test_the_gate_order_is_asserted_directly():
    """Replaces the old `inspect.getsource(...).index(...)` guard.

    Two placements carry released bug fixes. Force charge must come after the
    ladder has been narrowed (2.13.1), and the protection reduce-write must come
    after force charge so a forced charge does not write twice (2.13.3).
    """
    from tuya_ev_charger.charge_gates import GATES

    names = [gate.__name__ for gate in GATES]
    assert names.index("_gate_force_charge") < names.index("_gate_protection_reduce")
    # Parking an unplugged charger does not consume any of the power budget.
    assert names[0] == "_gate_cap_only_unplugged"
    assert names[1] == "_gate_no_currents"
    # The idle branch is the fallback, so it must be last.
    assert names[-1] == "_gate_start"
    # The external safety veto must win over even a force-charge request.
    assert names[2] == "_gate_external_charge_blocked"
    assert names.index("_gate_external_charge_blocked") < names.index("_gate_force_charge")
    # The battery-floor/off-peak fallback is the no-solar tier: it must not
    # need a grid sensor, but must still lose to an explicit pause.
    assert (
        names.index("_gate_pause")
        < names.index("_gate_battery_floor_tariff_fallback")
        < names.index("_gate_grid_sensor")
    )
    # Cap-only regulation must lose to protection reduce, tariff and pause, and
    # decide before the surplus-off idle.
    assert (
        names.index("_gate_protection_reduce")
        < names.index("_gate_tariff")
        < names.index("_gate_pause")
        < names.index("_gate_cap_only")
        < names.index("_gate_mode_disabled")
    )


def test_the_narrowed_ladder_is_the_only_one_a_gate_can_see():
    """The 2.13.1 fix, now a property of the type rather than of the ordering.

    The context carries no un-narrowed ladder, so no gate can widen it back.
    """
    from tuya_ev_charger.charge_gates import GateContext

    fields = set(GateContext.__dataclass_fields__)
    assert "available_currents" in fields
    assert not {"unrestricted_currents", "raw_currents", "all_currents"} & fields


def test_force_charge_cannot_exceed_a_cap():
    from tuya_ev_charger.charge_gates import GateAction

    # A 15 A cap has already narrowed the ladder; 32 A is requested.
    verdict = _run(
        _ctx(
            available_currents=tuple(range(6, 16)),
            protection_cap=15,
            cap_source="inverter_limit",
            force_charge_active=True,
            force_charge_current_a=32,
        )
    )
    assert verdict.action is GateAction.FORCE_CHARGE
    # Clamped to the cap, not dropped to the minimum (2.13.3).
    assert verdict.target_current == 15


def test_force_charge_below_the_ladder_falls_back_to_the_minimum():
    verdict = _run(_ctx(force_charge_active=True, force_charge_current_a=3))
    assert verdict.target_current == 6


def test_force_charge_with_no_requested_current_uses_the_fastest_available():
    """`current_a` is documented as optional, defaulting to the fastest current.

    `force_charge_current_a or 0` used to send an omitted request through the
    same "nothing is affordable" path as an explicit request below the ladder,
    so leaving it out silently charged at the minimum instead.
    """
    verdict = _run(
        _ctx(
            available_currents=tuple(range(6, 16)),
            protection_cap=15,
            cap_source="inverter_limit",
            force_charge_active=True,
            force_charge_current_a=None,
        )
    )
    assert verdict.target_current == 15


# --- no usable current ----------------------------------------------------


def test_a_cap_with_no_headroom_stops_and_names_the_limit():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_ctx(available_currents=(), protection_cap=3, cap_source="inverter_limit"))
    assert verdict.action is GateAction.STOP_CHARGE
    assert verdict.reason is DecisionReason.INVERTER_LIMIT_NO_HEADROOM


def test_an_empty_ladder_without_a_cap_is_a_different_reason():
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(_ctx(available_currents=()))
    assert verdict.reason is DecisionReason.NO_ALLOWED_CURRENTS


def test_a_cap_with_headroom_reduces_the_current_in_one_write():
    """Every existing protection-cap test pairs the cap with either an empty
    ladder or an active force charge, so this write -- the actual reduce-to-
    cap step, straight to the value with no ramp -- had never run."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _charging(
            current_target=20,
            target_current=20,
            protection_cap=10,
            cap_source="inverter_limit",
        )
    )
    assert verdict.action is GateAction.SET_CURRENT
    assert verdict.target_current == 10
    assert verdict.reason is DecisionReason.INVERTER_LIMIT_REDUCED


# --- start delay ----------------------------------------------------------


def test_the_start_delay_must_be_served_in_full():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    timers = _timers()
    ctx = _ctx(available_surplus_w=3000.0, max_supported_current=13)

    first = _run(ctx, timers)
    assert first.reason is DecisionReason.START_DELAY_PENDING
    assert timers.start_candidate_since == 1000.0

    inside = _run(_ctx(**{**_fields(ctx), "now": 1029.0}), timers)
    assert inside.reason is DecisionReason.START_DELAY_PENDING

    elapsed = _run(_ctx(**{**_fields(ctx), "now": 1031.0}), timers)
    assert elapsed.action is GateAction.START_CHARGE
    assert elapsed.reason is DecisionReason.SURPLUS_START
    assert elapsed.target_current == 6
    assert timers.start_candidate_since is None


def test_a_dip_resets_the_start_delay_rather_than_banking_it():
    from tuya_ev_charger.charge_gates import DecisionReason

    timers = _timers()
    ready = _ctx(available_surplus_w=3000.0, max_supported_current=13)
    _run(ready, timers)
    assert timers.start_candidate_since is not None

    # Surplus collapses: the timer is forgotten.
    _run(_ctx(now=1020.0, available_surplus_w=100.0, max_supported_current=0), timers)
    assert timers.start_candidate_since is None

    # Back in the sun, the whole delay starts again.
    again = _run(_ctx(**{**_fields(ready), "now": 1025.0}), timers)
    assert again.reason is DecisionReason.START_DELAY_PENDING
    assert timers.start_candidate_since == 1025.0


# --- stop delay -----------------------------------------------------------


def _charging(**kwargs):
    base = {
        "is_charging": True,
        "session_active": True,
        "current_target": 10,
        "available_surplus_w": 2300.0,
        "max_supported_current": 10,
        "target_current": 10,
    }
    base.update(kwargs)
    return _ctx(**base)


def test_the_stop_delay_must_be_served_in_full():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    timers = _timers()
    # Surplus below the stop threshold.
    dying = _charging(available_surplus_w=500.0, max_supported_current=2)

    first = _run(dying, timers)
    assert first.reason is DecisionReason.STOP_DELAY_PENDING
    assert first.action is GateAction.HOLD

    inside = _run(_ctx(**{**_fields(dying), "now": 1059.0}), timers)
    assert inside.reason is DecisionReason.STOP_DELAY_PENDING

    elapsed = _run(_ctx(**{**_fields(dying), "now": 1061.0}), timers)
    assert elapsed.action is GateAction.STOP_CHARGE
    assert elapsed.reason is DecisionReason.BELOW_STOP_THRESHOLD


def test_recovering_surplus_resets_the_stop_delay():
    timers = _timers()
    _run(_charging(available_surplus_w=500.0, max_supported_current=2), timers)
    assert timers.stop_candidate_since is not None

    _run(_charging(now=1020.0), timers)
    assert timers.stop_candidate_since is None


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"battery_ready": False}, "battery_soc_below_threshold"),
        ({"available_surplus_w": 500.0, "max_supported_current": 2}, "below_stop_threshold"),
        ({"max_supported_current": 3}, "insufficient_surplus_current"),
    ],
)
def test_stop_reasons_are_prioritised(kwargs, expected):
    """Battery first, then the threshold, then the current: the most specific
    explanation the user can act on comes first."""
    timers = _timers(stop_candidate_since=900.0)  # delay already served
    verdict = _run(_charging(**kwargs), timers)
    assert verdict.reason.value == expected


def test_a_session_limit_outranks_every_other_stop_reason():
    """No test set session_limit_reason before: confirm it wins even over
    battery_ready, which _stop_reason itself checks second."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    timers = _timers(stop_candidate_since=900.0)  # delay already served
    verdict = _run(
        _charging(session_limit_reason=DecisionReason.SESSION_LIMIT_ENERGY, battery_ready=False),
        timers,
    )
    assert verdict.action is GateAction.STOP_CHARGE
    assert verdict.reason is DecisionReason.SESSION_LIMIT_ENERGY


def test_a_short_session_holds_through_an_ordinary_stop_instead_of_ending():
    """min_run_time_s is never > 0 in any other test, so this guard -- meant to
    ride out a very young session's surplus dip -- had never actually fired."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _charging(
            min_run_time_s=300.0,
            available_surplus_w=500.0,
            max_supported_current=2,
        )
    )
    assert verdict.action is GateAction.HOLD
    assert verdict.reason is DecisionReason.MIN_RUNTIME_GUARD


def test_the_minimum_runtime_never_guards_a_session_limit():
    """Hard limits (duration/energy/end time) are never guarded -- only the
    ordinary surplus oscillation is."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    timers = _timers(stop_candidate_since=900.0)  # delay already served
    verdict = _run(
        _charging(
            min_run_time_s=300.0,
            session_limit_reason=DecisionReason.SESSION_LIMIT_DURATION,
        ),
        timers,
    )
    assert verdict.action is GateAction.STOP_CHARGE
    assert verdict.reason is DecisionReason.SESSION_LIMIT_DURATION


# --- ramp and cooldowns ---------------------------------------------------


def test_the_ramp_moves_one_step_at_a_time():
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(_charging(current_target=10, target_current=20))
    assert verdict.reason is DecisionReason.ADJUST_CURRENT
    assert verdict.target_current == 11, "cars dislike jumps; one step only"


def test_the_up_cooldown_blocks_only_increases():
    from tuya_ev_charger.charge_gates import DecisionReason

    timers = _timers(last_increase_action_ts=1000.0, last_decrease_action_ts=0.0)
    ctx = _charging(now=1010.0, current_target=10, adjust_up_cooldown_s=60.0)

    # Increase: blocked.
    blocked = _run(_ctx(**{**_fields(ctx), "target_current": 20}), timers)
    assert blocked.reason is DecisionReason.ADJUST_COOLDOWN_ACTIVE

    # Decrease at the same instant: allowed, because the timers are independent.
    allowed = _run(_ctx(**{**_fields(ctx), "target_current": 8}), timers)
    assert allowed.reason is DecisionReason.ADJUST_CURRENT
    assert allowed.target_current == 9


def test_holding_when_the_target_is_already_the_setpoint():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_charging(current_target=10, target_current=10))
    assert verdict.action is GateAction.HOLD
    assert verdict.reason is DecisionReason.HOLDING_CURRENT


def test_a_setpoint_off_the_ladder_is_snapped_to_the_minimum():
    """The charger can report a value the ladder no longer contains, e.g. after
    a protection cap narrowed it."""
    verdict = _run(
        _charging(available_currents=tuple(range(6, 16)), current_target=32, target_current=15)
    )
    assert verdict.target_current == 7, "ramps up from the snapped minimum, not from 32"


# --- gating before regulation ---------------------------------------------


def test_surplus_mode_off_leaves_the_charger_alone():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_ctx(surplus_mode_enabled=False))
    assert verdict.action is GateAction.IDLE
    assert verdict.reason is DecisionReason.MODE_DISABLED


def test_a_pause_only_stops_our_own_session():
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(_ctx(pause_active=True, is_charging=True))
    assert verdict.reason is DecisionReason.SURPLUS_PAUSED_ACTIVE
    assert verdict.only_stop_own_session is True, (
        "a charge started from the app is not ours to stop"
    )


def test_external_charge_block_overrides_even_a_force_charge_request():
    """The scenario this exists for -- protecting the house battery during a
    grid outage -- must win over every other reason the charger might
    otherwise be told to run."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _ctx(
            external_charge_allowed=False,
            force_charge_active=True,
            force_charge_current_a=16,
            is_charging=True,
        )
    )
    assert verdict.action is GateAction.STOP_CHARGE
    assert verdict.reason is DecisionReason.EXTERNAL_CHARGE_BLOCKED


def test_external_charge_allowed_by_default_when_unconfigured():
    """Not configuring the sensor must never be why a charge fails to run."""
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(_ctx(is_charging=True))
    assert verdict.reason is not DecisionReason.EXTERNAL_CHARGE_BLOCKED


def test_an_unavailable_grid_reading_forgets_both_delay_timers():
    from tuya_ev_charger.charge_gates import DecisionReason

    timers = _timers(start_candidate_since=900.0, stop_candidate_since=900.0)
    verdict = _run(_ctx(grid_power_w=None), timers)
    assert verdict.reason is DecisionReason.GRID_SENSOR_UNAVAILABLE
    assert timers.start_candidate_since is None
    assert timers.stop_candidate_since is None


def test_no_grid_sensor_configured_is_idle_not_unavailable():
    """The only existing test with grid_sensor_configured=False also sets up
    the battery-floor fallback, which intercepts first -- so the gate's own
    verdict here had never actually been reached."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_ctx(grid_sensor_configured=False))
    assert verdict.action is GateAction.IDLE
    assert verdict.reason is DecisionReason.MISSING_GRID_SENSOR


def test_tariffs_never_defer_a_surplus_charge():
    """Free solar beats any off-peak rate, so the tariff gate stands down when
    surplus mode is on."""
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(
        _ctx(
            surplus_mode_enabled=True,
            tariff_allowed=False,
            tariff_reason=DecisionReason.TARIFF_WAITING_FOR_OFF_PEAK,
            available_surplus_w=100.0,
        )
    )
    assert verdict.reason is not DecisionReason.TARIFF_WAITING_FOR_OFF_PEAK


def test_a_tariff_refusal_stops_the_charge_when_surplus_is_off():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _ctx(
            surplus_mode_enabled=False,
            tariff_allowed=False,
            tariff_reason=DecisionReason.TARIFF_WAITING_FOR_OFF_PEAK,
        )
    )
    assert verdict.action is GateAction.STOP_CHARGE
    assert verdict.reason is DecisionReason.TARIFF_WAITING_FOR_OFF_PEAK


def test_a_deadline_starts_the_charge_regardless_of_the_hour():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_ctx(surplus_mode_enabled=False, tariff_allowed=True, tariff_is_deadline=True))
    assert verdict.action is GateAction.START_CHARGE
    assert verdict.reason is DecisionReason.TARIFF_DEADLINE


def test_an_off_peak_window_starts_the_charge_without_a_deadline():
    """#43: off-peak windows/sensor had no effect with surplus mode off --
    the tariff gate only ever stopped or forced a deadline start, never
    started for the plain "we are in the window" case, so evaluation fell
    through to the mode-disabled gate and nothing happened."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _ctx(
            surplus_mode_enabled=False,
            tariff_allowed=True,
            tariff_is_deadline=False,
            tariff_reason=DecisionReason.TARIFF_OFF_PEAK,
        )
    )
    assert verdict.action is GateAction.START_CHARGE
    assert verdict.reason is DecisionReason.TARIFF_OFF_PEAK


def test_an_off_peak_window_does_not_re_issue_start_once_charging():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _charging(
            surplus_mode_enabled=False,
            tariff_allowed=True,
            tariff_is_deadline=False,
            tariff_reason=DecisionReason.TARIFF_OFF_PEAK,
        )
    )
    assert verdict.action is GateAction.IDLE
    assert verdict.reason is DecisionReason.MODE_DISABLED


def test_off_peak_wins_over_a_simultaneously_configured_deadline():
    """plan_charge() always resolves to the OFF_PEAK window once inside it,
    never DEADLINE, so tariff_is_deadline is already False here -- this pins
    that the two START branches cannot both fire for the same tick."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _ctx(
            surplus_mode_enabled=False,
            tariff_allowed=True,
            tariff_is_deadline=False,
            tariff_reason=DecisionReason.TARIFF_OFF_PEAK,
        )
    )
    assert verdict.action is GateAction.START_CHARGE
    assert verdict.reason is DecisionReason.TARIFF_OFF_PEAK
    assert verdict.reason is not DecisionReason.TARIFF_DEADLINE


# --- battery-floor / off-peak fallback --------------------------------------


def test_battery_floor_fallback_defers_when_no_window_is_configured():
    """Backward-compat pin: nobody without an off-peak window configured may
    see any behavioural change -- hitting the floor must still hard-stop."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_ctx(battery_ready=False))
    assert verdict.action is GateAction.IDLE
    assert verdict.reason is DecisionReason.BATTERY_SOC_BELOW_THRESHOLD


def test_battery_floor_fallback_stops_hard_outside_the_window():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_ctx(battery_ready=False, tariff_allowed=False))
    assert verdict.action is GateAction.IDLE
    assert verdict.reason is DecisionReason.BATTERY_SOC_BELOW_THRESHOLD


def test_battery_floor_fallback_starts_charging_inside_the_window():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_ctx(battery_ready=False, tariff_allowed=True))
    assert verdict.action is GateAction.START_CHARGE
    assert verdict.reason is DecisionReason.BATTERY_FLOOR_OFF_PEAK_START
    assert verdict.target_current == 6, "starts at the snapped minimum, like solar surplus does"


def test_battery_floor_fallback_ramps_towards_the_ceiling_while_charging():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_charging(battery_ready=False, tariff_allowed=True, current_target=6))
    assert verdict.action is GateAction.SET_CURRENT
    assert verdict.reason is DecisionReason.BATTERY_FLOOR_OFF_PEAK_CHARGING
    assert verdict.target_current == 7


def test_battery_floor_fallback_holds_once_at_the_ceiling():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_charging(battery_ready=False, tariff_allowed=True, current_target=32))
    assert verdict.action is GateAction.HOLD
    assert verdict.reason is DecisionReason.BATTERY_FLOOR_OFF_PEAK_CHARGING


def test_battery_floor_fallback_ramp_waits_after_a_cap_reduced_the_current():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _charging(
            battery_ready=False,
            tariff_allowed=True,
            current_target=10,
            protection_hold_s=60.0,
        ),
        _timers(last_protection_reduce_ts=990.0),
    )
    assert verdict.action is GateAction.HOLD
    assert verdict.reason is DecisionReason.PROTECTION_HOLD


def test_battery_floor_fallback_does_not_need_a_grid_sensor():
    """It is explicitly the no-solar tier; requiring a grid sensor would trap
    the installs -- a nightly window, no solar sensor wired up -- it exists
    for."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_ctx(battery_ready=False, tariff_allowed=True, grid_sensor_configured=False))
    assert verdict.action is GateAction.START_CHARGE
    assert verdict.reason is DecisionReason.BATTERY_FLOOR_OFF_PEAK_START


def test_a_pause_still_wins_over_the_battery_floor_fallback():
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(
        _ctx(battery_ready=False, tariff_allowed=True, pause_active=True, is_charging=True)
    )
    assert verdict.reason is DecisionReason.SURPLUS_PAUSED_ACTIVE


# --- battery hysteresis ---------------------------------------------------


@pytest.mark.parametrize(
    ("soc", "enabled", "expected"),
    [
        # First sight: only the high threshold enables it.
        (50.0, None, False),
        (85.0, None, True),
        # Enabled: stays on between the thresholds, off below the low one.
        (70.0, True, True),
        (61.0, True, True),
        (60.0, True, False),
        # Disabled: needs the high threshold again, not merely the low one.
        (70.0, False, False),
        (80.0, False, True),
    ],
)
def test_battery_hysteresis(soc, enabled, expected):
    """Two thresholds so a battery hovering at one level cannot switch the car on
    and off repeatedly."""
    from tuya_ev_charger.charge_gates import battery_hysteresis

    assert battery_hysteresis(soc, high=80.0, low=60.0, enabled=enabled) is expected


# --- the protection hold ---------------------------------------------------


def _ramping(**kwargs):
    """A running charge at 19 A that the surplus wants at 21 A."""
    base = {
        "now": 1000.0,
        "is_charging": True,
        "session_active": True,
        "current_target": 19,
        "available_currents": tuple(range(6, 33)),
        "available_surplus_w": 5000.0,
        "max_supported_current": 21,
        "target_current": 21,
        "protection_hold_s": 60.0,
    }
    base.update(kwargs)
    return _ctx(**base)


def test_a_ramp_up_waits_after_a_cap_reduced_the_current():
    """The sawtooth: step up, the cap drops it back, step up again. After a
    protection reduce the ramp must not climb for the hold time."""
    timers = _timers(last_protection_reduce_ts=980.0)
    verdict = _run(_ramping(), timers)
    assert verdict.reason.value == "protection_hold"
    assert verdict.action.value == "hold"


def test_the_ramp_resumes_once_the_hold_has_elapsed():
    timers = _timers(last_protection_reduce_ts=900.0)
    verdict = _run(_ramping(), timers)
    assert verdict.reason.value == "adjust_current"
    assert verdict.target_current == 20


def test_the_hold_never_delays_a_decrease():
    timers = _timers(last_protection_reduce_ts=990.0)
    verdict = _run(_ramping(current_target=21, target_current=18), timers)
    assert verdict.reason.value == "adjust_current"
    assert verdict.target_current == 20


def test_no_cap_means_no_hold():
    verdict = _run(_ramping(), _timers())
    assert verdict.reason.value == "adjust_current"


def test_a_protection_reduce_arms_the_hold():
    timers = _timers()
    verdict = _run(
        _ramping(current_target=21, protection_cap=19, cap_source="inverter_limit"), timers
    )
    assert verdict.reason.value == "inverter_limit_reduced"
    assert timers.last_protection_reduce_ts == 1000.0


# --- cap-only regulation (#48) -------------------------------------------


def _cap_only(**kwargs):
    base = {
        "surplus_mode_enabled": False,
        "cap_only_regulation": True,
        "available_currents": tuple(range(6, 17)),
        "protection_cap": 16,
        "cap_source": "load_limit",
        "ramp_step": 2,
    }
    base.update(kwargs)
    return _ctx(**base)


def test_cap_only_off_keeps_the_mode_disabled_behaviour():
    verdict = _run(
        _cap_only(cap_only_regulation=False, is_charging=True, current_target=10), _timers()
    )
    assert verdict.reason.value == "mode_disabled"


def test_cap_only_without_a_cap_reading_declines():
    verdict = _run(
        _cap_only(protection_cap=None, cap_source=None, is_charging=True, current_target=10),
        _timers(),
    )
    assert verdict.reason.value == "mode_disabled"


def test_cap_only_waits_when_no_vehicle_is_connected():
    verdict = _run(_cap_only(is_charging=False, vehicle_connected=False), _timers())
    assert verdict.action.value == "idle"


def test_cap_only_starts_the_charge_when_headroom_returns():
    verdict = _run(_cap_only(is_charging=False, vehicle_connected=True), _timers())
    assert verdict.action.value == "start_charge"
    assert verdict.reason.value == "cap_only_start"
    assert verdict.target_current == 6


def test_cap_only_climbs_one_step_towards_the_cap():
    verdict = _run(_cap_only(is_charging=True, current_target=10), _timers())
    assert verdict.action.value == "set_current"
    assert verdict.reason.value == "cap_only_regulating"
    assert verdict.target_current == 12


def test_cap_only_holds_at_the_cap():
    verdict = _run(_cap_only(is_charging=True, current_target=16), _timers())
    assert verdict.action.value == "hold"
    assert verdict.reason.value == "cap_only_regulating"


def test_cap_only_respects_the_up_cooldown_and_the_protection_hold():
    cooling = _run(
        _cap_only(is_charging=True, current_target=10, adjust_up_cooldown_s=30.0),
        _timers(last_increase_action_ts=990.0),
    )
    assert cooling.reason.value == "adjust_cooldown_active"
    held = _run(
        _cap_only(is_charging=True, current_target=10, protection_hold_s=60.0),
        _timers(last_protection_reduce_ts=980.0),
    )
    assert held.reason.value == "protection_hold"


def test_cap_only_still_reduces_in_one_write_and_stops_without_headroom():
    reduced = _run(
        _cap_only(
            is_charging=True,
            current_target=16,
            protection_cap=9,
            available_currents=tuple(range(6, 10)),
        ),
        _timers(),
    )
    assert reduced.reason.value == "load_limit_reduced"
    assert reduced.target_current == 9
    stopped = _run(_cap_only(is_charging=True, current_target=10, available_currents=()), _timers())
    assert stopped.action.value == "stop_charge"
    assert stopped.reason.value == "load_limit_no_headroom"


def test_cap_only_yields_to_an_active_pause():
    verdict = _run(_cap_only(is_charging=True, current_target=10, pause_active=True), _timers())
    assert verdict.reason.value == "surplus_paused_active"


def test_a_pause_is_still_ignored_with_surplus_off_and_no_cap_only():
    verdict = _run(
        _cap_only(
            cap_only_regulation=False, is_charging=True, current_target=10, pause_active=True
        ),
        _timers(),
    )
    assert verdict.reason.value == "mode_disabled"


# --- restart lock after a surplus stop (#75) -------------------------------


def _stop_then_ask_again(*, after_s, restart_lock_s):
    """Run a surplus stop at t=1000+, then the next idle evaluation `after_s` later."""
    timers = _timers()
    dying = _charging(available_surplus_w=500.0, max_supported_current=2)
    _run(dying, timers)
    stopped = _run(_ctx(**{**_fields(dying), "now": 1061.0}), timers)
    assert stopped.action.value == "stop_charge"

    idle = _ctx(
        now=1061.0 + after_s,
        available_surplus_w=3000.0,
        max_supported_current=13,
        restart_lock_s=restart_lock_s,
    )
    # The first evaluation after a lock starts the start delay, the second serves it.
    first = _run(idle, timers)
    later = _run(_ctx(**{**_fields(idle), "now": idle.now + 31.0}), timers)
    return first, later


def test_a_surplus_stop_locks_the_next_start_for_the_configured_time():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    first, later = _stop_then_ask_again(after_s=60.0, restart_lock_s=300.0)

    assert first.action is GateAction.IDLE
    assert first.reason is DecisionReason.RESTART_LOCK_ACTIVE
    assert later.reason is DecisionReason.RESTART_LOCK_ACTIVE


def test_the_start_delay_is_served_after_the_lock_not_during_it():
    from tuya_ev_charger.charge_gates import DecisionReason

    # Lock over: the first evaluation only arms the 30 s delay, as for any start.
    first, later = _stop_then_ask_again(after_s=301.0, restart_lock_s=300.0)

    assert first.reason is DecisionReason.START_DELAY_PENDING
    assert later.action.value == "start_charge"


def test_without_a_restart_lock_a_surplus_stop_changes_nothing():
    from tuya_ev_charger.charge_gates import DecisionReason

    first, later = _stop_then_ask_again(after_s=5.0, restart_lock_s=0.0)

    assert first.reason is DecisionReason.START_DELAY_PENDING
    assert later.action.value == "start_charge"


def test_only_a_surplus_stop_arms_the_lock():
    """A pause, a cap or a session limit is not the surplus oscillation the lock bounds."""
    from tuya_ev_charger.charge_gates import DecisionReason

    timers = _timers()
    _run(_charging(pause_active=True), timers)
    assert timers.last_surplus_stop_ts is None

    ready = _ctx(
        now=1002.0, available_surplus_w=3000.0, max_supported_current=13, restart_lock_s=300.0
    )
    assert _run(ready, timers).reason is DecisionReason.START_DELAY_PENDING


# --- stay at the minimum current (#75) -------------------------------------


def test_staying_at_the_minimum_current_replaces_the_surplus_stop():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    ctx = _charging(
        available_surplus_w=500.0,
        stop_threshold_w=400.0,
        max_supported_current=2,
        current_target=6,
        target_current=6,
        stay_at_min_current=True,
    )
    verdict = _run(ctx)

    assert verdict.action is GateAction.HOLD
    assert verdict.reason is DecisionReason.HOLDING_MINIMUM_CURRENT


def test_staying_at_the_minimum_walks_a_higher_current_down_to_it():
    from tuya_ev_charger.charge_gates import GateAction

    ctx = _charging(
        available_surplus_w=500.0,
        stop_threshold_w=400.0,
        max_supported_current=2,
        current_target=12,
        target_current=6,
        stay_at_min_current=True,
        now=2000.0,
    )
    verdict = _run(ctx)

    assert verdict.action is GateAction.SET_CURRENT
    assert verdict.target_current == 11


def test_staying_at_the_minimum_still_stops_on_the_battery_floor_and_session_limits():
    from tuya_ev_charger.charge_gates import DecisionReason

    timers = _timers()
    base = _charging(
        available_surplus_w=500.0,
        stop_threshold_w=400.0,
        max_supported_current=2,
        stay_at_min_current=True,
        battery_ready=False,
    )
    _run(base, timers)
    stopped = _run(_ctx(**{**_fields(base), "now": 1061.0}), timers)
    assert stopped.action.value == "stop_charge"
    assert stopped.reason is DecisionReason.BATTERY_SOC_BELOW_THRESHOLD

    limited = _run(
        _charging(
            stay_at_min_current=True,
            session_limit_reason=DecisionReason.SESSION_LIMIT_ENERGY,
            available_surplus_w=500.0,
            stop_threshold_w=400.0,
            max_supported_current=2,
        ),
        _timers(),
    )
    assert limited.reason is DecisionReason.STOP_DELAY_PENDING


def test_staying_at_the_minimum_still_stops_below_the_stop_threshold():
    """#72: start at 750 W, charge at 6 A in between, stop under 750 W."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    timers = _timers()
    base = _charging(
        start_threshold_w=750.0,
        stop_threshold_w=750.0,
        available_surplus_w=700.0,
        max_supported_current=3,
        current_target=6,
        target_current=6,
        stay_at_min_current=True,
    )
    pending = _run(base, timers)
    assert pending.reason is DecisionReason.STOP_DELAY_PENDING

    stopped = _run(_ctx(**{**_fields(base), "now": 1061.0}), timers)
    assert stopped.action is GateAction.STOP_CHARGE
    assert stopped.reason is DecisionReason.BELOW_STOP_THRESHOLD


def test_staying_at_the_minimum_keeps_charging_between_the_threshold_and_the_minimum_current():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _charging(
            start_threshold_w=750.0,
            stop_threshold_w=750.0,
            available_surplus_w=900.0,
            max_supported_current=3,
            current_target=6,
            target_current=6,
            stay_at_min_current=True,
        )
    )

    assert verdict.action is GateAction.HOLD
    assert verdict.reason is DecisionReason.HOLDING_MINIMUM_CURRENT


def test_staying_at_the_minimum_starts_on_a_surplus_below_the_minimum_current():
    """#72: a start threshold of 750 W with a 6 A minimum (about 1380 W)."""
    from tuya_ev_charger.charge_gates import DecisionReason

    timers = _timers()
    ctx = _ctx(
        start_threshold_w=750.0,
        available_surplus_w=800.0,
        max_supported_current=3,
        stay_at_min_current=True,
    )
    _run(ctx, timers)
    verdict = _run(_ctx(**{**_fields(ctx), "now": 1031.0}), timers)

    assert verdict.action.value == "start_charge"
    assert verdict.target_current == 6
    assert verdict.reason is DecisionReason.SURPLUS_START


def test_without_staying_at_the_minimum_a_small_surplus_still_cannot_start():
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(
        _ctx(start_threshold_w=750.0, available_surplus_w=800.0, max_supported_current=3)
    )

    assert verdict.reason is DecisionReason.INSUFFICIENT_SURPLUS_CURRENT


# --- charging in off-peak hours with surplus mode on (#43) -----------------


def test_off_peak_charging_starts_without_a_battery_or_any_surplus():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _ctx(
            charge_in_off_peak=True,
            tariff_allowed=True,
            available_surplus_w=0.0,
            grid_sensor_configured=False,
        )
    )

    assert verdict.action is GateAction.START_CHARGE
    assert verdict.reason is DecisionReason.OFF_PEAK_CHARGE_START
    assert verdict.target_current == 6


def test_off_peak_charging_ramps_to_the_highest_allowed_current():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _ctx(charge_in_off_peak=True, tariff_allowed=True, is_charging=True, current_target=10)
    )

    assert verdict.action is GateAction.SET_CURRENT
    assert verdict.reason is DecisionReason.OFF_PEAK_CHARGING
    assert verdict.target_current == 11


def test_off_peak_charging_does_nothing_outside_the_window_or_when_switched_off():
    from tuya_ev_charger.charge_gates import DecisionReason

    outside = _run(_ctx(charge_in_off_peak=True, tariff_allowed=False, available_surplus_w=0.0))
    assert outside.reason is DecisionReason.BELOW_START_THRESHOLD

    option_off = _run(_ctx(charge_in_off_peak=False, tariff_allowed=True, available_surplus_w=0.0))
    assert option_off.reason is DecisionReason.BELOW_START_THRESHOLD

    no_window = _run(_ctx(charge_in_off_peak=True, tariff_allowed=None, available_surplus_w=0.0))
    assert no_window.reason is DecisionReason.BELOW_START_THRESHOLD


def test_the_battery_floor_still_reports_its_own_reason_when_both_apply():
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(_ctx(charge_in_off_peak=True, tariff_allowed=True, battery_ready=False))

    assert verdict.reason is DecisionReason.BATTERY_FLOOR_OFF_PEAK_START


# --- battery hold (#50) -------------------------------------------------------


def _holding(**kwargs):
    base = {
        "hold_from_battery": True,
        "battery_ready": True,
        # The grid meter says "exporting nothing useful": plain surplus rules
        # would throttle the car to the minimum.
        "available_surplus_w": 0.0,
        "max_supported_current": 0,
        "target_current": 6,
        "current_target": 20,
    }
    base.update(kwargs)
    return _charging(**base)


def test_battery_hold_is_inert_unless_asked_for():
    """Opt-in pin: the default charge keeps following the surplus."""
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(_holding(hold_from_battery=False))
    assert verdict.reason is not DecisionReason.BATTERY_HOLD_CHARGING


def test_battery_hold_keeps_the_current_while_the_surplus_says_throttle():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_holding(current_target=32))
    assert verdict.action is GateAction.HOLD
    assert verdict.reason is DecisionReason.BATTERY_HOLD_CHARGING
    assert verdict.decided_by == "battery_hold"


def test_battery_hold_walks_up_to_the_ceiling_one_step_at_a_time():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_holding(current_target=20))
    assert verdict.action is GateAction.SET_CURRENT
    assert verdict.reason is DecisionReason.BATTERY_HOLD_CHARGING
    assert verdict.target_current == 21


def test_battery_hold_is_bounded_by_the_protection_caps():
    """The ladder arrives already narrowed, so the hold can never exceed a cap."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _holding(current_target=16, available_currents=tuple(range(6, 17)), protection_cap=16)
    )
    assert verdict.action is GateAction.HOLD
    assert verdict.reason is DecisionReason.BATTERY_HOLD_CHARGING


def test_battery_hold_is_bounded_by_the_discharge_budget():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    at_budget = _run(_holding(current_target=12, battery_hold_ceiling_a=12))
    assert at_budget.action is GateAction.HOLD
    assert at_budget.reason is DecisionReason.BATTERY_HOLD_CHARGING

    below = _run(_holding(current_target=10, battery_hold_ceiling_a=12))
    assert below.target_current == 11


def test_battery_hold_comes_down_when_the_budget_shrinks():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_holding(current_target=20, battery_hold_ceiling_a=12))
    assert verdict.action is GateAction.SET_CURRENT
    assert verdict.reason is DecisionReason.BATTERY_HOLD_CHARGING
    assert verdict.target_current == 19, "a step down, with the down cooldown"

    waiting = _run(
        _holding(current_target=20, battery_hold_ceiling_a=12, adjust_down_cooldown_s=30.0),
        _timers(last_decrease_action_ts=990.0),
    )
    assert waiting.reason is DecisionReason.ADJUST_COOLDOWN_ACTIVE


def test_battery_hold_declines_when_the_budget_cannot_pay_for_the_minimum():
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(_holding(battery_hold_ceiling_a=0))
    assert verdict.reason is not DecisionReason.BATTERY_HOLD_CHARGING

    below_ladder = _run(_holding(battery_hold_ceiling_a=5))
    assert below_ladder.reason is not DecisionReason.BATTERY_HOLD_CHARGING


def test_battery_hold_ends_at_the_low_threshold():
    """`battery_ready` False hands over to the ordinary battery stop."""
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(_holding(battery_ready=False))
    assert verdict.reason is not DecisionReason.BATTERY_HOLD_CHARGING
    assert verdict.decided_by == "charging"
    assert verdict.reason is DecisionReason.STOP_DELAY_PENDING


def test_battery_hold_hands_over_to_the_off_peak_fallback_at_the_floor():
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(_holding(battery_ready=False, tariff_allowed=True))
    assert verdict.reason is DecisionReason.BATTERY_FLOOR_OFF_PEAK_CHARGING


def test_battery_hold_does_not_start_a_charge():
    """Only a running charge is held; the start stays with surplus."""
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(_ctx(hold_from_battery=True, battery_ready=True, available_surplus_w=0.0))
    assert verdict.action is GateAction.IDLE
    assert verdict.reason is DecisionReason.BELOW_START_THRESHOLD


def test_battery_hold_yields_to_a_session_limit():
    from tuya_ev_charger.charge_gates import DecisionReason

    verdict = _run(_holding(session_limit_reason=DecisionReason.SESSION_LIMIT_ENERGY))
    assert verdict.reason is not DecisionReason.BATTERY_HOLD_CHARGING


def test_battery_hold_yields_to_a_pause_and_to_the_protection_reduce():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    paused = _run(_holding(pause_active=True))
    assert paused.reason is DecisionReason.SURPLUS_PAUSED_ACTIVE

    reduced = _run(
        _holding(
            current_target=25,
            available_currents=tuple(range(6, 17)),
            protection_cap=16,
            cap_source="load_limit",
        )
    )
    assert reduced.action is GateAction.SET_CURRENT
    assert reduced.reason is DecisionReason.LOAD_LIMIT_REDUCED
    assert reduced.target_current == 16


def test_battery_hold_ramp_waits_after_a_cap_reduced_the_current():
    from tuya_ev_charger.charge_gates import DecisionReason, GateAction

    verdict = _run(
        _holding(current_target=10, protection_hold_s=60.0),
        _timers(last_protection_reduce_ts=990.0),
    )
    assert verdict.action is GateAction.HOLD
    assert verdict.reason is DecisionReason.PROTECTION_HOLD


def test_the_battery_hold_sits_between_the_battery_floor_and_the_grid_check():
    from tuya_ev_charger.charge_gates import GATES

    names = [gate.__name__ for gate in GATES]
    assert (
        names.index("_gate_battery_floor_tariff_fallback")
        < names.index("_gate_battery_hold")
        < names.index("_gate_grid_sensor")
    )
    assert names.index("_gate_pause") < names.index("_gate_battery_hold")
    assert names.index("_gate_protection_reduce") < names.index("_gate_battery_hold")


# --- helper ---------------------------------------------------------------


def _fields(ctx):
    """The context's values as a dict, for building a variant of it."""
    from dataclasses import fields

    return {f.name: getattr(ctx, f.name) for f in fields(ctx)}


@pytest.mark.parametrize("ceiling", [6, 9, 13, 16])
def test_cap_only_fast_start_uses_the_available_ceiling(ceiling):
    verdict = _run(
        _cap_only(
            cap_only_start_at_max_current=True,
            vehicle_connected=True,
            available_currents=tuple(range(6, ceiling + 1)),
            protection_cap=ceiling,
        )
    )
    assert verdict.action.value == "start_charge"
    assert verdict.target_current == ceiling


@pytest.mark.parametrize("protection_cap", [None, 0, 9, 16])
def test_cap_only_standby_does_not_follow_the_protection_cap(protection_cap):
    timers = _timers(cap_only_started=True)
    context = _cap_only(
        cap_only_start_at_max_current=True,
        current_target=16,
        standby_current=6,
        protection_cap=protection_cap,
        available_currents=() if protection_cap == 0 else tuple(range(6, 17)),
    )
    verdict = _run(context, timers)
    assert verdict.action.value == "set_current"
    assert verdict.target_current == 6
    assert not verdict.regulation_active
    assert not timers.cap_only_started

    from dataclasses import replace

    settled = _run(replace(context, current_target=6), timers)
    assert settled.action.value == "idle"
    assert settled.target_current is None


@pytest.mark.parametrize("current_target,standby_current", [(None, 6), (16, None), (6, 6)])
def test_cap_only_standby_does_not_write_without_a_known_change(current_target, standby_current):
    verdict = _run(
        _cap_only(
            cap_only_start_at_max_current=True,
            current_target=current_target,
            standby_current=standby_current,
        )
    )
    assert verdict.action.value == "idle"


def test_cap_only_fast_start_handles_a_charger_that_started_itself():
    from dataclasses import replace

    timers = _timers()
    context = _cap_only(
        cap_only_start_at_max_current=True,
        vehicle_connected=True,
        is_charging=True,
        current_target=6,
    )
    assert _run(context, timers).target_current == 16
    assert _run(replace(context, current_target=16), timers).action.value == "hold"

    # After the initial jump, protection reduction and recovery still use the hold and ramp.
    reduced = _run(
        replace(context, current_target=16, protection_cap=9, available_currents=(6, 7, 8, 9)),
        timers,
    )
    assert reduced.target_current == 9
    assert reduced.reason.value == "load_limit_reduced"
    recovery = _run(replace(context, current_target=9), timers)
    assert recovery.target_current == 11


def test_cap_only_fast_restart_respects_a_recent_protection_hold():
    verdict = _run(
        _cap_only(
            cap_only_start_at_max_current=True,
            vehicle_connected=True,
            protection_hold_s=60,
        ),
        _timers(last_protection_reduce_ts=990),
    )
    assert verdict.action.value == "start_charge"
    assert verdict.target_current == 6


@pytest.mark.parametrize(
    "overrides",
    [
        {"available_currents": (), "protection_cap": 0},
        {"protection_cap": None},
        {"external_charge_allowed": False},
        {"pause_active": True},
        {"tariff_allowed": False},
    ],
)
def test_cap_only_fast_start_obeys_existing_blocks(overrides):
    verdict = _run(
        _cap_only(cap_only_start_at_max_current=True, vehicle_connected=True, **overrides)
    )
    assert verdict.action.value != "start_charge"


# --- an unanswered start ----------------------------------------------------


@pytest.mark.parametrize(
    ("requested_since", "now", "expected"),
    [
        (None, 1000.0, False),  # nothing sent yet
        (1000.0, 1089.0, False),  # still within the delay
        (1000.0, 1090.0, True),  # the delay has run in full
        (1000.0, 5000.0, True),
    ],
)
def test_a_start_is_unanswered_only_once_the_delay_has_run(requested_since, now, expected):
    from tuya_ev_charger.charge_gates import start_unanswered

    assert start_unanswered(requested_since, now, 90.0) is expected


@pytest.mark.parametrize(
    ("last_wanted", "now", "expected"),
    [
        (None, 1000.0, False),  # never wanted yet
        (1000.0, 1600.0, False),  # the gap itself is still the same series
        (1000.0, 1601.0, True),
    ],
)
def test_a_start_series_lapses_only_past_the_gap(last_wanted, now, expected):
    from tuya_ev_charger.charge_gates import start_series_lapsed

    assert start_series_lapsed(last_wanted, now, 600.0) is expected
