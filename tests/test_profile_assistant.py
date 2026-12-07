"""The profile assistant: which profile fits a raw read, and what it can propose.

An unknown layout must never be dressed up as a known one. A renumbered DP 102
layout can be re-mapped with a JSON; a scalar layout no decoder reads cannot, and
the assistant says so instead of producing a mapping that decodes nothing.

Every import is inside a function: the integration is only importable once the
session-scoped conftest fixture has set the path up.
"""

from __future__ import annotations

import json

import pytest

QCCDZ = {"4": 16, "13": "controlpi_12v", "18": True, "38": "charger_free"}
BLOB = json.dumps({"L1": [2300, 0, 0], "L2": [2300, 0, 0], "L3": [2300, 0, 0]})
# The AFYEEV capture of #110: standard work-state vocabulary on DP 3, setpoint on DP 4.
AFYEEV = {"3": "charger_charging", "4": 16, "9": 3, "18": True, "25": 1125}


def _candidates(**by_role):
    roles = ("metrics", "charger_info", "do_charge", "current_target", "work_state_debug")
    return {role: by_role.get(role, []) for role in roles}


def test_a_layout_that_matches_nothing_is_none_not_generic():
    from tuya_ev_charger.profile_assistant import match_builtin_profile, suggest_profile

    assert match_builtin_profile({"1": True}) is None
    assert suggest_profile({"1": True}) == "generic_v1"


def test_a_known_layout_is_matched():
    from tuya_ev_charger.profile_assistant import match_builtin_profile

    assert match_builtin_profile(QCCDZ) == "qccdz_v1"


@pytest.mark.parametrize(
    ("selected", "dps", "expected"),
    [
        ("depow_v2", QCCDZ, "qccdz_v1"),
        ("depow_v2", {"1": True}, "depow_v2"),
        ("depow_v2", None, "depow_v2"),
        ("feyree_v1", QCCDZ, "feyree_v1"),
        ("custom_json", QCCDZ, "custom_json"),
    ],
)
def test_only_the_untouched_default_gives_way_to_a_recognised_layout(selected, dps, expected):
    from tuya_ev_charger.profile_assistant import profile_for_new_entry

    assert profile_for_new_entry(selected, dps) == expected


def test_a_shipped_profile_needs_no_mapping():
    from tuya_ev_charger.profile_assistant import propose_mapping

    proposal = propose_mapping(QCCDZ, _candidates())

    assert proposal["kind"] == "builtin"
    assert proposal["profile"] == "qccdz_v1"


def test_a_renumbered_blob_layout_gets_a_usable_json_draft():
    from tuya_ev_charger.dp_profile import validate_custom_dp_profile
    from tuya_ev_charger.profile_assistant import propose_mapping

    dps = {"7": BLOB, "8": True, "9": 16, "10": "WORKING"}
    proposal = propose_mapping(
        dps,
        _candidates(
            metrics=["7"],
            do_charge=["8"],
            current_target=["9"],
            work_state_debug=["10"],
        ),
    )

    assert proposal["kind"] == "custom_json"
    draft = proposal["charger_profile_json"]
    assert draft == {
        "metrics": "7",
        "do_charge": "8",
        "current_target": "9",
        "work_state_debug": "10",
    }
    assert validate_custom_dp_profile(json.dumps(draft)) is None
    assert proposal["missing_roles"] == ["charger_info"]


def test_an_ambiguous_role_is_left_out_rather_than_guessed():
    from tuya_ev_charger.profile_assistant import propose_mapping

    dps = {"7": BLOB, "8": True, "11": False}
    proposal = propose_mapping(dps, _candidates(metrics=["7"], do_charge=["8", "11"]))

    assert proposal["kind"] == "custom_json"
    assert "do_charge" not in proposal["charger_profile_json"]
    assert "do_charge" in proposal["missing_roles"]


def test_a_scalar_layout_no_decoder_reads_is_evidence_only():
    from tuya_ev_charger.profile_assistant import propose_mapping

    proposal = propose_mapping(AFYEEV, _candidates(do_charge=["18"], current_target=["4"]))

    assert proposal["kind"] == "draft_only"
    assert "charger_profile_json" not in proposal
    assert proposal["guesses"] == {
        "status_text": ["3"],
        "current_setpoint": ["4"],
        "on_off_flag": ["18"],
    }
    assert "capture_dps.py" in proposal["note"]
