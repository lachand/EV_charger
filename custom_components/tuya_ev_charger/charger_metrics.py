"""Turning a charger's raw data points into readings the rest of the code uses.

Everything here is a pure function of a payload: no connection, no I/O. The
decoding is tolerant by design, because firmwares disagree about types (a flag can
arrive as a bool, an int or a string) and about which DPs they report at all, and
one odd value must not take down a poll. Split out of ``tuya_ev_charger.py`` so the
decoding can be tested without a client; behaviour is unchanged.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from .const import (
    AFYEEV_DP_ENERGY_TOTAL,
    AFYEEV_DP_FIRMWARE,
    AFYEEV_DP_POWER,
    AFYEEV_DP_SESSION_ENERGY,
    AFYEEV_DP_TEMPERATURE,
    FEYREE_DP_CURRENT_L1,
    FEYREE_DP_CURRENT_L2,
    FEYREE_DP_CURRENT_L3,
    FEYREE_DP_POWER_TOTAL,
    FEYREE_DP_SESSION_ENERGY,
    FEYREE_DP_TEMPERATURE,
    FEYREE_DP_VOLTAGE_L1,
    FEYREE_DP_VOLTAGE_L2,
    FEYREE_DP_VOLTAGE_L3,
    QCCDZ_DP_CONNECTION_STATE,
    QCCDZ_DP_CURRENT,
    QCCDZ_DP_POWER,
    QCCDZ_DP_SESSION_ENERGY,
    QCCDZ_DP_SYSTEM_VERSION,
    QCCDZ_DP_TEMPERATURE,
    QCCDZ_DP_VOLTAGE,
    QCCDZ_FAULT_LABELS,
    QCCDZ_MAX_CURRENT_A,
)
from .depow_codes import protection_alarm, state_from_work_code
from .dp_profile import DPProfile
from .option_values import coerce_optional_bool, coerce_optional_int

LOGGER = logging.getLogger(__name__)

PHASE_NAMES: tuple[str, ...] = ("L1", "L2", "L3")
# DP 109 states observed across models: SLEEP (standby), IDLE (ready, unplugged),
# IDLEINS (cable inserted, not charging), WORKING (charging).
WORK_STATE_CHARGING = "WORKING"
# DP 101 reads 300 while charging. Some 7.4 kW wallboxes report DP 109 SLEEP
# during a real charge once their display goes dark, while DP 101 stays at 300
# (#57); 204 (paused) and 200 (ready) never carry that value.
WORK_STATE_CODE_CHARGING = 300

# Friendly, translatable status decoded from the raw DP 109 string. The mapping
# matches tuya_local's config for this exact product (`dewall_evcharger.yaml`,
# product id gxrtu5vljdthtd3g), so the values stay stable for automations
# instead of exposing firmware strings. IDLEINS in particular reads as a bare
# "IDLEINS" today, which means nothing to a user.
STATUS_MAP: dict[str, str] = {
    "SLEEP": "sleep",
    "IDLE": "idle",
    "IDLEINS": "plugged_in",
    "WORKING": "charging",
    "WAIT": "waiting",
    "ERRORPAUSE": "fault",
    "PAUSE": "paused",
    "STOP": "charged",
}
# dict.fromkeys keeps order while tolerating two raw states sharing a value.
STATUS_OPTIONS: tuple[str, ...] = tuple(dict.fromkeys(STATUS_MAP.values()))

# DP 154 decides what the charger does when a cable is plugged in. "idle" is the
# clean way to stop a car auto-starting a charge.
PLUG_IN_ACTION_MAP: dict[int, str] = {0: "prompt", 1: "charge", 2: "idle"}
PLUG_IN_ACTION_OPTIONS: tuple[str, ...] = tuple(PLUG_IN_ACTION_MAP.values())
QCCDZ_PLUG_IN_ACTION_OPTIONS: tuple[str, ...] = ("charge", "idle")

# IEC 61851 status letters, the vocabulary evcc consumes: A = no vehicle,
# B = connected but not charging, C = charging.
EVCC_STATUS_OPTIONS: tuple[str, ...] = ("A", "B", "C")
# Above this the charger is really delivering. WORKING can linger after a
# completed charge, so power is what separates "charging" from "connected".
EVCC_CHARGING_POWER_KW = 0.1
# Statuses that mean a vehicle is plugged in but not drawing.
_EVCC_CONNECTED = frozenset({"plugged_in", "waiting", "paused", "charged", "fault"})


def evcc_status(status: str | None, total_power: float) -> str:
    """Map our decoded status to the A/B/C letter evcc expects."""
    if status == "charging":
        return "C" if total_power >= EVCC_CHARGING_POWER_KW else "B"
    if total_power >= EVCC_CHARGING_POWER_KW:
        return "C"
    if status in _EVCC_CONNECTED:
        return "B"
    return "A"


@dataclass(slots=True, frozen=True)
class PhaseMetrics:
    """Per-phase readings decoded from DP 102.

    Voltage and current use a verified /10 scale (2270 -> 227.0 V, 87 -> 8.7 A).
    Power is expressed in kW and derived from voltage x current rather than read
    from the third array element: the reported value is quantised to 0.1 kW
    (measured 19 for 227.0 V x 8.7 A = 1.975 kW), so deriving it is both finer
    grained and independent of a per-model scale. The reported value is kept in
    ``raw_power`` for diagnostics.
    """

    voltage: float
    current: float
    power: float
    raw_power: float


@dataclass(slots=True, frozen=True)
class EVMetrics:
    voltage_l1: float
    current_l1: float
    power_l1: float
    phases: dict[str, PhaseMetrics]
    total_power: float
    session_energy_kwh: float | None
    session_duration_s: int | None
    last_session_energy_kwh: float | None
    last_session_duration_s: int | None
    temperature: float
    work_state: int | None
    work_state_debug: str
    status: str | None
    plug_in_action: str | None
    do_charge: bool | None
    current_target: int | None
    max_current_cfg: int | None
    nfc_enabled: bool | None
    downcounter: int | None
    selftest: str | None
    alarm: str | None
    adjust_current_options: tuple[int, ...] | None
    product_variant: int | None
    charger_info: dict[str, Any]
    schedule_enabled: bool
    schedule_start: str | None
    schedule_end: str | None
    # The charger's lifetime energy counter, for chargers that report one (AFYEEV DP 1).
    total_energy_kwh: float | None = None
    # True when the power figures are an estimate (setpoint x voltage), not a reading.
    power_estimated: bool = False


def decode_metrics(dps: dict[str, Any], dp: DPProfile) -> EVMetrics:
    """Decode one status read (a DP-number -> value mapping) into ``EVMetrics``."""
    metrics_dict = _parse_json_object(dps.get(dp.metrics, "{}"))
    charger_info = _parse_json_object(dps.get(dp.charger_info, "{}"))
    schedule_dict = _parse_json_object(dps.get(dp.schedule, "{}"))
    history_dict = _parse_json_object(dps.get(dp.charge_history, "{}"))

    work_state_debug = _coerce_optional_text(dps.get(dp.work_state_debug)) or "UNKNOWN"
    work_state_debug = work_state_debug.strip().upper()
    do_charge = coerce_optional_bool(dps.get(dp.do_charge))
    work_state = coerce_optional_int(dps.get(dp.work_state))
    if work_state_debug == "UNKNOWN":
        # DP 109 is not always in a read (a 1.9.22 firmware, #113); DP 101 carries
        # the same state as a number, so use it rather than read `unknown`.
        work_state_debug = state_from_work_code(work_state) or work_state_debug

    # The charger keeps reporting the last power reading after a session
    # ends, which corrupts surplus regulation and "car full" detection, so
    # treat anything but an active session as zero power. A model that
    # reports DP 140 counts as charging when it says so, even if its DP 109
    # string is one we do not map to "charging" (#35).
    plug_in_raw = coerce_optional_int(dps.get(dp.plug_in_action))
    # Only SLEEP is overridden: PAUSE with a stale DP 102 must keep reading as
    # zero (#35), and DP 101 changes to 204 as soon as the charge is paused.
    asleep_but_charging = work_state_debug == "SLEEP" and work_state == WORK_STATE_CODE_CHARGING
    charging = work_state_debug == WORK_STATE_CHARGING or do_charge is True or asleep_but_charging
    phases = _parse_phases(metrics_dict, charging)
    l1 = phases.get("L1")

    return EVMetrics(
        voltage_l1=l1.voltage if l1 else 0.0,
        current_l1=l1.current if l1 else 0.0,
        power_l1=l1.power if l1 else 0.0,
        phases=phases,
        total_power=round(sum(phase.power for phase in phases.values()), 3),
        # DP 102 tracks the *running* session: "e" in 0.1 kWh, "d" in 0.1 s
        # (verified against 2h37 of charging at ~2 kW giving 5.2 kWh).
        session_energy_kwh=_tenths(metrics_dict.get("e")),
        session_duration_s=_deciseconds(metrics_dict.get("d")),
        # DP 105 is a frozen record of the last *completed* session, with its
        # duration in plain seconds.
        last_session_energy_kwh=_tenths(history_dict.get("c")),
        last_session_duration_s=coerce_optional_int(history_dict.get("d")),
        temperature=_coerce_float(metrics_dict.get("t", 0)) / 10.0,
        work_state=work_state,
        work_state_debug=work_state_debug,
        status=STATUS_MAP[WORK_STATE_CHARGING]
        if asleep_but_charging
        else STATUS_MAP.get(work_state_debug),
        plug_in_action=(PLUG_IN_ACTION_MAP.get(plug_in_raw) if plug_in_raw is not None else None),
        do_charge=do_charge,
        current_target=coerce_optional_int(dps.get(dp.current_target)),
        max_current_cfg=coerce_optional_int(dps.get(dp.max_current_cfg)),
        nfc_enabled=coerce_optional_bool(dps.get(dp.nfc_cfg)),
        downcounter=coerce_optional_int(dps.get(dp.downcounter)),
        selftest=_coerce_optional_text(dps.get(dp.selftest)),
        # DP 104 when the charger reports it; else a protection code carried by DP 101.
        alarm=_coerce_optional_json_text(dps.get(dp.alarm)) or protection_alarm(work_state),
        adjust_current_options=_parse_int_list(dps.get(dp.adjust_current)),
        product_variant=coerce_optional_int(dps.get(dp.product_variant)),
        charger_info=charger_info,
        schedule_enabled=schedule_dict.get("m", 0) == 2,
        schedule_start=_coerce_optional_text(schedule_dict.get("ss")),
        schedule_end=_coerce_optional_text(schedule_dict.get("se")),
    )


# `qccdz` firmwares report their state in Tuya's standard vocabulary (DP 38
# `evse_state`, DP 13 pilot state). Translated to the DP 109 words the rest of
# the code already reasons about (switch hold-off, surplus, poll pacing), so no
# consumer needs to know which family it is talking to.
QCCDZ_EVSE_STATE_MAP: dict[str, str] = {
    "not_plugged_in": "IDLE",
    "plugged_in_no_demand": "IDLEINS",
    "plugged_in_demand": "WAIT",
    "plugged_in_charging": WORK_STATE_CHARGING,
    "session_ending": "STOP",
    "fault": "ERRORPAUSE",
}
# Fallback when DP 38 is missing: IEC 61851 pilot levels (A = 12 V, B = 9 V,
# C = 6 V; `_pwm` once the charger offers current).
QCCDZ_PILOT_STATE_MAP: dict[str, str] = {
    "controlpi_12v": "IDLE",
    "controlpi_12v_pwm": "IDLE",
    "controlpi_9v": "IDLEINS",
    "controlpi_9v_pwm": "IDLEINS",
    "controlpi_6v": "WAIT",
    "controlpi_6v_pwm": WORK_STATE_CHARGING,
    "controlpi_error": "ERRORPAUSE",
}


def decode_qccdz_metrics(
    dps: dict[str, Any], dp: DPProfile, max_current_a: int = QCCDZ_MAX_CURRENT_A
) -> EVMetrics:
    """Decode a `qccdz` firmware's scalar DPs into ``EVMetrics`` (#46).

    Power, current and voltage arrive as plain integers in tenths (DP 48/49/50)
    and the session energy in hundredths of a kWh (DP 25). Like DP 102 on the
    depow_v2 firmwares, DP 48/49 keep their last value after the car is
    unplugged (#46: 1.4 kW / 6.0 A reported with no car), so power and current
    only count while the charger says it is charging.
    """
    raw_state = _coerce_optional_text(dps.get(dp.work_state_debug))
    pilot = _coerce_optional_text(dps.get(QCCDZ_DP_CONNECTION_STATE))
    if raw_state is not None:
        work_state_debug = QCCDZ_EVSE_STATE_MAP.get(raw_state.lower(), raw_state.upper())
    elif pilot is not None:
        work_state_debug = QCCDZ_PILOT_STATE_MAP.get(pilot.lower(), "UNKNOWN")
    else:
        work_state_debug = "UNKNOWN"
    do_charge = _qccdz_do_charge(dps.get(dp.do_charge))
    # DP 38 reads `session_ending` both when the car is full and when the session
    # was stopped through DP 35; only the latter leaves DP 35 at "disabled".
    if work_state_debug == "STOP" and do_charge is False:
        work_state_debug = "PAUSE"
    charging = work_state_debug == WORK_STATE_CHARGING

    phases: dict[str, PhaseMetrics] = {}
    raw_voltage = _coerce_optional_float(dps.get(QCCDZ_DP_VOLTAGE))
    raw_current = _coerce_optional_float(dps.get(QCCDZ_DP_CURRENT))
    raw_power = _coerce_optional_float(dps.get(QCCDZ_DP_POWER))
    if raw_voltage is not None or raw_current is not None:
        voltage = (raw_voltage or 0.0) / 10.0
        current = (raw_current or 0.0) / 10.0 if charging else 0.0
        phases["L1"] = PhaseMetrics(
            voltage=voltage,
            current=current,
            power=round(voltage * current / 1000.0, 3),
            raw_power=round((raw_power or 0.0) / 10.0, 2),
        )
    l1 = phases.get("L1")
    total_power = l1.power if l1 else 0.0
    if l1 is not None and charging and _qccdz_reports_three_phases(l1, raw_power):
        # DP 48/49/50 describe one phase's voltage and current but the whole
        # charger's power (#115: 6.2 kW against 226 V x 9.0 A). A three-phase unit
        # on this layout never reports L2/L3, so they are taken to carry the same
        # current as L1, and the total is the charger's own figure.
        total_power = round((raw_power or 0.0) / 10.0, 3)
        phases["L2"] = phases["L3"] = l1

    energy = _coerce_optional_float(dps.get(QCCDZ_DP_SESSION_ENERGY))
    firmware = _coerce_optional_text(dps.get(QCCDZ_DP_SYSTEM_VERSION))

    return EVMetrics(
        voltage_l1=l1.voltage if l1 else 0.0,
        current_l1=l1.current if l1 else 0.0,
        power_l1=l1.power if l1 else 0.0,
        phases=phases,
        total_power=total_power,
        session_energy_kwh=round(energy / 100.0, 2) if energy is not None else None,
        session_duration_s=None,
        last_session_energy_kwh=None,
        last_session_duration_s=None,
        temperature=_coerce_float(dps.get(QCCDZ_DP_TEMPERATURE, 0)),
        work_state=None,
        work_state_debug=work_state_debug,
        status=STATUS_MAP.get(work_state_debug),
        plug_in_action=_qccdz_plug_in_action(dps.get(dp.plug_in_action)),
        do_charge=do_charge,
        current_target=coerce_optional_int(dps.get(dp.current_target)),
        max_current_cfg=max_current_a,
        nfc_enabled=None,
        downcounter=None,
        selftest=None,
        alarm=_qccdz_fault_text(dps.get(dp.alarm)),
        adjust_current_options=None,
        product_variant=None,
        charger_info={"sw_version": firmware} if firmware else {},
        schedule_enabled=False,
        schedule_start=None,
        schedule_end=None,
    )


def _qccdz_plug_in_action(raw: Any) -> str | None:
    """DP 36 ``auto_start_enabled`` is a bool: no "prompt" on these firmwares."""
    auto_start = coerce_optional_bool(raw)
    if auto_start is None:
        return None
    return "charge" if auto_start else "idle"


# How far the charger's own power figure may stray from three times L1's V x A
# before it is not read as a three-phase charge. DP 48 is quantised to 0.1 kW
# (about 1 % at the 6 A minimum on three phases), so 8 % leaves room for that
# but not for a single-phase unit whose power briefly lags its current.
_QCCDZ_THREE_PHASE_TOLERANCE = 0.08


def _qccdz_reports_three_phases(l1: PhaseMetrics, raw_power: float | None) -> bool:
    """Whether DP 48 carries three phases' worth of power rather than L1's."""
    per_phase_kw = l1.voltage * l1.current / 1000.0
    if raw_power is None or per_phase_kw <= 0.0:
        return False
    ratio = (raw_power / 10.0) / per_phase_kw
    return abs(ratio - 3.0) <= 3.0 * _QCCDZ_THREE_PHASE_TOLERANCE


def _qccdz_do_charge(raw: Any) -> bool | None:
    """DP 35 is an enum; only "charge" means a session is allowed to run."""
    text = _coerce_optional_text(raw)
    return None if text is None else text.lower() == "charge"


# Feyree firmwares (Tuya product id ebdm8ax35pgodi2s, #98) spell their DP 101
# state with firmware-specific strings, misspellings included. Translated to
# the DP 109 words the rest of the code already reasons about.
FEYREE_STATUS_MAP: dict[str, str] = {
    "no_connet": "IDLE",
    "connect": "IDLEINS",
    "charing": WORK_STATE_CHARGING,
    "wait_rfid": "WAIT",
    "wait_charing": "WAIT",
    "finish": "STOP",
    "error": "ERRORPAUSE",
}


# A mains voltage read in tenths is above 1000 (2360 for 236 V); below that it is already in
# whole volts. A charger cannot be measuring 39 V, so the two cannot be confused (#136).
_FEYREE_TENTHS_FLOOR = 1000.0


def _feyree_voltage_v(raw: float | None) -> float:
    if raw is None:
        return 0.0
    return raw / 10.0 if raw >= _FEYREE_TENTHS_FLOOR else raw


def decode_feyree_metrics(dps: dict[str, Any], dp: DPProfile) -> EVMetrics:
    """Decode a Feyree charger's scalar DPs into ``EVMetrics`` (#98).

    Voltages and currents arrive per phase in tenths (DP 102-107); total power
    comes in tenths of a kW (DP 109) but quantised, so per-phase power is
    derived from V x A like the DP 102 path and summed. Two variants differ from
    the first report (#136): a voltage below 1000 is already in whole volts (the
    Kolanky F4-11KWAPP5M reads 392 for a 400 V line), and a unit that reports a
    single phase's V and A on a three-phase supply cannot give its total power
    from them, so DP 109 stands for it (3.8 kW, where V x A reads 0.22 kW).
    Session energy is in
    tenths of a kWh (DP 112), temperature in tenths of a degree (DP 110).
    DP 124 is a transient command enum that falls back to WaitOperation, so
    the charge state comes from the DP 101 string; like the other firmwares,
    current and power only count while the charger says it is charging.
    """
    raw_state = _coerce_optional_text(dps.get(dp.work_state_debug))
    work_state_debug = (
        FEYREE_STATUS_MAP.get(raw_state.lower(), "UNKNOWN") if raw_state else "UNKNOWN"
    )
    charging = work_state_debug == WORK_STATE_CHARGING
    do_charge = _feyree_do_charge(dps.get(dp.do_charge))

    phases: dict[str, PhaseMetrics] = {}
    for name, voltage_dp, current_dp in (
        ("L1", FEYREE_DP_VOLTAGE_L1, FEYREE_DP_CURRENT_L1),
        ("L2", FEYREE_DP_VOLTAGE_L2, FEYREE_DP_CURRENT_L2),
        ("L3", FEYREE_DP_VOLTAGE_L3, FEYREE_DP_CURRENT_L3),
    ):
        raw_voltage = _coerce_optional_float(dps.get(voltage_dp))
        raw_current = _coerce_optional_float(dps.get(current_dp))
        if raw_voltage is None and raw_current is None:
            continue
        voltage = _feyree_voltage_v(raw_voltage)
        current = (raw_current or 0.0) / 10.0 if charging else 0.0
        if name != "L1" and voltage == 0.0 and current == 0.0:
            # Phase not wired on this model.
            continue
        power = round(voltage * current / 1000.0, 3)
        phases[name] = PhaseMetrics(
            voltage=voltage,
            current=current,
            power=power,
            raw_power=power,
        )
    l1 = phases.get("L1")
    total_power = round(sum(phase.power for phase in phases.values()), 3)
    reported_power = _coerce_optional_float(dps.get(FEYREE_DP_POWER_TOTAL))
    if charging and reported_power is not None and len(phases) < 3:
        # Fewer than three phases measured: V x A misses the others.
        total_power = round(reported_power / 10.0, 3)

    energy = _coerce_optional_float(dps.get(FEYREE_DP_SESSION_ENERGY))
    raw_temperature = _coerce_optional_float(dps.get(FEYREE_DP_TEMPERATURE))

    return EVMetrics(
        voltage_l1=l1.voltage if l1 else 0.0,
        current_l1=l1.current if l1 else 0.0,
        power_l1=l1.power if l1 else 0.0,
        phases=phases,
        total_power=total_power,
        session_energy_kwh=round(energy / 10.0, 2) if energy is not None else None,
        session_duration_s=None,
        last_session_energy_kwh=None,
        last_session_duration_s=None,
        temperature=round(raw_temperature / 10.0, 1) if raw_temperature is not None else 0.0,
        work_state=None,
        work_state_debug=work_state_debug,
        status=STATUS_MAP.get(work_state_debug),
        plug_in_action=None,
        do_charge=do_charge,
        current_target=coerce_optional_int(dps.get(dp.current_target)),
        max_current_cfg=_feyree_max_current(dps.get(dp.max_current_cfg)),
        nfc_enabled=None,
        downcounter=None,
        selftest=None,
        alarm=_qccdz_fault_text(dps.get(dp.alarm)),
        adjust_current_options=None,
        product_variant=None,
        charger_info={},
        schedule_enabled=False,
        schedule_start=None,
        schedule_end=None,
    )


# AFYEEV firmwares (#110) report Tuya's standard work_state on DP 3.
AFYEEV_STATUS_MAP: dict[str, str] = {
    "charger_free": "IDLE",
    "charger_insert": "IDLEINS",
    "charger_wait": "WAIT",
    "charger_charging": WORK_STATE_CHARGING,
    "charger_pause": "PAUSE",
    "charger_end": "STOP",
    "charger_fault": "ERRORPAUSE",
}


def decode_afyeev_metrics(
    dps: dict[str, Any], dp: DPProfile, max_current_a: int = QCCDZ_MAX_CURRENT_A
) -> EVMetrics:
    """Decode an AFYEEV charger's scalar DPs into ``EVMetrics`` (#110).

    The charger reports no voltage and no current, and its power as a whole number
    of kW (the integer part: about 3.7 kW reads 3), so the power readings are coarse
    and there are no phase values. Its session energy only moves when a session
    ends; ``AfyeevSessionTracker`` builds the session figures from that.

    ``charger_end`` is one word for a car that is full, a stop from the app and a stop
    written through DP 18: the charger switches DP 18 off itself whenever a session
    ends, so DP 18 cannot tell them apart. It always reads as charged here;
    ``AfyeevSessionTracker`` turns it into paused when the integration sent the stop.
    Power only counts while charging, as on the other layouts.
    """
    raw_state = _coerce_optional_text(dps.get(dp.work_state_debug))
    if raw_state is None:
        work_state_debug = "UNKNOWN"
    else:
        work_state_debug = AFYEEV_STATUS_MAP.get(raw_state.lower(), raw_state.upper())
    do_charge = coerce_optional_bool(dps.get(dp.do_charge))
    charging = work_state_debug == WORK_STATE_CHARGING

    raw_power = _coerce_optional_float(dps.get(AFYEEV_DP_POWER))
    total_power = float(raw_power) if charging and raw_power is not None else 0.0
    energy = _coerce_optional_float(dps.get(AFYEEV_DP_SESSION_ENERGY))
    firmware = _coerce_optional_text(dps.get(AFYEEV_DP_FIRMWARE))

    return EVMetrics(
        voltage_l1=0.0,
        current_l1=0.0,
        power_l1=total_power,
        phases={},
        total_power=total_power,
        session_energy_kwh=round(energy / 100.0, 2) if energy is not None else None,
        session_duration_s=None,
        last_session_energy_kwh=None,
        last_session_duration_s=None,
        temperature=_coerce_float(dps.get(AFYEEV_DP_TEMPERATURE, 0)),
        work_state=None,
        work_state_debug=work_state_debug,
        status=STATUS_MAP.get(work_state_debug),
        plug_in_action=None,
        do_charge=do_charge,
        current_target=coerce_optional_int(dps.get(dp.current_target)),
        max_current_cfg=max_current_a,
        nfc_enabled=None,
        downcounter=None,
        selftest=None,
        alarm=_qccdz_fault_text(dps.get(dp.alarm)),
        adjust_current_options=None,
        product_variant=None,
        charger_info={"sw_version": firmware} if firmware else {},
        schedule_enabled=False,
        schedule_start=None,
        schedule_end=None,
        total_energy_kwh=afyeev_total_energy_kwh(dps),
    )


def afyeev_total_energy_kwh(dps: dict[str, Any]) -> float | None:
    """The lifetime energy counter (DP 1) in kWh; it only moves when a session ends."""
    raw = _coerce_optional_float(dps.get(AFYEEV_DP_ENERGY_TOTAL))
    return None if raw is None else raw / 100.0


def _feyree_do_charge(raw: Any) -> bool | None:
    """DP 124 is a transient command enum; WaitOperation is its idle value."""
    text = _coerce_optional_text(raw)
    if text is None:
        return None
    lowered = text.lower()
    if lowered == "opencharging":
        return True
    if lowered == "closecharging":
        return False
    return None


def _feyree_max_current(raw: Any) -> int | None:
    """DP 113 names the hardware limit in a string: "Max16A", "0_Max16A" (#136).

    The number after "Max" is the limit; some units prefix another figure
    ("0_Max16A"), so the first number in the text is not reliable. Without a "Max"
    the last number is used. A limit of zero or less is not a limit.
    """
    text = _coerce_optional_text(raw)
    if text is None:
        return None
    match = re.search(r"max\D*(\d+)", text, re.IGNORECASE)
    if match is None:
        numbers = re.findall(r"\d+", text)
        if not numbers:
            return None
        value = int(numbers[-1])
    else:
        value = int(match.group(1))
    return value if value > 0 else None


def _qccdz_fault_text(raw_value: Any) -> str | None:
    """Name the bits set in the DP 10 fault bitmap; None when there is no fault."""
    bits = coerce_optional_int(raw_value)
    if not bits:
        return None
    names = [label for i, label in enumerate(QCCDZ_FAULT_LABELS) if bits & (1 << i)]
    unknown = bits >> len(QCCDZ_FAULT_LABELS)
    if unknown:
        names.append(f"unknown_{unknown << len(QCCDZ_FAULT_LABELS):#x}")
    return ",".join(names)


def _parse_phases(
    metrics_dict: dict[str, Any],
    charging: bool,
) -> dict[str, PhaseMetrics]:
    """Decode the per-phase arrays of DP 102.

    Single-phase chargers report L2/L3 as all-zero; those phases are omitted so
    the entities show as unavailable rather than a misleading 0 V.
    """
    phases: dict[str, PhaseMetrics] = {}
    for name in PHASE_NAMES:
        raw = metrics_dict.get(name)
        if not isinstance(raw, list) or len(raw) < 3:
            continue
        voltage = _coerce_float(raw[0]) / 10.0
        current = _coerce_float(raw[1]) / 10.0
        raw_power = _coerce_float(raw[2])
        if name != "L1" and voltage == 0.0 and current == 0.0:
            # Phase not wired on this model.
            continue
        # Some firmwares keep echoing the last current (and power) reading
        # once a session ends, so treat both as zero outside an active
        # session -- same reasoning as the existing power reset below.
        metered_current = current if charging else 0.0
        phases[name] = PhaseMetrics(
            voltage=voltage,
            current=metered_current,
            # kW, to match the reported field's unit.
            power=round(voltage * metered_current / 1000.0, 3),
            raw_power=round(raw_power / 10.0, 2),
        )
    return phases


def _tenths(raw_value: Any) -> float | None:
    """Decode a counter reported in tenths of a unit (0.1 kWh)."""
    value = _coerce_optional_float(raw_value)
    if value is None:
        return None
    return round(value / 10.0, 2)


def _deciseconds(raw_value: Any) -> int | None:
    """Decode a duration reported in tenths of a second."""
    value = _coerce_optional_float(raw_value)
    if value is None:
        return None
    return int(value / 10.0)


def _parse_json_object(raw_value: Any) -> dict[str, Any]:
    if isinstance(raw_value, dict):
        return raw_value
    if not isinstance(raw_value, str):
        return {}

    try:
        decoded: Any = json.loads(raw_value)
    except json.JSONDecodeError:
        LOGGER.debug("Unable to decode JSON object: %s", raw_value)
        return {}

    if isinstance(decoded, dict):
        return decoded
    return {}


def _parse_int_list(raw_value: Any) -> tuple[int, ...] | None:
    parsed_list: list[Any]
    if isinstance(raw_value, list):
        parsed_list = raw_value
    elif isinstance(raw_value, str):
        try:
            decoded: Any = json.loads(raw_value)
        except json.JSONDecodeError:
            return None
        if not isinstance(decoded, list):
            return None
        parsed_list = decoded
    else:
        return None

    cleaned: list[int] = []
    for item in parsed_list:
        value = coerce_optional_int(item)
        if value is None:
            continue
        cleaned.append(value)
    if not cleaned:
        return None
    return tuple(sorted(set(cleaned)))


def _coerce_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _coerce_optional_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _coerce_optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = value.strip() if isinstance(value, str) else str(value).strip()
    if not text:
        return None
    return text


def _coerce_optional_json_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    try:
        return json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    except TypeError:
        return _coerce_optional_text(value)


def values_match(received: Any, expected: Any) -> bool:
    # Compare on the type actually written. `expected` is a real bool for the
    # on/off DPs and an int for the numeric ones (DP 101 work state, DP 150
    # current) -- coercing an int like 300 through bool() first made it "match"
    # a read-back of 200, so a write that never took looked verified.
    if isinstance(expected, bool):
        received_bool = coerce_optional_bool(received)
        return received_bool is not None and received_bool == expected

    expected_int = coerce_optional_int(expected)
    if expected_int is not None:
        received_int = coerce_optional_int(received)
        return received_int is not None and received_int == expected_int

    if isinstance(expected, str):
        return str(received).strip() == expected.strip()
    return bool(received == expected)
