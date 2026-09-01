from __future__ import annotations

import logging

import httpx

from ..clients.common import endpoint
from ..config import settings

log = logging.getLogger(__name__)

# 内置资源自己不持有文件，素材归推理服务所有。预览时按类别回源，MIME 只能给到大类：
# 具体格式由下游响应头决定（形象可能是 png/jpg，音色可能是 wav/mp3）。
BUILTIN_PREVIEW_MIME = {"avatar": "image/", "voice": "audio/"}
# 预览素材是单张参考图或一段参考音频，正常在 1 MB 量级；上限只用于挡住配置漂移。
MAX_PREVIEW_BYTES = 32 * 1024 * 1024


class BuiltinPreviewError(RuntimeError):
    """回源内置素材失败，携带要返回给管理后台的 HTTP 状态。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _route(kind: str, resource_id: str, render_backend: str) -> tuple[str, str]:
    if kind == "avatar":
        base = settings.render_endpoint_for(render_backend)
        return endpoint(base, f"/v1/avatars/{resource_id}/preview"), "render-svc"
    if kind == "voice":
        return endpoint(settings.tts_endpoint, f"/v1/voices/{resource_id}/preview"), "tts-svc"
    raise BuiltinPreviewError(404, "该资源没有可预览的素材")


async def fetch_builtin_preview(
    kind: str, resource_id: str, render_backend: str
) -> tuple[bytes, str]:
    """从推理服务取回内置资源的预览素材，返回 (内容, Content-Type)。"""
    url, service = _route(kind, resource_id, render_backend)
    expected_prefix = BUILTIN_PREVIEW_MIME[kind]
    try:
        async with (
            httpx.AsyncClient(timeout=settings.downstream_timeout_s, trust_env=False) as client,
            client.stream("GET", url) as response,
        ):
            if response.status_code == 404:
                raise BuiltinPreviewError(404, f"{service} 上没有该内置素材")
            if response.is_error:
                raise BuiltinPreviewError(502, f"{service} 返回 HTTP {response.status_code}")
            payload = bytearray()
            async for chunk in response.aiter_bytes():
                payload += chunk
                if len(payload) > MAX_PREVIEW_BYTES:
                    raise BuiltinPreviewError(502, f"{service} 返回的预览素材过大")
            content_type = response.headers.get("content-type", "")
    except BuiltinPreviewError:
        raise
    except (httpx.HTTPError, TimeoutError) as exc:
        log.warning("builtin preview fetch failed for %s: %s", resource_id, exc)
        raise BuiltinPreviewError(503, f"{service} 当前不可用") from exc

    media_type = content_type.split(";", 1)[0].strip()
    if not media_type.startswith(expected_prefix):
        raise BuiltinPreviewError(502, f"{service} 返回了非预期的素材类型")
    return bytes(payload), media_type
