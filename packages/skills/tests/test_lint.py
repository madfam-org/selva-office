"""Tests for the static SKILL.md checker (selva_skills.lint)."""

from __future__ import annotations

from pathlib import Path

import pytest

from selva_skills.lint import DEFAULT_ROOTS, LintReport, format_report, lint, main
from selva_skills.lint_waivers import WAIVERS, Waiver

GOOD_BODY = (
    "# Example\n\n"
    "1. Read the input.\n"
    "2. Write the output.\n\n"
    "| Error | Recovery |\n"
    "|---|---|\n"
    "| Input missing | Ask for it |\n"
)


def write_skill(
    root: Path,
    dir_name: str = "good-skill",
    *,
    name: str | None = None,
    description: str = "Does one thing well.",
    body: str = GOOD_BODY,
    tools: str = "allowed_tools: [file_read]\n",
    extra_frontmatter: str = "",
    raw: str | None = None,
) -> Path:
    skill_dir = root / dir_name
    skill_dir.mkdir(parents=True, exist_ok=True)
    if raw is None:
        raw = (
            "---\n"
            f"name: {dir_name if name is None else name}\n"
            f"description: {description}\n"
            f"{tools}"
            f"{extra_frontmatter}"
            "---\n\n"
            f"{body}"
        )
    (skill_dir / "SKILL.md").write_text(raw, encoding="utf-8")
    return skill_dir


def run(root: Path, waivers: tuple[Waiver, ...] = ()) -> LintReport:
    return lint([root], waivers=waivers, base=root)


def rules(report: LintReport) -> list[str]:
    return [f.rule for f in report.findings]


# -- Passing baseline ---------------------------------------------------------


def test_clean_skill_passes(tmp_path: Path) -> None:
    write_skill(tmp_path)
    report = run(tmp_path)
    assert report.skills == 1
    assert report.findings == []
    assert report.status == "OK"
    assert report.exit_code == 0
    assert report.advisories == []
    assert report.summary() == (
        "skill_lint=OK roots=1 skills=1 failed=0 findings=0 waived=0 unused_waivers=0 "
        "no_numbered_steps=0 no_recovery_table=0 no_allowed_tools=0"
    )


# -- SL-1 frontmatter ---------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "# No frontmatter\n",
        "---\nname: bad\n",
        "---\nname: [unclosed\n---\nbody\n",
        "---\n- a list\n- not a mapping\n---\nbody\n",
    ],
)
def test_g0_1_unparseable_frontmatter_fails(tmp_path: Path, raw: str) -> None:
    write_skill(tmp_path, "bad", raw=raw)
    report = run(tmp_path)
    assert rules(report) == ["SL-1"]
    assert report.status == "FAIL"
    assert report.exit_code == 1


# -- SL-2 name ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("dir_name", "name"),
    [
        ("my-skill", "other-skill"),  # does not match the directory
        ("My-Skill", "My-Skill"),  # uppercase
        ("my--skill", "my--skill"),  # double hyphen
        ("a" * 65, "a" * 65),  # too long
    ],
)
def test_g0_2_bad_name_fails(tmp_path: Path, dir_name: str, name: str) -> None:
    write_skill(tmp_path, dir_name, name=name)
    report = run(tmp_path)
    assert "SL-2" in rules(report)
    assert set(rules(report)) == {"SL-2"}
    assert report.exit_code == 1


def test_g0_2_missing_name_fails(tmp_path: Path) -> None:
    write_skill(tmp_path, "nameless", raw="---\ndescription: x\n---\n" + GOOD_BODY)
    assert rules(run(tmp_path)) == ["SL-2"]


def test_g0_2_name_at_limit_passes(tmp_path: Path) -> None:
    write_skill(tmp_path, "a" * 64)
    report = run(tmp_path)
    assert report.findings == []
    assert report.exit_code == 0


# -- SL-3 description ---------------------------------------------------------


def test_g0_3_missing_description_fails(tmp_path: Path) -> None:
    write_skill(tmp_path, "nodesc", raw="---\nname: nodesc\n---\n" + GOOD_BODY)
    assert rules(run(tmp_path)) == ["SL-3"]


def test_g0_3_empty_description_fails(tmp_path: Path) -> None:
    write_skill(tmp_path, description='""')
    assert rules(run(tmp_path)) == ["SL-3"]


def test_g0_3_long_description_fails_and_limit_passes(tmp_path: Path) -> None:
    write_skill(tmp_path / "over", description="x" * 1025)
    assert rules(run(tmp_path / "over")) == ["SL-3"]
    write_skill(tmp_path / "at", description="x" * 1024)
    assert run(tmp_path / "at").findings == []


# -- SL-4 body length ---------------------------------------------------------


def test_g0_4_body_of_500_lines_fails(tmp_path: Path) -> None:
    body = GOOD_BODY + "\n".join(f"line {i}" for i in range(500))
    write_skill(tmp_path, body=body)
    report = run(tmp_path)
    assert rules(report) == ["SL-4"]


def test_g0_4_body_of_499_lines_passes(tmp_path: Path) -> None:
    lines = GOOD_BODY.splitlines()
    body = "\n".join(lines + [f"line {i}" for i in range(499 - len(lines))])
    assert len(body.splitlines()) == 499
    write_skill(tmp_path, body=body)
    assert run(tmp_path).findings == []


# -- SL-5 referenced files ----------------------------------------------------


def test_g0_5_missing_reference_fails(tmp_path: Path) -> None:
    write_skill(tmp_path, body=GOOD_BODY + "\nRead `references/guide.md` first.\n")
    report = run(tmp_path)
    assert rules(report) == ["SL-5"]
    assert "references/guide.md" in report.findings[0].message


def test_g0_5_existing_reference_passes(tmp_path: Path) -> None:
    skill_dir = write_skill(
        tmp_path,
        body=GOOD_BODY
        + "\nRead `references/guide.md`, then run:\n\n```bash\npython3 scripts/run.py\n```\n",
    )
    (skill_dir / "references").mkdir()
    (skill_dir / "references" / "guide.md").write_text("guide")
    (skill_dir / "scripts").mkdir()
    (skill_dir / "scripts" / "run.py").write_text("print('ok')")
    assert run(tmp_path).findings == []


def test_g0_5_script_run_in_fenced_code_is_checked(tmp_path: Path) -> None:
    write_skill(tmp_path, body=GOOD_BODY + "\n```bash\npython scripts/missing.py --x\n```\n")
    assert rules(run(tmp_path)) == ["SL-5"]


def test_g0_5_ignores_examples_urls_comments_and_foreign_paths(tmp_path: Path) -> None:
    body = GOOD_BODY + (
        "\n```\nmy-skill/\n  scripts/example.py   # create this\n  assets/logo.png\n```\n"
        "See https://example.org/repo/scripts/tool.py for details.\n"
        "<!-- generated by scripts/generator.py -->\n"
        "Unpack with `ooxml/scripts/unpack.py` or `/opt/x/scripts/y.py`.\n"
        "The `scripts/` folder is optional; `scripts/run` has no extension.\n"
    )
    write_skill(tmp_path, body=body)
    assert run(tmp_path).findings == []


# -- SL-6 home-directory paths ------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["/Users/someone/project", "/home/someone/project", "C:\\Users\\someone\\project"],
)
def test_g0_6_home_path_fails(tmp_path: Path, path: str) -> None:
    write_skill(tmp_path, body=GOOD_BODY + f"\nOpen `{path}`.\n")
    assert rules(run(tmp_path)) == ["SL-6"]


def test_g0_6_home_path_in_code_block_fails(tmp_path: Path) -> None:
    write_skill(tmp_path, body=GOOD_BODY + "\n```\ncd /home/someone\n```\n")
    assert rules(run(tmp_path)) == ["SL-6"]


def test_g0_6_relative_and_placeholder_paths_pass(tmp_path: Path) -> None:
    body = GOOD_BODY + (
        "\nUse `~/project`, `$HOME/project`, `/home/<user>` or the API at `/api/Users/42`.\n"
    )
    write_skill(tmp_path, body=body)
    assert run(tmp_path).findings == []


# -- SL-9 allowed vs forbidden tools -----------------------------------------


@pytest.mark.parametrize(
    "frontmatter",
    [
        # both top level, YAML lists
        "allowed_tools: [file_read, shell]\nforbidden_tools: [shell]\n",
        # allowed top level, forbidden under metadata as a space-separated string
        "allowed_tools: [file_read, shell]\nmetadata:\n  forbidden_tools: shell git_push\n",
        # both under metadata, space-separated strings
        "metadata:\n  allowed_tools: file_read shell\n  forbidden_tools: shell\n",
        # open-format hyphenated spelling
        "allowed-tools: file_read shell\nforbidden_tools: [shell]\n",
    ],
)
def test_g0_9_forbidden_tool_also_allowed_fails(tmp_path: Path, frontmatter: str) -> None:
    write_skill(tmp_path, tools=frontmatter)
    report = run(tmp_path)
    assert rules(report) == ["SL-9"]
    assert "shell" in report.findings[0].message


def test_g0_9_disjoint_tools_pass(tmp_path: Path) -> None:
    write_skill(
        tmp_path,
        tools="allowed_tools: [file_read, api_call]\nmetadata:\n  forbidden_tools: shell\n",
    )
    report = run(tmp_path)
    assert report.findings == []
    assert report.advisories == []


def test_g0_9_no_forbidden_tools_is_not_a_finding(tmp_path: Path) -> None:
    write_skill(tmp_path, tools="allowed_tools: [shell]\n")
    assert run(tmp_path).findings == []


def test_g0_10_no_tool_list_is_advisory_only(tmp_path: Path) -> None:
    write_skill(tmp_path / "none", tools="")
    report = run(tmp_path / "none")
    assert report.findings == []
    assert report.exit_code == 0
    assert [f.rule for f in report.advisories] == ["SL-10"]
    assert report.summary().endswith("no_allowed_tools=1")
    write_skill(tmp_path / "meta", tools="metadata:\n  allowed_tools: file_read\n")
    assert run(tmp_path / "meta").advisories == []


# -- Advisory observations ----------------------------------------------------


def test_advisories_counted_but_never_fail(tmp_path: Path) -> None:
    write_skill(tmp_path, tools="", body="# Example\n\nJust prose, no steps and no table.\n")
    report = run(tmp_path)
    assert report.findings == []
    assert report.exit_code == 0
    assert {f.rule for f in report.advisories} == {"SL-7", "SL-8", "SL-10"}
    assert "no_numbered_steps=1 no_recovery_table=1 no_allowed_tools=1" in report.summary()


def test_spanish_recovery_table_and_numbered_heading_count(tmp_path: Path) -> None:
    body = (
        "# Ejemplo\n\n### Paso 1 Leer\n\n"
        "| Síntoma | Acción |\n|:---|---:|\n| Falta el archivo | Pedirlo |\n"
    )
    write_skill(tmp_path, body=body)
    assert run(tmp_path).advisories == []


# -- Waivers ------------------------------------------------------------------


def test_waived_finding_is_counted_and_does_not_fail(tmp_path: Path) -> None:
    write_skill(tmp_path, "renamed", name="original-name")
    waivers = (Waiver("renamed", "SL-2", "upstream name", "2026-12-05"),)
    report = run(tmp_path, waivers)
    assert len(report.findings) == 1
    assert report.findings[0].waived
    assert report.waived == 1
    assert report.unused_waivers == []
    assert report.status == "OK"
    assert report.exit_code == 0
    lines = format_report(report)
    assert lines[0].startswith("[skill-lint] renamed/SKILL.md  SL-2  ")
    assert lines[0].endswith("(waived)")
    assert "findings=1 waived=1 unused_waivers=0" in lines[-1]


def test_waiver_covers_only_its_rule(tmp_path: Path) -> None:
    write_skill(tmp_path, "renamed", name="original-name", description='""')
    waivers = (Waiver("renamed", "SL-2", "upstream name", "2026-12-05"),)
    report = run(tmp_path, waivers)
    assert report.status == "FAIL"
    assert [(f.rule, f.waived) for f in report.findings] == [("SL-2", True), ("SL-3", False)]


def test_unused_waiver_is_reported(tmp_path: Path) -> None:
    write_skill(tmp_path)
    stale = Waiver("good-skill", "SL-4", "was long once", "2026-12-05")
    report = run(tmp_path, (stale,))
    assert report.unused_waivers == [stale]
    assert report.exit_code == 0
    lines = format_report(report)
    assert any("unused waiver" in line for line in lines)
    assert "unused_waivers=1" in lines[-1]


def test_waiver_outside_scanned_roots_is_not_reported_unused(tmp_path: Path) -> None:
    write_skill(tmp_path / "scanned")
    elsewhere = Waiver("other-root/some-skill", "SL-4", "not scanned here", "2026-12-05")
    inside = Waiver("scanned/gone-skill", "SL-4", "skill was removed", "2026-12-05")
    report = lint([tmp_path / "scanned"], waivers=(elsewhere, inside), base=tmp_path)
    assert report.unused_waivers == [inside]


# -- Undetermined -------------------------------------------------------------


def test_zero_skills_is_undetermined(tmp_path: Path) -> None:
    report = run(tmp_path)
    assert report.skills == 0
    assert report.status == "UNDETERMINED"
    assert report.exit_code == 2
    assert report.summary().startswith("skill_lint=UNDETERMINED roots=1 skills=0 ")


def test_unreadable_root_is_undetermined(tmp_path: Path) -> None:
    write_skill(tmp_path / "ok")
    report = lint([tmp_path / "ok", tmp_path / "missing"], waivers=(), base=tmp_path)
    assert report.skills == 1
    assert report.unreadable_roots
    assert report.exit_code == 2
    assert format_report(report)[0].startswith("[skill-lint] root unreadable: missing")


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path)]) == 2
    assert capsys.readouterr().out.strip().endswith("no_allowed_tools=0")
    write_skill(tmp_path, "bad", name="not-bad")
    assert main([str(tmp_path)]) == 1
    out = capsys.readouterr().out.strip().splitlines()
    assert out[-1].startswith("skill_lint=FAIL ")


# -- The real tree ------------------------------------------------------------


def test_real_skill_roots_pass() -> None:
    report = lint()
    assert report.roots == len(DEFAULT_ROOTS) == 3
    assert report.unreadable_roots == []
    assert report.skills >= 57
    assert report.failed_skills == set(), format_report(report)
    assert report.status == "OK"
    assert report.exit_code == 0
    assert report.unused_waivers == []
    assert report.waived == len(WAIVERS)
    first_party = [f for f in report.findings if f.skill.startswith("skill-definitions/")]
    assert first_party == []
