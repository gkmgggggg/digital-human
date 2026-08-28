"""控制通道消息模型（浏览器传输协议 v0.5）。

这些模型是后端运行时校验来源。当前前端 TypeScript 类型仍为手工同步；
字段变更必须同时更新 shared/schemas、前端类型和两端测试。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from ..config import WebRTCIceServer
from ..pipeline.fsm import State

# ─────────────── 客户端 → 服务端 ───────────────


class SessionStart(BaseModel):
    type: Literal["session.start"] = "session.start"
    avatarId: str | None = None
    voiceId: str | None = None
    kbId: str | None = None


class TextInput(BaseModel):
    """无麦场景的文本输入。"""

    type: Literal["text.input"] = "text.input"
    text: str = Field(min_length=1, max_length=500)


class Interrupt(BaseModel):
    type: Literal["interrupt"] = "interrupt"


class PlaybackProgress(BaseModel):
    """客户端回报播放进度。

    打断时据此确定已播出的截断点 —— 服务端无法自行知道客户端播到哪了。
    """

    type: Literal["playback.progress"] = "playback.progress"
    utteranceId: str
    spokenChars: int = Field(ge=0)


class PlaybackFinished(BaseModel):
    """客户端确认正常发言已经播放到服务端声明的最终音频 PTS。"""

    type: Literal["playback.finished"] = "playback.finished"
    utteranceId: str


class SessionEnd(BaseModel):
    type: Literal["session.end"] = "session.end"


ClientMessage = Annotated[
    SessionStart | TextInput | Interrupt | PlaybackProgress | PlaybackFinished | SessionEnd,
    Field(discriminator="type"),
]

# ─────────────── 服务端 → 客户端 ───────────────


class SessionReady(BaseModel):
    type: Literal["session.ready"] = "session.ready"
    sessionId: str
    audioSampleRate: int
    micSampleRate: int
    transport: Literal["webrtc"] = "webrtc"
    iceServers: list[WebRTCIceServer] = Field(default_factory=list)


class AsrPartial(BaseModel):
    type: Literal["asr.partial"] = "asr.partial"
    text: str


class AsrFinal(BaseModel):
    type: Literal["asr.final"] = "asr.final"
    text: str


class LlmDelta(BaseModel):
    type: Literal["llm.delta"] = "llm.delta"
    text: str


class AssistantText(BaseModel):
    type: Literal["assistant.text"] = "assistant.text"
    text: str
    source: Literal["welcome"] = "welcome"


class StateChanged(BaseModel):
    type: Literal["state"] = "state"
    value: State


class MediaStart(BaseModel):
    """Declare the generation carrying the continuous ambient avatar stream."""

    type: Literal["media.start"] = "media.start"
    mediaGeneration: int = Field(ge=0)


class SpeakStart(BaseModel):
    type: Literal["speak.start"] = "speak.start"
    utteranceId: str
    mediaGeneration: int = Field(ge=0)


class SpeakStop(BaseModel):
    type: Literal["speak.stop"] = "speak.stop"
    utteranceId: str
    reason: Literal["finished", "interrupted"]
    finalPtsUs: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_final_pts(self) -> SpeakStop:
        if self.reason == "finished" and self.finalPtsUs is None:
            raise ValueError("finished speak.stop requires finalPtsUs")
        if self.reason == "interrupted" and self.finalPtsUs is not None:
            raise ValueError("interrupted speak.stop must not include finalPtsUs")
        return self


class ErrorCode:
    ASR_TIMEOUT = "ASR_TIMEOUT"
    LLM_TIMEOUT = "LLM_TIMEOUT"
    RENDER_BUSY = "RENDER_BUSY"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    CONTENT_BLOCKED = "CONTENT_BLOCKED"
    BAD_MESSAGE = "BAD_MESSAGE"


class ErrorMessage(BaseModel):
    type: Literal["error"] = "error"
    code: str
    msg: str


ServerMessage = Annotated[
    SessionReady
    | AsrPartial
    | AsrFinal
    | LlmDelta
    | AssistantText
    | StateChanged
    | MediaStart
    | SpeakStart
    | SpeakStop
    | ErrorMessage,
    Field(discriminator="type"),
]
