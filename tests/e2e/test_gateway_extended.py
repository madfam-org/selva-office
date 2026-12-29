"""Slack, inbound email and SMS with local configuration and isolated task doubles."""

import base64
import hashlib
import hmac
import time
from urllib.parse import urlencode


class TestSlackGateway:
    URL = "/api/v1/gateway/slack/webhook"

    def _signed(self, client, target, ts):
        body = urlencode({"command": "/initiate_acp", "text": target, "user_name": "fixture"})
        sig_base = f"v0:{ts}:{body}"
        sig = "v0=" + hmac.new(b"fixture", sig_base.encode(), hashlib.sha256).hexdigest()
        return client.post(
            self.URL,
            content=body.encode(),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Signature": sig,
                "X-Slack-Request-Timestamp": str(ts),
            },
        )

    def test_initiate_acp_with_valid_sig(self, gateway_client, gateway_io):
        gateway_io.settings.slack_signing_secret = "fixture"
        resp = self._signed(gateway_client, gateway_io.target, int(time.time()))
        gateway_io.assert_acp(resp, "slack")

    def test_rejects_stale_timestamp(self, gateway_client, gateway_io):
        gateway_io.settings.slack_signing_secret = "fixture"
        resp = self._signed(gateway_client, gateway_io.target, int(time.time()) - 400)
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Slack request timestamp too old"
        gateway_io.assert_idle()


class TestEmailGateway:
    URL = "/api/v1/gateway/email/inbound"

    def test_whitelisted_sender_triggers_acp(self, gateway_client, gateway_io):
        gateway_io.settings.gateway_email_whitelist = "reader@example.invalid"
        resp = gateway_client.post(
            self.URL,
            json={
                "from": "reader@example.invalid",
                "text": f"Intro\ninitiate_acp: {gateway_io.target}",
            },
        )
        gateway_io.assert_acp(resp, "email")

    def test_unlisted_sender_is_rejected(self, gateway_client, gateway_io):
        gateway_io.settings.gateway_email_whitelist = "reader@example.invalid"
        resp = gateway_client.post(
            self.URL,
            json={"from": "other@example.invalid", "text": f"initiate_acp: {gateway_io.target}"},
        )
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Sender not authorised"
        gateway_io.assert_idle()


class TestSMSGateway:
    URL = "/api/v1/gateway/sms/inbound"

    def _signed(self, client, text):
        fields = {"From": "fixture", "Body": text}
        url = str(client.base_url.join(self.URL))
        payload = url + "".join(k + v for k, v in sorted(fields.items()))
        signature = base64.b64encode(hmac.digest(b"fixture", payload.encode(), "sha1")).decode()
        return client.post(self.URL, data=fields, headers={"X-Twilio-Signature": signature})

    def test_acp_sms_command_no_auth_configured(self, gateway_client, gateway_io):
        gateway_io.settings.twilio_auth_token = ""
        resp = gateway_client.post(
            self.URL, data={"From": "fixture", "Body": f"acp {gateway_io.target}"}
        )
        assert resp.status_code == 503
        assert resp.json()["detail"] == "webhook endpoint not configured"
        gateway_io.assert_idle()

    def test_acp_sms_command_configured(self, gateway_client, gateway_io):
        gateway_io.settings.twilio_auth_token = "fixture"
        resp = self._signed(gateway_client, f"acp {gateway_io.target}")
        gateway_io.assert_acp(resp, "sms")

    def test_unknown_sms_body_ignored(self, gateway_client, gateway_io):
        gateway_io.settings.twilio_auth_token = "fixture"
        resp = self._signed(gateway_client, "hello world")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ignored"
        gateway_io.assert_idle()
