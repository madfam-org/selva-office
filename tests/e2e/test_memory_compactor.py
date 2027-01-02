"""
Tests for Gap 2: Memory LLM Summarization (MemoryCompactor).
"""

from __future__ import annotations

import sys
import time

import pytest


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    # Keep a first import of the module-level store inside the fixture directory.
    monkeypatch.chdir(tmp_path)
    from nexus_api.memory_store.db import EdgeMemoryDB

    db = EdgeMemoryDB(":memory:")
    yield db
    db.close()


def _seed_old_run(db, run_id: str, days_ago: int = 60):
    """Insert an episode and two transcripts backdated by days_ago."""
    cutoff = time.time() - (days_ago * 86400)
    db._conn.execute(
        "INSERT INTO conversation_episodes"
        " (id, run_id, agent_role, started_at)"
        " VALUES (?, ?, ?, ?)",
        (f"ep-{run_id}", run_id, "acp-analyst", cutoff),
    )
    for i, content in enumerate(["Phase I started scraping.", "Extracted 42 endpoints."]):
        db._conn.execute(
            "INSERT INTO transcripts (episode_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
            (f"ep-{run_id}", "assistant", content, cutoff + i),
        )


def test_compact_memory_replaces_old_rows(fresh_db):
    """The storage helpers replace verbose rows with the exact supplied summary."""
    _seed_old_run(fresh_db, "old-run-001", days_ago=60)

    from nexus_api.tasks.memory_tasks import (
        _fetch_raw_transcript,
        _get_old_run_ids,
        _replace_with_summary,
    )

    # Verify old runs are detected
    old_runs = _get_old_run_ids(fresh_db, before_days=30)
    assert "old-run-001" in old_runs

    # Run extractive summarisation directly
    raw = _fetch_raw_transcript(fresh_db, "old-run-001")
    assert "Phase I" in raw

    summary = "Extracted summary of old-run-001"
    _replace_with_summary(fresh_db, "old-run-001", summary)

    # After replacement, raw rows should be gone and summary row should exist
    cursor = fresh_db._conn.execute(
        "SELECT role, content FROM transcripts t"
        " JOIN conversation_episodes e ON t.episode_id = e.id"
        " WHERE e.run_id = ?",
        ("old-run-001",),
    )
    rows = cursor.fetchall()
    assert len(rows) == 1
    assert rows[0]["role"] == "summary"
    assert rows[0]["content"] == summary


@pytest.mark.asyncio
async def test_compact_memory_without_router(fresh_db, monkeypatch):
    from nexus_api.tasks.memory_tasks import _fetch_raw_transcript, compact_memory

    _seed_old_run(fresh_db, "old", days_ago=60)
    _seed_old_run(fresh_db, "recent", days_ago=1)
    before = _fetch_raw_transcript(fresh_db, "old")
    recent = _fetch_raw_transcript(fresh_db, "recent")
    assert len(before.splitlines()) == 2
    assert recent
    monkeypatch.setattr("nexus_api.memory_store.db.memory_store", fresh_db)
    monkeypatch.setitem(sys.modules, "madfam_inference", None)

    assert await compact_memory(retention_days=30) == {"compacted": 1, "run_ids": ["old"]}
    assert _fetch_raw_transcript(fresh_db, "old") == ""
    assert _fetch_raw_transcript(fresh_db, "recent") == recent
    summaries = fresh_db._conn.execute(
        "SELECT content FROM transcripts WHERE role = 'summary'"
    ).fetchall()
    assert [row["content"] for row in summaries] == [
        " | ".join(before.splitlines()) + " ... [2 total entries]"
    ]


def test_recent_runs_not_compacted(fresh_db, monkeypatch):
    """Runs started recently should not be compacted."""
    _seed_old_run(fresh_db, "new-run-001", days_ago=1)

    mod = __import__(
        "nexus_api.tasks.memory_tasks",
        fromlist=["_get_old_run_ids"],
    )
    old_runs = mod._get_old_run_ids(fresh_db, before_days=30)
    assert "new-run-001" not in old_runs
