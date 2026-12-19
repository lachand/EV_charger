"""The `afyeev_v1` profile: AFYEEV single-phase chargers, firmware 2.0.0 (#110).

The payloads are the real reads of the capture taken while charging (interval 15 s,
Tuya app driving the charger): state on DP 3 in Tuya's standard vocabulary, setpoint
on DP 4, start/stop on DP 18, power on DP 9 as a whole number of kW, temperature on
DP 24. DP 25 and DP 1 (0.01 kWh) only move when a session ends, so a live read shows
the previous session's DP 25 while charging.

Every import is inside a function: the integration is only importable once the
session-scoped conftest fixture has set the path up.
"""

from __future__ import annotations

import asyncio

import pytest

BASE = {"10": 0, "14": "charge_now", "23": "2.0.0", "27": "online"}

# 00:22:04, charging at 16 A. DP 25 still holds the previous session (11.25 kWh).
CHARGING = {
    **BASE,
    "1": 3910,
    "3": "charger_charging",
    "4": 16,
    "5": 0,
    "9": 0,
    "18": True,
    "24": 17,
    "25": 1125,
}
# 00:22:50, power appears about 1.5 minutes after the start (3 kW at 16 A).
CHARGING_WITH_POWER = {**CHARGING, "5": 3, "9": 3}
# 00:24:51, the setpoint is 10 A: 2 kW.
CHARGING_AT_10A = {**CHARGING, "4": 10, "5": 2, "9": 2, "24": 18}
# 00:26:14, stopped from the app: DP 18 off, DP 3 on charger_end, the energy of the
# segment lands in DP 25 and in the lifetime counter.
STOPPED = {**CHARGING, "1": 3928, "3": "charger_end", "5": 0, "9": 0, "18": False, "25": 18}
# 00:27:07, started again: DP 3 is back on charging, DP 25 still the segment's 0.18.
RESTARTED = {**STOPPED, "3": "charger_charging", "18": True}
# After unplugging (reported by the user, 2026-12-04): charger_free.
UNPLUGGED = {**STOPPED, "3": "charger_free"}
# The idle dump of the issue, right after a 13.41 kWh session.
IDLE_DUMP = {
    "1": 2785,
    "3": "charger_end",
    "4": 16,
    "5": 0,
    "9": 0,
    "10": 0,
    "14": "charge_now",
    "18": False,
    "23": "2.0.0",
    "24": 16,
    "25": 1341,
    "27": "online",
}


def _decode(dps):
    from tuya_ev_charger.charger_metrics import decode_afyeev_metrics
    from tuya_ev_charger.dp_profile import DP_PROFILE_MAP

    return decode_afyeev_metrics(dps, DP_PROFILE_MAP["afyeev_v1"])


def test_a_charging_read_is_decoded():
    m = _decode(CHARGING_WITH_POWER)

    assert m.status == "charging"
    assert m.work_state_debug == "WORKING"
    assert m.do_charge is True
    assert m.current_target == 16
    assert m.total_power == pytest.approx(3.0)
    assert m.temperature == 17.0
    assert m.charger_info == {"sw_version": "2.0.0"}
    # The charger reports neither voltage nor current.
    assert m.phases == {}
    assert m.voltage_l1 == 0.0


def test_the_lifetime_energy_counter_is_read_in_kwh():
    assert _decode(CHARGING).total_energy_kwh == pytest.approx(39.10)
    assert _decode(STOPPED).total_energy_kwh == pytest.approx(39.28)
    assert _decode({k: v for k, v in CHARGING.items() if k != "1"}).total_energy_kwh is None


def test_the_lifetime_energy_survives_the_session_tracker():
    metrics = _run([(CHARGING, 15), (STOPPED, 15), (UNPLUGGED, 15)])

    assert [m.total_energy_kwh for m in metrics] == pytest.approx([39.10, 39.28, 39.28])


def test_the_power_follows_the_setpoint_in_whole_kw():
    assert _decode(CHARGING_AT_10A).total_power == pytest.approx(2.0)


def test_power_only_counts_while_charging():
    assert _decode({**CHARGING_WITH_POWER, "3": "charger_end", "18": True}).total_power == 0.0


@pytest.mark.parametrize(
    ("state", "switch", "status"),
    [
        ("charger_free", False, "idle"),
        ("charger_insert", False, "plugged_in"),
        ("charger_wait", True, "waiting"),
        ("charger_charging", True, "charging"),
        ("charger_pause", True, "paused"),
        # One word for a full car, a stop from the app and a stop written through
        # DP 18, which the charger switches off itself at the end of a session.
        ("charger_end", True, "charged"),
        ("charger_end", False, "charged"),
        ("charger_fault", True, "fault"),
    ],
)
def test_the_states_of_the_standard_vocabulary(state, switch, status):
    assert _decode({**BASE, "3": state, "4": 16, "18": switch}).status == status


def test_a_state_this_profile_does_not_know_is_kept_as_is():
    m = _decode({**BASE, "3": "something_new", "4": 16, "18": True})

    assert m.status is None
    assert m.work_state_debug == "SOMETHING_NEW"


def test_the_fault_bitmap_is_named():
    assert _decode({**CHARGING, "10": 1 << 6}).alarm == "earth_fault"


def test_the_assistant_recognises_the_layout_busy_or_idle():
    from tuya_ev_charger.profile_assistant import suggest_profile

    assert suggest_profile(CHARGING) == "afyeev_v1"
    assert suggest_profile(IDLE_DUMP) == "afyeev_v1"
    assert suggest_profile({**CHARGING, "3": "charger_free"}) == "afyeev_v1"


def test_the_assistant_keeps_the_other_layouts_on_their_own_profiles():
    from tuya_ev_charger.profile_assistant import suggest_profile

    qccdz = {"4": 16, "13": "controlpi_12v", "18": True, "3": "charger_free"}
    assert suggest_profile(qccdz) == "qccdz_v1"
    # DP 3 alone is generic: a bare status string with no setpoint is not enough.
    assert suggest_profile({"3": "charger_free"}) == "generic_v1"


# --- the session, rebuilt from counters that only move at the end ---------------


def _run(rows):
    """Feed (dps, seconds-since-previous[, command]) rows through one tracker.

    The command is what the integration just sent through DP 18: True (start) or
    False (stop); it is noted before the poll is read.
    """
    from tuya_ev_charger.afyeev_session import AfyeevSessionTracker

    tracker = AfyeevSessionTracker()
    out, now = [], 1_000.0
    for dps, gap, *command in rows:
        now += gap
        if command and command[0] is not None:
            tracker.note_command(command[0], now)
        out.append(tracker.apply(_decode(dps), dps, now))
    return out


def test_a_session_opens_at_zero_instead_of_showing_the_previous_one():
    first = _run([(CHARGING, 15)])[0]

    # DP 25 reads 11.25 kWh here, the previous session's.
    assert first.session_energy_kwh == 0.0
    assert first.last_session_energy_kwh is None


def test_a_stop_inside_the_session_adds_its_energy_and_keeps_it_open():
    metrics = _run(
        [(CHARGING, 15), (CHARGING_WITH_POWER, 15), (STOPPED, 15, False), (RESTARTED, 15)]
    )

    assert metrics[2].session_energy_kwh == pytest.approx(0.18)
    assert metrics[2].last_session_energy_kwh is None  # a stop is not the end
    assert metrics[3].session_energy_kwh == pytest.approx(0.18)


def test_the_session_closes_on_unplug_and_is_repeated_until_the_next_one():
    rows = [(CHARGING, 15)] * 2 + [(STOPPED, 15, False), (RESTARTED, 15), (RESTARTED, 15)]
    rows += [(UNPLUGGED, 15), (UNPLUGGED, 15), (UNPLUGGED, 15)]
    metrics = _run(rows)

    closed = metrics[5]
    assert closed.last_session_energy_kwh == pytest.approx(0.18)
    # Seconds between polls that follow a charging poll: 15 s before the stop, none
    # while it was stopped, then 15 s before the next poll and 15 s up to the unplug.
    assert closed.last_session_duration_s == 60
    # Every later poll repeats the same record, so the history logs it once.
    assert metrics[6].last_session_energy_kwh == closed.last_session_energy_kwh
    assert metrics[7].last_session_duration_s == closed.last_session_duration_s


def test_a_new_charge_starts_a_new_session():
    metrics = _run([(CHARGING, 15), (STOPPED, 15), (UNPLUGGED, 15), (CHARGING_WITH_POWER, 15)])

    assert metrics[2].last_session_energy_kwh == pytest.approx(0.18)
    assert metrics[3].session_energy_kwh == 0.0
    assert metrics[3].last_session_energy_kwh is None


def test_a_car_that_ends_its_own_charge_closes_the_session():
    full = {**STOPPED, "18": True}  # charger_end with the switch still on

    metrics = _run([(CHARGING, 15), (full, 15)])

    assert metrics[1].status == "charged"
    assert metrics[1].last_session_energy_kwh == pytest.approx(0.18)


def test_the_night_charge_of_110_closes_with_its_energy():
    # The car reached its target: charger_end and DP 18 off, DP 1 moved in steps
    # during the charge, DP 25 holds the session at the end, then resets to 0.
    step = {**CHARGING_WITH_POWER, "25": 0}
    rows = [(step, 15), ({**step, "1": 3910 + 169}, 1800), ({**step, "1": 3910 + 338}, 1800)]
    ended = {**step, "1": 3910 + 788, "3": "charger_end", "5": 0, "9": 0, "18": False, "25": 788}
    rows += [(ended, 15), (ended, 15), ({**ended, "25": 0}, 21600)]

    metrics = _run(rows)

    assert metrics[2].session_energy_kwh == pytest.approx(3.38)
    assert metrics[3].status == "charged"
    assert metrics[3].last_session_energy_kwh == pytest.approx(7.88)
    # Repeated on later polls, and DP 25 resetting to 0 changes nothing.
    assert metrics[4].last_session_energy_kwh == pytest.approx(7.88)
    assert metrics[5].last_session_energy_kwh == pytest.approx(7.88)


def test_a_stop_sent_by_the_integration_reads_paused_and_keeps_the_session_open():
    metrics = _run(
        [
            (CHARGING, 15, None),
            (CHARGING, 15, False),  # the stop is written, DP 3 has not moved yet
            (STOPPED, 15, None),
            (STOPPED, 15, None),
            (CHARGING, 15, True),  # restarted
            (CHARGING, 15, None),
        ]
    )

    assert [m.status for m in metrics] == [
        "charging",
        "charging",
        "paused",
        "paused",
        "charging",
        "charging",
    ]
    assert all(m.last_session_energy_kwh is None for m in metrics)


def test_the_stop_is_over_once_the_charger_has_moved_on():
    metrics = _run(
        [
            (CHARGING, 15, None),
            (STOPPED, 15, False),
            (CHARGING, 15, None),
            (STOPPED, 15, None),  # the car ends its own charge, not our stop
        ]
    )

    assert [m.status for m in metrics] == ["charging", "paused", "charging", "charged"]
    assert metrics[3].last_session_energy_kwh == pytest.approx(0.18)


def test_a_gap_longer_than_a_stall_is_not_counted_as_charging_time():
    metrics = _run([(CHARGING, 15), (CHARGING, 15), (CHARGING, 3600), (UNPLUGGED, 15)])

    # 15 s counted, the hour-long gap not, then 15 s up to the unplug.
    assert metrics[3].last_session_duration_s == 30


def test_a_session_without_energy_leaves_no_record():
    quiet = {**STOPPED, "1": 3910, "25": 1125}

    metrics = _run([(CHARGING, 15), (quiet, 15), ({**quiet, "3": "charger_free"}, 15)])

    assert metrics[2].last_session_energy_kwh is None


def test_without_the_lifetime_counter_the_final_session_figure_is_used():
    no_total = {k: v for k, v in CHARGING.items() if k != "1"}
    ended = {k: v for k, v in UNPLUGGED.items() if k != "1"}

    metrics = _run([(no_total, 15), (ended, 15)])

    assert metrics[0].session_energy_kwh is None  # unknown while charging
    assert metrics[1].last_session_energy_kwh == pytest.approx(0.18)


def test_an_idle_charger_seen_for_the_first_time_shows_its_last_session():
    idle = {**IDLE_DUMP, "3": "charger_free"}

    m = _run([(idle, 15)])[0]

    assert m.session_energy_kwh == pytest.approx(13.41)
    # Not a session this run saw, so not one to log.
    assert m.last_session_energy_kwh is None


# --- through the client ----------------------------------------------------------


class _FakeDevice:
    def __init__(self, dps):
        self._dps = dict(dps)
        self.set_calls: list[tuple[str, object]] = []

    def status(self):
        return {"dps": self._dps}

    def set_value(self, dp_id, value):
        self.set_calls.append((dp_id, value))
        self._dps[dp_id] = value  # echo it back, so read-back verification matches
        return {"dps": {dp_id: value}}


def _client(dps, **kwargs):
    from tuya_ev_charger.tuya_ev_charger import TuyaEVChargerClient

    client = TuyaEVChargerClient(
        "dev", "1.2.3.4", "key", "3.5", charger_profile="afyeev_v1", **kwargs
    )
    client._device = _FakeDevice(dps)
    return client


def test_the_client_decodes_with_the_afyeev_decoder():
    metrics = asyncio.run(_client(CHARGING_WITH_POWER).async_get_metrics())

    assert metrics is not None
    assert metrics.status == "charging"
    assert metrics.total_power == pytest.approx(3.0)


@pytest.mark.parametrize("enabled", [True, False])
def test_start_and_stop_write_the_bool_on_dp18(enabled):
    client = _client(CHARGING)

    assert asyncio.run(client.async_set_charge_enabled(enabled)) is True
    assert client._device.set_calls == [("18", enabled)]


def test_a_stop_through_the_client_reads_paused_then_a_start_clears_it():
    client = _client(STOPPED)

    assert asyncio.run(client.async_set_charge_enabled(False)) is True
    assert asyncio.run(client.async_get_metrics()).status == "paused"
    assert asyncio.run(client.async_set_charge_enabled(True)) is True
    client._device._dps = dict(CHARGING)
    assert asyncio.run(client.async_get_metrics()).status == "charging"


def test_a_stop_that_is_not_accepted_does_not_change_the_reading():
    client = _client(STOPPED)
    client._device.set_value = lambda dp, value: {"Error": "Check device key", "Err": "914"}

    assert asyncio.run(client.async_set_charge_enabled(False)) is False
    assert asyncio.run(client.async_get_metrics()).status == "charged"


def test_the_setpoint_goes_to_dp4():
    client = _client(CHARGING)

    assert asyncio.run(client.async_set_charge_current(10)) is True
    assert client._device.set_calls == [("4", 10)]


def test_the_charger_limit_is_16a_unless_the_user_sets_another():
    default = asyncio.run(_client(CHARGING).async_get_metrics())
    set_to_32 = asyncio.run(_client(CHARGING, max_current_a=32).async_get_metrics())

    assert default is not None
    assert default.max_current_cfg == 16
    assert set_to_32 is not None
    assert set_to_32.max_current_cfg == 32


# --- a partial read must not blank the readings (#110) ----------------------------


def test_a_partial_read_keeps_the_last_state_energies_and_setpoint():
    """ahyear saw Status, the energies and the setpoint go unknown for one poll, and the
    temperature read 0.0: the poll had come back without most DPs."""
    client = _client(CHARGING_WITH_POWER)
    complete = asyncio.run(client.async_get_metrics())

    client._device._dps = {"27": "online"}  # the module answered with one DP
    partial = asyncio.run(client.async_get_metrics())

    assert partial.status == complete.status == "charging"
    assert partial.current_target == complete.current_target
    assert partial.temperature == complete.temperature != 0.0
    assert partial.total_energy_kwh == complete.total_energy_kwh


def test_a_partial_read_is_completed_with_what_it_does_carry():
    client = _client(CHARGING_WITH_POWER)
    asyncio.run(client.async_get_metrics())

    client._device._dps = {"24": 21}  # a new temperature, nothing else
    assert asyncio.run(client.async_get_metrics()).temperature == 21.0


def test_a_charger_that_keeps_answering_partially_is_shown_as_it_answers():
    from tuya_ev_charger.tuya_ev_charger import MAX_PARTIAL_POLLS

    client = _client(CHARGING_WITH_POWER)
    asyncio.run(client.async_get_metrics())
    client._device._dps = {"27": "online"}

    for _ in range(MAX_PARTIAL_POLLS):
        assert asyncio.run(client.async_get_metrics()).status == "charging"
    assert asyncio.run(client.async_get_metrics()).status != "charging"


def test_a_complete_read_after_a_partial_one_starts_over():
    from tuya_ev_charger.tuya_ev_charger import MAX_PARTIAL_POLLS

    client = _client(CHARGING_WITH_POWER)
    asyncio.run(client.async_get_metrics())
    client._device._dps = {"27": "online"}
    for _ in range(MAX_PARTIAL_POLLS - 1):
        asyncio.run(client.async_get_metrics())
    client._device._dps = dict(CHARGING_WITH_POWER)
    asyncio.run(client.async_get_metrics())

    client._device._dps = {"27": "online"}
    for _ in range(MAX_PARTIAL_POLLS):
        assert asyncio.run(client.async_get_metrics()).status == "charging"


def test_a_first_read_that_is_partial_is_not_invented():
    client = _client({"27": "online"})
    assert asyncio.run(client.async_get_metrics()).status is None


def test_a_profile_without_a_state_dp_is_never_partial():
    """A depow on firmware 1.9.22 has no DP 109 at all (#113): nothing to compare."""
    from tuya_ev_charger.tuya_ev_charger import TuyaEVChargerClient

    client = TuyaEVChargerClient("dev", "1.2.3.4", "key", "3.5", charger_profile="depow_v2")
    first = {"101": 204, "150": 8, "152": 16}
    assert client._complete_partial_payload(first) == first
    assert client._complete_partial_payload({"150": 6}) == {"150": 6}


def test_a_stop_that_the_charger_never_followed_does_not_turn_a_later_end_into_paused():
    # The stop was sent while the car was not drawing (DP 3 never reached charger_end).
    # Minutes later the car ends its own session: that is a charged session, not a stop
    # of ours (#110: two micro-sessions that stayed "paused" and kept their cost back).
    metrics = _run([(CHARGING, 15), (CHARGING, 15, False), (STOPPED, 400)])

    assert metrics[2].status == "charged"


def test_a_stop_that_reaches_the_charger_in_the_usual_delay_still_reads_paused():
    metrics = _run([(CHARGING, 15), (CHARGING, 15, False), (STOPPED, 20)])

    assert metrics[2].status == "paused"
