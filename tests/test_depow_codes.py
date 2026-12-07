"""The depow state and protection codes (#113): DEPOW's own table, nothing guessed."""

from __future__ import annotations

import pytest


@pytest.mark.parametrize(
    ("code", "state"),
    [
        (101, "SLEEP"),
        (200, "IDLEINS"),
        (201, "STOP"),
        (202, "WAIT"),
        (204, "PAUSE"),
        (300, "WORKING"),
        (400, "ERRORPAUSE"),
        (507, "ERRORPAUSE"),
    ],
)
def test_a_work_code_maps_to_the_state_word_with_the_same_meaning(code, state):
    from tuya_ev_charger.depow_codes import state_from_work_code

    assert state_from_work_code(code) == state


@pytest.mark.parametrize("code", [None, 0, 1, 205, 399, 999])
def test_a_code_the_table_does_not_list_is_left_alone(code):
    from tuya_ev_charger.depow_codes import state_from_work_code

    assert state_from_work_code(code) is None


@pytest.mark.parametrize(
    ("alarm", "code"),
    [
        ('{"t":"2026-12-01 09:00:32","v":400}', 400),
        ('{"t": "x", "v": "501"}', 501),
        ("402", 402),
        ('{"v":null}', None),
        ('{"code":3}', None),
        ("not json", None),
        ("", None),
        (None, None),
    ],
)
def test_the_code_is_read_out_of_an_alarm(alarm, code):
    from tuya_ev_charger.depow_codes import alarm_code

    assert alarm_code(alarm) == code


def test_a_known_code_has_a_reason_and_an_unknown_one_does_not():
    from tuya_ev_charger.depow_codes import alarm_reason

    assert alarm_reason(400) == "overcurrent_protection"
    assert alarm_reason(504) == "control_pilot_fault"
    assert alarm_reason(401) == "overvoltage_protection"
    assert alarm_reason(999) is None
    assert alarm_reason(None) is None


def test_a_protection_code_makes_an_alarm_in_the_shape_dp_104_uses():
    from tuya_ev_charger.depow_codes import alarm_code, protection_alarm

    assert protection_alarm(400) == '{"v":400}'
    assert alarm_code(protection_alarm(504)) == 504


@pytest.mark.parametrize("code", [None, 101, 200, 204, 300, 399, 999])
def test_a_normal_state_is_never_an_alarm(code):
    from tuya_ev_charger.depow_codes import protection_alarm

    assert protection_alarm(code) is None
