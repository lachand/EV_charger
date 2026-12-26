"""The coordinator's poll loop: what it does when the charger stops answering.

This is the integration's recovery logic -- relocate after a DHCP change, fetch a
rotated local_key, tell the user *why* it is failing -- and it only runs when
something is wrong, so it is the part a happy-path test never reaches. Each test
builds a coordinator without Home Assistant (`__new__` plus the attributes the
method under test reads) and fakes the collaborators at the module seams the
coordinator itself uses.

Every import is inside a function: the integration is only importable once the
session-scoped conftest fixture has set the path up.
"""

from __future__ import annotations

import asyncio
import types
from datetime import timedelta

import pytest


class _Clock:
    def __init__(self, now=10_000.0):
        self.now = now

    def __call__(self):
        return self.now


class _Client:
    """The client surface the coordinator touches; every call is recorded."""

    def __init__(self, *, host="192.168.1.10", local_key="oldkey"):
        self.host = host
        self.local_key = local_key
        self.metrics_results: list = []
        self.fault = None
        self.tcp_reachable = True
        self.probe_hosts: set[str] = set()
        self.calls: list[tuple] = []

    async def async_get_metrics(self):
        self.calls.append(("get_metrics",))
        result = self.metrics_results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    async def async_classify_fault(self):
        self.calls.append(("classify",))
        return self.fault

    async def async_connect(self):
        self.calls.append(("connect",))

    async def async_tcp_reachable(self):
        return self.tcp_reachable

    async def async_probe_host(self, host):
        self.calls.append(("probe", host))
        return host in self.probe_hosts

    async def async_update_host(self, host):
        self.calls.append(("update_host", host))
        self.host = host

    async def async_update_local_key(self, key):
        self.calls.append(("update_key", key))
        self.local_key = key


def _coordinator(monkeypatch, *, entry_data=None, options=None, client=None, data="last"):
    from tuya_ev_charger import coordinator as module

    coord = module.TuyaEVChargerDataUpdateCoordinator.__new__(
        module.TuyaEVChargerDataUpdateCoordinator
    )
    clock = _Clock()
    coord.clock = clock
    coord.hass = types.SimpleNamespace(loop=types.SimpleNamespace(time=clock))
    coord.client = client or _Client()
    coord.entry = types.SimpleNamespace(
        entry_id="e1", title="charger", data=entry_data or {}, options=options or {}
    )
    coord.data = data
    coord.vehicle_tracker = None
    coord.session_history = None
    coord.vehicle_curves = None
    coord.solar_surplus_controller = None
    coord.session_meter = module.SessionMeter()
    coord.session_meter_store = None
    coord._session_log_primed = False
    coord._last_rediscovery_at = 0.0
    coord._last_key_refresh_at = 0.0
    coord._last_fault = None
    coord._last_fault_at = 0.0
    coord._undecryptable_since = None
    coord._reconnect_tried = False
    coord._polls_ok = 0
    coord._polls_failed = 0
    coord._consecutive_failures = 0
    coord._last_success_at = None
    coord._last_failure_at = None
    coord._relocations = 0
    coord._key_refreshes = 0
    coord._relocating = None
    coord._base_interval_s = 30
    coord._release_until = None
    coord.regulating = False
    coord._unmapped_polls = 0
    coord._profile_mismatch_raised = False
    coord._profile_fix_checked = False
    coord._readings_fingerprint = None
    coord._readings_changed_at = None
    coord.update_interval = timedelta(seconds=30)
    coord.last_discovery = None
    coord.new_local_key = None

    coord.issues = []
    monkeypatch.setattr(
        module,
        "async_raise",
        lambda _hass, entry_id, kind, **kw: coord.issues.append(("raise", kind, kw)),
    )
    monkeypatch.setattr(
        module, "async_clear", lambda _hass, entry_id, kind: coord.issues.append(("clear", kind))
    )
    return coord


GWID = "bf1234567890abcdefxyz1"


def _metrics(**overrides):
    base = {
        "status": "idle",
        "total_power": 0.0,
        "session_energy_kwh": 0.0,
        "session_duration_s": None,
        "last_session_duration_s": None,
        "last_session_energy_kwh": None,
    }
    base.update(overrides)
    return types.SimpleNamespace(**base)


# --- _async_update_data: the recovery ladder ------------------------------------


def test_a_good_poll_returns_the_metrics_and_counts_as_a_success(monkeypatch):
    coord = _coordinator(monkeypatch)
    metrics = _metrics()
    coord.client.metrics_results = [metrics]

    assert asyncio.run(coord._async_update_data()) is metrics
    assert coord._polls_ok == 1
    assert coord.client.calls == [("get_metrics",)]


def test_a_poll_failure_after_relocation_succeeds_on_the_retry(monkeypatch):
    coord = _coordinator(monkeypatch)
    metrics = _metrics()
    coord.client.metrics_results = [None, metrics]

    async def _relocated():
        return True

    coord._async_try_rediscover_host = _relocated

    assert asyncio.run(coord._async_update_data()) is metrics
    assert coord._polls_failed == 0


def test_a_poll_failure_after_a_key_refresh_succeeds_on_the_retry(monkeypatch):
    coord = _coordinator(monkeypatch)
    metrics = _metrics()
    coord.client.metrics_results = [None, metrics]

    async def _no():
        return False

    async def _refreshed():
        return True

    coord._async_try_rediscover_host = _no
    coord._async_try_refresh_local_key = _refreshed

    assert asyncio.run(coord._async_update_data()) is metrics


def _failing(monkeypatch, *, fault):
    coord = _coordinator(monkeypatch)
    # The second read is only consumed by the one reconnect after the grace period.
    coord.client.metrics_results = [None, None]
    coord.client.fault = fault

    async def _no():
        return False

    coord._async_try_rediscover_host = _no
    coord._async_try_refresh_local_key = _no
    return coord


def test_a_failed_poll_raises_update_failed_and_counts_it(monkeypatch):
    from tuya_ev_charger.const import ConnectionFault
    from tuya_ev_charger.coordinator import UpdateFailed

    coord = _failing(monkeypatch, fault=ConnectionFault.UNREACHABLE)

    with pytest.raises(UpdateFailed, match="nothing answers"):
        asyncio.run(coord._async_update_data())

    assert coord._polls_failed == 1
    assert coord._consecutive_failures == 1
    assert coord._last_failure_at is not None


def test_undecryptable_polls_ask_for_reauthentication_once_the_grace_period_is_over(monkeypatch):
    from tuya_ev_charger.const import (
        UNDECRYPTABLE_FAILURES_BEFORE_REAUTH,
        UNDECRYPTABLE_GRACE_SECONDS,
        ConnectionFault,
    )
    from tuya_ev_charger.coordinator import ConfigEntryAuthFailed

    coord = _failing(monkeypatch, fault=ConnectionFault.UNDECRYPTABLE)
    coord._consecutive_failures = UNDECRYPTABLE_FAILURES_BEFORE_REAUTH - 1
    coord._undecryptable_since = coord.clock.now - UNDECRYPTABLE_GRACE_SECONDS

    with pytest.raises(ConfigEntryAuthFailed, match="cannot be decrypted"):
        asyncio.run(coord._async_update_data())


def _rebuilt(monkeypatch, previous):
    """The coordinator Home Assistant builds on the next setup retry.

    A failing first refresh throws the coordinator away, so the next one starts
    from nothing but what the module remembers; it shares the clock only so time
    keeps moving.
    """
    from tuya_ev_charger.const import ConnectionFault

    coord = _failing(monkeypatch, fault=ConnectionFault.UNDECRYPTABLE)
    coord.clock = previous.clock
    coord.hass.loop.time = previous.clock
    coord._restore_undecryptable_run()
    return coord


def test_a_key_that_stays_undecryptable_across_setup_retries_asks_for_reauth(monkeypatch):
    """The reported case: a re-paired charger sat in "retrying" and never asked for the key."""
    from tuya_ev_charger.const import (
        UNDECRYPTABLE_FAILURES_BEFORE_REAUTH,
        UNDECRYPTABLE_GRACE_SECONDS,
        ConnectionFault,
    )
    from tuya_ev_charger.coordinator import ConfigEntryAuthFailed, UpdateFailed

    coord = _failing(monkeypatch, fault=ConnectionFault.UNDECRYPTABLE)
    first = coord
    for _ in range(UNDECRYPTABLE_FAILURES_BEFORE_REAUTH - 1):
        with pytest.raises(UpdateFailed):
            asyncio.run(coord._async_update_data())
        coord = _rebuilt(monkeypatch, first)
    first.clock.now += UNDECRYPTABLE_GRACE_SECONDS

    with pytest.raises(ConfigEntryAuthFailed):
        asyncio.run(coord._async_update_data())


def test_a_readable_reply_ends_the_remembered_run(monkeypatch):
    from tuya_ev_charger import coordinator as module
    from tuya_ev_charger.const import ConnectionFault
    from tuya_ev_charger.coordinator import UpdateFailed

    coord = _failing(monkeypatch, fault=ConnectionFault.UNDECRYPTABLE)
    with pytest.raises(UpdateFailed):
        asyncio.run(coord._async_update_data())
    assert "e1" in module._UNDECRYPTABLE_RUNS

    coord._async_note_success()

    assert "e1" not in module._UNDECRYPTABLE_RUNS
    assert _rebuilt(monkeypatch, coord)._consecutive_failures == 0


def test_another_kind_of_failure_does_not_carry_an_old_run_over(monkeypatch):
    from tuya_ev_charger import coordinator as module
    from tuya_ev_charger.const import ConnectionFault
    from tuya_ev_charger.coordinator import UpdateFailed

    coord = _failing(monkeypatch, fault=ConnectionFault.UNDECRYPTABLE)
    with pytest.raises(UpdateFailed):
        asyncio.run(coord._async_update_data())
    coord.client.fault = ConnectionFault.UNREACHABLE
    coord.client.metrics_results = [None, None]
    coord._last_fault = None  # the verdict is cached between polls: ask again

    with pytest.raises(UpdateFailed):
        asyncio.run(coord._async_update_data())

    assert "e1" not in module._UNDECRYPTABLE_RUNS


def test_a_charger_that_keeps_failing_is_polled_less_often_and_a_good_read_restores_the_pace(
    monkeypatch,
):
    from tuya_ev_charger.const import ConnectionFault
    from tuya_ev_charger.coordinator import UpdateFailed

    coord = _failing(monkeypatch, fault=ConnectionFault.UNREACHABLE)
    coord._base_interval_s = 30
    coord.update_interval = timedelta(seconds=30)
    seen = []
    for _ in range(7):
        coord.client.metrics_results = [None, None]
        with pytest.raises(UpdateFailed):
            asyncio.run(coord._async_update_data())
        seen.append(int(coord.update_interval.total_seconds()))

    assert seen == [30, 30, 30, 30, 30, 60, 60]


def test_the_client_is_rebuilt_once_before_the_reauth_and_a_good_read_recovers(monkeypatch):
    """#52: a reload cleared the stuck state with the same key, so rebuild the client
    after the grace period and only ask for the key if that does not help."""
    from tuya_ev_charger.const import (
        UNDECRYPTABLE_FAILURES_BEFORE_REAUTH,
        UNDECRYPTABLE_GRACE_SECONDS,
        ConnectionFault,
    )

    coord = _failing(monkeypatch, fault=ConnectionFault.UNDECRYPTABLE)
    recovered = _metrics()
    coord.client.metrics_results = [None, recovered]
    coord._consecutive_failures = UNDECRYPTABLE_FAILURES_BEFORE_REAUTH - 1
    coord._undecryptable_since = coord.clock.now - UNDECRYPTABLE_GRACE_SECONDS

    assert asyncio.run(coord._async_update_data()) is recovered

    assert ("connect",) in coord.client.calls
    assert coord._undecryptable_since is None
    assert coord._consecutive_failures == 0


def test_the_client_is_rebuilt_only_once_per_undecryptable_run(monkeypatch):
    from tuya_ev_charger.const import (
        UNDECRYPTABLE_FAILURES_BEFORE_REAUTH,
        UNDECRYPTABLE_GRACE_SECONDS,
        ConnectionFault,
    )
    from tuya_ev_charger.coordinator import ConfigEntryAuthFailed

    coord = _failing(monkeypatch, fault=ConnectionFault.UNDECRYPTABLE)
    coord._consecutive_failures = UNDECRYPTABLE_FAILURES_BEFORE_REAUTH - 1
    coord._undecryptable_since = coord.clock.now - UNDECRYPTABLE_GRACE_SECONDS

    with pytest.raises(ConfigEntryAuthFailed):
        asyncio.run(coord._async_update_data())
    assert coord.client.calls.count(("connect",)) == 1

    # A later poll of the same run (HA may poll again after a reauth is dismissed)
    # goes straight to the reauth: no second rebuild.
    coord.client.metrics_results = [None]
    with pytest.raises(ConfigEntryAuthFailed):
        asyncio.run(coord._async_update_data())
    assert coord.client.calls.count(("connect",)) == 1


def test_many_undecryptable_polls_inside_the_grace_period_do_not_stop_polling(monkeypatch):
    """#52: HA stops polling after ConfigEntryAuthFailed, so a short clash with another
    client over the charger's single connection must not raise it, however many
    polls it spans."""
    from tuya_ev_charger.const import (
        UNDECRYPTABLE_FAILURES_BEFORE_REAUTH,
        UNDECRYPTABLE_GRACE_SECONDS,
        ConnectionFault,
    )
    from tuya_ev_charger.coordinator import ConfigEntryAuthFailed, UpdateFailed

    coord = _failing(monkeypatch, fault=ConnectionFault.UNDECRYPTABLE)
    coord._consecutive_failures = 10 * UNDECRYPTABLE_FAILURES_BEFORE_REAUTH
    coord._undecryptable_since = coord.clock.now - (UNDECRYPTABLE_GRACE_SECONDS - 1)

    with pytest.raises(UpdateFailed) as caught:
        asyncio.run(coord._async_update_data())
    assert not isinstance(caught.value, ConfigEntryAuthFailed)


def test_the_first_undecryptable_poll_starts_the_grace_clock(monkeypatch):
    from tuya_ev_charger.const import ConnectionFault
    from tuya_ev_charger.coordinator import UpdateFailed

    coord = _failing(monkeypatch, fault=ConnectionFault.UNDECRYPTABLE)

    with pytest.raises(UpdateFailed):
        asyncio.run(coord._async_update_data())

    assert coord._undecryptable_since == coord.clock.now
    coord.clock.now += 42
    assert coord.connection_health["undecryptable_for_s"] == 42


def test_a_different_fault_or_a_good_poll_resets_the_grace_clock(monkeypatch):
    from tuya_ev_charger.const import ConnectionFault
    from tuya_ev_charger.coordinator import UpdateFailed

    # The charger stops answering altogether: no longer an undecryptable run.
    coord = _failing(monkeypatch, fault=ConnectionFault.UNREACHABLE)
    coord._undecryptable_since = coord.clock.now - 500
    with pytest.raises(UpdateFailed):
        asyncio.run(coord._async_update_data())
    assert coord._undecryptable_since is None

    # Readable replies again.
    coord._undecryptable_since = coord.clock.now - 500
    coord._async_note_success()
    assert coord._undecryptable_since is None
    assert coord.connection_health["undecryptable_for_s"] is None


def test_a_released_connection_skips_the_poll_and_keeps_the_last_value(monkeypatch):
    coord = _coordinator(monkeypatch, data="held")
    coord._release_until = coord.clock.now + 600

    assert asyncio.run(coord._async_update_data()) == "held"
    assert coord.client.calls == []


# --- _async_failure_message -----------------------------------------------------


@pytest.mark.parametrize(
    ("fault", "fragment", "issue"),
    [
        (None, "no telemetry received", None),
        ("refused", "refused the connection", ("raise", "connection_refused")),
        ("undecryptable", "cannot be decrypted", ("clear", "connection_refused")),
        ("unreachable", "nothing answers", ("clear", "connection_refused")),
    ],
)
def test_the_failure_message_says_why_and_manages_the_repair(monkeypatch, fault, fragment, issue):
    from tuya_ev_charger.const import ConnectionFault
    from tuya_ev_charger.repairs import ISSUE_CONNECTION_REFUSED

    coord = _coordinator(monkeypatch)
    coord.client.fault = ConnectionFault(fault) if fault else None

    message = asyncio.run(coord._async_failure_message())

    assert fragment in message
    assert "192.168.1.10" in message
    if issue is None:
        assert coord.issues == []
    else:
        kind = ISSUE_CONNECTION_REFUSED
        assert [(i[0], i[1]) for i in coord.issues] == [(issue[0], kind)]


def test_a_refused_connection_raises_the_repair_with_the_host(monkeypatch):
    from tuya_ev_charger.const import ConnectionFault

    coord = _coordinator(monkeypatch)
    coord.client.fault = ConnectionFault.REFUSED

    asyncio.run(coord._async_failure_message())

    assert coord.issues[0][2] == {"translation_placeholders": {"host": "192.168.1.10"}}


def test_a_failed_diagnosis_falls_back_to_the_cached_verdict(monkeypatch):
    from tuya_ev_charger.const import ConnectionFault

    coord = _coordinator(monkeypatch)
    coord._last_fault = ConnectionFault.UNREACHABLE
    coord._last_fault_at = coord.clock.now - 10_000  # past the cooldown

    async def _boom():
        raise OSError("probe failed")

    coord.client.async_classify_fault = _boom

    assert asyncio.run(coord._async_classify_fault_throttled()) == ConnectionFault.UNREACHABLE


# --- relocation -----------------------------------------------------------------


def _scan(monkeypatch, result):
    from tuya_ev_charger import coordinator as module

    calls = []

    async def _scanner(_hass, scantime, wantids):
        calls.append((scantime, wantids))
        return result

    monkeypatch.setattr(module, "async_scan_devices_by_id", _scanner)
    return calls


def test_a_charger_that_moved_is_followed_to_its_new_address(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data={"device_id": GWID})
    calls = _scan(monkeypatch, {GWID: {"ip": "192.168.1.99"}})

    assert asyncio.run(coord._async_relocate()) is True

    assert coord.client.host == "192.168.1.99"
    assert coord._relocations == 1
    assert coord.last_discovery == {"ip": "192.168.1.99"}
    # The scan targets our charger so a neighbour's broadcast cannot end it early.
    assert calls[0][1] == [GWID]


def test_a_charger_still_at_the_same_address_is_not_a_relocation(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data={"device_id": GWID})
    _scan(monkeypatch, {GWID: {"ip": "192.168.1.10"}})

    assert asyncio.run(coord._async_relocate()) is False
    assert coord._relocations == 0


def test_a_charger_not_heard_does_not_get_other_devices_probed_with_its_key(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data={"device_id": GWID})
    _scan(monkeypatch, {"someone_else": {"ip": "192.168.1.55"}})

    assert asyncio.run(coord._async_relocate()) is False
    assert not [c for c in coord.client.calls if c[0] == "probe"]


def test_an_empty_scan_finds_nothing(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data={"device_id": GWID})
    _scan(monkeypatch, {})

    assert asyncio.run(coord._async_relocate()) is False


def test_a_legacy_entry_without_a_gwid_is_identified_by_a_live_read(monkeypatch):
    """An old scan saved the IP as the device_id; only a decrypting read can tell."""
    coord = _coordinator(monkeypatch, entry_data={"device_id": "192.168.1.10"})
    coord.client.probe_hosts = {"192.168.1.77"}
    _scan(
        monkeypatch,
        {"a": {"ip": "192.168.1.55"}, "b": {"ip": "192.168.1.77"}, "c": {"ip": "192.168.1.10"}},
    )

    assert asyncio.run(coord._async_relocate()) is True

    assert coord.client.host == "192.168.1.77"
    assert coord.last_discovery == {"ip": "192.168.1.77"}
    # The current (failing) host is never probed again.
    assert ("probe", "192.168.1.10") not in coord.client.calls


def test_a_legacy_entry_with_no_matching_device_gives_up(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data={"device_id": "192.168.1.10"})
    _scan(monkeypatch, {"a": {"ip": "192.168.1.55"}})

    assert asyncio.run(coord._async_relocate()) is False


def test_rediscovery_is_throttled(monkeypatch):
    coord = _coordinator(monkeypatch, data=None)
    calls = _scan(monkeypatch, {})

    asyncio.run(coord._async_try_rediscover_host())
    asyncio.run(coord._async_try_rediscover_host())

    assert len(calls) == 1


def test_a_routine_poll_relocates_in_the_background_not_inline(monkeypatch):
    coord = _coordinator(monkeypatch, data="have-data")
    scheduled = []
    coord._schedule_relocation = lambda: scheduled.append(1)

    assert asyncio.run(coord._async_try_rediscover_host()) is False
    assert scheduled == [1]


def test_the_background_relocation_refreshes_straight_away_when_it_moves(monkeypatch):
    coord = _coordinator(monkeypatch)
    created = []
    refreshed = []

    def _create(_hass, coro, name=None):
        created.append((coro, name))
        return types.SimpleNamespace(done=lambda: False)

    coord.entry.async_create_background_task = _create

    async def _relocate():
        return True

    async def _refresh():
        refreshed.append(1)

    coord._async_relocate = _relocate
    coord.async_request_refresh = _refresh

    coord._schedule_relocation()
    assert created[0][1] == "tuya_ev_charger_relocate"
    asyncio.run(created[0][0])

    assert refreshed == [1]


def test_a_second_relocation_is_not_started_while_one_runs(monkeypatch):
    coord = _coordinator(monkeypatch)
    coord._relocating = types.SimpleNamespace(done=lambda: False)
    coord.entry.async_create_background_task = lambda *a, **k: pytest.fail("started twice")

    coord._schedule_relocation()


def test_a_background_relocation_that_raises_is_swallowed(monkeypatch):
    coord = _coordinator(monkeypatch)
    created = []
    coord.entry.async_create_background_task = lambda _h, coro, name=None: created.append(coro)

    async def _boom():
        raise OSError("scan failed")

    coord._async_relocate = _boom

    coord._schedule_relocation()
    asyncio.run(created[0])  # must not raise


def test_the_candidate_helpers_skip_the_failing_host_and_blanks():
    from tuya_ev_charger.coordinator import TuyaEVChargerDataUpdateCoordinator as C

    candidates = {
        "a": {"ip": "192.168.1.1"},
        "b": {"ip": " "},
        "c": {"ip": "192.168.1.2"},
        "d": {"ip": "192.168.1.1"},
    }

    assert C._other_candidate_hosts(candidates, "192.168.1.2") == ["192.168.1.1"]
    assert C._discovery_for_host(candidates, "192.168.1.2") == {"ip": "192.168.1.2"}
    # Unknown host: only the address is known, so that is all the record holds.
    assert C._discovery_for_host(candidates, "10.0.0.1") == {"ip": "10.0.0.1"}


# --- local_key refresh ----------------------------------------------------------

CLOUD = {
    "device_id": GWID,
    "cloud_api_key": "k",
    "cloud_api_secret": "s",
    "cloud_region": "eu",
}


def _cloud(monkeypatch, *, key=None, error=None):
    from tuya_ev_charger import coordinator as module

    calls = []

    async def _fetch(_hass, region, api_key, api_secret, device_id):
        calls.append((region, api_key, api_secret, device_id))
        if error:
            raise error
        return key

    monkeypatch.setattr(module, "async_fetch_local_key", _fetch)
    return calls


def test_without_cloud_credentials_the_key_refresh_is_a_no_op(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data={"device_id": GWID})
    calls = _cloud(monkeypatch, key="new")

    assert asyncio.run(coord._async_try_refresh_local_key()) is False
    assert calls == []


def test_a_closed_port_is_a_network_problem_not_a_key_problem(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data=CLOUD)
    coord.client.tcp_reachable = False
    calls = _cloud(monkeypatch, key="new")

    assert asyncio.run(coord._async_try_refresh_local_key()) is False
    assert calls == []


def test_a_rotated_key_is_adopted(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data=CLOUD)
    calls = _cloud(monkeypatch, key="newkey")

    assert asyncio.run(coord._async_try_refresh_local_key()) is True

    assert coord.client.local_key == "newkey"
    assert coord.new_local_key == "newkey"
    assert coord._key_refreshes == 1
    assert calls == [("eu", "k", "s", GWID)]


@pytest.mark.parametrize("returned", [None, "oldkey"])
def test_an_unchanged_or_missing_key_is_not_adopted(monkeypatch, returned):
    coord = _coordinator(monkeypatch, entry_data=CLOUD)
    _cloud(monkeypatch, key=returned)

    assert asyncio.run(coord._async_try_refresh_local_key()) is False
    assert coord._key_refreshes == 0


def test_a_cloud_error_is_logged_not_raised(monkeypatch):
    from tuya_ev_charger.cloud import TuyaCloudError

    coord = _coordinator(monkeypatch, entry_data=CLOUD)
    _cloud(monkeypatch, error=TuyaCloudError("quota"))

    assert asyncio.run(coord._async_try_refresh_local_key()) is False


def test_the_cloud_is_not_asked_again_inside_the_cooldown(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data=CLOUD)
    calls = _cloud(monkeypatch, key=None)

    asyncio.run(coord._async_try_refresh_local_key())
    asyncio.run(coord._async_try_refresh_local_key())

    assert len(calls) == 1


# --- bookkeeping that must never break the poll ---------------------------------


class _History:
    def __init__(self, *, new=True, fail=False, sessions=()):
        self._new = new
        self._fail = fail
        self.sessions = list(sessions)
        self.recorded = []
        self.seen = []

    def is_new_session(self, duration_s, energy_kwh):
        return self._new

    async def async_record(self, record):
        if self._fail:
            raise OSError("disk full")
        self.recorded.append(record)

    async def async_note_seen(self, duration_s, energy_kwh):
        self.seen.append((duration_s, energy_kwh))


def _finished(**kw):
    return _metrics(last_session_duration_s=3600, last_session_energy_kwh=7.2, **kw)


def test_the_first_sighting_of_a_stored_session_is_noted_not_logged(monkeypatch):
    """The charger's stored session may be weeks old; logging it would invent one."""
    coord = _coordinator(monkeypatch)
    coord.session_history = _History()

    asyncio.run(coord._async_log_completed_session(_finished()))

    assert coord.session_history.recorded == []
    assert coord.session_history.seen == [(3600, 7.2)]
    assert coord._session_log_primed is True


def test_a_later_new_session_is_recorded_with_its_cost_and_vehicle(monkeypatch):
    coord = _coordinator(
        monkeypatch,
        options={"off_peak_price": 0.1, "peak_price": 0.2, "off_peak_windows": ""},
    )
    coord.session_history = _History()
    coord._session_log_primed = True
    coord.vehicle_tracker = types.SimpleNamespace(active_vehicle="Zoe")

    asyncio.run(coord._async_log_completed_session(_finished()))

    (record,) = coord.session_history.recorded
    assert record.energy_kwh == 7.2
    assert record.duration_s == 3600
    assert record.vehicle == "Zoe"


def test_a_logged_session_is_announced_with_its_result(monkeypatch):
    coord = _coordinator(monkeypatch, options={"peak_price": 0.2})
    fired = []
    coord.hass.bus = types.SimpleNamespace(
        async_fire=lambda event, data: fired.append((event, data))
    )
    coord.session_history = _History()
    coord._session_log_primed = True
    coord.vehicle_tracker = types.SimpleNamespace(active_vehicle="Twingo")

    asyncio.run(coord._async_log_completed_session(_finished()))

    ((event, data),) = fired
    assert event == "tuya_ev_charger_session_ended"
    assert data["entry_id"] == "e1"
    assert data["energy_kwh"] == 7.2
    assert data["vehicle"] == "Twingo"
    assert data["cost"] == pytest.approx(1.44)


def test_a_session_noted_after_a_restart_is_not_announced(monkeypatch):
    coord = _coordinator(monkeypatch)
    fired = []
    coord.hass.bus = types.SimpleNamespace(async_fire=lambda event, data: fired.append(event))
    coord.session_history = _History()

    asyncio.run(coord._async_log_completed_session(_finished()))

    assert fired == []


def test_a_known_session_is_not_logged_twice(monkeypatch):
    coord = _coordinator(monkeypatch)
    coord.session_history = _History(new=False)
    coord._session_log_primed = True

    asyncio.run(coord._async_log_completed_session(_finished()))

    assert coord.session_history.recorded == []


def test_an_incomplete_session_reading_is_ignored(monkeypatch):
    coord = _coordinator(monkeypatch)
    coord.session_history = _History()

    asyncio.run(coord._async_log_completed_session(_metrics()))

    assert coord.session_history.seen == []


_QCCDZ = {"charger_profile": "qccdz_v1"}


def test_a_qccdz_run_started_mid_charge_logs_the_session_at_unplug(monkeypatch):
    """qccdz only has a result once unplugged: a restart mid-charge must not lose it."""
    coord = _coordinator(monkeypatch, entry_data=_QCCDZ)
    coord.session_history = _History()

    for status in ("charging", "paused", "charging"):
        asyncio.run(coord._async_log_completed_session(_metrics(status=status)))
    asyncio.run(coord._async_log_completed_session(_finished(status="idle")))

    assert len(coord.session_history.recorded) == 1
    assert coord.session_history.seen == []


def test_an_idle_qccdz_run_with_no_result_does_not_prime(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data=_QCCDZ)
    coord.session_history = _History()

    asyncio.run(coord._async_log_completed_session(_metrics(status="idle")))

    assert coord._session_log_primed is False


def test_a_depow_reading_without_a_result_does_not_prime(monkeypatch):
    """Depow repeats DP 105 every poll: a late, old one must not pass as new."""
    coord = _coordinator(monkeypatch)
    coord.session_history = _History()

    asyncio.run(coord._async_log_completed_session(_metrics(status="charging")))
    asyncio.run(coord._async_log_completed_session(_finished(status="charging")))

    assert coord.session_history.recorded == []
    assert coord.session_history.seen == [(3600, 7.2)]


def test_a_known_first_result_still_primes_for_the_next_session(monkeypatch):
    coord = _coordinator(monkeypatch)
    coord.session_history = _History(new=False)

    asyncio.run(coord._async_log_completed_session(_finished()))
    coord.session_history._new = True
    asyncio.run(coord._async_log_completed_session(_finished()))

    assert coord.session_history.seen == []
    assert len(coord.session_history.recorded) == 1


def test_the_options_profile_wins_over_the_setup_one(monkeypatch):
    coord = _coordinator(monkeypatch, entry_data={"charger_profile": "depow_v2"}, options=_QCCDZ)
    coord.session_history = _History()

    asyncio.run(coord._async_log_completed_session(_metrics(status="charging")))

    assert coord._session_log_primed is True


def test_a_failing_history_never_fails_the_poll(monkeypatch):
    coord = _coordinator(monkeypatch)
    coord.session_history = _History(fail=True)
    coord._session_log_primed = True

    asyncio.run(coord._async_log_completed_session(_finished()))  # must not raise

    assert coord._session_log_primed is True


def test_a_session_record_keeps_the_charging_time_apart_from_the_plug_in_time(monkeypatch):
    """#59: DP 105's duration spans plug-in to unplug; DP 102's counts charging only."""
    coord = _coordinator(monkeypatch)
    coord.solar_surplus_controller = None

    record = coord._build_session_record(_finished(session_duration_s=8301), 55857, 16.7)

    assert record.duration_s == 55857  # DP 105 as reported: it is the session signature
    assert record.charging_s == 8301


def test_the_charging_time_is_never_longer_than_the_recorded_duration(monkeypatch):
    coord = _coordinator(monkeypatch)
    coord.solar_surplus_controller = None

    assert (
        coord._build_session_record(_finished(session_duration_s=9999), 3600, 6.0).charging_s
        == 3600
    )


@pytest.mark.parametrize("live", [None, 0])
def test_an_unknown_charging_time_is_left_unset(monkeypatch, live):
    coord = _coordinator(monkeypatch)
    coord.solar_surplus_controller = None

    assert (
        coord._build_session_record(_finished(session_duration_s=live), 3600, 6.0).charging_s
        is None
    )


# --- the session meter: each kWh priced when it is drawn ---------------------------


def _reader(**readings):
    """The controller's sensor reader, as far as the session meter uses it."""
    values = {
        "read_grid_power_w": None,
        "read_battery_net_discharge_w": None,
        "resolve_off_peak_now": None,
        "read_price_now": None,
    }
    values.update(readings)
    reader = types.SimpleNamespace(**{name: (lambda v=v: v) for name, v in values.items()})
    return types.SimpleNamespace(inputs=reader)


def _poll(coord, counter_kwh, *, power_kw=2.2, **readings):
    coord.solar_surplus_controller = _reader(**readings)
    coord._async_meter_session(
        _metrics(status="charging", total_power=power_kw, session_energy_kwh=counter_kwh)
    )


TEMPO = {"price_sensor_entity_id": "sensor.tempo", "off_peak_sensor_entity_id": "binary_sensor.hc"}


def test_a_night_with_a_top_up_after_six_is_priced_tariff_by_tariff(monkeypatch):
    """2026-10-20 to 21: 15.20 kWh off-peak, the car full at 04:56, 0.43 kWh after
    06:00. The old tally was cleared by the top-up and priced it all at peak."""
    coord = _coordinator(monkeypatch, options=TEMPO)
    _poll(coord, 0.0, resolve_off_peak_now=True, read_price_now=0.1356)
    _poll(coord, 15.20, resolve_off_peak_now=True, read_price_now=0.1356)
    _poll(coord, 15.20, power_kw=0.0, resolve_off_peak_now=False, read_price_now=0.1654)
    _poll(coord, 15.63, resolve_off_peak_now=False, read_price_now=0.1654)

    record = coord._build_session_record(_finished(), 36000, 15.63)

    assert record.cost == pytest.approx(2.13, abs=0.005)
    assert (record.off_peak_kwh, record.peak_kwh) == pytest.approx((15.20, 0.43))
    assert record.estimated is False


def test_logging_a_session_clears_the_meter_for_the_next(monkeypatch):
    coord = _coordinator(monkeypatch, options={"peak_price": 0.2})
    _poll(coord, 0.0)
    _poll(coord, 6.0)

    coord._build_session_record(_finished(), 3600, 6.0)

    assert coord.session_meter.energy_kwh == 0.0
    assert coord.session_meter.cost == 0.0


def _poll_and_log(coord, metrics):
    """One whole poll as the coordinator runs it: metering first, then the session log."""
    coord._async_note_readings = lambda _m: None
    coord._async_check_profile_match = lambda _m: None
    coord._async_record_curve_sample = lambda _m: None

    async def _no_vehicle(_m):
        return None

    coord._async_track_vehicle_energy = _no_vehicle
    coord.solar_surplus_controller = _reader(
        resolve_off_peak_now=metrics.off_peak, read_price_now=metrics.price
    )
    asyncio.run(coord._async_on_metrics(metrics))


def _metered(counter_kwh, *, off_peak, price, status="charging", **overrides):
    return _metrics(
        status=status,
        total_power=2.2 if status == "charging" else 0.0,
        session_energy_kwh=counter_kwh,
        off_peak=off_peak,
        price=price,
        **overrides,
    )


def test_a_session_that_resets_the_counter_in_its_last_poll_keeps_its_metered_price(monkeypatch):
    """#160: depow_v2 drops the live counter to 0 in the poll that publishes DP 105.

    The night is metered tariff by tariff (off-peak until 07:40, peak after); the
    poll that ends it must log that, not a reconstruction at the end-of-session rate.
    """
    coord = _coordinator(monkeypatch, options=TEMPO)
    coord.session_history = _History()
    coord._session_log_primed = True
    _poll_and_log(coord, _metered(0.0, off_peak=True, price=0.1589))
    _poll_and_log(coord, _metered(16.65, off_peak=True, price=0.1589))
    _poll_and_log(coord, _metered(17.60, off_peak=False, price=0.2142))

    _poll_and_log(
        coord,
        _metered(
            0.0,
            off_peak=False,
            price=0.2142,
            status="idle",
            last_session_duration_s=22000,
            last_session_energy_kwh=17.60,
        ),
    )

    (record,) = coord.session_history.recorded
    assert record.estimated is False
    assert (record.off_peak_kwh, record.peak_kwh) == pytest.approx((16.65, 0.95))
    assert record.cost == pytest.approx(16.65 * 0.1589 + 0.95 * 0.2142, abs=0.0001)
    # The next session starts from a clean meter.
    assert coord.session_meter.energy_kwh == 0.0
    assert coord.session_meter.cost == 0.0


def test_the_reset_poll_does_not_leak_the_old_session_into_the_next(monkeypatch):
    """The counter restarts above zero in the same poll: that energy belongs to the
    next session, not to the one being logged."""
    coord = _coordinator(monkeypatch, options={"peak_price": 0.2})
    coord.session_history = _History()
    coord._session_log_primed = True
    _poll_and_log(coord, _metered(0.0, off_peak=None, price=None))
    _poll_and_log(coord, _metered(6.0, off_peak=None, price=None))

    _poll_and_log(
        coord,
        _metered(
            0.4,
            off_peak=None,
            price=None,
            last_session_duration_s=3600,
            last_session_energy_kwh=6.0,
        ),
    )

    (record,) = coord.session_history.recorded
    assert record.energy_kwh == 6.0
    assert record.peak_kwh == pytest.approx(6.0)
    assert coord.session_meter.energy_kwh == pytest.approx(0.4)


def test_a_counter_that_drops_without_a_new_session_is_not_logged(monkeypatch):
    coord = _coordinator(monkeypatch, options={"peak_price": 0.2})
    coord.session_history = _History(new=False)
    coord._session_log_primed = True
    _poll_and_log(coord, _metered(0.0, off_peak=None, price=None))
    _poll_and_log(coord, _metered(3.0, off_peak=None, price=None))

    _poll_and_log(
        coord,
        _metered(
            0.0,
            off_peak=None,
            price=None,
            status="idle",
            last_session_duration_s=3600,
            last_session_energy_kwh=3.0,
        ),
    )

    assert coord.session_history.recorded == []
    assert coord.session_meter.energy_kwh == 0.0


def test_solar_and_battery_are_priced_at_the_self_consumption_price(monkeypatch):
    coord = _coordinator(
        monkeypatch,
        options={
            "peak_price": 0.25,
            "self_consumption_split": True,
            "self_consumption_price": 0.1,
        },
    )
    _poll(coord, 0.0)
    # 2 kW car: the house imports 1 kW and the battery gives 0.5 kW.
    _poll(coord, 4.0, power_kw=2.0, read_grid_power_w=1000.0, read_battery_net_discharge_w=500.0)

    record = coord._build_session_record(_finished(), 7200, 4.0)

    assert (record.peak_kwh, record.battery_kwh, record.solar_kwh) == pytest.approx((2.0, 1.0, 1.0))
    assert record.cost == pytest.approx(2.0 * 0.25 + 2.0 * 0.1)


def test_without_the_opt_in_a_surplus_charge_still_counts_as_grid(monkeypatch):
    """The split lowers the cost shown; nobody gets it without asking."""
    coord = _coordinator(monkeypatch, options={"peak_price": 0.25})
    _poll(coord, 0.0)
    _poll(coord, 4.0, power_kw=2.0, read_grid_power_w=-800.0)

    record = coord._build_session_record(_finished(), 7200, 4.0)

    assert (record.peak_kwh, record.solar_kwh) == pytest.approx((4.0, 0.0))
    assert record.cost == pytest.approx(1.0)


def test_energy_the_meter_missed_is_priced_now_and_flagged(monkeypatch):
    coord = _coordinator(monkeypatch, options={"off_peak_price": 0.1, "peak_price": 0.3})
    _poll(coord, 0.0, resolve_off_peak_now=True)
    _poll(coord, 5.0, resolve_off_peak_now=True)
    coord.solar_surplus_controller = _reader(resolve_off_peak_now=False)

    record = coord._build_session_record(_finished(), 7200, 6.0)

    assert (record.off_peak_kwh, record.peak_kwh) == pytest.approx((5.0, 1.0))
    assert record.cost == pytest.approx(5.0 * 0.1 + 1.0 * 0.3)
    assert record.estimated is True


def test_an_unmetered_session_is_reconstructed_from_the_windows(monkeypatch):
    coord = _coordinator(
        monkeypatch,
        options={"off_peak_windows": "22:00-06:00", "off_peak_price": 0.1, "peak_price": 0.3},
    )

    record = coord._build_session_record(_finished(), 3600, 6.0)

    assert record.off_peak_kwh + record.peak_kwh == pytest.approx(6.0)
    assert record.estimated is True


@pytest.mark.parametrize(("price", "cost"), [(0.25, 1.5), (None, 0.0)])
def test_an_unmetered_session_with_a_price_sensor_is_priced_now(monkeypatch, price, cost):
    coord = _coordinator(monkeypatch, options={"price_sensor_entity_id": "sensor.price"})
    coord.solar_surplus_controller = _reader(read_price_now=price)

    assert coord._build_session_record(_finished(), 3600, 6.0).cost == cost


def test_without_any_price_the_cost_is_unknown_not_zero(monkeypatch):
    coord = _coordinator(monkeypatch)
    _poll(coord, 0.0)
    _poll(coord, 6.0)

    assert coord._build_session_record(_finished(), 3600, 6.0).cost is None


def test_a_broken_reader_never_fails_the_poll(monkeypatch):
    coord = _coordinator(monkeypatch, options={"peak_price": 0.2})

    def _boom():
        raise RuntimeError("sensor gone")

    coord.solar_surplus_controller = types.SimpleNamespace(
        inputs=types.SimpleNamespace(
            read_grid_power_w=_boom,
            read_battery_net_discharge_w=_boom,
            resolve_off_peak_now=_boom,
            read_price_now=_boom,
        )
    )
    coord._async_meter_session(_metrics(status="charging", total_power=2.0, session_energy_kwh=1.0))
    coord._async_meter_session(_metrics(status="charging", total_power=2.0, session_energy_kwh=2.0))

    assert coord.session_meter.peak_kwh == pytest.approx(1.0)


def test_anomaly_detection_syncs_the_repairs(monkeypatch):
    from tuya_ev_charger import coordinator as module

    coord = _coordinator(monkeypatch)
    coord.session_history = _History(sessions=[{"energy_kwh": 5.0}])
    synced = []
    monkeypatch.setattr(module, "detect_anomalies", lambda *a, **k: [])
    monkeypatch.setattr(
        module, "async_sync_session_anomalies", lambda _h, entry_id, values: synced.append(values)
    )

    coord._async_check_session_anomalies()

    assert synced == [[]]


def test_anomaly_detection_without_history_does_nothing(monkeypatch):
    coord = _coordinator(monkeypatch)

    coord._async_check_session_anomalies()  # must not raise


def test_vehicle_energy_is_routed_to_the_tracker_and_its_failures_swallowed(monkeypatch):
    coord = _coordinator(monkeypatch)
    seen = []

    class _Tracker:
        async def async_process_counter(self, value):
            seen.append(value)

    coord.vehicle_tracker = _Tracker()
    asyncio.run(coord._async_track_vehicle_energy(_metrics(session_energy_kwh=3.5)))
    assert seen == [3.5]

    class _Broken:
        async def async_process_counter(self, value):
            raise ValueError("bad counter")

    coord.vehicle_tracker = _Broken()
    asyncio.run(coord._async_track_vehicle_energy(_metrics()))  # must not raise


def test_a_raising_client_reads_as_a_failed_poll(monkeypatch):
    coord = _coordinator(monkeypatch)
    coord.client.metrics_results = [OSError("socket")]

    assert asyncio.run(coord._async_fetch_metrics()) is None


def test_metrics_flush_the_curve_store_after_a_poll(monkeypatch):
    coord = _coordinator(monkeypatch)
    flushed = []

    class _Curves:
        async def async_flush(self, now):
            flushed.append(now)

    coord.vehicle_curves = _Curves()
    asyncio.run(coord._async_on_metrics(_metrics()))

    assert flushed == [coord.clock.now]


def test_a_poll_feeds_the_curve_from_the_chargers_session_counter(monkeypatch):
    coord = _coordinator(monkeypatch)
    recorded = []
    coord.vehicle_curves = types.SimpleNamespace(
        record=lambda vehicle, energy, power: recorded.append((vehicle, energy, power))
    )
    coord.vehicle_tracker = None

    coord._async_record_curve_sample(_metrics(session_energy_kwh=3.0, total_power=7.0))

    assert recorded == [(None, 3.0, 7.0)]


def test_the_curve_learns_whoever_started_the_charge(monkeypatch):
    # No surplus controller attached at all: a manual charge still counts.
    coord = _coordinator(monkeypatch)
    recorded = []
    coord.solar_surplus_controller = None
    coord.vehicle_curves = types.SimpleNamespace(record=lambda *a: recorded.append(a))
    coord.vehicle_tracker = types.SimpleNamespace(active_vehicle="Zoe")

    coord._async_record_curve_sample(_metrics(session_energy_kwh=1.2, total_power=3.5))

    assert recorded == [("Zoe", 1.2, 3.5)]


def test_no_session_counter_means_no_curve_sample(monkeypatch):
    coord = _coordinator(monkeypatch)
    recorded = []
    coord.vehicle_curves = types.SimpleNamespace(record=lambda *a: recorded.append(a))

    coord._async_record_curve_sample(_metrics(session_energy_kwh=None))
    coord.vehicle_curves = None
    coord._async_record_curve_sample(_metrics(session_energy_kwh=2.0))  # must not raise

    assert recorded == []


def _reading(temperature=17.0, energy=0.0, duration=0, voltage=233.0, current=0.0):
    return types.SimpleNamespace(
        temperature=temperature,
        session_energy_kwh=energy,
        session_duration_s=duration,
        phases={"L1": types.SimpleNamespace(voltage=voltage, current=current)},
    )


def test_readings_age_only_while_they_do_not_change(monkeypatch):
    coord = _coordinator(monkeypatch, data=None)
    assert coord.connection_health["readings_unchanged_for_s"] is None

    coord._async_note_readings(_reading())
    coord.clock.now += 300
    coord._async_note_readings(_reading())  # the module answered the same numbers
    assert coord.connection_health["readings_unchanged_for_s"] == 300

    coord._async_note_readings(_reading(voltage=232.0))  # a refresh
    assert coord.connection_health["readings_unchanged_for_s"] == 0


def test_each_live_reading_counts_as_a_change(monkeypatch):
    coord = _coordinator(monkeypatch)
    coord._async_note_readings(_reading())
    for changed in (
        _reading(temperature=18.0),
        _reading(temperature=18.0, energy=0.1),
        _reading(temperature=18.0, energy=0.1, duration=60),
        _reading(temperature=18.0, energy=0.1, duration=60, current=8.0),
    ):
        coord.clock.now += 10
        coord._async_note_readings(changed)
        assert coord.connection_health["readings_unchanged_for_s"] == 0


def test_a_reading_without_phases_does_not_break_the_poll(monkeypatch):
    coord = _coordinator(monkeypatch)

    coord._async_note_readings(types.SimpleNamespace())

    assert coord.connection_health["readings_unchanged_for_s"] == 0


# --- the poll interval and the health report ------------------------------------


def test_the_interval_follows_what_the_charger_is_doing(monkeypatch):
    from tuya_ev_charger.polling import poll_interval_s

    coord = _coordinator(monkeypatch)
    coord.regulating = True

    coord._async_retune_interval(_metrics(status="charging"))

    assert coord.update_interval == timedelta(
        seconds=poll_interval_s(base_interval_s=30, status="charging", regulating=True)
    )


def test_the_connection_health_report(monkeypatch):
    coord = _coordinator(monkeypatch)
    coord._polls_ok = 3
    coord._polls_failed = 1

    health = coord.connection_health

    assert health["success_rate_pct"] == 75.0
    assert health["host"] == "192.168.1.10"
    assert health["poll_interval_s"] == 30
    assert health["last_fault"] is None


def test_the_health_report_has_no_rate_before_the_first_poll(monkeypatch):
    coord = _coordinator(monkeypatch)

    assert coord.connection_health["success_rate_pct"] is None


def test_option_helpers_tolerate_missing_and_bad_values():
    from tuya_ev_charger.option_values import option_float, option_text

    assert option_text({"k": "x"}, "k", "") == "x"
    assert option_text({}, "k", "") == ""
    assert option_float({"k": "1.5"}, "k") == 1.5
    # A price typed with a stray comma must not break a poll: it reads as zero.
    assert option_float({"k": "1,5"}, "k") == 0.0
    assert option_float({}, "k") == 0.0
    assert option_float({"k": None}, "k") == 0.0
    assert option_float({"k": ""}, "k") == 0.0


def test_a_session_under_a_negative_tariff_is_recorded_with_a_negative_cost(monkeypatch):
    """The coordinator reads the price with its sign, so the record can show a gain."""
    coord = _coordinator(monkeypatch, options={"off_peak_price": -0.05, "peak_price": 0})
    _poll(coord, 0.0, resolve_off_peak_now=True)
    _poll(coord, 10.0, resolve_off_peak_now=True)

    record = coord._build_session_record(_finished(), 3600, 10.0)

    assert record.cost == pytest.approx(-0.5)


# --- the real constructor -------------------------------------------------------------


def test_a_new_coordinator_starts_clean(monkeypatch):
    """Every other test builds one with `__new__`; this is the only one that runs the
    constructor, so it is where a forgotten or mis-typed initial value would show."""
    from tuya_ev_charger.coordinator import TuyaEVChargerDataUpdateCoordinator

    client = _Client()
    entry = types.SimpleNamespace(entry_id="e1", title="charger", data={}, options={})

    coord = TuyaEVChargerDataUpdateCoordinator(
        hass=types.SimpleNamespace(),
        client=client,
        entry=entry,
        update_interval=timedelta(seconds=45),
    )

    assert coord.client is client
    assert coord.entry is entry
    assert coord._base_interval_s == 45
    assert (coord._polls_ok, coord._polls_failed, coord._consecutive_failures) == (0, 0, 0)
    assert (coord._relocations, coord._key_refreshes) == (0, 0)
    assert coord._release_until is None
    assert coord.regulating is False
    assert coord._last_fault is None
    assert coord.last_discovery is None
    assert coord.new_local_key is None
    assert coord._session_log_primed is False
    for attached_later in (
        coord.vehicle_tracker,
        coord.session_history,
        coord.vehicle_curves,
        coord.solar_surplus_controller,
    ):
        assert attached_later is None


# --- _async_check_profile_match: a profile that decodes nothing (#115, #110) ------


def _unmapped(**overrides):
    return _metrics(status=None, work_state_debug="UNKNOWN", phases={}, **overrides)


def _poll_unmapped(coord, polls):
    for _ in range(polls):
        coord._async_check_profile_match(_unmapped())


def test_a_profile_that_decodes_nothing_raises_a_repair_after_several_polls(monkeypatch):
    from tuya_ev_charger.coordinator import PROFILE_MISMATCH_POLLS

    coord = _coordinator(monkeypatch)
    coord.client.dp_profile = "depow_v2"

    _poll_unmapped(coord, PROFILE_MISMATCH_POLLS - 1)
    assert coord.issues == []

    _poll_unmapped(coord, 1)
    assert coord.issues == [
        ("raise", "profile_mismatch", {"translation_placeholders": {"profile": "depow_v2"}})
    ]

    # Raised once, not on every later poll.
    _poll_unmapped(coord, 5)
    assert len(coord.issues) == 1


def test_a_poll_that_decodes_clears_the_repair_and_the_count(monkeypatch):
    from tuya_ev_charger.coordinator import PROFILE_MISMATCH_POLLS

    coord = _coordinator(monkeypatch)
    coord.client.dp_profile = "depow_v2"
    _poll_unmapped(coord, PROFILE_MISMATCH_POLLS)
    coord.issues.clear()

    coord._async_check_profile_match(_metrics(status="idle"))

    assert coord.issues == [("clear", "profile_mismatch")]
    # A clear is only sent when something was raised.
    coord._async_check_profile_match(_metrics(status="idle"))
    assert coord.issues == [("clear", "profile_mismatch")]


def test_a_charger_in_a_state_the_profile_names_is_never_a_mismatch(monkeypatch):
    from tuya_ev_charger.coordinator import PROFILE_MISMATCH_POLLS

    coord = _coordinator(monkeypatch)
    coord.client.dp_profile = "qccdz_v1"
    # No status mapped but a raw state string and a voltage: partly understood.
    for _ in range(PROFILE_MISMATCH_POLLS * 2):
        coord._async_check_profile_match(
            _metrics(status=None, work_state_debug="SOMETHING", phases={})
        )
        coord._async_check_profile_match(
            _metrics(status=None, work_state_debug="UNKNOWN", phases={"L1": object()})
        )

    assert coord.issues == []


def test_unmapped_polls_must_be_consecutive(monkeypatch):
    from tuya_ev_charger.coordinator import PROFILE_MISMATCH_POLLS

    coord = _coordinator(monkeypatch)
    coord.client.dp_profile = "depow_v2"
    for _ in range(PROFILE_MISMATCH_POLLS * 2):
        _poll_unmapped(coord, PROFILE_MISMATCH_POLLS - 1)
        coord._async_check_profile_match(_metrics(status="idle"))

    assert coord.issues == []


# --- the mismatch notice becomes a one-click fix when a profile fits ---------------

QCCDZ_RAW = {"4": 16, "13": "controlpi_12v", "18": True, "38": "charger_free"}


def _raw_client(coord, raw, profile="depow_v2"):
    coord.client = types.SimpleNamespace(dp_profile=profile)

    async def _raw():
        if isinstance(raw, Exception):
            raise raw
        return raw

    coord.client.async_get_raw_dps = _raw


def test_a_raised_mismatch_is_offered_as_a_fix_when_another_profile_fits(monkeypatch):
    from tuya_ev_charger.coordinator import PROFILE_MISMATCH_POLLS

    coord = _coordinator(monkeypatch)
    _raw_client(coord, QCCDZ_RAW)
    _poll_unmapped(coord, PROFILE_MISMATCH_POLLS)
    coord.issues.clear()

    asyncio.run(coord._async_offer_profile_fix())

    assert coord.issues[0] == ("clear", "profile_mismatch")
    kind, name, kw = coord.issues[1]
    assert (kind, name) == ("raise", "profile_mismatch_suggested")
    assert kw["is_fixable"] is True
    assert kw["data"]["profile"] == "qccdz_v1"
    assert kw["data"]["current"] == "depow_v2"


@pytest.mark.parametrize(
    "raw", [None, {}, RuntimeError("boom"), {"1": True}, {**QCCDZ_RAW, "13": "x"}]
)
def test_no_fix_is_offered_when_nothing_fits_or_the_read_fails(monkeypatch, raw):
    coord = _coordinator(monkeypatch)
    _raw_client(coord, raw)

    asyncio.run(coord._async_offer_profile_fix())

    assert coord.issues == []


def test_no_fix_is_offered_for_the_profile_already_selected(monkeypatch):
    coord = _coordinator(monkeypatch)
    _raw_client(coord, QCCDZ_RAW, profile="qccdz_v1")

    asyncio.run(coord._async_offer_profile_fix())

    assert coord.issues == []


def test_a_poll_that_decodes_clears_the_fix_too(monkeypatch):
    from tuya_ev_charger.coordinator import PROFILE_MISMATCH_POLLS

    coord = _coordinator(monkeypatch)
    _raw_client(coord, QCCDZ_RAW)
    _poll_unmapped(coord, PROFILE_MISMATCH_POLLS)
    asyncio.run(coord._async_offer_profile_fix())
    coord.issues.clear()

    coord._async_check_profile_match(_metrics(status="idle"))

    assert coord.issues == [("clear", "profile_mismatch"), ("clear", "profile_mismatch_suggested")]


def test_the_raw_read_for_the_fix_happens_once_per_notice(monkeypatch):
    from tuya_ev_charger.coordinator import PROFILE_MISMATCH_POLLS

    coord = _coordinator(monkeypatch)
    reads = []

    async def _raw():
        reads.append(1)
        return {"1": True}

    coord.client = types.SimpleNamespace(dp_profile="depow_v2", async_get_raw_dps=_raw)
    _poll_unmapped(coord, PROFILE_MISMATCH_POLLS)
    for _ in range(3):
        if coord._profile_mismatch_raised and not coord._profile_fix_checked:
            asyncio.run(coord._async_offer_profile_fix())

    assert len(reads) == 1


# --- #106: a session that ended while Home Assistant was down --------------------


def test_a_session_that_ended_during_a_restart_is_logged_not_noted(monkeypatch):
    """#106: the restored meter held a running session, and the first poll after the
    restart already shows its DP 105. Noting it would lose the session for good."""
    coord = _coordinator(monkeypatch, options={"peak_price": 0.2})
    coord.hass.bus = types.SimpleNamespace(async_fire=lambda event, data: None)
    coord.session_history = _History()

    asyncio.run(coord._async_log_completed_session(_finished(), resumed_mid_session=True))

    assert coord.session_history.seen == []
    (record,) = coord.session_history.recorded
    assert record.energy_kwh == 7.2
    assert coord._session_log_primed is True


def test_a_stored_session_already_logged_is_not_logged_again_after_a_mid_session_restart(
    monkeypatch,
):
    coord = _coordinator(monkeypatch)
    coord.session_history = _History(new=False)

    asyncio.run(coord._async_log_completed_session(_finished(), resumed_mid_session=True))

    assert coord.session_history.recorded == []
    assert coord.session_history.seen == []
    assert coord._session_log_primed is True


def test_the_meter_holding_energy_at_the_first_poll_marks_the_run_as_resumed(monkeypatch):
    """The flag is read before metering: a counter that dropped would clear it."""
    coord = _coordinator(monkeypatch)
    coord.session_meter.solar_kwh = 3.0
    seen = []

    async def _log(metrics, *, resumed_mid_session=False, closing_meter=None):
        seen.append(resumed_mid_session)

    async def _noop(metrics):
        return None

    coord._async_log_completed_session = _log
    coord._async_track_vehicle_energy = _noop
    coord._async_meter_session = lambda metrics: coord.session_meter.clear()

    asyncio.run(coord._async_on_metrics(_metrics()))

    assert seen == [True]


def test_an_empty_meter_does_not_mark_the_run_as_resumed(monkeypatch):
    coord = _coordinator(monkeypatch)
    seen = []

    async def _log(metrics, *, resumed_mid_session=False, closing_meter=None):
        seen.append(resumed_mid_session)

    async def _noop(metrics):
        return None

    coord._async_log_completed_session = _log
    coord._async_track_vehicle_energy = _noop
    coord._async_meter_session = lambda metrics: None

    asyncio.run(coord._async_on_metrics(_metrics()))

    assert seen == [False]


# --- frozen readings during a charge (#35, #118) ----------------------------------


def _charging_data(charging=True):
    return types.SimpleNamespace(do_charge=charging, work_state_debug="WORKING")


def test_readings_are_stale_only_during_a_charge_and_after_the_delay(monkeypatch):
    from tuya_ev_charger.const import FROZEN_READINGS_AFTER_S

    coord = _coordinator(monkeypatch)
    coord.data = _charging_data()
    coord._async_note_readings(_reading())

    coord.clock.now += FROZEN_READINGS_AFTER_S - 1
    assert coord.connection_health["readings_stale"] is False

    coord.clock.now += 1
    assert coord.connection_health["readings_stale"] is True
    assert coord.readings_unchanged_for_s() == FROZEN_READINGS_AFTER_S


def test_frozen_readings_at_rest_are_not_stale(monkeypatch):
    """A charger that is not charging serves old values all the time: nothing to flag."""
    coord = _coordinator(monkeypatch)
    coord.data = _charging_data(charging=False)
    coord.data.work_state_debug = "IDLEINS"
    coord._async_note_readings(_reading())
    coord.clock.now += 3600

    assert coord.connection_health["readings_stale"] is False


def test_a_refresh_clears_the_stale_flag(monkeypatch):
    coord = _coordinator(monkeypatch)
    coord.data = _charging_data()
    coord._async_note_readings(_reading())
    coord.clock.now += 600
    assert coord.connection_health["readings_stale"] is True

    coord._async_note_readings(_reading(voltage=231.0))

    assert coord.connection_health["readings_stale"] is False


def test_the_age_is_unknown_before_the_first_poll(monkeypatch):
    coord = _coordinator(monkeypatch)

    assert coord.readings_unchanged_for_s() is None
    assert coord.connection_health["readings_stale"] is False
