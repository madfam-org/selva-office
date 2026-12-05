"""Static checks for SKILL.md files against the open Agent Skills format (agentskills.io).

Deterministic and offline: no model calls, no network. Run it with::

    python -m selva_skills.lint [paths...]

With no paths it checks the package's three skill roots (``skill-definitions``,
``community-skills`` and ``vendor``). A path may be a directory (searched
recursively for ``SKILL.md``) or a single ``SKILL.md`` file.

Blocking rules (an unwaived finding fails the skill):

- ``SL-1`` the frontmatter parses: ``---`` fences and a YAML mapping, split the
  same way :mod:`selva_skills.parser` splits it at runtime.
- ``SL-2`` ``name`` is present, at most 64 characters, lowercase letters, digits
  and single hyphens, and equal to the skill's directory name.
- ``SL-3`` ``description`` is present, non-empty and at most 1,024 characters.
- ``SL-4`` the body is under 500 lines.
- ``SL-5`` every file the body references under ``scripts/``, ``references/`` or
  ``assets/`` exists beside the skill.
- ``SL-6`` the body holds no hard-coded home-directory path.
- ``SL-9`` when a skill declares ``forbidden_tools``, none of them is also in its
  ``allowed_tools``. Both lists are read at the top level and under
  ``metadata``, as a YAML list or a space-separated string (the open format's
  hyphenated ``allowed-tools`` spelling is read too). No ``forbidden_tools``
  is not a finding.

Advisory observations (counted, never failing):

- ``SL-7`` the body has at least one numbered step.
- ``SL-8`` the body has an error-recovery table.
- ``SL-10`` the skill declares a tool list (``allowed_tools``).

Known findings that cannot be fixed in this repository (upstream community or
vendored content) are waived in :mod:`selva_skills.lint_waivers`. A waived
finding is still printed and counted; a waiver that matches nothing is reported.

Exit codes: 0 when at least one skill was read and none failed; 1 when any
unwaived blocking finding exists; 2 (``UNDETERMINED``) when no skill was read or
a root could not be read. Reading nothing never reports OK.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .lint_waivers import WAIVERS, Waiver

PACKAGE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ROOTS: tuple[Path, ...] = (
    PACKAGE_DIR / "skill-definitions",
    PACKAGE_DIR / "community-skills",
    PACKAGE_DIR / "vendor",
)

SKILL_FILE = "SKILL.md"
NAME_MAX = 64
DESCRIPTION_MAX = 1024
BODY_MAX_LINES = 500  # the body must be strictly under this many lines
NAME_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

BLOCKING_RULES: dict[str, str] = {
    "SL-1": "frontmatter",
    "SL-2": "name",
    "SL-3": "description",
    "SL-4": "body-length",
    "SL-5": "missing-reference",
    "SL-6": "home-path",
    "SL-9": "tool-conflict",
}
ADVISORY_RULES: dict[str, str] = {
    "SL-7": "no-numbered-steps",
    "SL-8": "no-recovery-table",
    "SL-10": "no-allowed-tools",
}
ALLOWED_TOOLS_KEYS = ("allowed_tools", "allowed-tools")
FORBIDDEN_TOOLS_KEYS = ("forbidden_tools", "forbidden-tools")

_FENCE_OPEN = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://\S+")

# A skill-relative path under one of the three resource directories, with a
# file extension. The look-behind keeps out paths that merely contain the
# directory name further in (``ooxml/scripts/pack.py``, ``/scripts/x.py``).
_REF_PATH = r"(?:\./)?((?:scripts|references|assets)/[\w./-]*[\w-]\.[A-Za-z0-9]{1,8})(?![\w/])"
_REF_PROSE = re.compile(r"(?<![\w./~$-])" + _REF_PATH)
# Inside fenced code only a script handed to an interpreter (or run as
# ``./scripts/...``) counts: other code is usually an example for the reader.
_REF_FENCED = re.compile(
    r"(?:^|[\s;&|(])"
    r"(?:(?:python3?|bash|sh|zsh|node|ruby|perl|source|uv run(?: python3?)?)(?:\s+-\S+)*\s+"
    r"(?:\./)?|\./)"
    r"((?:scripts|references|assets)/[\w./-]*[\w-]\.[A-Za-z0-9]{1,8})(?![\w/])"
)

_HOME_PATHS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![\w.~/-])/(?:Users|home)/[A-Za-z0-9._-]+"),
    re.compile(r"file://(?:/Users|/home)/[A-Za-z0-9._-]+"),
    re.compile(r"\b[A-Za-z]:\\+Users\\+", re.IGNORECASE),
)

_NUMBERED_ITEM = re.compile(r"^\s*\d+[.)]\s+\S")
_NUMBERED_HEADING = re.compile(r"^#{1,6}\s+(?:(?:step|paso)\s+\d+|\d+[.):]\s)", re.IGNORECASE)
_TABLE_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_FAILURE_WORDS = re.compile(
    r"\b(error|errors|failure|failures|fail|failed|failing|symptom|symptoms|problem|issue|"
    r"fallo|fallos|falla|fallas|síntoma|sintoma|síntomas|sintomas|problema|problemas)\b",
    re.IGNORECASE,
)
_RECOVERY_WORDS = re.compile(
    r"\b(recovery|recover|action|actions|fix|remedy|resolution|mitigation|response|"
    r"recuperación|recuperacion|recuperar|acción|accion|acciones|solución|solucion|remedio)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Finding:
    """One rule violation (blocking) or observation (advisory) for one skill."""

    skill: str  # display path of the skill directory
    rule: str
    message: str
    waived: bool = False

    @property
    def file(self) -> str:
        return f"{self.skill}/{SKILL_FILE}"


@dataclass
class LintReport:
    """Everything one run read and found."""

    roots: int = 0
    unreadable_roots: list[str] = field(default_factory=list)
    skills: int = 0
    findings: list[Finding] = field(default_factory=list)
    advisories: list[Finding] = field(default_factory=list)
    unused_waivers: list[Waiver] = field(default_factory=list)

    @property
    def failed_skills(self) -> set[str]:
        return {f.skill for f in self.findings if not f.waived}

    @property
    def waived(self) -> int:
        return sum(1 for f in self.findings if f.waived)

    def advisory_count(self, rule: str) -> int:
        return sum(1 for f in self.advisories if f.rule == rule)

    @property
    def status(self) -> str:
        if self.skills == 0 or self.unreadable_roots:
            return "UNDETERMINED"
        if self.failed_skills:
            return "FAIL"
        return "OK"

    @property
    def exit_code(self) -> int:
        return {"OK": 0, "FAIL": 1, "UNDETERMINED": 2}[self.status]

    def summary(self) -> str:
        return (
            f"skill_lint={self.status} roots={self.roots} skills={self.skills} "
            f"failed={len(self.failed_skills)} findings={len(self.findings)} "
            f"waived={self.waived} unused_waivers={len(self.unused_waivers)} "
            f"no_numbered_steps={self.advisory_count('SL-7')} "
            f"no_recovery_table={self.advisory_count('SL-8')} "
            f"no_allowed_tools={self.advisory_count('SL-10')}"
        )


# ---------------------------------------------------------------------------
# Frontmatter
# ---------------------------------------------------------------------------


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split SKILL.md text into its frontmatter mapping and body.

    Mirrors the fence handling of :func:`selva_skills.parser.parse_skill_md`
    (which also validates the mapping into ``SkillMetadata`` and raises on the
    first problem, so the linter cannot call it to collect per-rule findings).

    Raises:
        ValueError: If the fences are missing or the YAML is not a mapping.
    """
    if not text.startswith("---"):
        raise ValueError("SKILL.md must start with a '---' YAML frontmatter fence")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError("SKILL.md must have opening and closing '---' fences")
    try:
        frontmatter = yaml.safe_load(parts[1].strip())
    except yaml.YAMLError as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        raise ValueError(f"frontmatter is not valid YAML: {first_line}") from exc
    if not isinstance(frontmatter, dict):
        raise ValueError("frontmatter must be a YAML mapping")
    return frontmatter, parts[2].strip()


# ---------------------------------------------------------------------------
# Body helpers
# ---------------------------------------------------------------------------


def _blank_html_comments(body: str) -> str:
    """Replace HTML comments with blank lines, keeping line numbers stable."""
    return _HTML_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), body)


def _classify_lines(body: str) -> list[tuple[str, bool]]:
    """Return ``(line, inside_fenced_code)`` for every body line."""
    result: list[tuple[str, bool]] = []
    fence: str | None = None
    for line in body.splitlines():
        match = _FENCE_OPEN.match(line)
        if fence is None:
            if match:
                fence = match.group(1)
                result.append((line, True))
                continue
            result.append((line, False))
        else:
            result.append((line, True))
            # A closing fence uses the same character, is at least as long as
            # the opening one, and carries nothing after it.
            if (
                match
                and match.group(1)[0] == fence[0]
                and len(match.group(1)) >= len(fence)
                and not line.strip()[len(match.group(1)) :].strip()
            ):
                fence = None
    return result


def referenced_files(body: str) -> list[str]:
    """Skill-relative files under scripts/, references/ or assets/ the body points to.

    Conservative on purpose: URLs and HTML comments are ignored, and inside
    fenced code only a path handed to an interpreter counts.
    """
    found: list[str] = []
    for line, fenced in _classify_lines(_blank_html_comments(body)):
        text = _URL.sub(" ", line)
        pattern = _REF_FENCED if fenced else _REF_PROSE
        for match in pattern.finditer(text):
            ref = match.group(1)
            if ref not in found:
                found.append(ref)
    return found


def home_paths(body: str) -> list[str]:
    """Hard-coded home-directory paths anywhere in the body, code included."""
    hits: list[str] = []
    for pattern in _HOME_PATHS:
        for match in pattern.finditer(body):
            if match.group(0) not in hits:
                hits.append(match.group(0))
    return hits


def has_numbered_step(body: str) -> bool:
    return any(
        _NUMBERED_ITEM.match(line) or _NUMBERED_HEADING.match(line)
        for line, fenced in _classify_lines(body)
        if not fenced
    )


def has_recovery_table(body: str) -> bool:
    lines = [line for line, fenced in _classify_lines(body) if not fenced]
    for header, separator in zip(lines, lines[1:], strict=False):
        if "|" not in header or not _TABLE_SEPARATOR.match(separator):
            continue
        if _FAILURE_WORDS.search(header) and _RECOVERY_WORDS.search(header):
            return True
    return False


def _tool_names(value: Any) -> set[str]:
    """Normalise one tool declaration: a YAML list or a space-separated string."""
    if isinstance(value, str):
        return set(value.split())
    if isinstance(value, (list, tuple, set)):
        return {str(item).strip() for item in value if str(item).strip()}
    return {str(value)}


def declared_tools(frontmatter: dict[str, Any], keys: Sequence[str]) -> set[str] | None:
    """Tools declared under any of *keys*, at the top level or under ``metadata``.

    Returns ``None`` when no such key is present anywhere (an explicit empty
    list is a declaration and returns an empty set).
    """
    places: list[dict[str, Any]] = [frontmatter]
    metadata = frontmatter.get("metadata")
    if isinstance(metadata, dict):
        places.append(metadata)
    tools: set[str] | None = None
    for place in places:
        for key in keys:
            if key in place and place[key] is not None:
                tools = (tools or set()) | _tool_names(place[key])
    return tools


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def check_skill(skill_md: Path, display: str) -> tuple[list[Finding], list[Finding]]:
    """Run every rule against one SKILL.md. Returns (blocking, advisory) findings."""
    blocking: list[Finding] = []
    advisory: list[Finding] = []

    def fail(rule: str, message: str) -> None:
        blocking.append(Finding(display, rule, message))

    try:
        text = skill_md.read_text(encoding="utf-8")
        frontmatter, body = split_frontmatter(text)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        fail("SL-1", str(exc))
        return blocking, advisory

    skill_dir = skill_md.parent

    # SL-2 name
    name = frontmatter.get("name")
    if not isinstance(name, str) or not name:
        fail("SL-2", "name is missing or not a string")
    else:
        if len(name) > NAME_MAX:
            fail("SL-2", f"name is {len(name)} characters; the limit is {NAME_MAX}")
        if not NAME_PATTERN.match(name):
            fail("SL-2", f"name '{name}' must be lowercase letters, digits and single hyphens")
        if name != skill_dir.name:
            fail("SL-2", f"name '{name}' does not match directory name '{skill_dir.name}'")

    # SL-3 description
    description = frontmatter.get("description")
    if not isinstance(description, str) or not description.strip():
        fail("SL-3", "description is missing or empty")
    elif len(description) > DESCRIPTION_MAX:
        fail(
            "SL-3",
            f"description is {len(description)} characters; the limit is {DESCRIPTION_MAX}",
        )

    # SL-4 body length
    body_lines = len(body.splitlines())
    if body_lines >= BODY_MAX_LINES:
        fail("SL-4", f"body is {body_lines} lines; it must be under {BODY_MAX_LINES}")

    # SL-5 referenced files exist
    for ref in referenced_files(body):
        if not (skill_dir / ref).is_file():
            fail("SL-5", f"references '{ref}', which does not exist beside the skill")

    # SL-6 home-directory paths
    for hit in home_paths(body):
        fail("SL-6", f"hard-coded home-directory path '{hit}'")

    # SL-9 allowed vs forbidden tools
    allowed = declared_tools(frontmatter, ALLOWED_TOOLS_KEYS)
    forbidden = declared_tools(frontmatter, FORBIDDEN_TOOLS_KEYS)
    if allowed and forbidden:
        overlap = sorted(allowed & forbidden)
        if overlap:
            fail("SL-9", f"tools both allowed and forbidden: {', '.join(overlap)}")

    # Advisory
    if not has_numbered_step(body):
        advisory.append(Finding(display, "SL-7", "body has no numbered step"))
    if not has_recovery_table(body):
        advisory.append(Finding(display, "SL-8", "body has no error-recovery table"))
    if allowed is None:
        advisory.append(Finding(display, "SL-10", "declares no allowed_tools list"))

    return blocking, advisory


def _display_path(path: Path, base: Path) -> str:
    for anchor in (base, Path.cwd()):
        try:
            return path.resolve().relative_to(anchor.resolve()).as_posix()
        except ValueError:
            continue
    return path.resolve().as_posix()


def _discover(root: Path) -> list[Path]:
    """SKILL.md files under *root*. Raises OSError if the root cannot be read."""
    if root.is_file():
        if root.name != SKILL_FILE:
            raise OSError(f"{root} is not a {SKILL_FILE} file")
        return [root]
    if not root.is_dir():
        raise OSError(f"{root} does not exist or is not a directory")
    return sorted(root.rglob(SKILL_FILE))


def lint(
    roots: Sequence[Path] | None = None,
    waivers: Iterable[Waiver] | None = None,
    base: Path | None = None,
) -> LintReport:
    """Check every SKILL.md under *roots*, applying *waivers*.

    Args:
        roots: Directories (searched recursively) or SKILL.md files. Defaults
            to the package's three skill roots.
        waivers: Known findings to waive. Defaults to :data:`lint_waivers.WAIVERS`.
        base: Directory that display paths and waiver paths are relative to.
            Defaults to the package directory.
    """
    roots = list(DEFAULT_ROOTS if roots is None else roots)
    waiver_list = list(WAIVERS if waivers is None else waivers)
    base = PACKAGE_DIR if base is None else base

    report = LintReport(roots=len(roots))
    seen: set[Path] = set()
    scanned_roots: list[str] = []
    for root in roots:
        try:
            skill_files = _discover(root)
        except OSError as exc:
            report.unreadable_roots.append(f"{_display_path(root, base)}: {exc}")
            continue
        scanned_roots.append(_display_path(root.parent if root.is_file() else root, base))
        for skill_md in skill_files:
            resolved = skill_md.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            report.skills += 1
            display = _display_path(skill_md.parent, base)
            blocking, advisory = check_skill(skill_md, display)
            report.findings.extend(blocking)
            report.advisories.extend(advisory)

    used: set[Waiver] = set()
    waived_findings: list[Finding] = []
    for finding in report.findings:
        match = next(
            (w for w in waiver_list if w.path == finding.skill and w.rule == finding.rule), None
        )
        if match is not None:
            used.add(match)
            waived_findings.append(
                Finding(finding.skill, finding.rule, finding.message, waived=True)
            )
        else:
            waived_findings.append(finding)
    report.findings = waived_findings

    # A waiver is unused only if its skill lies under a root this run scanned;
    # checking one unrelated path must not report every waiver as stale.
    def in_scope(waiver: Waiver) -> bool:
        return any(
            root == "." or waiver.path == root or waiver.path.startswith(f"{root}/")
            for root in scanned_roots
        )

    report.unused_waivers = [w for w in waiver_list if w not in used and in_scope(w)]
    return report


def format_report(report: LintReport, *, show_advisory: bool = False) -> list[str]:
    """Render the report as output lines; the summary line is always last."""
    lines = [f"[skill-lint] root unreadable: {entry}" for entry in report.unreadable_roots]
    for finding in report.findings:
        suffix = "  (waived)" if finding.waived else ""
        lines.append(f"[skill-lint] {finding.file}  {finding.rule}  {finding.message}{suffix}")
    for waiver in report.unused_waivers:
        lines.append(
            f"[skill-lint] {waiver.path}/{SKILL_FILE}  {waiver.rule}  "
            f"unused waiver ({waiver.date}): {waiver.reason}"
        )
    if show_advisory:
        for finding in report.advisories:
            lines.append(
                f"[skill-lint] {finding.file}  {finding.rule}  {finding.message}  (advisory)"
            )
    lines.append(report.summary())
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m selva_skills.lint",
        description="Static checks for SKILL.md files (open Agent Skills format).",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="skill roots or SKILL.md files (default: the package's three skill roots)",
    )
    parser.add_argument(
        "--advisory",
        action="store_true",
        help="also list each advisory observation (SL-7, SL-8, SL-10), not only the counts",
    )
    args = parser.parse_args(argv)
    report = lint(args.paths or None)
    for line in format_report(report, show_advisory=args.advisory):
        print(line)
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
