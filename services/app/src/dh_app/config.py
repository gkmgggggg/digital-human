"""运行时配置。所有可调参数集中于此，避免散落在代码各处。"""

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class WebRTCIceServer(BaseModel):
    urls: str | list[str]
    username: str | None = None
    credential: str | None = None


# 硬截断相对软目标的冗余倍数，见 Settings.max_reply_chars。
REPLY_HARD_LIMIT_RATIO = 1.5


def default_reply_hard_limit(max_chars: int) -> int:
    """未显式配置硬截断时，按软目标推导的兜底上限。"""
    return max(max_chars, int(max_chars * REPLY_HARD_LIMIT_RATIO))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DH_", env_file=".env", extra="ignore")

    host: str = "0.0.0.0"
    port: int = 18080

    # ── 浏览器 WebRTC ──
    # 生产环境建议使用 TURN REST API 下发短期凭据，不要在配置仓库保存长期密码。
    webrtc_ice_servers: list[WebRTCIceServer] = Field(default_factory=list)
    webrtc_connect_timeout_s: float = 10.0
    webrtc_audio_queue_size: int = 250
    webrtc_video_queue_size: int = 120
    webrtc_audio_buffer_bytes: int = 64 * 1024
    webrtc_video_buffer_bytes: int = 512 * 1024

    # ── 下游服务 ──
    asr_endpoint: str = "http://127.0.0.1:19001"
    llm_endpoint: str = "http://127.0.0.1:18001/v1"
    llm_model: str = "Qwen3-14B-AWQ"
    llm_enable_thinking: bool = False
    llm_reasoning_effort: str = ""
    rag_endpoint: str = "http://127.0.0.1:19002"
    tts_endpoint: str = "http://127.0.0.1:19003"
    render_endpoint: str = "http://127.0.0.1:19004"
    flashhead_render_endpoint: str = "http://127.0.0.1:19005"
    downstream_timeout_s: float = 30.0

    def render_endpoint_for(self, backend: str) -> str:
        endpoints = {
            "musetalk": self.render_endpoint,
            "flashhead": self.flashhead_render_endpoint,
        }
        try:
            return endpoints[backend]
        except KeyError as exc:
            raise ValueError(f"unsupported render backend: {backend}") from exc

    # ── 音频参数 ──
    mic_sample_rate: int = 16000  # 上行采样率，ASR 要求
    tts_sample_rate: int = 24000  # 下行采样率，CosyVoice 输出
    audio_frame_ms: int = 20  # 上行分包粒度

    # ── 分句切分（见 pipeline/segmenter.py）──
    seg_first_min_chars: int = 6  # 首句最小字数，抢首帧
    seg_comma_min_chars: int = 12  # 逗号处切分的最小累计字数
    seg_force_max_chars: int = 30  # 无标点时的强制切分长度

    # ── 打断 ──
    vad_silence_ms: int = 200  # 端点判定静音时长
    barge_in_threshold: float = 0.6  # Silero VAD 语音概率阈值
    barge_in_min_ms: int = 120  # 持续多久才认定为真打断
    abort_timeout_s: float = 1.0  # abort 请求超时，必须短

    # ── 回复约束 ──
    # 软目标：写进 system prompt，要求模型自行控制长度。
    max_reply_chars: int = 120
    # 硬截断：流水线实际执行的上限，0 表示按软目标自动留 REPLY_HARD_LIMIT_RATIO 倍冗余。
    # 与软目标分开是因为截断直接砍在字符中间，残句仍会送去合成，听感是话说一半戛然而止；
    # 留冗余可以让长度主要由提示词控制，硬截断只作兜底。
    reply_hard_limit_chars: int = 0
    history_turns: int = 8
    system_prompt: str = "你是一名简洁、自然的中文数字人助手。回答应口语化且适合朗读。"

    @property
    def reply_hard_limit(self) -> int:
        """LLM 输出的硬截断上限。显式配置优先，且不会低于软目标。"""
        if self.reply_hard_limit_chars > 0:
            return max(self.reply_hard_limit_chars, self.max_reply_chars)
        return default_reply_hard_limit(self.max_reply_chars)

    # ── 可观测 ──
    otlp_endpoint: str = ""
    log_level: str = "info"

    # ── 管理后台 ──
    admin_username: str = ""
    admin_password_hash: str = ""
    admin_session_secret: str = ""
    admin_cookie_secure: bool = False
    admin_session_ttl_hours: int = 8
    admin_database_url: str = "sqlite+aiosqlite:///./data/dh-admin.sqlite3"
    admin_asset_dir: str = "./data/admin-assets"
    admin_session_retention_days: int = 30
    admin_audit_retention_days: int = 180
    admin_avatar_max_mb: int = 500
    admin_avatar_processing_timeout_s: float = 3600.0
    admin_voice_max_mb: int = 50
    admin_voice_processing_timeout_s: float = 300.0
    admin_document_max_mb: int = 100
    admin_health_timeout_s: float = 2.0
    admin_health_cache_seconds: float = 5.0


settings = Settings()
