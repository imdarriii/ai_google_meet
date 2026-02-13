"""Tests for RecallClient — HTTP API wrapper with mocked responses."""

import pytest
import httpx
import respx

from meet_agent.transport.client import RecallClient
from meet_agent.transport.models import CreateBotRequest, RecordingConfig

BASE_URL = "https://ap-northeast-1.recall.ai"


@pytest.fixture
def client():
    c = RecallClient(api_key="test-key", base_url=BASE_URL)
    yield c


class TestCreateBot:
    @respx.mock
    async def test_create_bot_success(self, client: RecallClient):
        respx.post(f"{BASE_URL}/api/v1/bot/").mock(
            return_value=httpx.Response(
                201,
                json={
                    "id": "bot-abc",
                    "bot_name": "AI Assistant",
                    "status_changes": [
                        {"code": "joining_call", "message": None},
                    ],
                    "metadata": {},
                },
            )
        )

        req = CreateBotRequest(
            meeting_url="https://meet.google.com/abc-defg-hij",
        )
        bot = await client.create_bot(req)

        assert bot.id == "bot-abc"
        assert bot.latest_status == "joining_call"
        await client.close()

    @respx.mock
    async def test_create_bot_sends_correct_payload(self, client: RecallClient):
        route = respx.post(f"{BASE_URL}/api/v1/bot/").mock(
            return_value=httpx.Response(201, json={"id": "bot-xyz"}),
        )

        req = CreateBotRequest(
            meeting_url="https://meet.google.com/test-meet",
            bot_name="TestBot",
        )
        await client.create_bot(req)

        assert route.called
        body = route.calls[0].request.content
        assert b"test-meet" in body
        assert b"TestBot" in body
        await client.close()


class TestSendAudio:
    @respx.mock
    async def test_send_audio(self, client: RecallClient):
        respx.post(f"{BASE_URL}/api/v1/bot/bot-1/output_audio/").mock(
            return_value=httpx.Response(200),
        )

        await client.send_audio("bot-1", "dGVzdA==")
        await client.close()


class TestSendChat:
    @respx.mock
    async def test_send_chat_message(self, client: RecallClient):
        route = respx.post(f"{BASE_URL}/api/v1/bot/bot-1/send_chat_message/").mock(
            return_value=httpx.Response(200),
        )

        await client.send_chat_message("bot-1", "Hello from bot!")

        assert route.called
        body = route.calls[0].request.content
        assert b"Hello from bot!" in body
        await client.close()


class TestLeaveCall:
    @respx.mock
    async def test_leave_call(self, client: RecallClient):
        respx.post(f"{BASE_URL}/api/v1/bot/bot-1/leave_call/").mock(
            return_value=httpx.Response(200),
        )

        await client.leave_call("bot-1")
        await client.close()


class TestGetBot:
    @respx.mock
    async def test_get_bot(self, client: RecallClient):
        respx.get(f"{BASE_URL}/api/v1/bot/bot-1/").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "bot-1",
                    "bot_name": "AI Assistant",
                    "status_changes": [
                        {"code": "joining_call"},
                        {"code": "in_call_recording"},
                    ],
                },
            )
        )

        bot = await client.get_bot("bot-1")
        assert bot.id == "bot-1"
        assert bot.latest_status == "in_call_recording"
        await client.close()


class TestAuthHeader:
    @respx.mock
    async def test_auth_token_sent(self, client: RecallClient):
        route = respx.get(f"{BASE_URL}/api/v1/bot/bot-1/").mock(
            return_value=httpx.Response(200, json={"id": "bot-1"}),
        )

        await client.get_bot("bot-1")

        auth_header = route.calls[0].request.headers["authorization"]
        assert auth_header == "Token test-key"
        await client.close()
