"""A power figure for a charger that does not measure one (#139).

Some AFYEEV-layout chargers (the Andalung) report no voltage, no current, and a power
datapoint that stays at zero while the car draws the full setpoint. With the option on,
a charging charger that reports no power gets the setpoint times the nominal line
voltage instead, flagged as an estimate: a car draws at most what it is offered, so
this is an upper bound, not a measurement.
"""

from __future__ import annotations

from dataclasses import replace

from .charger_metrics import WORK_STATE_CHARGING, EVMetrics
from .const import CHARGER_PROFILE_AFYEEV_V1
from .surplus_metrics import commanded_power_w

# Profiles whose charger has no usable power reading of its own.
ESTIMATING_PROFILES = frozenset({CHARGER_PROFILE_AFYEEV_V1})


def with_estimated_power(
    metrics: EVMetrics, *, enabled: bool, profile: str, phases: int
) -> EVMetrics:
    """``metrics`` with an estimated power while charging, when the charger reports none."""
    if not enabled or profile not in ESTIMATING_PROFILES:
        return metrics
    if metrics.work_state_debug != WORK_STATE_CHARGING or metrics.total_power > 0:
        return metrics
    watts = commanded_power_w(metrics, phases)
    if watts <= 0:
        return metrics
    total_kw = round(watts / 1000.0, 2)
    return replace(
        metrics,
        total_power=total_kw,
        power_l1=round(total_kw / max(phases, 1), 2),
        power_estimated=True,
    )
