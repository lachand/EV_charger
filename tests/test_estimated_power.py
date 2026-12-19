"""The optional estimated power for a charger that reports none (#139, Andalung).

Its DP 9 stays at 0 while the car draws the full setpoint. With the option on, a charging
`afyeev_v1` charger with no reported power gets setpoint x 230 V, flagged as an estimate;
nothing else changes. Every import is inside a function: the integration is only
importable once the session-scoped conftest fixture has set the path up.
"""

from __future__ import annotations

import pytest

CHARGING_NO_POWER = {
    "3": "charger_charging",
    "4": 10,
    "9": 0,
    "10": 0,
    "14": "charge_now",
    "18": True,
    "23": "HW:1.0, SW:1.6.6",
    "24": 25,
}


def _metrics(dps):
    from tuya_ev_charger.charger_metrics import decode_afyeev_metrics
    from tuya_ev_charger.dp_profile import resolve_profile

    _, dp = resolve_profile("afyeev_v1", "")
    return decode_afyeev_metrics(dps, dp)


def _estimate(metrics, *, enabled=True, profile="afyeev_v1", phases=1):
    from tuya_ev_charger.estimated_power import with_estimated_power

    return with_estimated_power(metrics, enabled=enabled, profile=profile, phases=phases)


def test_a_charging_charger_with_no_power_gets_setpoint_times_230_v():
    result = _estimate(_metrics(CHARGING_NO_POWER))

    assert result.total_power == 2.3
    assert result.power_l1 == 2.3
    assert result.power_estimated is True


def test_the_estimate_follows_the_setpoint():
    result = _estimate(_metrics({**CHARGING_NO_POWER, "4": 16}))

    assert result.total_power == 3.68


def test_a_three_phase_installation_multiplies_by_three_and_splits_l1():
    result = _estimate(_metrics(CHARGING_NO_POWER), phases=3)

    assert result.total_power == 6.9
    assert result.power_l1 == 2.3


def test_the_option_is_off_by_default_and_changes_nothing():
    metrics = _metrics(CHARGING_NO_POWER)

    assert _estimate(metrics, enabled=False) is metrics
    assert metrics.total_power == 0.0
    assert metrics.power_estimated is False


def test_a_power_the_charger_reports_is_kept():
    metrics = _metrics({**CHARGING_NO_POWER, "9": 3})

    result = _estimate(metrics)

    assert result is metrics
    assert result.total_power == 3.0
    assert result.power_estimated is False


@pytest.mark.parametrize("state", ["charger_free", "charger_end", "charger_wait", "charger_pause"])
def test_nothing_is_estimated_while_not_charging(state):
    result = _estimate(_metrics({**CHARGING_NO_POWER, "3": state}))

    assert result.total_power == 0.0
    assert result.power_estimated is False


def test_no_setpoint_means_no_estimate():
    dps = {k: v for k, v in CHARGING_NO_POWER.items() if k != "4"}

    assert _estimate(_metrics(dps)).power_estimated is False


@pytest.mark.parametrize("profile", ["depow_v2", "qccdz_v1", "feyree_v1", "generic_v1"])
def test_other_profiles_are_left_alone(profile):
    metrics = _metrics(CHARGING_NO_POWER)

    assert _estimate(metrics, profile=profile) is metrics
