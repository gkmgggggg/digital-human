"""Session-scoped runtime state owned by the app orchestration layer."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from ..clients import AudioChunk, RenderSessionStream


@dataclass
class RenderRuntime:
    """Mutable state for one continuous render connection."""

    stream: RenderSessionStream | None = None
    task: asyncio.Task[None] | None = None
    ends: dict[str, asyncio.Future[int]] = field(default_factory=dict)
    error: BaseException | None = None
    forward_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    epoch: int = 0
    speech_utterance_id: str | None = None
    speech_generation: int = -1
    speech_audio_pts: int | None = None
    first_audio_recorded: bool = False
    first_video_recorded: bool = False
    closing: bool = False
    """Set before a deliberate shutdown so the forwarder does not report a fault."""

    def clear_speech_timing(self) -> None:
        self.speech_utterance_id = None
        self.speech_generation = -1
        self.speech_audio_pts = None
        self.first_audio_recorded = False
        self.first_video_recorded = False


@dataclass
class SessionRuntime:
    """Tasks and transient coordination state for one browser session."""

    audio_queue: asyncio.Queue[AudioChunk] = field(
        default_factory=lambda: asyncio.Queue(maxsize=500)
    )
    asr_task: asyncio.Task[None] | None = None
    reply_task: asyncio.Task[None] | None = None
    history_committed_generation: int = -1
    awaiting_playback_generation: int = -1
    awaiting_playback_utterance_id: str | None = None
    telemetry_events: set[tuple[str, str]] = field(default_factory=set)
    render: RenderRuntime = field(default_factory=RenderRuntime)

    def clear_reply_timing(self, utterance_id: str) -> None:
        self.telemetry_events.difference_update(
            {key for key in self.telemetry_events if key[0] == utterance_id}
        )

    def clear_playback_wait(self) -> None:
        self.awaiting_playback_generation = -1
        self.awaiting_playback_utterance_id = None
