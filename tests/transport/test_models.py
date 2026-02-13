"""Tests for Recall AI Pydantic models — serialization & validation."""

from meet_agent.transport.models import (
    AudioData,
    AutomaticAudioOutput,
    BotResponse,
    BotStatus,
    BotStatusEvent,
    BotStatusEventData,
    CreateBotRequest,
    EndpointConfig,
    OutputAudioRequest,
    Participant,
    RealTimeEndpoint,
    RealTimeEndpointType,
    RecordingConfig,
    TranscriptConfig,
    TranscriptData,
    TranscriptEvent,
    TranscriptEventPayload,
    TranscriptWord,
    Timestamp,
)


class TestAudioModels:
    def test_audio_data_defaults(self):
        ad = AudioData(b64_data="abc123==")
        assert ad.kind == "mp3"
        assert ad.b64_data == "abc123=="

    def test_output_audio_request_serialization(self):
        req = OutputAudioRequest(b64_data="dGVzdA==")
        d = req.model_dump()
        assert d == {"kind": "mp3", "b64_data": "dGVzdA=="}

    def test_automatic_audio_output_with_recording(self):
        from meet_agent.transport.models import InCallRecording
        auto = AutomaticAudioOutput(
            in_call_recording=InCallRecording(
                data=AudioData(b64_data="hello=="),
            ),
        )
        d = auto.model_dump(exclude_none=True)
        assert "in_call_recording" in d
        assert d["in_call_recording"]["data"]["b64_data"] == "hello=="


class TestCreateBotRequest:
    def test_minimal_request(self):
        req = CreateBotRequest(meeting_url="https://meet.google.com/abc-defg-hij")
        d = req.model_dump(exclude_none=True)
        assert d["meeting_url"] == "https://meet.google.com/abc-defg-hij"
        assert d["bot_name"] == "AI Assistant"
        assert "recording_config" in d

    def test_full_request_with_endpoints(self):
        req = CreateBotRequest(
            meeting_url="https://meet.google.com/abc-defg-hij",
            bot_name="TestBot",
            automatic_audio_output=AutomaticAudioOutput(
                in_call_recording_disclaimer=AudioData(b64_data="greeting=="),
            ),
            recording_config=RecordingConfig(
                transcript=TranscriptConfig(),
                real_time_endpoints=[
                    RealTimeEndpoint(
                        type=RealTimeEndpointType.WEBHOOK,
                        config=EndpointConfig(
                            url="https://example.com/webhook",
                            events=["transcript.data"],
                        ),
                    ),
                ],
            ),
        )
        d = req.model_dump(exclude_none=True)
        assert len(d["recording_config"]["real_time_endpoints"]) == 1
        ep = d["recording_config"]["real_time_endpoints"][0]
        assert ep["type"] == "webhook"
        assert ep["config"]["url"] == "https://example.com/webhook"


class TestBotResponse:
    def test_parse_minimal(self):
        bot = BotResponse.model_validate({"id": "bot-123"})
        assert bot.id == "bot-123"
        assert bot.latest_status is None

    def test_parse_full_with_status_changes(self):
        bot = BotResponse.model_validate(
            {
                "id": "bot-456",
                "meeting_url": {
                    "meeting_id": "abc-defg-hij",
                    "platform": "google_meet",
                },
                "bot_name": "TestBot",
                "status_changes": [
                    {
                        "code": "joining_call",
                        "message": None,
                        "created_at": "2026-01-15T10:30:00Z",
                        "sub_code": None,
                    },
                    {
                        "code": "in_call_recording",
                        "message": None,
                        "created_at": "2026-01-15T10:30:05Z",
                        "sub_code": None,
                    },
                ],
                "metadata": {"key": "value"},
            }
        )
        assert bot.id == "bot-456"
        assert bot.latest_status == BotStatus.IN_CALL_RECORDING
        assert len(bot.status_changes) == 2
        assert not bot.is_fatal
        assert not bot.is_done

    def test_fatal_response(self):
        bot = BotResponse.model_validate(
            {
                "id": "bot-789",
                "status_changes": [
                    {"code": "joining_call"},
                    {
                        "code": "fatal",
                        "message": "Meeting requires sign-in",
                        "sub_code": "meeting_requires_sign_in",
                    },
                ],
            }
        )
        assert bot.is_fatal
        assert bot.is_done
        assert bot.latest_message == "Meeting requires sign-in"


class TestWebhookPayloads:
    def test_transcript_event(self):
        raw = {
            "event": "transcript.data",
            "data": {
                "bot": {"metadata": {"external_id": "meeting-1"}},
                "data": {
                    "words": [
                        {
                            "text": "Hello",
                            "start_timestamp": {"absolute": "2026-01-15T10:30:01Z"},
                            "end_timestamp": {"absolute": "2026-01-15T10:30:02Z"},
                        },
                        {
                            "text": "world",
                            "start_timestamp": {"absolute": "2026-01-15T10:30:02Z"},
                            "end_timestamp": {"absolute": "2026-01-15T10:30:03Z"},
                        },
                    ],
                    "participant": {"name": "Alice", "platform": "google_meet"},
                },
            },
        }
        ev = TranscriptEvent.model_validate(raw)
        assert ev.event == "transcript.data"
        assert len(ev.data.data.words) == 2
        assert ev.data.data.words[0].text == "Hello"
        assert ev.data.data.participant.name == "Alice"

    def test_bot_status_event(self):
        raw = {
            "id": "evt-001",
            "timestamp": "2026-01-15T10:30:00Z",
            "data": {
                "code": "in_call_recording",
                "sub_code": None,
                "bot": {"metadata": {}},
            },
        }
        ev = BotStatusEvent.model_validate(raw)
        assert ev.data.code == BotStatus.IN_CALL_RECORDING
        assert ev.data.sub_code is None

    def test_fatal_status_with_sub_code(self):
        raw = {
            "data": {
                "code": "fatal",
                "sub_code": "BOT_SIGN_IN_FAILED",
            },
        }
        ev = BotStatusEvent.model_validate(raw)
        assert ev.data.code == BotStatus.FATAL
        assert ev.data.sub_code == "BOT_SIGN_IN_FAILED"


class TestBotStatusEnum:
    def test_all_values(self):
        assert BotStatus.JOINING_CALL == "joining_call"
        assert BotStatus.IN_WAITING_ROOM == "in_waiting_room"
        assert BotStatus.DONE == "done"
        assert BotStatus.FATAL == "fatal"
