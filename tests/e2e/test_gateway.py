"""Telegram and Discord through the application's in-process ASGI routes."""

import hashlib
import hmac
import json


class TestTelegramGateway:
    URL = "/api/v1/gateway/telegram/webhook"
    HEADER = "X-Telegram-Bot-Api-Secret-Token"

    def test_initiate_acp_no_secret_configured(self, gateway_client, gateway_io):
        gateway_io.settings.telegram_webhook_secret = ""
        payload = {"message": {"text": f"/initiate_acp {gateway_io.target}"}}
        resp = gateway_client.post(self.URL, json=payload)
        assert resp.status_code == 503
        assert resp.json()["detail"] == "webhook endpoint not configured"
        gateway_io.assert_idle()

    def test_initiate_acp_configured(self, gateway_client, gateway_io):
        gateway_io.settings.telegram_webhook_secret = "fixture"
        payload = {"message": {"text": f"/initiate_acp {gateway_io.target}"}}
        resp = gateway_client.post(self.URL, json=payload, headers={self.HEADER: "fixture"})
        gateway_io.assert_acp(resp, "telegram")

    def test_rejects_bad_secret(self, gateway_client, gateway_io):
        gateway_io.settings.telegram_webhook_secret = "fixture"
        payload = {"message": {"text": f"/initiate_acp {gateway_io.target}"}}
        resp = gateway_client.post(self.URL, json=payload, headers={self.HEADER: "wrong"})
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid Telegram secret token"
        gateway_io.assert_idle()

    def test_ignored_for_unknown_command(self, gateway_client, gateway_io):
        gateway_io.settings.telegram_webhook_secret = "fixture"
        payload = {"message": {"text": "/hello world"}}
        resp = gateway_client.post(self.URL, json=payload, headers={self.HEADER: "fixture"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "ignored"
        gateway_io.assert_idle()


class TestDiscordGateway:
    URL = "/api/v1/gateway/discord/webhook"

    def _signed_request(self, client, payload: dict, secret: str):
        body = json.dumps(payload).encode()
        sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return client.post(
            self.URL,
            content=body,
            headers={"Content-Type": "application/json", "X-Signature-256": sig},
        )

    def test_status_command_unavailable_when_unconfigured(self, gateway_client, gateway_io):
        gateway_io.settings.discord_webhook_secret = ""
        resp = gateway_client.post(self.URL, json={"content": "/status acp"})
        assert resp.status_code == 503
        assert resp.json()["detail"] == "Discord webhook secret not configured -- endpoint disabled"
        gateway_io.assert_idle()

    def test_status_command_returns_fts_results(self, gateway_client, gateway_io):
        gateway_io.settings.discord_webhook_secret = "fixture"
        hits = [{"run_id": "fixture", "agent_role": "acp", "content": "sample result"}]
        gateway_io.memory.fts_search.return_value = hits
        resp = self._signed_request(gateway_client, {"content": "/status acp"}, "fixture")
        assert resp.status_code == 200
        assert resp.json() == {
            "status": "success",
            "action": "memory_recall",
            "query": "acp",
            "results": hits,
        }
        gateway_io.memory.fts_search.assert_called_once_with("acp", limit=5)
        gateway_io.memory.insert_transcript.assert_not_called()
        gateway_io.task.delay.assert_not_called()
        gateway_io.resolve.assert_not_called()

    def test_rejects_invalid_signature(self, gateway_client, gateway_io):
        gateway_io.settings.discord_webhook_secret = "fixture"
        payload = {"content": f"/initiate_acp {gateway_io.target}"}
        resp = self._signed_request(gateway_client, payload, "wrong")
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid Discord webhook signature"
        gateway_io.assert_idle()

    def test_initiate_acp_from_discord_with_valid_sig(self, gateway_client, gateway_io):
        gateway_io.settings.discord_webhook_secret = "fixture"
        payload = {"content": f"/initiate_acp {gateway_io.target}"}
        resp = self._signed_request(gateway_client, payload, "fixture")
        gateway_io.assert_acp(resp, "discord")
