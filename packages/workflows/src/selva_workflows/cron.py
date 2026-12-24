"""Five-field cron expressions, read the same way by the API and the worker.

The API parses an expression to accept or refuse a schedule; the worker parses
the stored one to decide whether it is due. One parser means the worker can run
every expression the API accepted.

Fields: minute, hour, day of month, month, day of week. Each takes ``*``, a
number, a range (``9-17``), a step over either (``*/15``, ``9-17/2``) and
comma-separated lists of those. Months and weekdays also take three-letter
English names (``JAN``, ``MON-FRI``). Sunday is 0 or 7.

As in standard cron, when both day of month and day of week are restricted the
expression matches a day that satisfies either one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
_WEEKDAYS = ("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT")


class CronError(ValueError):
    """The text is not a cron expression this module can run."""


@dataclass(frozen=True)
class _Field:
    label: str
    low: int
    high: int
    names: dict[str, int]


_FIELDS = (
    _Field("minute", 0, 59, {}),
    _Field("hour", 0, 23, {}),
    _Field("day of month", 1, 31, {}),
    _Field("month", 1, 12, {name: i for i, name in enumerate(_MONTHS, start=1)}),
    _Field("day of week", 0, 7, {name: i for i, name in enumerate(_WEEKDAYS)}),
)


@dataclass(frozen=True)
class CronExpression:
    """A parsed expression. Weekdays run from Sunday (0) to Saturday (6)."""

    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]
    either_day_field: bool

    def matches(self, when: datetime) -> bool:
        """Whether the expression fires in the minute of ``when``."""
        if (
            when.minute not in self.minutes
            or when.hour not in self.hours
            or when.month not in self.months
        ):
            return False
        day = when.day in self.days
        weekday = when.isoweekday() % 7 in self.weekdays
        return (day or weekday) if self.either_day_field else (day and weekday)


def parse_cron(expression: str) -> CronExpression:
    """Parse a five-field expression, or raise :class:`CronError` saying why not."""
    parts = expression.split()
    if len(parts) != len(_FIELDS):
        raise CronError(f"expected 5 fields (minute hour day month weekday), got {len(parts)}")
    minutes, hours, days, months, weekdays = (
        _parse_field(text, field) for text, field in zip(parts, _FIELDS, strict=True)
    )
    return CronExpression(
        minutes=minutes,
        hours=hours,
        days=days,
        months=months,
        weekdays=frozenset(day % 7 for day in weekdays),
        either_day_field=not (parts[2].startswith("*") or parts[4].startswith("*")),
    )


def _parse_field(text: str, field: _Field) -> frozenset[int]:
    values: set[int] = set()
    for item in text.split(","):
        span, has_step, step_text = item.partition("/")
        start_text, is_range, end_text = span.partition("-")
        if span == "*":
            start, end = field.low, field.high
        elif is_range:
            start, end = _number(start_text, field), _number(end_text, field)
            if field.high == 7 and end == 0:
                end = 7  # a range that ends on Sunday, such as FRI-SUN
        elif has_step:
            raise CronError(f"{field.label}: a step needs '*' or a range before it, got '{item}'")
        else:
            start = end = _number(span, field)
        if start > end:
            raise CronError(f"{field.label}: range '{span}' runs backwards")

        step = 1
        if has_step:
            step = int(step_text) if step_text.isascii() and step_text.isdigit() else 0
            if step < 1:
                raise CronError(f"{field.label}: '{step_text}' is not a step")
        values.update(range(start, end + 1, step))
    return frozenset(values)


def _number(text: str, field: _Field) -> int:
    named = field.names.get(text.upper())
    if named is not None:
        return named
    if not (text.isascii() and text.isdigit()):
        raise CronError(f"{field.label}: '{text}' is not a value")
    value = int(text)
    if not field.low <= value <= field.high:
        raise CronError(f"{field.label}: {value} is outside {field.low}-{field.high}")
    return value
