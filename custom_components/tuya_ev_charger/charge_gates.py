"""What the charger should do next, decided without touching Home Assistant.

`surplus_decision.py` extracted the arithmetic in 2.5.0, but the *orchestration*
stayed in a single 300-line method that grew a new branch with every feature
(load balancing, tariffs, departure, the inverter cap). That method reached 27
exit points, and the ordering between them was invisible: the `force_charge_for`
bug fixed in 2.13.1 was exactly an ordering mistake, and it could only be guarded
by asserting on the *source text* of the method.

Here the order is a list. Each gate looks at an immutable snapshot and either
declines (`None`, meaning "nothing to say, ask the next one") or returns the
`Verdict` that ends the cycle. The controller reads sensors, builds the snapshot,
runs the list, and applies the single verdict it gets back.

Two invariants are structural rather than hoped for:

* `GateContext.available_currents` is **already** narrowed by the protection caps
  when the context is built. The un-narrowed ladder is not in the context at all,
  so no gate — force charge included — can widen it again.
* Exactly one verdict comes out per cycle, so a decision cannot be silently
  overwritten by a later branch, and the charger cannot be written to twice.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum


class GateAction(StrEnum):
    """What the controller must carry out for a verdict."""

    # Nothing to do; regulation is not driving the charger.
    IDLE = "idle"
    # Charging and deliberately leaving the setpoint alone.
    HOLD = "hold"
    START_CHARGE = "start_charge"
    STOP_CHARGE = "stop_charge"
    SET_CURRENT = "set_current"
    # Force charge: set the current if needed, then make sure it is charging.
    FORCE_CHARGE = "force_charge"


class DecisionReason(StrEnum):
    """Every reason the regulation can report.

    Enumerated in one place so they can be translated and so a typo becomes an
    import error instead of a string nobody recognises.
    """

    STARTUP = "startup"
    RERUN = "rerun"
    EVALUATION_EXCEPTION = "evaluation_exception"

    # Nothing to decide with.
    NO_COORDINATOR_DATA = "no_coordinator_data"
    NO_ALLOWED_CURRENTS = "no_allowed_currents"

    # An external condition (e.g. an inverter's on-grid/off-grid status) vetoes
    # charging outright, ahead of every other reason to charge.
    EXTERNAL_CHARGE_BLOCKED = "external_charge_blocked"

    # Protection limits. The prefix matches the limit that bound, so the user can
    # tell the breaker cap from the inverter cap.
    LOAD_LIMIT_NO_HEADROOM = "load_limit_no_headroom"
    LOAD_LIMIT_REDUCED = "load_limit_reduced"
    INVERTER_LIMIT_NO_HEADROOM = "inverter_limit_no_headroom"
    INVERTER_LIMIT_REDUCED = "inverter_limit_reduced"

    # Force charge.
    FORCE_CHARGE_REQUESTED = "force_charge_requested"
    FORCE_CHARGE_START = "force_charge_start"
    FORCE_CHARGE_HOLDING = "force_charge_holding"
    FORCE_CHARGE_ADJUST_CURRENT = "force_charge_adjust_current"
    FORCE_CHARGE_FAILED_SET_CURRENT = "force_charge_failed_set_current"
    FORCE_CHARGE_FAILED_START = "force_charge_failed_start"

    # Tariff planning.
    TARIFF_OFF_PEAK = "tariff_off_peak"
    TARIFF_DEADLINE = "tariff_deadline"
    TARIFF_CRITICAL_PEAK = "tariff_critical_peak"
    TARIFF_WAITING_FOR_OFF_PEAK = "tariff_waiting_for_off_peak"
    TARIFF_UNRESTRICTED = "tariff_unrestricted"

    # Third tier: the house battery has hit its floor, so a configured
    # off-peak window drives a grid-only charge instead of stopping outright.
    BATTERY_FLOOR_OFF_PEAK_START = "battery_floor_off_peak_start"
    BATTERY_FLOOR_OFF_PEAK_CHARGING = "battery_floor_off_peak_charging"

    # The house battery is above its low threshold and the user asked for the
    # scheduled current to be held from it, whatever the grid meter says (#50).
    BATTERY_HOLD_CHARGING = "battery_hold_charging"

    # Surplus mode on and "charge in off-peak hours" set (#43): the window drives a
    # grid charge whatever the battery says, outside it the surplus rules again.
    OFF_PEAK_CHARGE_START = "off_peak_charge_start"
    OFF_PEAK_CHARGING = "off_peak_charging"

    # Surplus mode off, but the protection caps drive the current (#48).
    CAP_ONLY_START = "cap_only_start"
    CAP_ONLY_WAITING_FOR_VEHICLE = "cap_only_waiting_for_vehicle"
    CAP_ONLY_REGULATING = "cap_only_regulating"

    MODE_DISABLED = "mode_disabled"
    SURPLUS_PAUSED = "surplus_paused"
    SURPLUS_PAUSED_ACTIVE = "surplus_paused_active"
    MISSING_GRID_SENSOR = "missing_grid_sensor"
    GRID_SENSOR_UNAVAILABLE = "grid_sensor_unavailable"

    # While charging.
    MIN_RUNTIME_GUARD = "min_runtime_guard"
    STOP_DELAY_PENDING = "stop_delay_pending"
    NO_TARGET_CURRENT = "no_target_current"
    ADJUST_CURRENT = "adjust_current"
    ADJUST_COOLDOWN_ACTIVE = "adjust_cooldown_active"
    PROTECTION_HOLD = "protection_hold"
    TARGET_ALREADY_REACHED = "target_already_reached"
    HOLDING_CURRENT = "holding_current"
    # "Stay at the minimum current" (#75): the surplus no longer pays for it, the
    # charge carries on at the minimum instead of stopping.
    HOLDING_MINIMUM_CURRENT = "holding_minimum_current"

    # Reasons a running session ends.
    BELOW_STOP_THRESHOLD = "below_stop_threshold"
    INSUFFICIENT_SURPLUS_CURRENT = "insufficient_surplus_current"
    BATTERY_SOC_BELOW_THRESHOLD = "battery_soc_below_threshold"
    SESSION_LIMIT_DURATION = "session_limit_duration"
    SESSION_LIMIT_ENERGY = "session_limit_energy"
    SESSION_LIMIT_END_TIME = "session_limit_end_time"

    # While idle.
    BELOW_START_THRESHOLD = "below_start_threshold"
    START_DELAY_PENDING = "start_delay_pending"
    # A surplus stop is followed by a pause before the next start (#75), so a
    # surplus hovering around the threshold cannot cycle the contactor.
    RESTART_LOCK_ACTIVE = "restart_lock_active"
    SURPLUS_START = "surplus_start"

    # Outcomes of a write, produced by the apply layer rather than by a gate:
    # they describe what the charger did, not what we decided.
    FAILED_SET_STARTUP_CURRENT = "failed_set_startup_current"
    FAILED_START_CHARGE = "failed_start_charge"
    FAILED_SET_CURRENT = "failed_set_current"
    # The charger took the start command but the car never began to draw, and
    # the command is no longer re-sent (each write makes the charger beep).
    VEHICLE_NOT_RESPONDING = "vehicle_not_responding"
    # A start was wanted with no car plugged in; it is sent once one is.
    WAITING_FOR_VEHICLE = "waiting_for_vehicle"


@dataclass(slots=True)
class TimerState:
    """The regulation's memory between cycles.

    Mutable on purpose: hysteresis *is* state. Keeping it here rather than on the
    controller is what makes the start/stop delays and the ramp cooldowns
    testable without Home Assistant.
    """

    start_candidate_since: float | None = None
    stop_candidate_since: float | None = None
    last_increase_action_ts: float = 0.0
    last_decrease_action_ts: float = 0.0
    # When a protection cap last forced the current down; None if it never has.
    last_protection_reduce_ts: float | None = None
    # When surplus regulation last stopped the charge; None if it never has.
    last_surplus_stop_ts: float | None = None
    # One initial jump per connection; later recovery still uses the ramp.
    cap_only_started: bool = False
    # First start command of a series the car has not answered yet; None once a
    # charge is seen, the car is unplugged, or the user asks again.
    start_requested_since: float | None = None
    # Last cycle that wanted a start, or was serving the delay before one.
    start_last_wanted_ts: float | None = None

    def copy(self) -> TimerState:
        """A detached copy, for asking what *would* happen.

        The gates advance these timers as a side effect of being consulted, so a
        dry run has to be given a copy or merely asking the question would change
        the answer to the next real evaluation.
        """
        return replace(self)


@dataclass(slots=True, frozen=True)
class GateContext:
    """Everything the gates may look at, resolved once by the controller."""

    now: float
    is_charging: bool
    session_active: bool
    current_target: int | None

    # Already narrowed by the protection caps -- see the module docstring. Empty
    # means nothing may be offered at all.
    available_currents: tuple[int, ...]
    protection_cap: int | None = None
    # "load_limit" or "inverter_limit", naming the cap that bound.
    cap_source: str | None = None

    surplus_mode_enabled: bool = False
    # Surplus mode off: aim for the highest current the protection caps allow.
    cap_only_regulation: bool = False
    cap_only_start_at_max_current: bool = False
    # Installation minimum, used only while a confirmed unplugged charger is idle.
    standby_current: int | None = None
    vehicle_connected: bool = False
    grid_sensor_configured: bool = False
    grid_power_w: float | None = None

    force_charge_active: bool = False
    force_charge_current_a: int | None = None
    pause_active: bool = False

    # True when nothing is configured, same "not configured means never
    # consult" discipline as every other optional gate here.
    external_charge_allowed: bool = True

    # None when no off-peak window is configured, so tariffs are not consulted.
    tariff_allowed: bool | None = None
    tariff_reason: DecisionReason | None = None
    tariff_is_deadline: bool = False

    battery_ready: bool = True
    # Hold the scheduled current from the battery while it is above its low
    # threshold (#50). The controller only sets this when a battery SOC sensor
    # exists and any reading the budget needs is available.
    hold_from_battery: bool = False
    # Highest current the battery discharge budget pays for; None when no
    # net-discharge sensor is configured, so there is no budget to hold to.
    battery_hold_ceiling_a: int | None = None
    available_surplus_w: float = 0.0
    start_threshold_w: float = 0.0
    stop_threshold_w: float = 0.0
    max_supported_current: int = 0
    target_current: int | None = None

    adjust_up_cooldown_s: float = 0.0
    adjust_down_cooldown_s: float = 0.0
    start_delay_s: float = 0.0
    stop_delay_s: float = 0.0
    ramp_step: int = 1
    # How long a ramp-up stays put after a protection cap forced a reduction.
    protection_hold_s: float = 0.0
    min_run_time_s: float = 0.0
    # Seconds to wait after a surplus stop before a surplus start (#75); 0 = none.
    restart_lock_s: float = 0.0
    # Keep charging at the minimum current instead of stopping when the surplus
    # cannot pay for it (#75), down to the stop threshold. The difference is
    # imported from the grid.
    stay_at_min_current: bool = False
    # Charge from the grid during an off-peak window even in surplus mode (#43).
    charge_in_off_peak: bool = False
    # Already-computed session limit, if any (duration, energy, end time).
    session_limit_reason: DecisionReason | None = None

    @property
    def min_current(self) -> int:
        return min(self.available_currents) if self.available_currents else 0

    @property
    def max_current(self) -> int:
        return max(self.available_currents) if self.available_currents else 0


@dataclass(slots=True, frozen=True)
class Verdict:
    action: GateAction
    reason: DecisionReason
    target_current: int | None = None
    regulation_active: bool = False
    # Surplus debug figures are meaningless when regulation did not run.
    clear_debug: bool = False
    # Stop the charger only if it is the one that started it.
    only_stop_own_session: bool = False
    # Gates consulted before this verdict, in order, followed by the one that
    # produced it. Populated by `evaluate`; a gate never sets it itself.
    consulted: tuple[str, ...] = ()
    decided_by: str = ""


Gate = Callable[[GateContext, TimerState], Verdict | None]


# --- individual gates ------------------------------------------------------
#
# Order is the list at the bottom of this module. Each returns None to defer.


def _gate_cap_only_unplugged(ctx: GateContext, timers: TimerState) -> Verdict | None:
    """Park at the installation minimum, independently of changing house load.

    With no vehicle drawing power this must precede the protection ladder: even
    zero headroom should leave the same standby setpoint, not chase the meter.
    """
    if (
        ctx.surplus_mode_enabled
        or not ctx.cap_only_regulation
        or not ctx.cap_only_start_at_max_current
        or ctx.vehicle_connected
        or ctx.is_charging
        or ctx.force_charge_active
    ):
        return None
    timers.cap_only_started = False
    if (
        ctx.standby_current is not None
        and ctx.current_target is not None
        and ctx.current_target != ctx.standby_current
    ):
        return Verdict(
            action=GateAction.SET_CURRENT,
            reason=DecisionReason.CAP_ONLY_WAITING_FOR_VEHICLE,
            target_current=ctx.standby_current,
        )
    return Verdict(
        action=GateAction.IDLE,
        reason=DecisionReason.CAP_ONLY_WAITING_FOR_VEHICLE,
    )


def _gate_no_currents(ctx: GateContext, timers: TimerState) -> Verdict | None:
    if ctx.available_currents:
        return None
    # An empty ladder with a cap set means the cap left no usable current at all;
    # without one it means the charger advertised nothing we can use.
    if ctx.protection_cap is not None and ctx.cap_source:
        return Verdict(
            action=GateAction.STOP_CHARGE,
            reason=DecisionReason(f"{ctx.cap_source}_no_headroom"),
            clear_debug=True,
        )
    return Verdict(
        action=GateAction.IDLE,
        reason=DecisionReason.NO_ALLOWED_CURRENTS,
        clear_debug=True,
    )


def _gate_external_charge_blocked(ctx: GateContext, timers: TimerState) -> Verdict | None:
    """A configured external condition -- e.g. an inverter's on-grid/off-grid
    status -- vetoes charging outright, ahead of even a force-charge request.

    Placed right after `_gate_no_currents` (the one structural check that must
    stay first) and before everything else, including `_gate_force_charge`:
    the scenario this exists for -- protecting the house battery during a
    grid outage -- has to win over every other reason the charger might
    otherwise be told to run. Not gated on `surplus_mode_enabled`: a
    tariff-only installation needs the same protection.
    """
    if ctx.external_charge_allowed:
        return None
    return Verdict(
        action=GateAction.STOP_CHARGE,
        reason=DecisionReason.EXTERNAL_CHARGE_BLOCKED,
        clear_debug=True,
    )


def _gate_force_charge(ctx: GateContext, timers: TimerState) -> Verdict | None:
    """Force charge overrides scheduling, never the installation's limits.

    It runs on the already-narrowed ladder, and clamps a request that is not on
    it down to the highest current still offered -- answering "as fast as you
    can" with the minimum would invert the intent (fixed in 2.13.3).

    No requested current at all -- the service's `current_a` is documented as
    optional, defaulting to the fastest available -- must not fall into the
    same bucket as a requested value the ladder cannot afford: `None or 0` used
    to do exactly that, so the documented default silently charged at the
    *minimum* instead of the maximum (`_gate_no_currents` already guarantees
    `available_currents` is non-empty here, or evaluation would have stopped
    before this gate).
    """
    if not ctx.force_charge_active:
        return None

    if ctx.force_charge_current_a is None:
        target = max(ctx.available_currents)
    else:
        affordable = [
            value for value in ctx.available_currents if value <= ctx.force_charge_current_a
        ]
        target = max(affordable) if affordable else ctx.min_current
    return Verdict(
        action=GateAction.FORCE_CHARGE,
        reason=DecisionReason.FORCE_CHARGE_HOLDING,
        target_current=target,
        regulation_active=True,
        clear_debug=True,
    )


def _gate_protection_reduce(ctx: GateContext, timers: TimerState) -> Verdict | None:
    """Bring the charger down to the cap in one write.

    Straight to the value: no ramp step, no cooldown. An overload is not a
    passing cloud, and stepping down 1 A at a time would trip the breaker long
    before arriving. The cycle ends here so surplus regulation cannot write a
    second time from a setpoint the charger has not yet reported (2.13.3).
    """
    if ctx.protection_cap is None or not ctx.cap_source:
        return None
    if ctx.current_target is None or ctx.current_target <= ctx.protection_cap:
        return None
    timers.last_protection_reduce_ts = ctx.now
    if ctx.cap_only_regulation and not ctx.surplus_mode_enabled:
        timers.cap_only_started = True
    return Verdict(
        action=GateAction.SET_CURRENT,
        reason=DecisionReason(f"{ctx.cap_source}_reduced"),
        target_current=ctx.protection_cap,
        regulation_active=True,
    )


def _gate_tariff(ctx: GateContext, timers: TimerState) -> Verdict | None:
    """Off-peak windows and the departure deadline.

    Only consulted when surplus mode is off: free solar beats any off-peak rate,
    so a surplus charge must never be deferred for a tariff.
    """
    if ctx.surplus_mode_enabled or ctx.tariff_allowed is None:
        return None
    if not ctx.tariff_allowed:
        return Verdict(
            action=GateAction.STOP_CHARGE,
            reason=ctx.tariff_reason or DecisionReason.TARIFF_WAITING_FOR_OFF_PEAK,
            clear_debug=True,
        )
    if ctx.tariff_is_deadline and not ctx.is_charging:
        # Waiting any longer would miss the departure.
        return Verdict(
            action=GateAction.START_CHARGE,
            reason=DecisionReason.TARIFF_DEADLINE,
        )
    if not ctx.is_charging:
        # Plain off-peak window, no deadline pressure: still a green light to charge.
        return Verdict(
            action=GateAction.START_CHARGE,
            reason=ctx.tariff_reason or DecisionReason.TARIFF_OFF_PEAK,
        )
    return None


def _gate_mode_disabled(ctx: GateContext, timers: TimerState) -> Verdict | None:
    if ctx.surplus_mode_enabled:
        return None
    return Verdict(
        action=GateAction.IDLE,
        reason=DecisionReason.MODE_DISABLED,
        clear_debug=True,
    )


def _gate_pause(ctx: GateContext, timers: TimerState) -> Verdict | None:
    if not ctx.pause_active:
        return None
    # Before cap-only regulation existed this gate sat behind `_gate_mode_disabled`,
    # so with surplus mode off a pause was never consulted. Keep that.
    if not ctx.surplus_mode_enabled and not ctx.cap_only_regulation:
        return None
    return Verdict(
        action=GateAction.STOP_CHARGE,
        reason=DecisionReason.SURPLUS_PAUSED_ACTIVE,
        clear_debug=True,
        # A charge someone else started is not ours to stop.
        only_stop_own_session=True,
    )


def _gate_cap_only(ctx: GateContext, timers: TimerState) -> Verdict | None:
    """With surplus mode off, regulate on the protection caps alone (#48).

    `available_currents` is already narrowed by the caps and recomputed every
    cycle, so `max_current` *is* the highest current the installation allows
    right now: it drops when headroom shrinks and climbs back when it returns.
    An empty ladder (`*_no_headroom`) stops the charge in `_gate_no_currents`,
    and the first cycle with headroom again starts it here.

    Declines without a usable cap reading (`protection_cap is None`): the last
    setpoint is kept, the same fail-safe as the caps themselves. Reductions are
    not done here but by `_gate_protection_reduce`, in one write and without a
    cooldown; this gate only walks the current back up, one ramp step at a time.
    """
    if ctx.surplus_mode_enabled or not ctx.cap_only_regulation:
        return None
    if ctx.protection_cap is None or not ctx.available_currents:
        return None

    timers.start_candidate_since = None
    timers.stop_candidate_since = None

    if not ctx.is_charging:
        if not ctx.vehicle_connected:
            return Verdict(
                action=GateAction.IDLE,
                reason=DecisionReason.CAP_ONLY_WAITING_FOR_VEHICLE,
            )
        timers.cap_only_started = True
        target = (
            ctx.max_current
            if ctx.cap_only_start_at_max_current and not _protection_hold_active(ctx, timers)
            else ctx.min_current
        )
        return Verdict(
            action=GateAction.START_CHARGE,
            reason=DecisionReason.CAP_ONLY_START,
            target_current=target,
            regulation_active=True,
        )

    if ctx.cap_only_start_at_max_current and not timers.cap_only_started:
        timers.cap_only_started = True
        # The charger may have started itself before HA observed the plug-in.
        if ctx.current_target != ctx.max_current and not _protection_hold_active(ctx, timers):
            return Verdict(
                action=GateAction.SET_CURRENT,
                reason=DecisionReason.CAP_ONLY_REGULATING,
                target_current=ctx.max_current,
                regulation_active=True,
            )

    current = (
        ctx.current_target if ctx.current_target in ctx.available_currents else ctx.min_current
    )
    ceiling = ctx.max_current
    if current >= ceiling:
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.CAP_ONLY_REGULATING,
            regulation_active=True,
        )
    if ctx.now - timers.last_increase_action_ts < ctx.adjust_up_cooldown_s:
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.ADJUST_COOLDOWN_ACTIVE,
            regulation_active=True,
        )
    if _protection_hold_active(ctx, timers):
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.PROTECTION_HOLD,
            regulation_active=True,
        )
    return Verdict(
        action=GateAction.SET_CURRENT,
        reason=DecisionReason.CAP_ONLY_REGULATING,
        target_current=_ramp(current, ceiling, ctx.available_currents, ctx.ramp_step),
        regulation_active=True,
    )


def _gate_battery_floor_tariff_fallback(ctx: GateContext, timers: TimerState) -> Verdict | None:
    """Third tier: solar, then the house battery to its floor, then a
    configured off-peak window, instead of a hard stop.

    Engages only once the battery has hit its floor (`battery_ready` False)
    *and* an off-peak window is actually configured (`tariff_allowed is not
    None` -- the same "None means don't consult" rule every optional feature
    in this file follows). Any other case declines, letting the pre-existing
    hard stop in `_gate_charging` / `_gate_start` fire unchanged -- that is
    the backward-compatibility guarantee: nobody without an off-peak window
    configured sees any behavioural change.

    With `charge_in_off_peak` (#43) the window also drives the charge while the
    battery is fine, so a house without a battery sensor, or one that wants the
    cheap hours used whatever the sun does, still charges from the grid then.
    Outside the window the surplus rules take back over. The option is off by
    default, so nobody relying on a solar-only surplus mode sees a change.

    Placed before `_gate_grid_sensor` on purpose: this fallback is explicitly
    the no-solar tier, so it must not require a grid sensor -- placing it
    after would block exactly the installs (a nightly off-peak window with no
    solar sensor wired up for surplus regulation) it exists for.
    """
    if not ctx.surplus_mode_enabled or ctx.tariff_allowed is None:
        return None
    battery_floor = not ctx.battery_ready
    if not (battery_floor or ctx.charge_in_off_peak):
        return None
    if not ctx.tariff_allowed:
        return None
    if not ctx.available_currents:
        return None  # _gate_no_currents already handled this
    start_reason = (
        DecisionReason.BATTERY_FLOOR_OFF_PEAK_START
        if battery_floor
        else DecisionReason.OFF_PEAK_CHARGE_START
    )
    charging_reason = (
        DecisionReason.BATTERY_FLOOR_OFF_PEAK_CHARGING
        if battery_floor
        else DecisionReason.OFF_PEAK_CHARGING
    )

    # Whichever gate is in control this cycle owns the delay timers; a stale
    # one left over from surplus regulation must not fire once this tier
    # hands control back to `_gate_charging` (e.g. once the window closes).
    timers.start_candidate_since = None
    timers.stop_candidate_since = None

    if not ctx.is_charging:
        return Verdict(
            action=GateAction.START_CHARGE,
            reason=start_reason,
            target_current=ctx.min_current,
            regulation_active=True,
        )

    current = (
        ctx.current_target if ctx.current_target in ctx.available_currents else ctx.min_current
    )
    ceiling = ctx.max_current
    if current >= ceiling:
        return Verdict(
            action=GateAction.HOLD,
            reason=charging_reason,
            regulation_active=True,
        )
    if _protection_hold_active(ctx, timers):
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.PROTECTION_HOLD,
            regulation_active=True,
        )
    next_current = _ramp(current, ceiling, ctx.available_currents, ctx.ramp_step)
    return Verdict(
        action=GateAction.SET_CURRENT,
        reason=charging_reason,
        target_current=next_current,
        regulation_active=True,
    )


def _gate_battery_hold(ctx: GateContext, timers: TimerState) -> Verdict | None:
    """Fourth tier, opt-in: keep the scheduled current while the battery has charge (#50).

    Surplus regulation sizes the current from ``ev - grid``. That only equals "what
    the car can draw" when the inverter zeroes the grid meter by itself while it
    discharges; when it does not, the export looks like missing headroom and the
    car is throttled even with the battery full. This gate stops asking the grid
    meter: while the battery is above its low threshold (`battery_ready`), a
    running charge is walked up to the highest current the ladder allows and held
    there, drawing on the battery for whatever the sun does not cover.

    Bounded by every limit that already narrowed the ladder (both protection
    caps), and by the net-discharge budget when a net-discharge sensor is
    configured (`battery_hold_ceiling_a`). A budget that cannot pay for even the
    minimum current declines, so the ordinary surplus rules decide.

    It only *holds*: a charge is still started by surplus (or the off-peak tiers),
    so a car plugged in at night does not begin draining the battery. Once the
    battery reaches its low threshold `battery_ready` goes False, this gate
    declines, and the battery-floor/off-peak fallback or the battery stop takes
    over exactly as before. Session limits also decline, so they still end it.
    """
    if not (ctx.surplus_mode_enabled and ctx.hold_from_battery and ctx.battery_ready):
        return None
    if not ctx.is_charging or not ctx.available_currents:
        return None
    if ctx.session_active and ctx.session_limit_reason is not None:
        return None

    ceiling = ctx.max_current
    if ctx.battery_hold_ceiling_a is not None:
        ceiling = min(ceiling, ctx.battery_hold_ceiling_a)
        # Snap to what the ladder offers; below its first rung there is nothing
        # the battery budget can pay for.
        affordable = [value for value in ctx.available_currents if value <= ceiling]
        if not affordable:
            return None
        ceiling = max(affordable)

    timers.start_candidate_since = None
    timers.stop_candidate_since = None

    current = (
        ctx.current_target if ctx.current_target in ctx.available_currents else ctx.min_current
    )
    if current == ceiling:
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.BATTERY_HOLD_CHARGING,
            regulation_active=True,
        )

    increasing = current < ceiling
    last_action = timers.last_increase_action_ts if increasing else timers.last_decrease_action_ts
    cooldown = ctx.adjust_up_cooldown_s if increasing else ctx.adjust_down_cooldown_s
    if ctx.now - last_action < cooldown:
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.ADJUST_COOLDOWN_ACTIVE,
            regulation_active=True,
        )
    if increasing and _protection_hold_active(ctx, timers):
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.PROTECTION_HOLD,
            regulation_active=True,
        )
    return Verdict(
        action=GateAction.SET_CURRENT,
        reason=DecisionReason.BATTERY_HOLD_CHARGING,
        target_current=_ramp(current, ceiling, ctx.available_currents, ctx.ramp_step),
        regulation_active=True,
    )


def _gate_grid_sensor(ctx: GateContext, timers: TimerState) -> Verdict | None:
    if not ctx.grid_sensor_configured:
        return Verdict(
            action=GateAction.IDLE,
            reason=DecisionReason.MISSING_GRID_SENSOR,
            clear_debug=True,
        )
    if ctx.grid_power_w is None:
        # Forget both delay timers: a reading gap must not count as progress
        # towards starting or stopping.
        timers.start_candidate_since = None
        timers.stop_candidate_since = None
        return Verdict(
            action=GateAction.IDLE,
            reason=DecisionReason.GRID_SENSOR_UNAVAILABLE,
            clear_debug=True,
        )
    return None


def _stop_reason(ctx: GateContext) -> DecisionReason | None:
    """Why a running session should end, in priority order."""
    if ctx.session_active and ctx.session_limit_reason is not None:
        return ctx.session_limit_reason
    if not ctx.battery_ready:
        return DecisionReason.BATTERY_SOC_BELOW_THRESHOLD
    if ctx.available_surplus_w <= ctx.stop_threshold_w:
        return DecisionReason.BELOW_STOP_THRESHOLD
    if ctx.stay_at_min_current:
        # Between the stop threshold and the surplus that pays for the minimum
        # current, the charge carries on at the minimum and imports the difference.
        return None
    if ctx.max_supported_current < ctx.min_current:
        return DecisionReason.INSUFFICIENT_SURPLUS_CURRENT
    return None


def _gate_charging(ctx: GateContext, timers: TimerState) -> Verdict | None:
    """The whole branch that applies while a charge is running."""
    if not ctx.is_charging:
        return None

    timers.start_candidate_since = None
    stop_reason = _stop_reason(ctx)

    if stop_reason is not None:
        if _min_runtime_guard_applies(ctx, stop_reason):
            timers.stop_candidate_since = None
            return Verdict(
                action=GateAction.HOLD,
                reason=DecisionReason.MIN_RUNTIME_GUARD,
                regulation_active=True,
            )

        # The stop delay rides out a transient dip rather than cutting the
        # charge on one bad reading.
        if timers.stop_candidate_since is None:
            timers.stop_candidate_since = ctx.now
            return Verdict(
                action=GateAction.HOLD,
                reason=DecisionReason.STOP_DELAY_PENDING,
                regulation_active=True,
            )
        if ctx.now - timers.stop_candidate_since < ctx.stop_delay_s:
            return Verdict(
                action=GateAction.HOLD,
                reason=DecisionReason.STOP_DELAY_PENDING,
                regulation_active=True,
            )

        timers.stop_candidate_since = None
        if stop_reason in _SURPLUS_STOP_REASONS:
            timers.last_surplus_stop_ts = ctx.now
        return Verdict(action=GateAction.STOP_CHARGE, reason=stop_reason)

    timers.stop_candidate_since = None

    if ctx.target_current is None:
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.NO_TARGET_CURRENT,
            regulation_active=True,
        )

    # The charger may report a setpoint the current ladder no longer contains,
    # for instance after its maximum changed.
    current = ctx.current_target
    if current is None or current not in ctx.available_currents:
        current = ctx.min_current

    if ctx.target_current == current:
        on_the_minimum = ctx.stay_at_min_current and ctx.max_supported_current < ctx.min_current
        return Verdict(
            action=GateAction.HOLD,
            reason=(
                DecisionReason.HOLDING_MINIMUM_CURRENT
                if on_the_minimum
                else DecisionReason.HOLDING_CURRENT
            ),
            regulation_active=True,
        )

    increasing = ctx.target_current > current
    last_action = timers.last_increase_action_ts if increasing else timers.last_decrease_action_ts
    cooldown = ctx.adjust_up_cooldown_s if increasing else ctx.adjust_down_cooldown_s
    if ctx.now - last_action < cooldown:
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.ADJUST_COOLDOWN_ACTIVE,
            regulation_active=True,
        )
    if increasing and _protection_hold_active(ctx, timers):
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.PROTECTION_HOLD,
            regulation_active=True,
        )

    # Cars dislike large current jumps, so the setpoint is walked one step.
    next_current = _ramp(current, ctx.target_current, ctx.available_currents, ctx.ramp_step)
    if next_current == current:
        return Verdict(
            action=GateAction.HOLD,
            reason=DecisionReason.TARGET_ALREADY_REACHED,
            regulation_active=True,
        )
    return Verdict(
        action=GateAction.SET_CURRENT,
        reason=DecisionReason.ADJUST_CURRENT,
        target_current=next_current,
        regulation_active=True,
    )


def _gate_start(ctx: GateContext, timers: TimerState) -> Verdict | None:
    """The whole branch that applies while idle."""
    timers.stop_candidate_since = None

    if not ctx.battery_ready:
        timers.start_candidate_since = None
        return Verdict(
            action=GateAction.IDLE,
            reason=DecisionReason.BATTERY_SOC_BELOW_THRESHOLD,
        )

    if ctx.available_surplus_w < ctx.start_threshold_w:
        timers.start_candidate_since = None
        return Verdict(
            action=GateAction.IDLE,
            reason=DecisionReason.BELOW_START_THRESHOLD,
        )

    if ctx.max_supported_current < ctx.min_current and not ctx.stay_at_min_current:
        timers.start_candidate_since = None
        return Verdict(
            action=GateAction.IDLE,
            reason=DecisionReason.INSUFFICIENT_SURPLUS_CURRENT,
        )

    if _restart_lock_active(ctx, timers):
        # Not counted as start-delay progress: the delay is served after the lock.
        timers.start_candidate_since = None
        return Verdict(action=GateAction.IDLE, reason=DecisionReason.RESTART_LOCK_ACTIVE)

    # The start delay must be served in full and from scratch: a dip resets it
    # above rather than banking partial progress.
    if timers.start_candidate_since is None:
        timers.start_candidate_since = ctx.now
        return Verdict(action=GateAction.IDLE, reason=DecisionReason.START_DELAY_PENDING)
    if ctx.now - timers.start_candidate_since < ctx.start_delay_s:
        return Verdict(action=GateAction.IDLE, reason=DecisionReason.START_DELAY_PENDING)

    timers.start_candidate_since = None
    return Verdict(
        action=GateAction.START_CHARGE,
        reason=DecisionReason.SURPLUS_START,
        target_current=ctx.min_current,
        regulation_active=True,
    )


# --- helpers ---------------------------------------------------------------

# The stops that surplus regulation causes by itself. Hard limits (caps, external
# veto, session limits, a pause) are not in it, nor is the battery floor, which has
# its own hysteresis: the restart lock exists to bound the surplus oscillation.
_SURPLUS_STOP_REASONS = frozenset(
    {
        DecisionReason.BELOW_STOP_THRESHOLD,
        DecisionReason.INSUFFICIENT_SURPLUS_CURRENT,
    }
)


def _restart_lock_active(ctx: GateContext, timers: TimerState) -> bool:
    """Whether a surplus start must wait because surplus regulation just stopped."""
    if ctx.restart_lock_s <= 0 or timers.last_surplus_stop_ts is None:
        return False
    return ctx.now - timers.last_surplus_stop_ts < ctx.restart_lock_s


def _protection_hold_active(ctx: GateContext, timers: TimerState) -> bool:
    """Whether a ramp-up must wait because a cap just refused a higher current.

    The caps read an instantaneous measurement that wobbles around its limit, so
    without this the ramp climbs one step, the cap drops it straight back, and
    the setpoint saws between the two. Only increases are held: a decrease is
    never delayed.
    """
    if timers.last_protection_reduce_ts is None:
        return False
    return ctx.now - timers.last_protection_reduce_ts < ctx.protection_hold_s


def _min_runtime_guard_applies(ctx: GateContext, stop_reason: DecisionReason) -> bool:
    """Whether a very short session may resist a normal surplus stop.

    Hard limits are never guarded; only the ordinary surplus oscillation is.
    Inert while the minimum run time is zero, which it is today.
    """
    if ctx.min_run_time_s <= 0:
        return False
    return stop_reason in {
        DecisionReason.BELOW_STOP_THRESHOLD,
        DecisionReason.INSUFFICIENT_SURPLUS_CURRENT,
        DecisionReason.BATTERY_SOC_BELOW_THRESHOLD,
    }


def _ramp(current: int, target: int, ladder: tuple[int, ...], step: int) -> int:
    from .surplus_decision import ramp_towards

    return ramp_towards(current, target, ladder, step=max(1, step))


def battery_hysteresis(soc: float, *, high: float, low: float, enabled: bool | None) -> bool:
    """Whether the house battery may feed the car.

    Two thresholds so a battery hovering at one level does not switch the car on
    and off: it takes `high` to start contributing and `low` to stop.
    """
    if enabled is None:
        return soc >= high
    if enabled and soc <= low:
        return False
    if not enabled and soc >= high:
        return True
    return enabled


def start_unanswered(requested_since: float | None, now: float, timeout_s: float) -> bool:
    """Whether the car has ignored the start command for long enough to stop asking.

    A charger that does not report DP 140 only shows a charge once the car draws,
    so a sleeping car keeps the controller asking every cycle, and every ask
    makes the charger beep. The last command leaves the charger authorised: a car
    that wakes up on its own still charges without being asked again.
    """
    return requested_since is not None and now - requested_since >= timeout_s


def start_series_lapsed(last_wanted: float | None, now: float, gap_s: float) -> bool:
    """Whether regulation gave up on starting for long enough to ask afresh.

    Judged on the gap rather than on each verdict that does not want a start: a
    surplus hovering around its threshold would otherwise open a new series after
    every dip, and the watch would never run its course.
    """
    return last_wanted is not None and now - last_wanted > gap_s


# --- the order -------------------------------------------------------------
#
# This tuple *is* the priority. It is data, so a test can assert it directly --
# which is what replaced asserting on the source text of a 300-line method.
#
# Two placements carry the fixes from 2.13.1 and 2.13.3 and must not be swapped:
#   * force charge sits after the ladder was narrowed (done at context build), so
#     it can never exceed a protection cap;
#   * the protection reduce-write sits after force charge, so a forced charge
#     does not produce two writes -- and two beeps -- in one cycle.
# Two more recent placements, same rule -- data, not a story to re-derive:
#   * the external block sits before even force charge, since it is a safety
#     veto that must win over every other reason to charge;
#   * the battery-floor/off-peak fallback sits before the grid sensor check,
#     since it is the no-solar tier and must not require one, but after the
#     tariff/mode/pause gates it depends on or must still lose to;
#   * the battery hold (#50) sits right after it: it only applies while the
#     battery is *above* its floor, so the two never compete, and it must come
#     before the surplus branch whose grid-meter arithmetic it replaces.
GATES: tuple[Gate, ...] = (
    _gate_cap_only_unplugged,
    _gate_no_currents,
    _gate_external_charge_blocked,
    _gate_force_charge,
    _gate_protection_reduce,
    _gate_tariff,
    _gate_pause,
    _gate_cap_only,
    _gate_mode_disabled,
    _gate_battery_floor_tariff_fallback,
    _gate_battery_hold,
    _gate_grid_sensor,
    _gate_charging,
    _gate_start,
)


def evaluate(context: GateContext, timers: TimerState) -> Verdict:
    """Run the gates in order and return the one verdict for this cycle.

    The verdict records which gates were consulted and which one decided. That
    turns "why is it not charging?" into something answerable from the entity's
    attributes instead of from a reading of this file.
    """
    consulted: list[str] = []
    for gate in GATES:
        name = _gate_label(gate)
        verdict = gate(context, timers)
        if verdict is not None:
            return replace(verdict, consulted=tuple(consulted), decided_by=name)
        consulted.append(name)
    # _gate_start always decides, so this is unreachable; kept explicit rather
    # than relying on that.
    return Verdict(
        action=GateAction.IDLE,
        reason=DecisionReason.NO_TARGET_CURRENT,
        consulted=tuple(consulted),
    )


def _gate_label(gate: Gate) -> str:
    """`_gate_force_charge` -> `force_charge`, for readable attributes."""
    return gate.__name__.removeprefix("_gate_")
