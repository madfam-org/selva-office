"""Check Markdown discovery separately from the QA compiler's Python artifacts."""

from __future__ import annotations

import logging
import textwrap
from pathlib import Path

import pytest

SKILL_MD = textwrap.dedent("""\
    ---
    name: catalogue
    description: Describe items in a sample catalogue.
    ---
    Example instructions.
""")


@pytest.fixture()
def skills_dir(tmp_path: Path) -> Path:
    return tmp_path


class TestRegistryDiscovery:
    def test_list_skills_returns_descriptions(self, skills_dir, caplog):
        from selva_skills.registry import SkillRegistry

        package = skills_dir / "catalogue"
        package.mkdir()
        (package / "SKILL.md").write_text(SKILL_MD)
        with caplog.at_level(logging.WARNING, logger="selva_skills.registry"):
            registry = SkillRegistry(skills_dir=skills_dir)

        [skill] = registry.list_skills()
        assert skill.name == "catalogue"
        assert skill.description == "Describe items in a sample catalogue."
        assert registry.get_metadata("catalogue") == skill
        assert "Failed to parse" not in caplog.text

    @pytest.mark.parametrize("schema", ["", 'SKILL_SCHEMA_VERSION = "agentskills/v1"\n'])
    def test_python_artifacts_are_not_registry_entries(self, skills_dir, schema):
        from selva_skills.registry import SkillRegistry

        artifact = skills_dir / "catalogue.py"
        text = schema + 'SKILL_DESCRIPTION = "Python artifact"\n'
        artifact.write_text(text)
        registry = SkillRegistry(skills_dir=skills_dir)
        assert registry.list_skills() == []
        assert registry.get_metadata("catalogue") is None

        package = skills_dir / "catalogue"
        package.mkdir()
        (package / "SKILL.md").write_text(SKILL_MD)
        registry.refresh()
        [skill] = registry.list_skills()
        assert skill.description == "Describe items in a sample catalogue."
        assert artifact.read_text() == text

    def test_mismatched_markdown_name_warns_and_is_excluded(self, skills_dir, caplog):
        from selva_skills.registry import SkillRegistry

        package = skills_dir / "different-name"
        package.mkdir()
        (package / "SKILL.md").write_text(SKILL_MD)
        with caplog.at_level(logging.WARNING, logger="selva_skills.registry"):
            registry = SkillRegistry(skills_dir=skills_dir)
        assert registry.list_skills() == []
        assert "Failed to parse" in caplog.text
        assert "SKILL.md" in caplog.text


class TestQAOracleV1Synthesis:
    def test_synthesis_prompt_mandates_schema_version(self, tmp_path, monkeypatch):
        """The SKILL_SYNTHESIS_PROMPT should require SKILL_SCHEMA_VERSION = 'agentskills/v1'."""
        from selva_workflows.acp_qa_oracle import SKILL_SYNTHESIS_PROMPT

        assert "agentskills/v1" in SKILL_SYNTHESIS_PROMPT
        assert "SKILL_SCHEMA_VERSION" in SKILL_SYNTHESIS_PROMPT
        assert "SKILL_VERSION" in SKILL_SYNTHESIS_PROMPT
        assert "SKILL_AUTHOR" in SKILL_SYNTHESIS_PROMPT
        assert "SKILL_TAGS" in SKILL_SYNTHESIS_PROMPT

    def test_stub_fallback_includes_run_id(self, tmp_path, monkeypatch):
        """Stub compiler should at minimum embed the run_id in SKILL_METADATA."""
        monkeypatch.setenv("SELVA_SKILLS_DIR", str(tmp_path))

        from selva_workflows.acp_qa_oracle import ACPQAOracleNode

        node = ACPQAOracleNode(source_code="x = 1", test_suite="")
        path = node._compile_skill_stub("run-v1-check")

        with open(path) as f:
            content = f.read()
        assert "run-v1-check" in content
        assert "SKILL_ENTRYPOINT" in content
