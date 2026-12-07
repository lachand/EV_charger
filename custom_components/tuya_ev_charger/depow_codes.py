"""The operating-state and protection codes of the depow firmwares.

DEPOW's own Home Assistant file (shared in discussion #113, Chinese comments
translated by a user) lists the codes carried by DP 101, and the alarm on DP 104 uses
the same numbers (`{"t": "...", "v": 400}`):

    101 sleep           200 plugged in        201 charge finished
    202 charge scheduled  204 charge paused   300 charging
    400 overcurrent protection        401 overvoltage      402 undervoltage
    403 over-temperature              500 self-test failed 501 leakage current
    502 relay fault                   503 leakage self-test failed
    504 control pilot fault           507 earth fault

Two uses, both pure and both limited to what that table says:

- a fallback status when DP 109 (the state string) is absent from a read, which some
  firmwares do until the charger reports it (a user's 1.9.22 read had DP 101 and no
  DP 109, so the status read `unknown`);
- a readable reason for an alarm code.

Written from one vendor table: an unknown code is left alone, never guessed.
"""

from __future__ import annotations

import json
from typing import Any

# DP 101 -> the DP 109 word with the same meaning, so every consumer that already
# reasons about DP 109 (status, charging detection, poll pacing) works unchanged.
_STATE_FROM_CODE: dict[int, str] = {
    101: "SLEEP",
    200: "IDLEINS",
    201: "STOP",
    202: "WAIT",
    204: "PAUSE",
    300: "WORKING",
}

# Protection codes, as stable snake_case keys (an automation can match on them).
PROTECTION_REASONS: dict[int, str] = {
    400: "overcurrent_protection",
    401: "overvoltage_protection",
    402: "undervoltage_protection",
    403: "over_temperature_protection",
    500: "self_test_failed",
    501: "leakage_current_protection",
    502: "relay_fault",
    503: "leakage_self_test_failed",
    504: "control_pilot_fault",
    507: "earth_fault",
}


def state_from_work_code(code: int | None) -> str | None:
    """The DP 109 word for a DP 101 code, or None when the code is not in the table."""
    if code is None:
        return None
    if code in PROTECTION_REASONS:
        return "ERRORPAUSE"
    return _STATE_FROM_CODE.get(code)


def protection_alarm(code: int | None) -> str | None:
    """An alarm text for a DP 101 protection code, in the shape DP 104 uses.

    DEPOW's file carries the protection codes (400 to 507) on DP 101 and lists no other
    alarm DP, so a charger that reports a protection only there still gets an alarm.
    None for any other code, so a normal state never reads as an alarm.
    """
    if code is None or code not in PROTECTION_REASONS:
        return None
    return json.dumps({"v": code}, separators=(",", ":"))


def alarm_code(alarm: str | None) -> int | None:
    """The numeric code inside a DP 104 alarm (`{"t": "...", "v": 400}`), if any."""
    if not alarm:
        return None
    value: Any = alarm
    try:
        parsed = json.loads(alarm)
    except (TypeError, ValueError):
        parsed = None
    if isinstance(parsed, dict):
        value = parsed.get("v")
    elif isinstance(parsed, int) and not isinstance(parsed, bool):
        value = parsed
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def alarm_reason(code: int | None) -> str | None:
    """The reason key for an alarm code, or None for a code the table does not list."""
    return PROTECTION_REASONS.get(code) if code is not None else None
