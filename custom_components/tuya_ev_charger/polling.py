"""How often to poll, and when not to poll at all.

A Tuya charger accepts exactly one local connection. Polling it every 30 s
whether it is regulating a charge or asleep in an empty garage spends that slot
for nothing and fights the Smart Life app for it.

The interval is therefore matched to what is happening: fast while a charge is
being regulated, where the reaction time is the feature; slow when a cable is
merely plugged in; slower still when the charger is asleep and nothing can change
without a person being present.

Pure: a state in, seconds out.
"""

from __future__ import annotations

# Multipliers on the user's configured interval rather than absolute seconds, so
# somebody who deliberately set 5 s or 120 s keeps their intent and only gets the
# relative shape.
CHARGING_FACTOR = 0.34
PLUGGED_IN_FACTOR = 1.0
IDLE_FACTOR = 2.0
ASLEEP_FACTOR = 4.0

# Bounds, whatever the factors work out to. The floor protects the single
# connection; the ceiling keeps a charger from looking frozen for minutes.
MIN_INTERVAL_S = 5
MAX_INTERVAL_S = 300

# Statuses where regulation needs to see changes quickly.
_ACTIVE_STATUSES = frozenset({"charging", "waiting"})
# Statuses meaning a car is present but nothing is moving.
_PRESENT_STATUSES = frozenset({"plugged_in", "paused", "charged"})


# A charger that does not answer is asked again at a calmer pace than one that is
# charging: each attempt costs a connection timeout, and an error in the log.
# Fast at first, because a power cut or a reboot is over within a minute or two.
OFFLINE_FAST_POLLS = 5
OFFLINE_FAST_MIN_S = 30
OFFLINE_SLOW_POLLS = 20
OFFLINE_SLOW_S = 60
OFFLINE_SLOWEST_S = 120


def offline_interval_s(*, base_interval_s: int, consecutive_failures: int) -> int:
    """Seconds to wait before asking a charger that has stopped answering again.

    The configured interval for the first few failures (never below 30 s), then
    every minute, then every two. The ``reconnect`` action and the DHCP wake-up
    skip this wait when something knows the charger is back.
    """
    if consecutive_failures <= OFFLINE_FAST_POLLS:
        return max(OFFLINE_FAST_MIN_S, min(MAX_INTERVAL_S, base_interval_s))
    if consecutive_failures <= OFFLINE_SLOW_POLLS:
        return max(OFFLINE_SLOW_S, base_interval_s)
    return max(OFFLINE_SLOWEST_S, base_interval_s)


def poll_interval_s(
    *,
    base_interval_s: int,
    status: str | None,
    regulating: bool,
) -> int:
    """Seconds to wait before the next poll.

    ``regulating`` wins over the status: while surplus or a protection limit is
    actively driving the charger, the loop needs fresh readings even if the
    charger has not yet reported that it is charging.
    """
    if regulating or (status in _ACTIVE_STATUSES):
        factor = CHARGING_FACTOR
    elif status in _PRESENT_STATUSES:
        factor = PLUGGED_IN_FACTOR
    elif status == "sleep":
        factor = ASLEEP_FACTOR
    else:
        # Includes `idle`, `fault` and an unknown status: nothing to regulate,
        # but not so dormant that a long wait is warranted.
        factor = IDLE_FACTOR

    return max(MIN_INTERVAL_S, min(MAX_INTERVAL_S, round(base_interval_s * factor)))
