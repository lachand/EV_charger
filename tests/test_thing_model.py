"""The Thing Model of the charger, and its comparison with a local read."""

from __future__ import annotations

import json
import pathlib

import pytest

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "thing_model_000003s9mj.json"


@pytest.fixture
def parsed():
    from tuya_ev_charger.thing_model import parse_thing_model

    return parse_thing_model(json.loads(FIXTURE.read_text(encoding="utf-8")))


def test_the_model_of_a_real_charger_is_read_whole(parsed):
    assert parsed["model_id"] == "000003s9mj"
    by_dp = {p["dp"]: p for p in parsed["properties"]}
    assert len(by_dp) == 31
    assert [p["dp"] for p in parsed["properties"]] == sorted(by_dp)
    assert by_dp[109]["type"] == "enum" and "WORKING" in by_dp[109]["range"]
    assert by_dp[188]["code"] == "x_heartbeat" and by_dp[188]["access"] == "rw"
    assert by_dp[190]["type"] == "bool"
    assert by_dp[150]["type"] == "value" and by_dp[150]["min"] <= 6


def test_the_vendor_text_is_kept_but_bounded(parsed):
    heartbeat = next(p for p in parsed["properties"] if p["dp"] == 188)
    assert heartbeat["name"]
    assert all(len(p.get("description", "")) <= 120 for p in parsed["properties"])


@pytest.mark.parametrize("payload", [None, {}, {"result": {}}, {"result": {"model": "{broken"}}])
def test_an_answer_without_a_model_is_refused(payload):
    from tuya_ev_charger.thing_model import parse_thing_model

    with pytest.raises(ValueError):
        parse_thing_model(payload)


def test_a_model_given_as_a_dict_is_accepted():
    from tuya_ev_charger.thing_model import parse_thing_model

    model = {"modelId": "m", "services": [{"properties": [{"abilityId": 7, "code": "c"}]}]}
    assert parse_thing_model({"result": {"model": model}})["properties"][0]["dp"] == 7


def test_the_comparison_names_what_is_missing_on_each_side(parsed):
    from tuya_ev_charger.thing_model import compare_with_read

    read = {"101": 204, "109": "WORKING", "150": 10, "999": 1, "ip": "x"}
    result = compare_with_read(parsed, read)

    assert result["reported_not_in_model"] == ["999", "ip"]
    assert 188 in {d["dp"] for d in result["in_model_not_reported"]}
    assert 109 not in {d["dp"] for d in result["in_model_not_reported"]}
    assert result["mismatches"] == []


@pytest.mark.parametrize(
    ("dp", "value", "expected"),
    [
        ("150", 500, "above"),
        ("150", 0, "below"),
        ("150", "6", "expected a number"),
        ("109", "ASLEEP", "not one of"),
        ("190", "yes", "expected a boolean"),
        ("102", 5, "expected a string"),
    ],
)
def test_a_value_the_model_does_not_allow_is_flagged(parsed, dp, value, expected):
    from tuya_ev_charger.thing_model import compare_with_read

    mismatches = compare_with_read(parsed, {dp: value})["mismatches"]

    assert len(mismatches) == 1 and expected in mismatches[0]["problem"]
