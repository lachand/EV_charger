"""Tests against a real Home Assistant, through pytest-homeassistant-custom-component.

`tests/` runs the integration against hand-written stubs of Home Assistant: fast and
independent of its version, but blind to anything the stubs do not model (the flow
manager, the issue registry, the repairs platform, translations, entity setup). This
suite loads the real thing, with only the network edge faked: `tinytuya.Device`.

It must run on its own, `pytest -c tests_ha/pytest.ini`: the stubs of `tests/` replace
`homeassistant` in `sys.modules`, so the two suites cannot share a process.
"""

from __future__ import annotations

import pathlib
import sys
from typing import Any, ClassVar

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load `custom_components/tuya_ev_charger` from this repo."""


# The capture taken while charging in #110 (AFYEEV, firmware 2.0.0).
AFYEEV_CHARGING: dict[str, Any] = {
    "1": 3910,
    "3": "charger_charging",
    "4": 16,
    "5": 3,
    "9": 3,
    "10": 0,
    "14": "charge_now",
    "18": True,
    "23": "2.0.0",
    "24": 17,
    "25": 1125,
    "27": "online",
}
# A dé charger on Tuya's standard qccdz layout, idle (#115, #46).
QCCDZ_IDLE: dict[str, Any] = {"4": 16, "13": "controlpi_12v", "18": True, "38": "not_plugged_in"}


class FakeDevice:
    """Stands in for `tinytuya.Device`: answers a status read with fixed DPs."""

    dps: ClassVar[dict[str, Any]] = {}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.set_calls: list[tuple[str, Any]] = []

    def __getattr__(self, name: str) -> Any:
        # set_socketTimeout, set_version, close, ... : tuning calls with no effect here.
        return lambda *args, **kwargs: None

    def status(self) -> dict[str, Any]:
        return {"dps": dict(type(self).dps)}

    def set_value(self, dp_id: str, value: Any) -> dict[str, Any]:
        self.set_calls.append((dp_id, value))
        type(self).dps[dp_id] = value
        return {"dps": {dp_id: value}}


@pytest.fixture
def fake_charger(monkeypatch: pytest.MonkeyPatch) -> type[FakeDevice]:
    """Make every `tinytuya.Device` the integration builds a `FakeDevice`."""
    import tinytuya

    class _Device(FakeDevice):
        dps: ClassVar[dict[str, Any]] = {}

    monkeypatch.setattr(tinytuya, "Device", _Device)
    return _Device
