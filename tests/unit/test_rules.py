import copy
import json
from datetime import datetime, timezone

import pytest

from app import rules
from tests.conftest import ROOT

AT = datetime(2026, 12, 13, tzinfo=timezone.utc)


def result(operator, fields, row, **parameters):
    rule = {
        "id": "example",
        "operator": operator,
        "fields": fields,
        "severity": "high",
        "weight": 5,
        "parameters": parameters,
    }
    return list(rules.evaluate({"rules": [rule]}, row, AT))[0]


@pytest.mark.parametrize(
    "value,expected",
    [
        (True, True),
        ("true", True),
        ("YES", True),
        ("1", True),
        (False, False),
        ("false", False),
        ("0", False),
        ("no", False),
    ],
)
def test_boolean_normalization(value, expected):
    assert rules.boolean(value) is expected


@pytest.mark.parametrize("value", ["maybe", "", None, "null", "nan"])
def test_boolean_rejects_unknown(value):
    with pytest.raises(ValueError):
        rules.boolean(value)


def test_regex_flags_are_full_booleans():
    assert rules.valid_email("analyst@example.invalid") is True
    assert rules.valid_phone("+12025550101") is True
    assert rules.valid_phone("12025550101 trailing") is False
    assert rules.valid_email("user@example.invalid trailing") is False
    assert "Match" not in json.dumps(
        result("email", ["email"], {"email": "analyst@example.invalid"}).as_dict()
    )


@pytest.mark.parametrize(
    "value,expected",
    [
        ("XXXX-1234", True),
        ("**** **** 1234", True),
        ("4111111111111111", False),
        ("----", False),
        ("*4111111111111111", False),
    ],
)
def test_masking_requires_real_mask(value, expected):
    assert rules.masked(value) is expected


@pytest.mark.parametrize(
    "value,outcome",
    [
        ("2026-12-13", "pass"),
        ("2023-12-13", "pass"),
        ("2023-12-12", "fail"),
        ("2030-01-01", "fail"),
        ("not-date", "fail"),
        ("", "fail"),
    ],
)
def test_retention_is_bounded_and_reproducible(value, outcome):
    check = result("retention", ["date"], {"date": value}, years=3)
    assert check.outcome == outcome
    assert check.weight == (5 if outcome == "fail" else 0)


def test_not_applicable_and_missing_required():
    assert (
        result("research_mask", ["research", "id"], {"research": "false", "id": ""}).outcome
        == "not_applicable"
    )
    assert result("required", ["id"], {"id": "null"}).outcome == "fail"
    assert (
        result(
            "deleted_pii",
            ["status", "email"],
            {"status": "active", "email": "user@example.invalid"},
        ).outcome
        == "not_applicable"
    )


@pytest.mark.parametrize("exception", [RuntimeError, TypeError, ValueError])
def test_programming_errors_not_misreported_as_policy_failures(monkeypatch, exception):
    def broken(*args):
        raise exception("raw@example.invalid")

    monkeypatch.setattr(rules, "evaluate_operator", broken)
    finding = result("email", ["email"], {"email": "raw@example.invalid"})
    assert finding.outcome == "error" and finding.weight == 0
    assert "raw@example.invalid" not in json.dumps(finding.as_dict())


def test_rule_configuration_only_allows_registered_operators():
    definition = json.loads((ROOT / "rule_sets/general.json").read_text())
    assert len(rules.validate_definition(definition)) == 64
    mutated = copy.deepcopy(definition)
    mutated["rules"][0]["operator"] = "eval"
    with pytest.raises(ValueError):
        rules.validate_definition(mutated)
    mutated = copy.deepcopy(definition)
    mutated["rules"][0]["parameters"] = {"expression": "__import__('os')"}
    with pytest.raises(ValueError):
        rules.validate_definition(mutated)
