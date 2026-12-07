"""A session record for AFYEEV chargers, which report their energy late (#110).

The session energy (DP 25) and the lifetime energy (DP 1) only move when a session
ends: while charging, DP 25 still holds the previous session's figure. Reading it as
it comes would show a stale session and, at the end, a jump that the session meter
would price wrongly. So the session is rebuilt here:

- a session opens at the first poll that sees the charger charging, and the lifetime
  energy at that moment is the baseline, so its energy is the lifetime counter's
  increase since then. That also covers a stop and a restart inside one session,
  whether or not DP 25 accumulates across them;
- while it is open the energy is what the counter has recorded so far, which stays
  at zero until the first stop;
- it closes when the car is unplugged (``idle``) or ended its own charge
  (``charged``); a stop written through DP 18 reads as paused and keeps it open;
- the closed session is then repeated on every poll as the last session, so the
  history, which decides itself whether it has seen it, logs it once.

A run that starts in the middle of a charge opens the session late: the energy
drawn before the restart is not counted.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from .charger_metrics import EVMetrics, afyeev_total_energy_kwh

# A longer gap between two polls is a stall or a restart, not charging time.
_MAX_POLL_GAP_S = 300.0


class AfyeevSessionTracker:
    def __init__(self) -> None:
        self._open = False
        self._baseline_kwh: float | None = None
        self._charging_s = 0.0
        self._last_poll: float | None = None
        self._was_charging = False
        self._record: tuple[float, int] | None = None

    def apply(self, metrics: EVMetrics, dps: dict[str, Any], now: float) -> EVMetrics:
        charging = metrics.status == "charging"
        if self._open and self._was_charging and self._last_poll is not None:
            gap = now - self._last_poll
            if 0 < gap <= _MAX_POLL_GAP_S:
                self._charging_s += gap
        self._last_poll = now
        self._was_charging = charging

        total = afyeev_total_energy_kwh(dps)
        if charging and not self._open:
            self._open = True
            self._baseline_kwh = total
            self._charging_s = 0.0
            self._record = None

        if self._open and metrics.status in ("idle", "charged"):
            final = self._energy_since_open(total, metrics.session_energy_kwh, closing=True)
            self._open = False
            self._record = (
                (final, int(self._charging_s)) if final is not None and final > 0 else None
            )
        elif self._open:
            return replace(
                metrics,
                session_energy_kwh=self._energy_since_open(
                    total, metrics.session_energy_kwh, closing=False
                ),
                session_duration_s=int(self._charging_s),
            )

        if self._record is not None:
            energy_kwh, duration_s = self._record
            return replace(
                metrics,
                session_energy_kwh=energy_kwh,
                session_duration_s=duration_s,
                last_session_energy_kwh=energy_kwh,
                last_session_duration_s=duration_s,
            )
        return metrics

    def _energy_since_open(
        self, total: float | None, counter: float | None, *, closing: bool
    ) -> float | None:
        if total is not None and self._baseline_kwh is not None and total >= self._baseline_kwh:
            return round(total - self._baseline_kwh, 2)
        # No lifetime counter, or it went backwards: at the end DP 25 holds the
        # session's energy; before that it holds the previous session's.
        return counter if closing else None
