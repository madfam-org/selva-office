"""In-process WhatsApp, Matrix, Mattermost and Signal gateway contracts."""

import hmac
import json

import pytest

pytestmark = pytest.mark.asyncio


def _make_whatsapp_payload(text: str, from_number: str = "fixture-source") -> dict:
    return {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {"text": {"body": text}, "from": from_number},
                            ]
                        }
                    }
                ],
            }
        ]
    }


def _make_matrix_payload(text: str, sender: str = "@fixture:example.invalid") -> dict:
    return {
        "events": [
            {
                "type": "m.room.message",
                "sender": sender,
                "content": {"msgtype": "m.text", "body": text},
            }
        ]
    }


def _relay_body(payload, header):
    content = json.dumps(payload).encode()
    signature = "sha256=" + hmac.digest(b"fixture", content, "sha256").hex()
    return {"content": content, "headers": {"Content-Type": "application/json", header: signature}}


class TestWhatsAppGateway:
    URL = "/api/v1/gateway/whatsapp/webhook"

    async def test_webhook_verification_challenge(self, gateway_async_client, gateway_io):
        gateway_io.settings.whatsapp_verify_token = "fixture"
        params = {"hub.mode": "subscribe", "hub.verify_token": "fixture", "hub.challenge": "abc123"}
        response = await gateway_async_client.get(self.URL, params=params)
        assert response.status_code == 200
        assert response.text == "abc123"
        gateway_io.assert_idle()

    async def test_webhook_verification_fails_wrong_token(self, gateway_async_client, gateway_io):
        gateway_io.settings.whatsapp_verify_token = "fixture"
        params = {"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "abc123"}
        response = await gateway_async_client.get(self.URL, params=params)
        assert response.status_code == 403
        assert response.json()["detail"] == "WhatsApp webhook verification failed"
        gateway_io.assert_idle()

    async def test_acp_command_triggers_task(self, gateway_async_client, gateway_io):
        gateway_io.settings.whatsapp_access_token = "fixture"
        payload = _make_whatsapp_payload(f"acp {gateway_io.target}")
        response = await gateway_async_client.post(
            self.URL, **_relay_body(payload, "X-Hub-Signature-256")
        )
        gateway_io.assert_acp(response, "whatsapp")


class TestMatrixGateway:
    URL = "/api/v1/gateway/matrix/webhook"

    async def test_valid_token_routes_acp(self, gateway_async_client, gateway_io):
        gateway_io.settings.matrix_appservice_token = "fixture"
        payload = _make_matrix_payload(f"acp {gateway_io.target}")
        response = await gateway_async_client.post(
            self.URL, json=payload, headers={"Authorization": "Bearer fixture"}
        )
        gateway_io.assert_acp(response, "matrix")

    async def test_invalid_token_rejected(self, gateway_async_client, gateway_io):
        gateway_io.settings.matrix_appservice_token = "fixture"
        payload = _make_matrix_payload(f"acp {gateway_io.target}")
        response = await gateway_async_client.post(
            self.URL, json=payload, headers={"Authorization": "Bearer wrong"}
        )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid Matrix appservice token"
        gateway_io.assert_idle()


class TestMattermostGateway:
    URL = "/api/v1/gateway/mattermost/webhook"

    async def test_slash_command_triggers_acp(self, gateway_async_client, gateway_io):
        gateway_io.settings.mattermost_token = "fixture"
        response = await gateway_async_client.post(
            self.URL,
            data={"token": "fixture", "text": gateway_io.target, "user_name": "fixture"},
        )
        gateway_io.assert_acp(response, "mattermost")

    async def test_invalid_token_rejected(self, gateway_async_client, gateway_io):
        gateway_io.settings.mattermost_token = "fixture"
        response = await gateway_async_client.post(
            self.URL, data={"token": "wrong", "text": gateway_io.target}
        )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid Mattermost token"
        gateway_io.assert_idle()


class TestSignalGateway:
    URL = "/api/v1/gateway/signal/webhook"

    def _message(self, source, target):
        payload = {"envelope": {"source": source, "dataMessage": {"message": f"acp {target}"}}}
        return _relay_body(payload, "X-Webhook-Signature")

    async def test_whitelisted_source_triggers_acp(self, gateway_async_client, gateway_io):
        gateway_io.settings.signal_webhook_secret = "fixture"
        gateway_io.settings.signal_allowed_numbers = "fixture-source"
        response = await gateway_async_client.post(
            self.URL, **self._message("fixture-source", gateway_io.target)
        )
        gateway_io.assert_acp(response, "signal")

    async def test_non_whitelisted_source_rejected(self, gateway_async_client, gateway_io):
        gateway_io.settings.signal_webhook_secret = "fixture"
        gateway_io.settings.signal_allowed_numbers = "fixture-source"
        response = await gateway_async_client.post(
            self.URL, **self._message("other-source", gateway_io.target)
        )
        assert response.status_code == 403
        assert response.json()["detail"] == "Signal source not in allowlist"
        gateway_io.assert_idle()
