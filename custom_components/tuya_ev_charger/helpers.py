from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .charger_metrics import EVMetrics
from .const import (
    ALLOWED_CURRENTS,
    CONF_CONTINUOUS_CURRENT,
    CONF_MAX_CHARGE_CURRENT_A,
    CONF_MAX_COMFORT_CURRENT_A,
    CONF_MIN_CHARGE_CURRENT_A,
    DEFAULT_CONTINUOUS_CURRENT,
    DEFAULT_MAX_CHARGE_CURRENT_A,
    DEFAULT_MIN_CHARGE_CURRENT_A,
)


def allowed_currents(
    data: EVMetrics | None,
    options: Mapping[str, Any] | None = None,
    *,
    comfort_limit: bool = True,
) -> tuple[int, ...]:
    """The currents the charger may be set to, narrowed by every limit.

    ``comfort_limit=False`` leaves out the runtime comfort ceiling (#137): it gives
    the range that ceiling is chosen from, i.e. what the charger and the circuit
    allow.
    """
    min_current = min(ALLOWED_CURRENTS)
    max_current = max(ALLOWED_CURRENTS)

    # A hardware ceiling of zero or less is a charger that reports no usable limit
    # (a Kolanky once sent "0_Max16A", which read as 0): treat it as unknown rather
    # than offering no current at all, which disables the entities.
    hardware_max = _usable_ceiling(data.max_current_cfg if data is not None else None)

    if hardware_max is not None:
        max_current = max(min_current, min(max_current, hardware_max))

    is_continuous = DEFAULT_CONTINUOUS_CURRENT
    if options is not None:
        is_continuous = bool(options.get(CONF_CONTINUOUS_CURRENT, DEFAULT_CONTINUOUS_CURRENT))

    if is_continuous:
        if data is not None and data.adjust_current_options:
            # Only the floor comes from the preset list; the ceiling stays
            # governed by max_current_cfg (DP 152, the charger's real hardware
            # limit) computed above. DP 107 ("adjust_current_options") is only
            # the set of quick-select shortcuts the Tuya app shows, not a
            # hardware ceiling -- continuous mode is meant to allow any 1A step
            # up to DP 152. Some chargers report a narrower preset list than
            # they can actually deliver continuously, e.g. presets
            # [6,8,10,13]A on a unit whose DP 152 correctly reports a 15A
            # hardware max. Letting the preset list's max override
            # max_current here silently capped continuous mode below what the
            # hardware supports.
            min_current = min(data.adjust_current_options)
            # Some firmwares never report DP 152 at all. With no hardware
            # ceiling to defer to, the preset list's own max is the only
            # signal left -- falling through to the global ALLOWED_CURRENTS
            # max would offer currents the charger never advertised.
            if hardware_max is None:
                max_current = max(data.adjust_current_options)

        if hardware_max is not None:
            max_current = min(max_current, hardware_max)
        max_current = max(min_current, max_current)

        return _apply_installation_limits(
            tuple(range(min_current, max_current + 1)), options, comfort_limit
        )

    if data is not None and data.adjust_current_options:
        opts = tuple(
            sorted(
                {
                    value
                    for value in data.adjust_current_options
                    if min_current <= value <= max_current
                }
            )
        )
        if opts:
            return _apply_installation_limits(opts, options, comfort_limit)

    return _apply_installation_limits(
        tuple(range(min_current, max_current + 1)), options, comfort_limit
    )


def _usable_ceiling(value: int | None) -> int | None:
    """A reported hardware current ceiling, or None when it is missing or not positive."""
    return value if value is not None and value > 0 else None


def _apply_installation_limits(
    currents: tuple[int, ...],
    options: Mapping[str, Any] | None,
    comfort_limit: bool = True,
) -> tuple[int, ...]:
    """Narrow the offered currents to what the wiring can actually carry.

    A charger's rating is not its circuit's rating: a 32 A unit on a 25 A breaker
    must never be offered 32 A, by the number entity or by surplus regulation.
    Exceeding it does not fail cleanly — the breaker trips after a long session,
    which is hard to connect back to a cause.

    Applied last, and to every branch, so no later step can widen the range
    again. A limit that would leave nothing offered keeps the single lowest
    current rather than returning an empty tuple, which would read as "this
    charger reports no currents" and disable the entity entirely.
    """
    if not currents or options is None:
        return currents

    ceiling = _positive_int(options.get(CONF_MAX_CHARGE_CURRENT_A), DEFAULT_MAX_CHARGE_CURRENT_A)
    if comfort_limit:
        # The comfort ceiling only ever lowers the circuit rating, so a stale value
        # above a rating lowered since is harmless.
        comfort = _positive_int(options.get(CONF_MAX_COMFORT_CURRENT_A), 0)
        if comfort > 0:
            ceiling = min(ceiling, comfort) if ceiling > 0 else comfort
    floor = _positive_int(options.get(CONF_MIN_CHARGE_CURRENT_A), DEFAULT_MIN_CHARGE_CURRENT_A)

    limited = currents
    if ceiling > 0:
        limited = tuple(value for value in limited if value <= ceiling) or (min(currents),)
    if floor > 0:
        limited = tuple(value for value in limited if value >= floor) or (max(limited),)
    return limited


def _positive_int(value: Any, default: int) -> int:
    """0 (the default) means "no limit"; anything unparseable means the same."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default
