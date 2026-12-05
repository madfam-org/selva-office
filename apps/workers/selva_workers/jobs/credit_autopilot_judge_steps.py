"""Pure helpers for the autopilot ``judge`` mode. No I/O.

A judge item sends answers that earlier autopilot items already stored, blind,
to two model judges. This module holds everything that does not touch the
database or a provider:

* ``parse_judge_config`` validates the item's ``judge:`` block;
* ``select_answers`` keeps one stored answer per (answering model, target id),
  the one from the source item listed LATER winning;
* ``plan_cases`` turns those answers into cases and builds controls by
  rotation (a real stored answer presented under a different property);
* ``judge_prompt`` / ``parse_verdict`` are the blind prompt and the strict
  reply check (evidence must be quoted verbatim from the artefact);
* ``select_for_person`` decides which judged cases a person must rule on;
* ``control_scores`` scores each judge on the controls it was shown.
"""

from __future__ import annotations

import hashlib
import random
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .credit_autopilot_steps import extract_json

VERDICTS: tuple[str, ...] = ("tests", "partly", "does_not")
CONTROL_EXPECTED = "does_not"
NEEDS_DISAGREE = "disagree"
NEEDS_AUDIT = "audit"

#: Property, kind and wording ids form the target id ``<property>.<kind>.<wording>``,
#: so none of them may contain a dot.
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


class JudgeConfigError(ValueError):
    """The item's ``judge:`` block is invalid."""


@dataclass(frozen=True)
class JudgeSpec:
    id: str
    provider: str
    model: str


@dataclass(frozen=True)
class JudgeConfig:
    source_items: tuple[str, ...]
    #: (id, statement) sorted by id.
    properties: tuple[tuple[str, str], ...]
    #: (id, one-line description) sorted by id.
    kinds: tuple[tuple[str, str], ...]
    judges: tuple[JudgeSpec, ...]
    controls_per_property_kind: int
    controls_rotation: int
    controls_wording: str
    audit_size: int
    audit_seed: int
    audit_min_per_verdict: int
    control_pass_rate: float

    @property
    def property_map(self) -> dict[str, str]:
        return dict(self.properties)

    @property
    def kind_map(self) -> dict[str, str]:
        return dict(self.kinds)

    def public_summary(self) -> dict[str, Any]:
        """What the parent task payload records (config only, no answers)."""
        return {
            "source_items": list(self.source_items),
            "properties": dict(self.properties),
            "kinds": dict(self.kinds),
            "judges": [{"id": j.id, "provider": j.provider, "model": j.model} for j in self.judges],
            "control_pass_rate": self.control_pass_rate,
        }


def _int(raw: Any, name: str, item_id: str, *, minimum: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise JudgeConfigError(f"{item_id}: judge.{name} must be an integer")
    if raw < minimum:
        raise JudgeConfigError(f"{item_id}: judge.{name} must be >= {minimum}")
    return raw


def _id_map(raw: Any, name: str, item_id: str) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw, Mapping) or not raw:
        raise JudgeConfigError(f"{item_id}: judge.{name} must be a non-empty mapping")
    out: list[tuple[str, str]] = []
    for key, value in raw.items():
        key_s = str(key)
        if not _ID_RE.match(key_s):
            raise JudgeConfigError(
                f"{item_id}: judge.{name} id {key_s!r} must be letters, digits, '-' or '_'"
            )
        text = " ".join(str(value or "").split())
        if not isinstance(value, str) or not text:
            raise JudgeConfigError(f"{item_id}: judge.{name}.{key_s} needs a plain-words text")
        out.append((key_s, text))
    return tuple(sorted(out))


def parse_judge_config(raw: Any, item_id: str) -> JudgeConfig:
    """Validate an item's ``judge:`` block. Raises ``JudgeConfigError``."""
    if not isinstance(raw, Mapping):
        raise JudgeConfigError(f"{item_id}: judge mode needs a 'judge' mapping")

    sources = raw.get("source_items")
    if not isinstance(sources, list) or not sources:
        raise JudgeConfigError(f"{item_id}: judge.source_items must be a non-empty list")
    source_items = tuple(str(s) for s in sources)
    if any(not s for s in source_items) or len(set(source_items)) != len(source_items):
        raise JudgeConfigError(f"{item_id}: judge.source_items must be distinct item ids")
    if item_id in source_items:
        raise JudgeConfigError(f"{item_id}: judge.source_items cannot name the judge item itself")

    properties = _id_map(raw.get("properties"), "properties", item_id)
    kinds = _id_map(raw.get("kinds"), "kinds", item_id)

    raw_judges = raw.get("judges")
    if not isinstance(raw_judges, list) or len(raw_judges) != 2:
        raise JudgeConfigError(f"{item_id}: judge.judges must list exactly two judges")
    judges: list[JudgeSpec] = []
    for entry in raw_judges:
        if not isinstance(entry, Mapping):
            raise JudgeConfigError(f"{item_id}: each judge must be a mapping")
        jid, provider, model = (
            str(entry.get(k) or "").strip() for k in ("id", "provider", "model")
        )
        if not (jid and provider and model):
            raise JudgeConfigError(f"{item_id}: each judge needs id, provider and model")
        if not _ID_RE.match(jid):
            raise JudgeConfigError(f"{item_id}: judge id {jid!r} must be letters, digits, '-', '_'")
        judges.append(JudgeSpec(id=jid, provider=provider, model=model))
    if judges[0].id == judges[1].id:
        raise JudgeConfigError(f"{item_id}: the two judges need different ids")

    controls = raw.get("controls")
    if not isinstance(controls, Mapping):
        raise JudgeConfigError(f"{item_id}: judge.controls must be a mapping")
    per_pair = _int(
        controls.get("per_property_kind"), "controls.per_property_kind", item_id, minimum=1
    )
    rotation = _int(controls.get("rotation"), "controls.rotation", item_id, minimum=1)
    if len(properties) < 2:
        raise JudgeConfigError(f"{item_id}: controls need at least two properties")
    if rotation % len(properties) == 0:
        raise JudgeConfigError(
            f"{item_id}: judge.controls.rotation {rotation} maps every property onto itself "
            f"({len(properties)} properties)"
        )
    wording = str(controls.get("wording") or "")
    if not _ID_RE.match(wording):
        raise JudgeConfigError(f"{item_id}: judge.controls.wording must be a wording id")

    audit = raw.get("audit_sample")
    if not isinstance(audit, Mapping):
        raise JudgeConfigError(f"{item_id}: judge.audit_sample must be a mapping")
    size = _int(audit.get("size"), "audit_sample.size", item_id, minimum=0)
    seed = _int(audit.get("seed"), "audit_sample.seed", item_id, minimum=0)
    min_per = _int(audit.get("min_per_verdict"), "audit_sample.min_per_verdict", item_id, minimum=0)
    if min_per * len(VERDICTS) > size:
        raise JudgeConfigError(
            f"{item_id}: judge.audit_sample.size must be at least {len(VERDICTS)} x min_per_verdict"
        )

    rate_raw = raw.get("control_pass_rate")
    if isinstance(rate_raw, bool) or not isinstance(rate_raw, int | float):
        raise JudgeConfigError(f"{item_id}: judge.control_pass_rate must be a number")
    rate = float(rate_raw)
    if not 0.0 <= rate <= 1.0:
        raise JudgeConfigError(f"{item_id}: judge.control_pass_rate must be in [0, 1]")

    return JudgeConfig(
        source_items=source_items,
        properties=properties,
        kinds=kinds,
        judges=tuple(judges),
        controls_per_property_kind=per_pair,
        controls_rotation=rotation,
        controls_wording=wording,
        audit_size=size,
        audit_seed=seed,
        audit_min_per_verdict=min_per,
        control_pass_rate=rate,
    )


# -- stored answers and cases ------------------------------------------------------


@dataclass(frozen=True)
class StoredAnswer:
    """One answer an earlier item stored (a completed child task)."""

    source_task_id: str
    item_id: str
    model: str
    target_id: str
    text: str


def split_target(target_id: str) -> tuple[str, str, str] | None:
    """``<property>.<kind>.<wording>`` -> its three ids, or None."""
    parts = target_id.split(".")
    if len(parts) != 3 or not all(_ID_RE.match(p) for p in parts):
        return None
    return parts[0], parts[1], parts[2]


@dataclass
class AnswerStats:
    malformed_target: int = 0
    empty_text: int = 0
    unconfigured: int = 0


def select_answers(
    answers_by_item: Sequence[tuple[str, Sequence[StoredAnswer]]],
    stats: AnswerStats | None = None,
) -> dict[tuple[str, str], StoredAnswer]:
    """One answer per (answering model, target id).

    ``answers_by_item`` follows ``source_items`` order, and each item's answers
    are oldest first. A later answer replaces an earlier one for the same key,
    so the item listed LATER wins. Answers with empty text never count.
    """
    stats = stats if stats is not None else AnswerStats()
    chosen: dict[tuple[str, str], StoredAnswer] = {}
    for _item, answers in answers_by_item:
        for ans in answers:
            if split_target(ans.target_id) is None:
                stats.malformed_target += 1
                continue
            if not ans.text.strip():
                stats.empty_text += 1
                continue
            chosen[(ans.model, ans.target_id)] = ans
    return chosen


@dataclass(frozen=True)
class PlannedCase:
    key: str
    answer: StoredAnswer
    property_id: str
    kind_id: str
    wording: str
    presented_property_id: str
    is_control: bool
    control_expected: str | None
    #: Judge ids in seat order: index 0 sits in seat ``a``.
    seat_order: tuple[str, ...]


@dataclass
class CasePlan:
    controls: list[PlannedCase] = field(default_factory=list)
    cases: list[PlannedCase] = field(default_factory=list)
    controls_built: int = 0
    controls_not_built: int = 0
    stats: AnswerStats = field(default_factory=AnswerStats)

    @property
    def all_cases(self) -> list[PlannedCase]:
        return self.controls + self.cases


def _digest(*parts: object) -> str:
    return hashlib.sha256(":".join(str(p) for p in parts).encode()).hexdigest()


def case_key(model: str, target_id: str, presented_property_id: str) -> str:
    return f"{model}|{target_id}|{presented_property_id}"


def seat_order_for(key: str, judges: Sequence[JudgeSpec]) -> tuple[str, ...]:
    """Deterministic per case; the hash parity splits cases roughly half each way."""
    ids = tuple(j.id for j in judges)
    return ids if int(_digest("seat", key)[-1], 16) % 2 == 0 else tuple(reversed(ids))


def _planned(ans: StoredAnswer, presented: str, cfg: JudgeConfig, *, control: bool) -> PlannedCase:
    parts = split_target(ans.target_id)
    assert parts is not None  # select_answers dropped malformed ids
    prop, kind, wording = parts
    key = case_key(ans.model, ans.target_id, presented)
    return PlannedCase(
        key=key,
        answer=ans,
        property_id=prop,
        kind_id=kind,
        wording=wording,
        presented_property_id=presented,
        is_control=control,
        control_expected=CONTROL_EXPECTED if control else None,
        seat_order=seat_order_for(key, cfg.judges),
    )


def plan_cases(
    selected: Mapping[tuple[str, str], StoredAnswer],
    cfg: JudgeConfig,
    stats: AnswerStats | None = None,
) -> CasePlan:
    """Cases for every selected answer of a configured property and kind, plus controls.

    Control for (property P, kind K): a stored answer of kind K in the control
    wording, written for the property ``rotation`` places after P in the sorted
    property list (wrapping), presented under P. Expected verdict ``does_not``.
    When fewer stored answers exist than ``per_property_kind``, the missing
    controls are counted as not built. Nothing is invented.
    """
    plan = CasePlan(stats=stats if stats is not None else AnswerStats())
    props = [p for p, _ in cfg.properties]
    kinds = [k for k, _ in cfg.kinds]
    prop_set, kind_set = set(props), set(kinds)

    for (_model, target_id), ans in sorted(selected.items()):
        parts = split_target(target_id)
        if parts is None:
            continue
        if parts[0] not in prop_set or parts[1] not in kind_set:
            plan.stats.unconfigured += 1
            continue
        plan.cases.append(_planned(ans, parts[0], cfg, control=False))

    for index, presented in enumerate(props):
        donor = props[(index + cfg.controls_rotation) % len(props)]
        for kind in kinds:
            target_id = f"{donor}.{kind}.{cfg.controls_wording}"
            candidates = sorted(
                (a for (_m, t), a in selected.items() if t == target_id),
                key=lambda a: _digest(cfg.audit_seed, presented, kind, a.model),
            )
            picked = candidates[: cfg.controls_per_property_kind]
            plan.controls_built += len(picked)
            plan.controls_not_built += cfg.controls_per_property_kind - len(picked)
            for ans in picked:
                plan.controls.append(_planned(ans, presented, cfg, control=True))
    return plan


# -- prompt and reply ----------------------------------------------------------------

JUDGE_VERDICT_SYSTEM = (
    "You judge whether an artefact tests a stated property. Reply with JSON only, no prose "
    'and no code fence: {"verdict": "tests" | "partly" | "does_not", "evidence": "<one '
    'line quoted verbatim from the artefact>", "missing": "<what is not covered; empty '
    'when verdict is tests>"}. Verdicts: "tests" = every part of the property is exercised '
    'and asserted; "partly" = a named part of the property is not exercised or not '
    'asserted; "does_not" = the artefact is about something else, asserts nothing, or '
    "could not fail. The evidence must be copied exactly from the artefact."
)


def judge_prompt(property_statement: str, kind_line: str, artefact: str) -> str:
    """The blind prompt: the property, the kind line and the artefact. Nothing else."""
    return (
        f"Property:\n{property_statement}\n\nArtefact kind:\n{kind_line}\n\nArtefact:\n{artefact}"
    )


def collapse_ws(text: str) -> str:
    return " ".join(text.split())


class JudgementError(ValueError):
    """A judge reply that cannot be accepted."""


def parse_verdict(reply: str, artefact: str) -> dict[str, str]:
    """Strict reply check. Raises ``JudgementError`` with the reason."""
    try:
        data = extract_json(reply)
    except ValueError as exc:
        raise JudgementError("reply is not JSON") from exc
    if not isinstance(data, Mapping):
        raise JudgementError("reply is not a JSON object")
    verdict = data.get("verdict")
    if verdict not in VERDICTS:
        raise JudgementError(f"unknown verdict {str(verdict)[:40]!r}")
    evidence = data.get("evidence")
    if not isinstance(evidence, str) or not collapse_ws(evidence):
        raise JudgementError("evidence missing")
    if collapse_ws(evidence) not in collapse_ws(artefact):
        raise JudgementError("evidence not found in the artefact")
    missing = data.get("missing")
    return {
        "verdict": str(verdict),
        "evidence": evidence.strip(),
        "missing": missing.strip() if isinstance(missing, str) else "",
    }


# -- after judging -------------------------------------------------------------------


@dataclass(frozen=True)
class CaseOutcome:
    key: str
    is_control: bool
    #: judge id -> verdict, or None for a failed judgement.
    verdicts: Mapping[str, str | None]


def _agreed(outcome: CaseOutcome) -> str | None:
    values = list(outcome.verdicts.values())
    if len(values) < 2 or any(v is None for v in values) or len(set(values)) != 1:
        return None
    return values[0]


def select_for_person(outcomes: Iterable[CaseOutcome], cfg: JudgeConfig) -> dict[str, str]:
    """case key -> ``disagree`` | ``audit`` for the judged cases a person must rule on.

    * ``disagree``: the judges' verdicts differ, or a judgement failed
      (controls included: a control the judges split on is an ordinary case).
    * ``audit``: a seeded sample of ``size`` non-control cases both judges agree
      on, with at least ``min_per_verdict`` per verdict where that many exist;
      plus every control both judges agree on with a verdict other than
      ``does_not`` (a control both judges missed).

    Deterministic for a given seed and set of outcomes.
    """
    out: dict[str, str] = {}
    pool: dict[str, list[str]] = {v: [] for v in VERDICTS}
    for oc in outcomes:
        agreed = _agreed(oc)
        if agreed is None:
            out[oc.key] = NEEDS_DISAGREE
        elif oc.is_control:
            if agreed != CONTROL_EXPECTED:
                out[oc.key] = NEEDS_AUDIT
        else:
            pool[agreed].append(oc.key)

    rng = random.Random(cfg.audit_seed)
    picked: list[str] = []
    for verdict in VERDICTS:
        keys = sorted(pool[verdict])
        take = min(cfg.audit_min_per_verdict, len(keys))
        picked += rng.sample(keys, take)
    already = set(picked)
    rest = sorted(k for v in VERDICTS for k in pool[v] if k not in already)
    room = max(0, min(cfg.audit_size, sum(len(v) for v in pool.values())) - len(picked))
    picked += rng.sample(rest, min(room, len(rest)))
    for key in picked:
        out[key] = NEEDS_AUDIT
    return out


def control_scores(
    outcomes: Iterable[CaseOutcome], judges: Sequence[JudgeSpec], pass_rate: float
) -> list[dict[str, Any]]:
    """Per judge: controls caught (verdict ``does_not``) over controls shown.

    A judge under ``pass_rate`` (or shown no control) is ``counted: false``.
    """
    caught = {j.id: 0 for j in judges}
    shown = {j.id: 0 for j in judges}
    for oc in outcomes:
        if not oc.is_control:
            continue
        for jid, verdict in oc.verdicts.items():
            if jid not in shown:
                continue
            shown[jid] += 1
            caught[jid] += int(verdict == CONTROL_EXPECTED)
    return [
        {
            "id": j.id,
            "provider": j.provider,
            "model": j.model,
            "controls_caught": caught[j.id],
            "controls_shown": shown[j.id],
            "counted": shown[j.id] > 0 and caught[j.id] / shown[j.id] >= pass_rate,
        }
        for j in judges
    ]
