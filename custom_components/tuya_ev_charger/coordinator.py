from __future__ import annotations

import logging
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .charge_curve import learned_power_kw
from .charge_planner import parse_windows
from .charger_metrics import EVMetrics
from .cloud import TuyaCloudError, async_fetch_local_key
from .const import (
    CHARGER_PROFILE_AFYEEV_V1,
    CHARGER_PROFILE_QCCDZ_V1,
    CONF_CHARGER_PROFILE,
    CONF_CLOUD_API_KEY,
    CONF_CLOUD_API_SECRET,
    CONF_CLOUD_REGION,
    CONF_DEVICE_ID,
    CONF_ESTIMATE_POWER_FROM_SETPOINT,
    CONF_INSTALLATION_PHASES,
    CONF_OFF_PEAK_PRICE,
    CONF_OFF_PEAK_WINDOWS,
    CONF_PEAK_PRICE,
    CONF_PRICE_SENSOR_ENTITY_ID,
    CONF_SELF_CONSUMPTION_PRICE,
    CONF_SELF_CONSUMPTION_SPLIT,
    DEFAULT_CHARGER_PROFILE,
    DEFAULT_CLOUD_REGION,
    DEFAULT_ESTIMATE_POWER_FROM_SETPOINT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    FAULT_DIAGNOSIS_COOLDOWN_SECONDS,
    FROZEN_READINGS_AFTER_S,
    LOCAL_KEY_REFRESH_COOLDOWN_SECONDS,
    REDISCOVERY_COOLDOWN_SECONDS,
    REDISCOVERY_SCAN_SECONDS,
    UNDECRYPTABLE_FAILURES_BEFORE_REAUTH,
    UNDECRYPTABLE_GRACE_SECONDS,
    ConnectionFault,
)
from .discovery import async_scan_devices_by_id
from .estimated_power import with_estimated_power
from .option_values import option_bool, option_float, option_text
from .polling import offline_interval_s, poll_interval_s
from .profile_assistant import match_builtin_profile
from .repairs import (
    ISSUE_CONNECTION_REFUSED,
    ISSUE_PROFILE_MISMATCH,
    ISSUE_PROFILE_SUGGESTED,
    async_clear,
    async_raise,
    async_sync_session_anomalies,
)
from .session_anomaly import detect_anomalies, typical_energy_kwh
from .session_costing import SessionMeter, session_cost, split_session
from .session_history import SessionRecord
from .surplus_metrics import ev_power_w, is_charging
from .tuya_ev_charger import TuyaEVChargerClient

# A car is on the cable: the session being watched has not ended yet.
_PLUGGED_STATUSES = frozenset({"plugged_in", "charging", "waiting", "paused", "charged"})

LOGGER = logging.getLogger(__name__)

# The run of undecryptable replies in progress, per config entry: (failed polls,
# loop time of the first one, whether the client was already rebuilt). Kept outside
# the coordinator because a failing first refresh gets a new coordinator each retry.
_UNDECRYPTABLE_RUNS: dict[str, tuple[int, float, bool]] = {}

# Consecutive answered polls with no mapped data point before the profile is
# reported as the likely culprit (#115, #110): a few minutes at the default pace.
PROFILE_MISMATCH_POLLS = 6


def _looks_like_gwid(device_id: str) -> bool:
    """True when the stored device_id is a real Tuya gwId, not a legacy IP.

    Old buggy scans stored the IP in the device_id field; those have dots and are
    short. A genuine gwId is a long dotless token (e.g. bf23dbbd3d2eb2c804aswb).
    """
    return len(device_id) >= 12 and "." not in device_id


# Below this, a gap between the charger's session energy and the meter's is
# rounding, not energy the meter missed.
_UNSAMPLED_TOLERANCE_KWH = 0.05


def _charging_seconds(live_s: int | None, recorded_s: int) -> int | None:
    """The time the finished session spent charging, or None when not known.

    DP 105's duration can run from plug-in to unplug (#59), whereas DP 102's counts
    only the charging, and it still holds that value right after the session ends.
    Never more than the recorded duration: if the counter was already reset for a
    new session, a smaller number would be a different session's.
    """
    if not live_s or live_s <= 0:
        return None
    return int(min(live_s, recorded_s))


class TuyaEVChargerDataUpdateCoordinator(DataUpdateCoordinator[EVMetrics]):
    def __init__(
        self,
        hass: HomeAssistant,
        client: TuyaEVChargerClient,
        entry: ConfigEntry,
        update_interval: timedelta = DEFAULT_SCAN_INTERVAL,
    ) -> None:
        super().__init__(
            hass=hass,
            logger=LOGGER,
            name=DOMAIN,
            update_interval=update_interval,
        )
        self.client = client
        self.entry = entry
        self.last_discovery: dict[str, Any] | None = None
        self.new_local_key: str | None = None
        # Set by async_setup_entry once storage has been loaded.
        self.vehicle_tracker: Any = None
        self.session_history: Any = None
        self.vehicle_curves: Any = None
        # Set by async_setup_entry once constructed; its sensor reader gives the
        # grid, battery, tariff and price readings the session meter samples.
        self.solar_surplus_controller: Any = None
        # The running session, priced as it flows (see `_async_meter_session`).
        # Restored and saved by async_setup_entry through `session_meter_store`.
        self.session_meter = SessionMeter()
        self.session_meter_store: Any = None
        # The charger's stored last session is only logged from the *second*
        # sighting onward: see _async_log_completed_session.
        self._session_log_primed = False
        self._last_rediscovery_at: float = 0.0
        self._last_key_refresh_at: float = 0.0
        # Diagnosing a failure costs a TCP connect and possibly a full read, so
        # the verdict is cached: a charger that stays broken must not be probed
        # on every single poll.
        self._last_fault: ConnectionFault | None = None
        self._last_fault_at: float = 0.0
        # Loop time of the first poll of the current unbroken run of undecryptable
        # replies; None while the replies are readable. See _async_fail_poll.
        self._undecryptable_since: float | None = None
        # Whether the client was rebuilt during the current run of undecryptable
        # replies: it is tried once, after the grace period, before the reauth.
        self._reconnect_tried = False
        # Connection health. Kept here rather than derived from entity history
        # because the interesting events (a relocation, a key refresh) happen
        # between polls and leave no trace in the entity state.
        self._polls_ok = 0
        self._polls_failed = 0
        self._consecutive_failures = 0
        self._restore_undecryptable_run()
        self._last_success_at: datetime | None = None
        self._last_failure_at: datetime | None = None
        self._relocations = 0
        self._key_refreshes = 0
        self._relocating: Any = None
        # Polling cadence. The charger has a single local connection, so it is
        # matched to what is happening rather than fixed: see polling.py.
        self._base_interval_s = int(update_interval.total_seconds())
        # Set while the local connection is deliberately handed to another client
        # (the Smart Life app); see async_release_connection.
        self._release_until: float | None = None
        self.regulating = False
        # Answered polls in a row that decoded to nothing: the charger talks but
        # the selected profile maps none of what it says.
        self._unmapped_polls = 0
        self._profile_mismatch_raised = False
        self._profile_fix_checked = False
        # When the live readings last changed. A module that serves cached values
        # answers every poll with the same numbers (#35, #118): this says so.
        self._readings_fingerprint: tuple[Any, ...] | None = None
        self._readings_changed_at: float | None = None

    async def _async_update_data(self) -> EVMetrics:
        if self._release_until is not None:
            released = await self._async_handle_release()
            if released is not None:
                return released

        metrics = await self._async_fetch_metrics()
        if metrics is not None:
            self._async_note_success()
            await self._async_on_metrics(metrics)
            self._async_retune_interval(metrics)
            return metrics

        # Communication failed: after a power cycle the charger's DHCP IP may
        # have changed. Relocate it (scan + live read) and retry once before failing.
        if await self._async_try_rediscover_host():
            metrics = await self._async_fetch_metrics()
            if metrics is not None:
                self._async_note_success()
                await self._async_on_metrics(metrics)
                self._async_retune_interval(metrics)
                return metrics

        # Still failing while the control port answers: the payload does not
        # decrypt, which means the local_key was rotated by a re-pairing.
        if await self._async_try_refresh_local_key():
            metrics = await self._async_fetch_metrics()
            if metrics is not None:
                self._async_note_success()
                await self._async_on_metrics(metrics)
                self._async_retune_interval(metrics)
                return metrics

        self._polls_failed += 1
        self._consecutive_failures += 1
        self._last_failure_at = dt_util.now()
        self._async_slow_down_polling()

        message = await self._async_failure_message()
        if self._last_fault == ConnectionFault.UNDECRYPTABLE:
            now = self.hass.loop.time()
            if self._undecryptable_since is None:
                self._undecryptable_since = now
            if (
                self._consecutive_failures >= UNDECRYPTABLE_FAILURES_BEFORE_REAUTH
                and now - self._undecryptable_since >= UNDECRYPTABLE_GRACE_SECONDS
            ):
                # The charger answers but nothing decrypts, and has for several
                # polls and minutes in a row: the local_key was rotated by a
                # re-pairing. ConfigEntryAuthFailed is what puts a "Reconfigure"
                # banner in front of the user, but it also stops Home Assistant
                # polling until they act, so it is the last resort. A short run
                # of undecryptable polls is a transient handshake glitch (#34) or
                # another client briefly holding the connection (#52) and only
                # gets an UpdateFailed, so the next poll can recover on its own.
                #
                # Before giving up, rebuild the client once: a reload cleared this
                # state without touching the key (#52), so the stuck part is on our
                # side of the session, not in the key.
                metrics = await self._async_reconnect_and_fetch()
                if metrics is not None:
                    return metrics
                raise ConfigEntryAuthFailed(message)
        else:
            self._undecryptable_since = None
            self._reconnect_tried = False
        self._remember_undecryptable_run()
        raise UpdateFailed(message)

    async def _async_reconnect_and_fetch(self) -> EVMetrics | None:
        """Rebuild the client and read once, at most once per undecryptable run."""
        if self._reconnect_tried:
            return None
        self._reconnect_tried = True
        LOGGER.warning(
            "Charger at %s has been unreadable for %s s: rebuilding the connection once "
            "before asking for the local key.",
            self.client.host,
            round(self.hass.loop.time() - (self._undecryptable_since or 0)),
        )
        await self.client.async_connect()
        metrics = await self._async_fetch_metrics()
        if metrics is None:
            return None
        self._async_note_success()
        await self._async_on_metrics(metrics)
        self._async_retune_interval(metrics)
        return metrics

    async def _async_failure_message(self) -> str:
        """Explain *why* the poll failed, and raise a repair issue when useful."""
        host = self.client.host
        entry_id = self.entry.entry_id
        fault = await self._async_classify_fault_throttled()
        if fault is None:
            return f"Charger unreachable at {host} (no telemetry received)."

        if fault == ConnectionFault.REFUSED:
            async_raise(
                self.hass,
                entry_id,
                ISSUE_CONNECTION_REFUSED,
                translation_placeholders={"host": host},
            )
            return (
                f"Charger at {host} refused the connection. These chargers accept "
                "a single local connection at a time — check that the Smart Life "
                "app or another Tuya integration is not holding it."
            )

        async_clear(self.hass, entry_id, ISSUE_CONNECTION_REFUSED)

        if fault == ConnectionFault.UNDECRYPTABLE:
            return (
                f"Charger at {host} answers but its replies cannot be decrypted. "
                "Usually a rotated local_key (re-pair the charger to fix it), but "
                "a brief session-handshake glitch looks identical and clears on "
                "its own — give it a few minutes before assuming re-pairing is needed. "
                "If it does not, power-cycle the charger: its Wi-Fi module can get stuck."
            )
        return f"Charger unreachable at {host} (nothing answers at that address)."

    async def _async_classify_fault_throttled(self) -> ConnectionFault | None:
        """Diagnose the failure, at most once per cooldown.

        Classifying opens a TCP connection and, when the port answers, performs a
        full status read. A charger that stays broken would otherwise pay that
        cost on every poll, forever. Returns None when the diagnosis itself
        failed and no cached verdict is available.
        """
        now = self.hass.loop.time()
        if (
            self._last_fault is not None
            and now - self._last_fault_at < FAULT_DIAGNOSIS_COOLDOWN_SECONDS
        ):
            return self._last_fault

        try:
            fault = await self.client.async_classify_fault()
        except Exception as err:  # noqa: BLE001 - diagnosis is advisory and must not fail the poll
            LOGGER.debug("Fault diagnosis failed: %s", err)
            return self._last_fault

        self._last_fault = fault
        self._last_fault_at = now
        return fault

    def _async_slow_down_polling(self) -> None:
        """Ask a charger that does not answer less and less often (see `offline_interval_s`)."""
        wanted = timedelta(
            seconds=offline_interval_s(
                base_interval_s=self._base_interval_s,
                consecutive_failures=self._consecutive_failures,
            )
        )
        if wanted != self.update_interval:
            LOGGER.debug(
                "Poll interval %s -> %s (%d polls failed in a row)",
                self.update_interval,
                wanted,
                self._consecutive_failures,
            )
            self.update_interval = wanted

    def _async_retune_interval(self, metrics: EVMetrics) -> None:
        """Match the poll interval to what the charger is doing.

        Fast while a charge is being regulated, where reaction time *is* the
        feature; slower when a cable is merely plugged in; slower still when the
        charger is asleep, since nothing changes then without a person present.
        """
        wanted = timedelta(
            seconds=poll_interval_s(
                base_interval_s=self._base_interval_s,
                status=metrics.status,
                regulating=self.regulating,
            )
        )
        if wanted != self.update_interval:
            LOGGER.debug(
                "Poll interval %s -> %s (status=%s, regulating=%s)",
                self.update_interval,
                wanted,
                metrics.status,
                self.regulating,
            )
            self.update_interval = wanted

    async def async_release_connection(self, duration_s: int) -> None:
        """Hand the charger's single local slot to another client for a while.

        A Tuya charger accepts exactly one local connection, so using the Smart
        Life app meant disabling the whole integration. This closes the socket and
        stops polling for `duration_s`, then resumes on its own -- entities keep
        their last value rather than going unavailable, because the charger is not
        faulty, it is lent out.
        """
        self._release_until = self.hass.loop.time() + max(0, duration_s)
        await self.client.async_close()
        LOGGER.info("Released the local connection to %s for %ss", self.entry.title, duration_s)

    def async_resume_connection(self) -> None:
        """Take the local connection back before the release would expire.

        The release is set to expire now rather than cleared, so the next poll goes
        through the same reconnection path as a natural expiry. Nothing is read here:
        the poll that follows does it.
        """
        self._release_until = self.hass.loop.time()

    @property
    def connection_released(self) -> bool:
        if self._release_until is None:
            return False
        return self.hass.loop.time() < self._release_until

    async def _async_handle_release(self) -> EVMetrics | None:
        """Skip the poll while the connection is lent out.

        Returns the last known metrics so entities hold their values, or None once
        the release has expired so the caller polls normally again.
        """
        if self.connection_released:
            return self.data
        self._release_until = None
        # Closing the client for the loan left it without a Device, and a closed
        # client does not reopen by itself. Rebuilding it here rather than in
        # async_close (via _needs_reconnect) is deliberate: that would let any write
        # during the loan retake the slot from Smart Life, and unloading would
        # reopen a zombie socket. async_connect only builds the Device; tinytuya
        # connects on the first call, so this does no blocking I/O.
        await self.client.async_connect()
        LOGGER.info("Resuming polling of %s; the release expired", self.entry.title)
        return None

    @property
    def connection_health(self) -> dict[str, Any]:
        """Everything worth knowing about the local link, in one place.

        Surfaced both as a sensor and in diagnostics: the two things asked for by
        hand in every connection report are exactly the fault verdict and the
        result of the last discovery scan.
        """
        total = self._polls_ok + self._polls_failed
        return {
            "polls_ok": self._polls_ok,
            "polls_failed": self._polls_failed,
            "success_rate_pct": round(self._polls_ok * 100 / total, 1) if total else None,
            "consecutive_failures": self._consecutive_failures,
            "last_success_at": self._last_success_at.isoformat(timespec="seconds")
            if self._last_success_at
            else None,
            "last_failure_at": self._last_failure_at.isoformat(timespec="seconds")
            if self._last_failure_at
            else None,
            "last_fault": str(self._last_fault) if self._last_fault else None,
            # How long the replies have been unreadable: tells a transient clash
            # with another client from a rotated key in a bug report (#52).
            "undecryptable_for_s": round(self.hass.loop.time() - self._undecryptable_since)
            if self._undecryptable_since is not None
            else None,
            "host": self.client.host,
            "relocations": self._relocations,
            "key_refreshes": self._key_refreshes,
            "last_discovery": self.last_discovery,
            "poll_interval_s": int(self.update_interval.total_seconds())
            if self.update_interval
            else None,
            "connection_released": self.connection_released,
            # Seconds since voltage, temperature or session counters last moved. Long
            # while the charger is not charging is the module serving cached values.
            "readings_unchanged_for_s": round(self.hass.loop.time() - self._readings_changed_at)
            if self._readings_changed_at is not None
            else None,
            # True while a charge shows no new reading for FROZEN_READINGS_AFTER_S: the
            # module is serving a cache, and the power and current look unchanged.
            "readings_stale": self.readings_are_stale,
        }

    def readings_unchanged_for_s(self) -> float | None:
        """Seconds since the charger's readings last moved; None before the first poll."""
        if self._readings_changed_at is None:
            return None
        return self.hass.loop.time() - self._readings_changed_at

    @property
    def readings_are_stale(self) -> bool:
        """A charge is running and its readings have not moved for a while."""
        unchanged_s = self.readings_unchanged_for_s()
        return (
            unchanged_s is not None
            and unchanged_s >= FROZEN_READINGS_AFTER_S
            and self.data is not None
            and is_charging(self.data)
        )

    def _async_note_readings(self, metrics: EVMetrics) -> None:
        """Remember when the live readings last differed from the previous poll's."""
        phases = getattr(metrics, "phases", None) or {}
        fingerprint = (
            getattr(metrics, "temperature", None),
            getattr(metrics, "session_energy_kwh", None),
            getattr(metrics, "session_duration_s", None),
            tuple(
                (name, getattr(reading, "voltage", None), getattr(reading, "current", None))
                for name, reading in sorted(phases.items())
            ),
        )
        if fingerprint != self._readings_fingerprint:
            self._readings_fingerprint = fingerprint
            self._readings_changed_at = self.hass.loop.time()

    def _remember_undecryptable_run(self) -> None:
        """Keep the run of undecryptable replies across a failed setup.

        While the first refresh keeps failing, Home Assistant builds a brand-new
        coordinator on every retry, so counters held on the instance restart at
        one and the reauthentication threshold can never be reached: a charger
        whose key was rotated by a re-pairing would sit in "retrying" for ever
        instead of asking for the new key. Only a run in progress is kept.
        """
        if self._undecryptable_since is None:
            _UNDECRYPTABLE_RUNS.pop(self.entry.entry_id, None)
            return
        _UNDECRYPTABLE_RUNS[self.entry.entry_id] = (
            self._consecutive_failures,
            self._undecryptable_since,
            self._reconnect_tried,
        )

    def _restore_undecryptable_run(self) -> None:
        run = _UNDECRYPTABLE_RUNS.get(self.entry.entry_id)
        if run is not None:
            self._consecutive_failures, self._undecryptable_since, self._reconnect_tried = run

    def _async_note_success(self) -> None:
        """The charger answered: drop any stale diagnosis and repair issue."""
        self._polls_ok += 1
        self._consecutive_failures = 0
        self._undecryptable_since = None
        self._reconnect_tried = False
        _UNDECRYPTABLE_RUNS.pop(self.entry.entry_id, None)
        self._last_success_at = dt_util.now()
        if self._last_fault is not None:
            self._last_fault = None
            self._last_fault_at = 0.0
            async_clear(self.hass, self.entry.entry_id, ISSUE_CONNECTION_REFUSED)

    def _async_check_profile_match(self, metrics: EVMetrics) -> None:
        """Say so when the charger answers but the profile decodes nothing.

        A wrong profile fails silently: polling succeeds, every entity stays
        unknown and nothing is logged (#115, #110). No state, no phase and no
        voltage over several polls in a row is not a charger that is idle, it is
        a layout the profile does not know.
        """
        unmapped = (
            metrics.status is None and metrics.work_state_debug == "UNKNOWN" and not metrics.phases
        )
        if not unmapped:
            self._unmapped_polls = 0
            if self._profile_mismatch_raised:
                self._profile_mismatch_raised = False
                async_clear(self.hass, self.entry.entry_id, ISSUE_PROFILE_MISMATCH)
                if self._profile_fix_checked:
                    async_clear(self.hass, self.entry.entry_id, ISSUE_PROFILE_SUGGESTED)
                self._profile_fix_checked = False
            return
        self._unmapped_polls += 1
        if self._unmapped_polls < PROFILE_MISMATCH_POLLS or self._profile_mismatch_raised:
            return
        self._profile_mismatch_raised = True
        profile = self.client.dp_profile
        LOGGER.warning(
            "The charger answers but none of its data points match the '%s' profile. "
            "Run the profile_assistant action to see which profile fits, then select "
            "it in the integration's options.",
            profile,
        )
        async_raise(
            self.hass,
            self.entry.entry_id,
            ISSUE_PROFILE_MISMATCH,
            translation_placeholders={"profile": profile},
        )

    async def _async_offer_profile_fix(self) -> None:
        """Turn the mismatch notice into a one-click fix when a profile fits.

        Read once per notice, not on every poll: the raw read competes with the
        regular one for the charger's single connection.
        """
        self._profile_fix_checked = True
        try:
            dps = await self.client.async_get_raw_dps()
        except Exception:  # the notice already stands without a fix
            LOGGER.debug("Raw DP read for the profile fix failed.", exc_info=True)
            return
        suggested = match_builtin_profile(dps) if dps else None
        current = self.client.dp_profile
        if suggested is None or suggested == current:
            return
        async_clear(self.hass, self.entry.entry_id, ISSUE_PROFILE_MISMATCH)
        async_raise(
            self.hass,
            self.entry.entry_id,
            ISSUE_PROFILE_SUGGESTED,
            translation_placeholders={"profile": current, "suggested": suggested},
            is_fixable=True,
            data={"entry_id": self.entry.entry_id, "profile": suggested, "current": current},
        )

    async def _async_on_metrics(self, metrics: EVMetrics) -> None:
        """Bookkeeping that follows a successful poll.

        Both steps are best-effort: a failure here is an accounting problem, not
        a reason to report the charger as unreachable.
        """
        self._async_note_readings(metrics)
        self._async_check_profile_match(metrics)
        if self._profile_mismatch_raised and not self._profile_fix_checked:
            await self._async_offer_profile_fix()
        # Read before metering: a counter that dropped clears the meter, and the
        # restored meter is the only trace of a session cut by a restart (#106).
        resumed_mid_session = not self._session_log_primed and self.session_meter.energy_kwh > 0
        await self._async_track_vehicle_energy(metrics)
        closing_meter = self._meter_about_to_reset(metrics)
        self._async_meter_session(metrics)
        self._async_record_curve_sample(metrics)
        await self._async_log_completed_session(
            metrics, resumed_mid_session=resumed_mid_session, closing_meter=closing_meter
        )
        if self.vehicle_curves is not None:
            # Rate-limited inside; a charge samples every few seconds but the store
            # is written at most every few minutes.
            await self.vehicle_curves.async_flush(self.hass.loop.time())

    def _meter_about_to_reset(self, metrics: EVMetrics) -> SessionMeter | None:
        """A copy of the session meter, when this poll's counter will clear it.

        Some chargers (depow_v2) drop the live session counter to 0 in the very poll
        that publishes the finished session in DP 105. Metering that poll clears the
        meter, and the session would then be logged as unseen: split by the fixed
        windows and priced at the end-of-session rate (#160). The copy still holds
        what was sampled while the charge ran.
        """
        meter = self.session_meter
        counter = metrics.session_energy_kwh
        if (
            counter is None
            or meter.counter_kwh is None
            or counter >= meter.counter_kwh
            or meter.energy_kwh <= 0
        ):
            return None
        return replace(meter)

    async def _async_log_completed_session(
        self,
        metrics: EVMetrics,
        *,
        resumed_mid_session: bool = False,
        closing_meter: SessionMeter | None = None,
    ) -> None:
        """Append DP 105 to the session log when it describes a new session.

        DP 105 is re-read on every poll and only changes when a session ends, so
        the history decides for itself whether this is one it has already seen.
        ``resumed_mid_session`` says the restored session meter held energy: a
        session was running, unlogged, when Home Assistant stopped.
        ``closing_meter`` is the meter as it was before this poll cleared it, when
        the same poll both ended the session and reset the counter.
        """
        history = self.session_history
        if history is None:
            return
        duration_s = metrics.last_session_duration_s
        energy_kwh = metrics.last_session_energy_kwh
        try:
            if not self._session_log_primed:
                if duration_s is not None and energy_kwh is not None:
                    # First result of this run: the charger's stored session may
                    # predate it by weeks, and logging it would invent a session
                    # that just happened. Unless the meter was mid-session when
                    # the run began: that session ended while Home Assistant was
                    # down or reloading, and noting it would lose it (#106).
                    self._session_log_primed = True
                    if not resumed_mid_session:
                        if history.is_new_session(duration_s, energy_kwh):
                            await history.async_note_seen(duration_s, energy_kwh)
                        return
                else:
                    if self._results_only_at_unplug() and metrics.status in _PLUGGED_STATUSES:
                        # A qccdz result only exists once the car is unplugged, so
                        # a run that starts mid-charge would otherwise never prime
                        # and the session it is watching would be noted, not logged.
                        self._session_log_primed = True
                    return
            if (
                duration_s is None
                or energy_kwh is None
                or not history.is_new_session(duration_s, energy_kwh)
            ):
                return
            record = self._build_session_record(
                metrics, duration_s, energy_kwh, closing_meter=closing_meter
            )
            await history.async_record(record)
            self._async_fire_session_ended(record)
            self._async_check_session_anomalies()
        except Exception as err:  # noqa: BLE001 - session logging must not fail the poll
            LOGGER.debug("Session logging failed: %s", err)

    def _results_only_at_unplug(self) -> bool:
        """Whether the profile reports a session result only after unplugging.

        Depow firmwares repeat their last DP 105 on every poll, so a reading
        without one is incomplete and priming on it would let a late, old DP 105
        pass as new. The qccdz clock fills the result only at unplug.
        """
        profile: str = self.entry.options.get(
            CONF_CHARGER_PROFILE,
            self.entry.data.get(CONF_CHARGER_PROFILE, DEFAULT_CHARGER_PROFILE),
        )
        return profile in (CHARGER_PROFILE_QCCDZ_V1, CHARGER_PROFILE_AFYEEV_V1)

    def _async_fire_session_ended(self, record: SessionRecord) -> None:
        """Announce a logged session, with its result, for automations.

        The device triggers say *that* a charge ended; this says what it was
        (energy, cost, tariff and origin split, vehicle), which is what a
        morning "the car took 15 kWh for 2.13 EUR" notification needs.
        """
        self.hass.bus.async_fire(
            f"{DOMAIN}_session_ended",
            {"entry_id": self.entry.entry_id, "entry_title": self.entry.title, **asdict(record)},
        )

    def _async_check_session_anomalies(self) -> None:
        """Surface a degrading charge as a repair notice, after a new session.

        Best-effort: an accounting glitch here must not disturb the poll loop.
        """
        history = self.session_history
        if history is None:
            return
        try:
            tracker = self.vehicle_tracker
            vehicle = tracker.active_vehicle if tracker is not None else None
            sessions = history.sessions
            anomalies = detect_anomalies(
                sessions,
                established_best_kw=learned_power_kw(sessions, vehicle=vehicle),
                typical_energy_kwh=typical_energy_kwh(sessions),
            )
            async_sync_session_anomalies(
                self.hass, self.entry.entry_id, [a.value for a in anomalies]
            )
        except Exception as err:  # pragma: no cover - never break the poll loop  # noqa: BLE001
            LOGGER.debug("Session anomaly check failed: %s", err)

    def _build_session_record(
        self,
        metrics: EVMetrics,
        duration_s: int,
        energy_kwh: float,
        *,
        closing_meter: SessionMeter | None = None,
    ) -> SessionRecord:
        ended_at = dt_util.now()
        # The live meter was already cleared (and may have started the next
        # session) when the poll that ended this one reset the counter.
        meter = closing_meter if closing_meter is not None else self.session_meter
        if meter.energy_kwh <= 0:
            # A session the meter never saw (Home Assistant down throughout, or
            # the first one after installing): reconstruct it as before.
            self._reconstruct_into_meter(ended_at, duration_s, energy_kwh)
        elif energy_kwh - meter.energy_kwh >= _UNSAMPLED_TOLERANCE_KWH:
            off_peak, grid_price = self._tariff_now()
            meter.add_unsampled(
                energy_kwh - meter.energy_kwh, off_peak=off_peak, grid_price=grid_price
            )
        tracker = self.vehicle_tracker
        record = SessionRecord(
            ended_at=ended_at.isoformat(timespec="seconds"),
            duration_s=int(duration_s),
            charging_s=_charging_seconds(metrics.session_duration_s, duration_s),
            energy_kwh=float(energy_kwh),
            off_peak_kwh=round(meter.off_peak_kwh, 3),
            peak_kwh=round(meter.peak_kwh, 3),
            solar_kwh=round(meter.solar_kwh, 3),
            battery_kwh=round(meter.battery_kwh, 3),
            cost=round(meter.cost, 4) if self.cost_tracking_enabled else None,
            vehicle=tracker.active_vehicle if tracker is not None else None,
            estimated=meter.estimated,
        )
        if closing_meter is None:
            meter.clear()
        self._async_save_session_meter()
        return record

    def _reconstruct_into_meter(
        self, ended_at: datetime, duration_s: int, energy_kwh: float
    ) -> None:
        """Fill the meter from the configured windows, the pre-meter estimate."""
        options = self.entry.options
        meter = self.session_meter
        split = split_session(
            ended_at=ended_at,
            duration_s=duration_s,
            off_peak_windows=parse_windows(option_text(options, CONF_OFF_PEAK_WINDOWS, "")),
        )
        meter.off_peak_kwh = energy_kwh * split.off_peak_fraction
        meter.peak_kwh = energy_kwh - meter.off_peak_kwh
        meter.estimated = True
        if option_text(options, CONF_PRICE_SENSOR_ENTITY_ID, ""):
            price = self._reader_call("read_price_now")
            meter.cost = 0.0 if price is None else energy_kwh * price
        else:
            meter.cost = (
                session_cost(
                    energy_kwh=energy_kwh,
                    split=split,
                    off_peak_price=option_float(options, CONF_OFF_PEAK_PRICE),
                    peak_price=option_float(options, CONF_PEAK_PRICE),
                )
                or 0.0
            )

    @property
    def cost_tracking_enabled(self) -> bool:
        """A price sensor, or at least one non-zero fixed price, is configured.

        Without one the cost stays unknown rather than 0: a sensor showing 0 for
        every session reads as a working meter reporting free electricity.
        """
        options = self.entry.options
        return bool(option_text(options, CONF_PRICE_SENSOR_ENTITY_ID, "")) or any(
            option_float(options, key) != 0 for key in (CONF_OFF_PEAK_PRICE, CONF_PEAK_PRICE)
        )

    def _reader_call(self, name: str) -> Any:
        """One reading from the controller's sensor reader, None without one."""
        controller = self.solar_surplus_controller
        reader = getattr(controller, "inputs", None) if controller is not None else None
        if reader is None:
            return None
        try:
            return getattr(reader, name)()
        except Exception as err:  # noqa: BLE001 - a bad reading must not fail the poll
            LOGGER.debug("Reading %s for the session meter failed: %s", name, err)
            return None

    def _tariff_now(self) -> tuple[bool | None, float | None]:
        """Whether it is off-peak, and the grid price per kWh, right now."""
        options = self.entry.options
        off_peak = self._reader_call("resolve_off_peak_now")
        if option_text(options, CONF_PRICE_SENSOR_ENTITY_ID, ""):
            return off_peak, self._reader_call("read_price_now")
        key = CONF_OFF_PEAK_PRICE if off_peak else CONF_PEAK_PRICE
        return off_peak, option_float(options, key)

    def _async_meter_session(self, metrics: EVMetrics) -> None:
        """Price the energy drawn since the last poll, at the rate in force now."""
        off_peak, grid_price = self._tariff_now()
        # Without the opt-in split, everything counts as grid.
        split = option_bool(self.entry.options, CONF_SELF_CONSUMPTION_SPLIT, False)
        try:
            changed = self.session_meter.add(
                metrics.session_energy_kwh,
                ev_power_w=ev_power_w(metrics),
                grid_power_w=self._reader_call("read_grid_power_w") if split else None,
                battery_discharge_w=(
                    self._reader_call("read_battery_net_discharge_w") if split else None
                ),
                off_peak=off_peak,
                grid_price=grid_price,
                local_price=option_float(self.entry.options, CONF_SELF_CONSUMPTION_PRICE),
            )
        except Exception as err:  # noqa: BLE001 - metering must not fail the poll
            LOGGER.debug("Session metering failed: %s", err)
            return
        if changed:
            self._async_save_session_meter()

    def _async_record_curve_sample(self, metrics: EVMetrics) -> None:
        """Feed this poll's (delivered energy, power) reading into the car's curve.

        Taken from the charger's own session counter, so it learns every charge
        however it was started -- the surplus controller, the switch, the charger's
        button or schedule. It used to hang off the controller's session, which
        only exists when the controller itself starts the charge. Profiles that
        report no live session energy simply learn nothing.
        """
        curves = self.vehicle_curves
        energy_kwh = metrics.session_energy_kwh
        if curves is None or energy_kwh is None:
            return
        tracker = self.vehicle_tracker
        vehicle = tracker.active_vehicle if tracker is not None else None
        try:
            curves.record(vehicle, energy_kwh, ev_power_w(metrics) / 1000.0)
        except Exception as err:  # noqa: BLE001 - learning a curve must not fail the poll
            LOGGER.debug("Could not record a charge-curve sample: %s", err)

    def _async_save_session_meter(self) -> None:
        # A charge changes the meter on every poll; batch the writes.
        if self.session_meter_store is not None:
            self.session_meter_store.async_delay_save(self.session_meter.to_stored, 30)

    async def _async_track_vehicle_energy(self, metrics: EVMetrics) -> None:
        """Route charged energy into the active vehicle's total.

        Driven by the per-session counter, which resets to zero at the start of
        each session; the tracker re-baselines on a decrease, so each session's
        increments land on whichever vehicle is selected.
        """
        tracker = self.vehicle_tracker
        if tracker is None:
            return
        try:
            await tracker.async_process_counter(metrics.session_energy_kwh)
        except Exception as err:  # noqa: BLE001 - vehicle tracking must not fail the poll
            LOGGER.debug("Vehicle energy tracking failed: %s", err)

    async def _async_fetch_metrics(self) -> EVMetrics | None:
        try:
            metrics = await self.client.async_get_metrics()
        except Exception as err:  # noqa: BLE001 - tinytuya can raise anything; a failed poll is handled by the caller
            LOGGER.debug("Charger poll failed: %s", err)
            return None
        if metrics is None or not option_bool(
            self.entry.options,
            CONF_ESTIMATE_POWER_FROM_SETPOINT,
            DEFAULT_ESTIMATE_POWER_FROM_SETPOINT,
        ):
            return metrics
        phases = 3 if str(self.entry.options.get(CONF_INSTALLATION_PHASES, "1")) == "3" else 1
        return with_estimated_power(
            metrics, enabled=True, profile=self.client.dp_profile, phases=phases
        )

    async def _async_try_rediscover_host(self) -> bool:
        """Relocate the charger when its IP changed.

        Listens for our charger's own broadcast (``wantids``) and trusts the IP
        it advertises for our device_id — the definitive identity. This ignores
        any unrelated Tuya device on the LAN. Only the in-memory client host is
        updated (immediate recovery, no config-entry reload); the new IP is
        persisted lazily on the next setup. Throttled so an offline charger does
        not scan on every poll.
        """
        now = self.hass.loop.time()
        if now - self._last_rediscovery_at < REDISCOVERY_COOLDOWN_SECONDS:
            return False
        self._last_rediscovery_at = now

        if self.data is not None:
            # Routine poll: listening for a broadcast takes seconds, and blocking
            # the update loop for that long stalls every entity. Relocate in the
            # background and let the next poll use the result.
            self._schedule_relocation()
            return False

        # First refresh: setup rebuilds the client from the stored host on every
        # retry, so an in-memory fix from a background task would be thrown away.
        # This one has to resolve inline.
        return await self._async_relocate()

    def _schedule_relocation(self) -> None:
        """Run one relocation in the background, never two at once."""
        if self._relocating is not None and not self._relocating.done():
            return

        async def _run() -> None:
            try:
                if await self._async_relocate():
                    # The host changed; pull fresh data straight away rather than
                    # waiting out the poll interval.
                    await self.async_request_refresh()
            except Exception as err:  # noqa: BLE001 - best-effort background relocation
                LOGGER.debug("Background relocation failed: %s", err)

        self._relocating = self.entry.async_create_background_task(
            self.hass, _run(), name=f"{DOMAIN}_relocate"
        )

    async def _async_relocate(self) -> bool:
        """Scan for our charger and adopt its advertised address."""
        device_id = str(self.entry.data.get(CONF_DEVICE_ID, "")).strip()
        current_host = self.client.host

        # Target our charger specifically so a neighbour's device broadcasting
        # first does not end the scan before ours is heard.
        wantids = [device_id] if _looks_like_gwid(device_id) else None
        candidates = await async_scan_devices_by_id(
            self.hass, scantime=REDISCOVERY_SCAN_SECONDS, wantids=wantids
        )
        if not candidates:
            LOGGER.debug("Re-discovery scan found no Tuya devices on the network.")
            return False

        # Strong path: our device_id is broadcasting -> trust the advertised IP.
        mine = candidates.get(device_id) if device_id else None
        if mine and mine.get("ip"):
            new_host = str(mine["ip"]).strip()
            if new_host and new_host != current_host:
                LOGGER.info(
                    "Charger %s found at %s (was %s) via broadcast; updating host.",
                    device_id,
                    new_host,
                    current_host,
                )
                self.last_discovery = mine
                await self.client.async_update_host(new_host)
                self._relocations += 1
                return True
            LOGGER.debug(
                "Charger %s still advertises %s; connection issue is not an IP change.",
                device_id,
                current_host,
            )
            return False

        # Our device_id is a proper gwId but was not heard: the charger is
        # offline or slow to broadcast. Do NOT probe unrelated devices with our
        # credentials — just fail this cycle and let the next poll retry.
        if _looks_like_gwid(device_id):
            LOGGER.debug(
                "Charger %s not heard on the network this cycle; will retry.",
                device_id,
            )
            return False

        # Legacy fallback only: the stored device_id is not a gwId (an old buggy
        # scan saved the IP there). Identify our charger by a live read.
        for host in self._other_candidate_hosts(candidates, current_host):
            if not await self.client.async_probe_host(host):
                continue
            LOGGER.info(
                "Charger confirmed at %s (was %s) via live telemetry read.",
                host,
                current_host,
            )
            self.last_discovery = self._discovery_for_host(candidates, host)
            await self.client.async_update_host(host)
            self._relocations += 1
            return True

        LOGGER.debug(
            "Re-discovery found %d device(s) but none matched our stored id/key.",
            len(candidates),
        )
        return False

    async def _async_try_refresh_local_key(self) -> bool:
        """Re-download the local_key from the Tuya Cloud after a re-pairing.

        Only attempted when the charger's control port *does* answer: a reachable
        port with unreadable payloads points at a rotated key rather than a
        network problem. Requires cloud credentials to have been configured;
        without them this is a no-op. Heavily throttled (cloud API quotas).
        """
        data = self.entry.data
        api_key = str(data.get(CONF_CLOUD_API_KEY, "")).strip()
        api_secret = str(data.get(CONF_CLOUD_API_SECRET, "")).strip()
        device_id = str(data.get(CONF_DEVICE_ID, "")).strip()
        if not (api_key and api_secret and device_id):
            return False

        now = self.hass.loop.time()
        if now - self._last_key_refresh_at < LOCAL_KEY_REFRESH_COOLDOWN_SECONDS:
            return False

        if not await self.client.async_tcp_reachable():
            # Port is down: this is a connectivity problem, not a key problem.
            return False
        self._last_key_refresh_at = now

        region = (
            str(data.get(CONF_CLOUD_REGION, DEFAULT_CLOUD_REGION)).strip() or DEFAULT_CLOUD_REGION
        )
        try:
            new_key = await async_fetch_local_key(self.hass, region, api_key, api_secret, device_id)
        except TuyaCloudError as err:
            LOGGER.warning("Could not refresh local_key from Tuya Cloud: %s", err)
            return False

        if not new_key or new_key == self.client.local_key:
            LOGGER.debug("Tuya Cloud returned no new local_key for %s.", device_id)
            return False

        LOGGER.info(
            "local_key for charger %s changed (re-pairing); adopting the new key.",
            device_id,
        )
        await self.client.async_update_local_key(new_key)
        self.new_local_key = new_key
        self._key_refreshes += 1
        return True

    @staticmethod
    def _other_candidate_hosts(
        candidates: dict[str, dict[str, Any]], current_host: str
    ) -> list[str]:
        """Discovered IPs to probe, excluding the already-failed current host."""
        hosts: list[str] = []
        for info in candidates.values():
            host = str(info.get("ip", "")).strip()
            if host and host != current_host and host not in hosts:
                hosts.append(host)
        return hosts

    @staticmethod
    def _discovery_for_host(candidates: dict[str, dict[str, Any]], host: str) -> dict[str, Any]:
        for info in candidates.values():
            if str(info.get("ip", "")).strip() == host:
                return info
        return {"ip": host}
