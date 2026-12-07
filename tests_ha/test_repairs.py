"""The wrong-profile repair, from the poll that notices it to the fix the user confirms.

Run through Home Assistant's real issue registry and repairs HTTP API, so the issue
id, the `is_fixable` flag, the translation keys and the platform's `async_create_fix_flow`
signature are all exercised, none of them stubbed.
"""

from __future__ import annotations

from http import HTTPStatus

from homeassistant.components.repairs.issue_handler import async_process_repairs_platforms
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.tuya_ev_charger.const import DOMAIN
from custom_components.tuya_ev_charger.coordinator import PROFILE_MISMATCH_POLLS

from .conftest import QCCDZ_IDLE, FakeDevice


async def _wrongly_configured_charger(
    hass: HomeAssistant, fake_charger: type[FakeDevice], dps: dict
) -> MockConfigEntry:
    """A qccdz-layout charger set up on the depow_v2 profile, polled until it is noticed."""
    fake_charger.dps = dict(dps)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="bf0123456789abcdef",
        data={
            "host": "192.168.1.50",
            "device_id": "bf0123456789abcdef",
            "local_key": "0123456789abcdef",
            "protocol_version": "3.5",
            "charger_profile": "depow_v2",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator
    for _ in range(PROFILE_MISMATCH_POLLS):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    return entry


def _issues(hass: HomeAssistant) -> dict[str, ir.IssueEntry]:
    return {
        issue_id: issue
        for (domain, issue_id), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN
    }


async def test_a_profile_that_decodes_nothing_becomes_a_fixable_repair(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    entry = await _wrongly_configured_charger(hass, fake_charger, QCCDZ_IDLE)

    issues = _issues(hass)
    assert list(issues) == [f"profile_mismatch_suggested_{entry.entry_id}"]
    issue = next(iter(issues.values()))
    assert issue.is_fixable
    assert issue.translation_placeholders == {"profile": "depow_v2", "suggested": "qccdz_v1"}


async def test_confirming_the_repair_switches_the_profile_and_clears_the_issue(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    fake_charger: type[FakeDevice],
) -> None:
    entry = await _wrongly_configured_charger(hass, fake_charger, QCCDZ_IDLE)
    assert await async_setup_component(hass, "repairs", {})
    await async_process_repairs_platforms(hass)
    client = await hass_client()
    (issue_id,) = _issues(hass)

    start = await client.post(
        "/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id}
    )
    assert start.status == HTTPStatus.OK
    flow = await start.json()
    assert flow["step_id"] == "confirm"
    assert flow["description_placeholders"] == {"profile": "qccdz_v1", "current": "depow_v2"}
    # Nothing changes until the user confirms.
    assert "charger_profile" not in entry.options

    done = await client.post(f"/api/repairs/issues/fix/{flow['flow_id']}", json={})
    assert done.status == HTTPStatus.OK
    assert (await done.json())["type"] == "create_entry"
    await hass.async_block_till_done()

    assert entry.options["charger_profile"] == "qccdz_v1"
    assert entry.state is ConfigEntryState.LOADED
    assert _issues(hass) == {}
    # Reloaded on the right profile, the charger now decodes.
    assert "idle" in {s.state for s in hass.states.async_all("sensor")}


async def test_a_charger_nothing_fits_keeps_the_plain_notice(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    entry = await _wrongly_configured_charger(hass, fake_charger, {"1": True})

    issues = _issues(hass)
    assert list(issues) == [f"profile_mismatch_{entry.entry_id}"]
    assert not next(iter(issues.values())).is_fixable
