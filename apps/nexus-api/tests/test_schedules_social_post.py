"""Validation tests for SOCIAL_POST schedules → materializer contract."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from nexus_api.services.scheduled_actions import prepare_social_post_schedule_payload


class TestPrepareSocialPostSchedulePayload:
    def test_keeps_the_post_and_drops_server_set_keys(self) -> None:
        post = {
            "platform": "reddit",
            "subreddit": "selva",
            "title": "Hello",
            "body": "Proof-backed copy",
            "persona_id": "growth",
        }
        server_set = {
            "org_id": "org-abc",
            "playbook_id": "p",
            "hitl_status": "pending",
            "materialized_from_schedule": "s",
        }
        assert prepare_social_post_schedule_payload({**post, **server_set}) == post

    def test_rejects_missing_platform(self) -> None:
        with pytest.raises(HTTPException) as exc:
            prepare_social_post_schedule_payload({"text": "hi"})
        assert exc.value.status_code == 422

    def test_rejects_incomplete_reddit_payload(self) -> None:
        with pytest.raises(HTTPException) as exc:
            prepare_social_post_schedule_payload(
                {"platform": "reddit", "subreddit": "selva"},
            )
        assert exc.value.status_code == 422

    @pytest.mark.parametrize(
        "extra",
        [
            {"persona_id": "p" * 65},
            {"persona_id": 7},
            {"max_retries": "many"},
            {"max_retries": 11},
            {"max_retries": -1},
            {"max_retries": True},
        ],
    )
    def test_rejects_values_the_queue_cannot_store(self, extra: dict[str, object]) -> None:
        with pytest.raises(HTTPException) as exc:
            prepare_social_post_schedule_payload({"platform": "bluesky", "text": "hi", **extra})
        assert exc.value.status_code == 422
