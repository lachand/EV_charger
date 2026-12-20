"""The refresh experiments of tools/capture_dps.py (#35, #118, #139).

The tool runs on a user's PC against a real charger. These tests only check that the two
experiments send what they claim to, and that a failing charger never aborts a capture.
"""

from __future__ import annotations

import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _tool():
    spec = importlib.util.spec_from_file_location("capture_dps", ROOT / "tools" / "capture_dps.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Device:
    def __init__(self, set_reply=None, fail=False):
        self.updated: list = []
        self.written: list = []
        self._set_reply = set_reply
        self._fail = fail

    def updatedps(self, index):
        if self._fail:
            raise OSError("socket")
        self.updated.append(index)

    def set_value(self, dp, value):
        if self._fail:
            raise OSError("socket")
        self.written.append((dp, value))
        return self._set_reply


def test_updatedps_asks_for_the_three_cached_dps():
    tool = _tool()
    device = _Device()

    assert tool.send_updatedps(device) is True
    assert device.updated == [[102, 106, 109]]


def test_the_refresh_write_is_dp_188_true_and_nothing_else():
    tool = _tool()
    device = _Device()

    assert tool.write_refresh_dp(device) is True
    assert device.written == [("188", True)]


def test_a_refused_refresh_write_reads_as_not_sent(capsys):
    tool = _tool()

    assert tool.write_refresh_dp(_Device(set_reply={"Error": "no", "Err": "905"})) is False
    assert "write failed" in capsys.readouterr().out


def test_a_failing_charger_never_aborts_the_capture(capsys):
    tool = _tool()
    device = _Device(fail=True)

    assert tool.send_updatedps(device) is False
    assert tool.write_refresh_dp(device) is False
    assert "failed" in capsys.readouterr().out


def test_the_setpoint_is_written_back_with_its_own_value():
    tool = _tool()
    device = _Device()

    assert tool.write_setpoint_back(device, {"150": 10, "109": "PAUSE"}) is True
    assert device.written == [("150", 10)]


def test_nothing_is_written_back_when_the_read_has_no_setpoint(capsys):
    tool = _tool()
    device = _Device()

    assert tool.write_setpoint_back(device, {"109": "PAUSE"}) is False
    assert tool.write_setpoint_back(device, {"150": True}) is False
    assert device.written == []
    assert "nothing to write back" in capsys.readouterr().out


def test_a_failing_setpoint_write_never_aborts_the_capture(capsys):
    tool = _tool()

    assert tool.write_setpoint_back(_Device(fail=True), {"150": 10}) is False
    assert tool.write_setpoint_back(_Device(set_reply={"Error": "no"}), {"150": 10}) is False
    assert capsys.readouterr().out.count("write failed") == 2


def test_refresh_dps_takes_numbers_and_ranges():
    tool = _tool()

    assert tool.parse_dp_list("102, 106,109") == (102, 106, 109)
    assert tool.parse_dp_list("1-5,3,10") == (1, 2, 3, 4, 5, 10)


def test_a_bad_refresh_list_is_refused_with_a_reason():
    import argparse

    import pytest

    tool = _tool()
    for bad in ("", "abc", "0", "5-3", "1-999", "1,,x"):
        with pytest.raises(argparse.ArgumentTypeError):
            tool.parse_dp_list(bad)


def test_updatedps_can_ask_for_other_dps_than_the_depow_three():
    tool = _tool()
    device = _Device()

    assert tool.send_updatedps(device, (1, 2, 5)) is True
    assert device.updated == [[1, 2, 5]]
