"""The profile assistant: guessing a charger's data-point layout from a raw read.

For an unfamiliar charger the DP numbers are the unknown; this reads every DP once
and reports which ones look like the metrics blob, the info blob, the on/off flag,
the current setpoint and the operating state, and which built-in profile fits best.
Split out of ``solar_surplus.py``; behaviour is unchanged.
"""

from __future__ import annotations

import json
from typing import Any

from .const import (
    AFYEEV_DP_CURRENT_TARGET,
    AFYEEV_DP_DO_CHARGE,
    AFYEEV_DP_STATUS,
    CHARGER_PROFILE_AFYEEV_V1,
    CHARGER_PROFILE_DEPOW_V2,
    CHARGER_PROFILE_FEYREE_V1,
    CHARGER_PROFILE_GENERIC_V1,
    CHARGER_PROFILE_QCCDZ_V1,
    DEFAULT_CHARGER_PROFILE,
    DP_CHARGER_INFO,
    DP_CURRENT_TARGET,
    DP_DO_CHARGE,
    DP_METRICS,
    DP_WORK_STATE_DEBUG,
    FEYREE_DP_CURRENT_TARGET,
    FEYREE_DP_DO_CHARGE,
    FEYREE_DP_STATUS,
    QCCDZ_DP_CONNECTION_STATE,
    QCCDZ_DP_CURRENT_TARGET,
    QCCDZ_DP_SWITCH,
)
from .dp_profile import DP_PROFILE_MAP, validate_custom_dp_profile
from .option_values import coerce_optional_bool, coerce_optional_int
from .tuya_ev_charger import TuyaEVChargerClient


async def profile_assistant_report(client: TuyaEVChargerClient) -> dict[str, Any]:
    dps = await client.async_get_raw_dps()
    if dps is None:
        return {"error": "Unable to read DPS payload from charger."}
    return build_report(dps)


def build_report(dps: dict[str, Any]) -> dict[str, Any]:
    """The assistant's findings for one raw read; no connection needed.

    Also what the diagnostics download embeds, so a device report arrives with
    the suggestion and the proposed mapping instead of asking for them.
    """
    candidates: dict[str, list[str]] = {
        "metrics": [],
        "charger_info": [],
        "do_charge": [],
        "current_target": [],
        "work_state_debug": [],
    }
    for dp_id, value in dps.items():
        if looks_like_metrics(value):
            candidates["metrics"].append(dp_id)
        if looks_like_charger_info(value):
            candidates["charger_info"].append(dp_id)
        if coerce_optional_bool(value) is not None:
            candidates["do_charge"].append(dp_id)
        if looks_like_current_target(value):
            candidates["current_target"].append(dp_id)
        if looks_like_state_debug(value):
            candidates["work_state_debug"].append(dp_id)

    return {
        "suggested_profile": suggest_profile(dps),
        "proposed_mapping": propose_mapping(dps, candidates),
        "detected_dp_ids": sorted(dps.keys()),
        "candidates": candidates,
        "sample_values": {key: dps[key] for key in sorted(dps.keys())[:15]},
    }


def match_builtin_profile(dps: dict[str, Any]) -> str | None:
    """The built-in profile whose DP layout this raw read matches, or None.

    None means "no built-in layout fits", which is different from "the generic
    profile fits": callers that act on the answer (the setup flow) need to tell
    those apart, so ``suggest_profile`` keeps its old always-a-string contract
    on top of this.
    """
    present = set(dps.keys())
    known_depows = {
        DP_METRICS,
        DP_CHARGER_INFO,
        DP_DO_CHARGE,
        DP_CURRENT_TARGET,
        DP_WORK_STATE_DEBUG,
    }
    if known_depows.issubset(present):
        return CHARGER_PROFILE_DEPOW_V2
    # DP 140 (do_charge) is write-only on some firmwares and never appears in a
    # status read (seen on a working depow_v2 charger, firmware 2.9.3, #118), so it
    # cannot be required. The metrics blob, checked by value, stands in for it.
    depow_readable = known_depows - {DP_DO_CHARGE}
    if depow_readable.issubset(present) and looks_like_metrics(dps[DP_METRICS]):
        return CHARGER_PROFILE_DEPOW_V2
    # Tuya's standard `qccdz` layout: pilot state, switch and setpoint, and no
    # DP 102 blob (#46). DP 13 is checked by value: the number alone is generic.
    known_qccdz = {QCCDZ_DP_CONNECTION_STATE, QCCDZ_DP_SWITCH, QCCDZ_DP_CURRENT_TARGET}
    if (
        known_qccdz.issubset(present)
        and DP_METRICS not in present
        and str(dps[QCCDZ_DP_CONNECTION_STATE]).startswith("controlpi_")
    ):
        return CHARGER_PROFILE_QCCDZ_V1
    # Feyree portable chargers: a DP 101 status string in Feyree's vocabulary
    # plus the DP 114 setpoint and the DP 124 command enum (#98). The status is
    # checked by value: DP 101 is a plain int on the depow layout.
    from .charger_metrics import FEYREE_STATUS_MAP

    known_feyree = {FEYREE_DP_STATUS, FEYREE_DP_CURRENT_TARGET, FEYREE_DP_DO_CHARGE}
    if known_feyree.issubset(present) and str(dps[FEYREE_DP_STATUS]).strip().lower() in (
        FEYREE_STATUS_MAP
    ):
        return CHARGER_PROFILE_FEYREE_V1
    # AFYEEV: Tuya's standard work state on DP 3 (checked by value, the number alone
    # is generic), the setpoint on DP 4 and the start/stop flag on DP 18 (#110). No
    # DP 102 blob, and none of the qccdz DPs.
    from .charger_metrics import AFYEEV_STATUS_MAP

    known_afyeev = {AFYEEV_DP_STATUS, AFYEEV_DP_CURRENT_TARGET, AFYEEV_DP_DO_CHARGE}
    if (
        known_afyeev.issubset(present)
        and DP_METRICS not in present
        and str(dps[AFYEEV_DP_STATUS]).strip().lower() in AFYEEV_STATUS_MAP
    ):
        return CHARGER_PROFILE_AFYEEV_V1
    return None


def suggest_profile(dps: dict[str, Any]) -> str:
    """The built-in profile whose DP layout this raw read matches best."""
    return match_builtin_profile(dps) or CHARGER_PROFILE_GENERIC_V1


def profile_for_new_entry(selected: str, dps: dict[str, Any] | None) -> str:
    """The profile a new charger should be created with.

    The setup form defaults to ``depow_v2``, and a charger of another family
    answers on that profile without decoding anything (#115). So when the user
    left the default and the raw read plainly belongs to another built-in
    layout, use that layout. A profile the user picked on purpose, or a read
    that matches nothing known, is never overridden.
    """
    if dps is None or selected != DEFAULT_CHARGER_PROFILE:
        return selected
    return match_builtin_profile(dps) or selected


def propose_mapping(dps: dict[str, Any], candidates: dict[str, list[str]]) -> dict[str, Any]:
    """What the assistant can offer for this layout, and how far to trust it.

    Three outcomes, so that a guess is never presented as more than it is:

    * ``builtin``: a shipped profile already fits, nothing to map.
    * ``custom_json``: a renumbered DP 102-style layout (a metrics blob is
      present). The depow decoder still applies, so a ``charger_profile_json``
      that only moves the DP numbers is usable as is. A role is filled only when
      exactly one DP could play it.
    * ``draft_only``: scalar DPs no shipped decoder reads. A mapping cannot make
      them work, because ``charger_profile_json`` renames DPs but does not change
      how their values are decoded. What is returned is evidence for a new
      profile, to attach to a device report.
    """
    builtin = match_builtin_profile(dps)
    if builtin is not None:
        return {
            "kind": "builtin",
            "profile": builtin,
            "note": f"The built-in '{builtin}' profile fits this charger.",
        }

    blob_dps = candidates.get("metrics", [])
    if blob_dps:
        draft: dict[str, str] = {"metrics": blob_dps[0]}
        for role in ("charger_info", "do_charge", "current_target", "work_state_debug"):
            options = [dp for dp in candidates.get(role, []) if dp not in draft.values()]
            if len(options) == 1:
                draft[role] = options[0]
        # A draft that only restates the depow_v2 numbers moves nothing: no point.
        base = DP_PROFILE_MAP[DEFAULT_CHARGER_PROFILE]
        moves = {role: dp for role, dp in draft.items() if dp != getattr(base, role)}
        if moves and validate_custom_dp_profile(json.dumps(draft)) is None:
            return {
                "kind": "custom_json",
                "charger_profile_json": draft,
                "missing_roles": sorted(
                    {"charger_info", "do_charge", "current_target", "work_state_debug"} - set(draft)
                ),
                "note": (
                    "Draft for 'charger_profile_json' (profile 'custom_json'). Check it "
                    "against the app before relying on it. Roles listed in "
                    "'missing_roles' had zero or several candidate DPs and keep the "
                    "depow_v2 numbers."
                ),
            }

    return {
        "kind": "draft_only",
        "guesses": _scalar_role_guesses(dps),
        "note": (
            "No shipped profile reads this layout, and a custom mapping cannot decode "
            "it. Nothing here is applied. Record the DPs while charging with "
            "tools/capture_dps.py and attach the result to a device report so that a "
            "profile can be written."
        ),
    }


def _scalar_role_guesses(dps: dict[str, Any]) -> dict[str, list[str]]:
    """DPs that look like a charger's status text, setpoint and on/off flag."""
    status: list[str] = []
    setpoint: list[str] = []
    switch: list[str] = []
    for dp_id, value in sorted(dps.items()):
        if isinstance(value, str) and value.strip().lower().startswith(("charger_", "controlpi_")):
            status.append(dp_id)
        elif isinstance(value, bool):
            switch.append(dp_id)
        elif looks_like_current_target(value) and not isinstance(value, str):
            setpoint.append(dp_id)
    return {"status_text": status, "current_setpoint": setpoint, "on_off_flag": switch}


def looks_like_metrics(value: Any) -> bool:
    if isinstance(value, dict) and "L1" in value:
        return True
    if isinstance(value, str):
        try:
            payload = json.loads(value)
        except json.JSONDecodeError:
            return False
        if isinstance(payload, dict) and "L1" in payload:
            return True
    return False


def looks_like_charger_info(value: Any) -> bool:
    if isinstance(value, dict):
        keys = {str(key).lower() for key in value}
        if {"model", "manufacturer"}.intersection(keys):
            return True
    if isinstance(value, str):
        try:
            payload = json.loads(value)
        except json.JSONDecodeError:
            return False
        if isinstance(payload, dict):
            keys = {str(key).lower() for key in payload}
            return bool({"model", "manufacturer"}.intersection(keys))
    return False


def looks_like_current_target(value: Any) -> bool:
    parsed = coerce_optional_int(value)
    if parsed is None:
        return False
    return 6 <= parsed <= 32


def looks_like_state_debug(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    normalized = value.strip().upper()
    if normalized in {"STANDBY", "WORKING", "DONE", "FAULT"}:
        return True
    # Feyree's DP 101 vocabulary, misspellings included (#98).
    from .charger_metrics import FEYREE_STATUS_MAP

    return normalized.lower() in FEYREE_STATUS_MAP
