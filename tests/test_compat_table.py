"""The compatibility tables of the README come from one data file.

`docs/compatible-chargers.json` is the source and `tools/compat_table.py` renders it
into the README. These tests fail when the README was edited by hand, when a table
names a profile the integration does not have, and when the feature matrix claims
something the profile's own DP mapping contradicts.

Every import of the integration is inside a function: it is only importable once the
session-scoped conftest fixture has set the path up.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = json.loads((ROOT / "docs" / "compatible-chargers.json").read_text(encoding="utf-8"))


def _tool():
    spec = importlib.util.spec_from_file_location(
        "compat_table", ROOT / "tools" / "compat_table.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_readme_tables_are_the_rendering_of_the_data_file():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert _tool().render_readme(readme, DATA) == readme, (
        "README.md differs from docs/compatible-chargers.json: run "
        "`python tools/compat_table.py` (edit the JSON, not the README tables)"
    )


def test_every_profile_named_in_the_tables_exists():
    from tuya_ev_charger.const import CHARGER_PROFILES

    named = {name for row in DATA["supported"] for name in row["profiles"]}
    named |= {name for column in DATA["matrix"]["columns"] for name in column["profiles"]}

    assert named <= set(CHARGER_PROFILES), sorted(named - set(CHARGER_PROFILES))


def test_every_built_in_profile_is_in_the_matrix():
    from tuya_ev_charger.const import CHARGER_PROFILES

    in_matrix = {name for column in DATA["matrix"]["columns"] for name in column["profiles"]}
    # custom_json is the user's own mapping: there is nothing to list.
    assert in_matrix == set(CHARGER_PROFILES) - {"custom_json"}


def test_a_supported_row_has_a_known_status_and_a_profile():
    for row in DATA["supported"]:
        assert row["status"] in _tool().STATUS_LABELS, row["charger"]
        assert row["profiles"], row["charger"]


def test_issue_references_look_like_issue_numbers():
    for row in [*DATA["supported"], *DATA["not_supported"]]:
        for ref in row.get("refs", []):
            # A reference is either an issue number or a short plain-text note.
            assert re.fullmatch(r"#\d+", ref) or not ref.startswith("#"), (row["charger"], ref)


def test_no_charger_is_both_supported_and_not_supported():
    supported = {row["charger"] for row in DATA["supported"]}
    unsupported = {row["charger"] for row in DATA["not_supported"]}

    assert not supported & unsupported


@pytest.mark.parametrize("feature", ["Schedule, NFC"])
def test_the_matrix_agrees_with_the_profiles_own_mapping(feature):
    from tuya_ev_charger.dp_profile import DP_PROFILE_MAP

    row = next(r for r in DATA["matrix"]["rows"] if r["feature"] == feature)
    for column, cell in zip(DATA["matrix"]["columns"], row["cells"], strict=True):
        for name in column["profiles"]:
            profile = DP_PROFILE_MAP[name]
            has_it = bool(profile.schedule) and bool(profile.nfc_cfg)
            assert (cell == "✅") == has_it, (name, cell)
