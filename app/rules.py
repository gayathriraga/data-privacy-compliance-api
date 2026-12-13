"""Allowlisted evaluator v1. No eval, dynamic imports or raw-value diagnostics."""

import calendar
import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

INDUSTRIES = {"general", "finance", "healthcare", "retail"}
SEVERITIES = {"critical", "high", "medium", "low"}
FIELDS = re.compile(r"[a-z][a-z0-9_]{0,63}")
IDENTIFIER = re.compile(r"[a-z][a-z0-9_.-]{0,79}")


class InvalidInput(ValueError):
    """A data-conversion failure, distinct from a broken evaluator implementation."""


def boolean(value):
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes"}:
        return True
    if text in {"false", "0", "no"}:
        return False
    raise InvalidInput("Invalid boolean")


def present(value):
    return value is not None and str(value).strip().lower() not in {"", "null", "nan", "none"}


def number(value):
    try:
        parsed = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise InvalidInput("Invalid number") from exc
    if not parsed.is_finite():
        raise InvalidInput("Invalid number")
    return parsed


def date(value):
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (ValueError, TypeError, OverflowError) as exc:
        raise InvalidInput("Invalid date") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def valid_email(value):
    return bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", str(value)))


def valid_phone(value):
    return bool(re.fullmatch(r"\+?[0-9]{10,15}", str(value)))


def masked(value):
    return bool(re.fullmatch(r"(?=.*[Xx*])[Xx*\s-]+[0-9]{0,4}", str(value)))


def evaluate_operator(rule, row, evaluation_at):
    fields, params = rule["fields"], rule.get("parameters", {})
    values = [row.get(field) for field in fields]
    op = rule["operator"]
    if op == "required":
        return "pass" if all(present(v) for v in values) else "fail"
    if op == "no_health_logs":
        return "fail" if present(values[0]) and str(values[1]).lower() == "logs" else "pass"
    if op == "research_mask":
        if not boolean(values[0]):
            return "not_applicable"
        return "pass" if str(values[1]).startswith("ANON") else "fail"
    if op == "deleted_pii":
        if str(values[0]).lower() != "deleted":
            return "not_applicable"
        return "fail" if any(present(v) for v in values[1:]) else "pass"
    if not all(present(v) for v in values):
        return "fail"
    checks = {
        "boolean": lambda: boolean(values[0]) is params.get("expected", True),
        "email": lambda: valid_email(values[0]),
        "phone": lambda: valid_phone(values[0]),
        "masked": lambda: masked(values[0]),
        "not_in": lambda: str(values[0]).casefold()
        not in {str(v).casefold() for v in params["values"]},
        "range": lambda: number(params["minimum"])
        <= number(values[0])
        <= number(params["maximum"]),
        "below": lambda: number(values[0]) < number(params["maximum"]),
        "contact": lambda: valid_phone(values[0]) and valid_email(values[1]),
        "phone_not_email": lambda: str(values[0]) not in str(values[1]),
    }
    if op == "retention":
        years = params["years"]
        if len(values) > 1:
            years = params.get("years_by_country", {}).get(str(values[1]), years)
        cutoff_year = evaluation_at.year - years
        day = min(evaluation_at.day, calendar.monthrange(cutoff_year, evaluation_at.month)[1])
        cutoff = evaluation_at.replace(year=cutoff_year, day=day)
        return "pass" if cutoff <= date(values[0]) <= evaluation_at else "fail"
    return "pass" if checks[op]() else "fail"


OPERATORS = {
    "required": None,
    "boolean": 1,
    "email": 1,
    "phone": 1,
    "masked": 1,
    "not_in": 1,
    "range": 1,
    "below": 1,
    "contact": 2,
    "phone_not_email": 2,
    "retention": None,
    "deleted_pii": None,
    "no_health_logs": 2,
    "research_mask": 2,
}


def validate_definition(definition):
    if not isinstance(definition, dict) or set(definition) != {
        "industry",
        "version",
        "evaluator_version",
        "rules",
    }:
        raise ValueError("Expected industry, version, evaluator_version and rules")
    if definition["industry"] not in INDUSTRIES or definition["evaluator_version"] != "1":
        raise ValueError("Unsupported industry or evaluator version")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,40}", str(definition["version"])):
        raise ValueError("Invalid version")
    rules = definition["rules"]
    if not isinstance(rules, list) or not 1 <= len(rules) <= 30:
        raise ValueError("A rule set must contain 1 to 30 rules")
    seen = set()
    for r in rules:
        required = {"id", "operator", "fields", "severity", "weight"}
        if not isinstance(r, dict) or not required <= set(r) or set(r) - required - {"parameters"}:
            raise ValueError("Invalid rule structure")
        if not isinstance(r["id"], str) or not IDENTIFIER.fullmatch(r["id"]) or r["id"] in seen:
            raise ValueError("Rule IDs must be unique identifiers")
        seen.add(r["id"])
        op = r["operator"]
        if not isinstance(op, str) or op not in OPERATORS or r["severity"] not in SEVERITIES:
            raise ValueError("Invalid operator or severity")
        if type(r["weight"]) is not int or not 0 <= r["weight"] <= 100:
            raise ValueError("Weights must be integers from 0 to 100")
        fields = r["fields"]
        if (
            not isinstance(fields, list)
            or not 1 <= len(fields) <= 20
            or any(not isinstance(f, str) or not FIELDS.fullmatch(f) for f in fields)
            or len(set(fields)) != len(fields)
        ):
            raise ValueError("Invalid field dependencies")
        if OPERATORS[op] and len(fields) != OPERATORS[op]:
            raise ValueError("Wrong field count")
        if op == "retention" and len(fields) not in (1, 2):
            raise ValueError("Retention requires date and optional country")
        if op == "deleted_pii" and len(fields) < 2:
            raise ValueError("Deleted PII requires status and contact fields")
        p = r.get("parameters", {})
        allowed = {
            "boolean": {"expected"},
            "range": {"minimum", "maximum"},
            "below": {"maximum"},
            "not_in": {"values"},
            "retention": {"years", "years_by_country"},
        }.get(op, set())
        if not isinstance(p, dict) or set(p) - allowed:
            raise ValueError("Invalid operator parameters")
        if op in {"range", "below"}:
            number(p.get("maximum"))
            if op == "range" and number(p.get("minimum")) > number(p["maximum"]):
                raise ValueError("Invalid range")
        if op == "not_in" and (
            not isinstance(p.get("values"), list)
            or not all(isinstance(v, str) for v in p["values"])
        ):
            raise ValueError("Expected list of blocked values")
        if op == "boolean" and type(p.get("expected", True)) is not bool:
            raise ValueError("Expected must be boolean")
        if op == "retention":
            country_years = p.get("years_by_country", {})
            if not isinstance(country_years, dict):
                raise ValueError("Invalid retention parameters")
            years = [p.get("years"), *country_years.values()]
            if any(type(y) is not int or not 1 <= y <= 100 for y in years):
                raise ValueError("Retention years must be from 1 to 100")
    serialized = json.dumps(definition, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(serialized) > 32000:
        raise ValueError("Rule definition is too large")
    return hashlib.sha256(serialized.encode()).hexdigest()


@dataclass(frozen=True)
class Result:
    rule_id: str
    outcome: str
    severity: str
    weight: int
    message: str

    def as_dict(self):
        return asdict(self)


def evaluate(definition, row, evaluation_at):
    if evaluation_at.tzinfo is None:
        evaluation_at = evaluation_at.replace(tzinfo=timezone.utc)
    for rule in definition["rules"]:
        try:
            outcome = evaluate_operator(rule, row, evaluation_at)
        except InvalidInput:
            outcome = "fail"
        except Exception:
            outcome = "error"
        yield Result(
            rule["id"],
            outcome,
            rule["severity"],
            rule["weight"] if outcome == "fail" else 0,
            {
                "pass": "Check passed",
                "fail": "Required condition not met",
                "not_applicable": "Condition not applicable",
                "error": "Evaluator error",
            }[outcome],
        )
