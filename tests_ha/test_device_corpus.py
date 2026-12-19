"""Every charger we have a real capture of loads cleanly on a real Home Assistant.

`tests_ha/devices/*.json` holds the DPs of chargers that people reported (the issue is
named in each file). One test loads each of them, as the integration would from the
config flow, and checks what must hold for *any* device:

- the entry loads and no platform fails to add an entity (the failure that made the
  current number entities unavailable on a Kolanky, #136, is an `Error adding entity`
  in the log, not a test failure of its own);
- nothing from the integration logs an error while it sets up and polls once;
- the current number entities, where the charger has a current at all, are available
  with a range whose minimum does not exceed its maximum;
- no entity an earlier version created has disappeared or changed its id (the
  snapshot in `snapshots/entities.json`): an update must not silently remove the
  entities of an installed charger, which would orphan its history and automations.

To add a charger: drop its DPs in a new file in `devices/` (the diagnostics of the issue
have them under `raw_dps`) and run once with `UPDATE_SNAPSHOTS=1`. To change entities on
purpose, run with `UPDATE_SNAPSHOTS=1` and say so in the changelog.
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ev_charger.const import DOMAIN

from .conftest import FakeDevice

HERE = pathlib.Path(__file__).parent
DEVICES = sorted((HERE / "devices").glob("*.json"))
SNAPSHOT = HERE / "snapshots" / "entities.json"
DEVICE_ID = "bf0123456789abcdef"


def _load(path: pathlib.Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _suffix(unique_id: str) -> str:
    """The part of a unique id that does not depend on the test's device id."""
    return unique_id.removeprefix(DEVICE_ID).lstrip("_")


@pytest.fixture(scope="module")
def snapshot() -> dict[str, Any]:
    return json.loads(SNAPSHOT.read_text(encoding="utf-8")) if SNAPSHOT.exists() else {}


@pytest.mark.parametrize("path", DEVICES, ids=[p.stem for p in DEVICES])
async def test_a_reported_charger_loads_cleanly(
    path: pathlib.Path,
    hass: HomeAssistant,
    fake_charger: type[FakeDevice],
    caplog: pytest.LogCaptureFixture,
    snapshot: dict[str, Any],
) -> None:
    device = _load(path)
    fake_charger.dps = dict(device["dps"])
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        data={
            "host": "192.168.1.50",
            "device_id": DEVICE_ID,
            "local_key": "0123456789abcdef",
            "protocol_version": device["protocol_version"],
            "charger_profile": device["profile"],
        },
    )
    entry.add_to_hass(hass)

    with caplog.at_level(logging.WARNING):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED, device["name"]
    failures = [
        r.getMessage()
        for r in caplog.records
        if r.levelno >= logging.ERROR
        and (
            r.name.startswith("custom_components.tuya_ev_charger")
            or "Error adding entity" in r.getMessage()
        )
    ]
    assert not failures, failures

    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert entries

    for number in (e for e in entries if e.domain == "number" and e.disabled_by is None):
        if not number.unique_id.endswith(("_charge_current", "_max_comfort_current")):
            continue
        state = hass.states.get(number.entity_id)
        assert state is not None and state.state != "unavailable", (
            number.unique_id,
            device["name"],
        )
        assert float(state.attributes["min"]) <= float(state.attributes["max"]), number.unique_id

    current = {f"{e.domain}:{_suffix(e.unique_id)}": e.disabled_by is None for e in entries}
    if os.environ.get("UPDATE_SNAPSHOTS"):
        stored = json.loads(SNAPSHOT.read_text(encoding="utf-8")) if SNAPSHOT.exists() else {}
        stored[path.stem] = dict(sorted(current.items()))
        SNAPSHOT.write_text(
            json.dumps(dict(sorted(stored.items())), indent=1) + "\n", encoding="utf-8"
        )
        return

    assert path.stem in snapshot, (
        f"no snapshot for {path.stem}: run with UPDATE_SNAPSHOTS=1 to record its entities"
    )
    missing = sorted(set(snapshot[path.stem]) - set(current))
    assert not missing, f"entities that an earlier version created are gone: {missing}"
    now_disabled = sorted(
        k for k, on in snapshot[path.stem].items() if on and not current.get(k, False)
    )
    assert not now_disabled, f"entities that were enabled are now disabled: {now_disabled}"
