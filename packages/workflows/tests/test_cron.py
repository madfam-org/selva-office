"""Tests for the cron parser shared by the schedules API and the worker."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from selva_workflows.cron import CronError, parse_cron

# 2026-06-01 is a Monday.
MONDAY = datetime(2026, 6, 1)


def _hours(expression: str, day: datetime = MONDAY) -> list[int]:
    cron = parse_cron(expression)
    return [h for h in range(24) if cron.matches(day.replace(hour=h))]


def _weekdays(expression: str) -> list[str]:
    cron = parse_cron(expression)
    week = [MONDAY + timedelta(days=i) for i in range(7)]
    return [day.strftime("%a") for day in week if cron.matches(day)]


def _june_days(expression: str) -> list[int]:
    cron = parse_cron(expression)
    return [d for d in range(1, 31) if cron.matches(MONDAY.replace(day=d))]


def test_fields_match_the_minute() -> None:
    cron = parse_cron("15 9 * * *")
    assert cron.matches(datetime(2026, 6, 1, 9, 15, 42))
    assert not cron.matches(datetime(2026, 6, 1, 9, 16))
    assert not cron.matches(datetime(2026, 6, 1, 10, 15))


@pytest.mark.parametrize(
    ("expression", "hours"),
    [
        ("0 9 * * *", [9]),
        ("0 9-12 * * *", [9, 10, 11, 12]),
        ("0 9-17/2 * * *", [9, 11, 13, 15, 17]),
        ("0 */6 * * *", [0, 6, 12, 18]),
        ("0 1,9-10,20-23/3 * * *", [1, 9, 10, 20, 23]),
    ],
)
def test_ranges_steps_and_lists(expression: str, hours: list[int]) -> None:
    assert _hours(expression) == hours


@pytest.mark.parametrize(
    ("expression", "weekdays"),
    [
        ("0 0 * * MON", ["Mon"]),
        ("0 0 * * mon-fri", ["Mon", "Tue", "Wed", "Thu", "Fri"]),
        ("0 0 * * 0", ["Sun"]),
        ("0 0 * * 7", ["Sun"]),
        ("0 0 * * FRI-SUN", ["Fri", "Sat", "Sun"]),
        ("0 0 * * 6-7", ["Sat", "Sun"]),
        ("0 0 * * *", ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]),
    ],
)
def test_weekdays_by_name_and_number(expression: str, weekdays: list[str]) -> None:
    assert _weekdays(expression) == weekdays


def test_month_names() -> None:
    cron = parse_cron("0 0 1 JAN,jun *")
    assert cron.matches(datetime(2026, 1, 1))
    assert cron.matches(datetime(2026, 6, 1))
    assert not cron.matches(datetime(2026, 2, 1))


def test_two_restricted_day_fields_match_either() -> None:
    assert _june_days("0 0 10 * MON") == [1, 8, 10, 15, 22, 29]
    assert _june_days("0 0 10 * *") == [10]
    assert _june_days("0 0 * * MON") == [1, 8, 15, 22, 29]


@pytest.mark.parametrize(
    "expression",
    [
        "",
        "0 9 * *",
        "0 9 * * * *",
        "a b c d e",
        "60 * * * *",
        "0 24 * * *",
        "0 0 0 * *",
        "0 0 * 13 *",
        "0 0 * * 8",
        "0 0 * * FUNDAY",
        "0 MON * * *",
        "0 17-9 * * *",
        "*/0 * * * *",
        "*/x * * * *",
        "*/ * * * *",
        "5/10 * * * *",
        "1,,2 * * * *",
        "-5 * * * *",
        "1- * * * *",
        "1-2-3 * * * *",
        "** * * * *",
        "@daily",
        "٣ * * * *",
    ],
)
def test_refuses_what_it_cannot_run(expression: str) -> None:
    with pytest.raises(CronError):
        parse_cron(expression)


def test_the_error_names_the_field() -> None:
    with pytest.raises(CronError, match="hour: 24 is outside 0-23"):
        parse_cron("0 24 * * *")
