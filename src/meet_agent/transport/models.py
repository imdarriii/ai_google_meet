"""Pydantic models matching Recall AI API schemas."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


# ── Enums ──────────────────────────────────────────────────────


class BotStatus(StrEnum):
    JOINING_CALL = "joining_call"
    IN_WAITING_ROOM = "in_waiting_room"
    IN_CALL_NOT_RECORDING = "in_call_not_recording"
    RECORDING_PERMISSION_ALLOWED = "recording_permission_allowed"
    RECORDING_PERMISSION_DENIED = "recording_permission_denied"
    IN_CALL_RECORDING = "in_call_recording"
    CALL_ENDED = "call_ended"
    DONE = "done"
    FATAL = "fatal"


class RealTimeEndpointType(StrEnum):
    WEBHOOK = "webhook"
    WEBSOCKET = "websocket"


# ── Audio ──────────────────────────────────────────────────────


class AudioData(BaseModel):
    kind: str = "mp3"
    b64_data: str


class ReplayOnParticipantJoin(BaseModel):
    debounce_mode: str = "trailing"
    debounce_interval: int = 10
    disable_after: int = 120


class InCallRecording(BaseModel):
    data: AudioData


class AutomaticAudioOutput(BaseModel):
    in_call_recording: InCallRecording | None = None
    replay_on_participant_join: ReplayOnParticipantJoin | None = None


# ── Real-time endpoints ───────────────────────────────────────


class RealTimeEndpoint(BaseModel):
    type: RealTimeEndpointType
    url: str
    events: list[str] = Field(default_factory=list)


# ── Transcription ─────────────────────────────────────────────


class TranscriptProviderMeetingCaptions(BaseModel):
    meeting_captions: dict[str, Any] = Field(default_factory=dict)


class TranscriptConfig(BaseModel):
    provider: TranscriptProviderMeetingCaptions = Field(
        default_factory=TranscriptProviderMeetingCaptions,
    )


# ── Recording config ──────────────────────────────────────────


class RecordingConfig(BaseModel):
    transcript: TranscriptConfig = Field(default_factory=TranscriptConfig)
    video_mixed_mp4: dict[str, Any] | None = None
    audio_mixed_raw: dict[str, Any] | None = None
    realtime_endpoints: list[RealTimeEndpoint] = Field(default_factory=list)


# ── Output Media (webpage for audio output) ──────────────────


class OutputMediaWebpageConfig(BaseModel):
    url: str


class OutputMediaCamera(BaseModel):
    kind: str = "webpage"
    config: OutputMediaWebpageConfig


class OutputMediaConfig(BaseModel):
    camera: OutputMediaCamera


# ── Bot create request / response ─────────────────────────────


class RealTimeTranscription(BaseModel):
    destination_url: str
    partial_results: bool = True


class CreateBotRequest(BaseModel):
    meeting_url: str
    bot_name: str = "AI Assistant"
    automatic_audio_output: AutomaticAudioOutput | None = None
    recording_config: RecordingConfig = Field(default_factory=RecordingConfig)
    real_time_transcription: RealTimeTranscription | None = None
    output_media: OutputMediaConfig | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class MeetingUrl(BaseModel):
    meeting_id: str = ""
    platform: str = ""


class StatusChange(BaseModel):
    code: str
    message: str | None = None
    created_at: datetime | None = None
    sub_code: str | None = None


class BotResponse(BaseModel):
    id: str
    meeting_url: MeetingUrl | str | None = None
    bot_name: str | None = None
    status_changes: list[StatusChange] = Field(default_factory=list)
    recordings: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def latest_status(self) -> str | None:
        """Return the most recent status code, or None if no changes yet."""
        if self.status_changes:
            return self.status_changes[-1].code
        return None

    @property
    def latest_message(self) -> str | None:
        """Return the message from the most recent status change."""
        if self.status_changes:
            return self.status_changes[-1].message
        return None

    @property
    def is_fatal(self) -> bool:
        return self.latest_status == BotStatus.FATAL

    @property
    def is_done(self) -> bool:
        return self.latest_status in (
            BotStatus.DONE,
            BotStatus.FATAL,
            BotStatus.CALL_ENDED,
        )


# ── Audio output request ──────────────────────────────────────


class OutputAudioRequest(BaseModel):
    kind: str = "mp3"
    b64_data: str


# ── Chat message request ──────────────────────────────────────


class SendChatMessageRequest(BaseModel):
    message: str


# ── Webhook payloads (incoming) ───────────────────────────────


class Timestamp(BaseModel):
    absolute: str


class TranscriptWord(BaseModel):
    text: str
    start_timestamp: Timestamp | None = None
    end_timestamp: Timestamp | None = None


class Participant(BaseModel):
    name: str = ""
    platform: str = ""


class TranscriptData(BaseModel):
    words: list[TranscriptWord] = Field(default_factory=list)
    participant: Participant = Field(default_factory=Participant)


class TranscriptBotInfo(BaseModel):
    metadata: dict[str, Any] = Field(default_factory=dict)


class TranscriptEvent(BaseModel):
    event: str
    data: TranscriptEventPayload


class TranscriptEventPayload(BaseModel):
    bot: TranscriptBotInfo = Field(default_factory=TranscriptBotInfo)
    data: TranscriptData = Field(default_factory=TranscriptData)


class BotStatusEventData(BaseModel):
    code: str
    sub_code: str | None = None
    bot: TranscriptBotInfo = Field(default_factory=TranscriptBotInfo)


class BotStatusEvent(BaseModel):
    id: str | None = None
    timestamp: str | None = None
    data: BotStatusEventData


# ── WebSocket first message (audio stream handshake) ──────────


class AudioStreamHandshake(BaseModel):
    protocol_version: str = ""
    bot_id: str = ""
    recording_id: str = ""
    separate_streams: bool = False
    offset: float = 0.0
