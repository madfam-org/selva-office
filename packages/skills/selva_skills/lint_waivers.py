"""Waived findings for :mod:`selva_skills.lint`.

Only for skills whose content is not ours to edit (community skills copied from
upstream, vendored skills pinned to a release). First-party skills in
``skill-definitions/`` are fixed, not waived.

A waiver names the skill directory relative to the package (``packages/skills``)
and one rule id. It waives every finding of that rule for that skill. A waived
finding is still printed and counted; a waiver that matches no finding is
reported as unused so stale entries get removed.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Waiver:
    path: str  # skill directory relative to packages/skills, e.g. "community-skills/foo"
    rule: str  # rule id, e.g. "SL-4"
    reason: str  # one line: why the finding is accepted
    date: str  # ISO date the waiver was added


WAIVERS: tuple[Waiver, ...] = (
    Waiver(
        path="community-skills/video-downloader",
        rule="SL-2",
        reason="upstream skill declares name 'youtube-downloader'; community content is not edited",
        date="2026-12-05",
    ),
    Waiver(
        path="community-skills/content-research-writer",
        rule="SL-4",
        reason="upstream body is 532 lines; community content is not edited",
        date="2026-12-05",
    ),
    Waiver(
        path="community-skills/slack-gif-creator",
        rule="SL-4",
        reason="upstream body is 640 lines; community content is not edited",
        date="2026-12-05",
    ),
)
