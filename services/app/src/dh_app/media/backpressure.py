"""背压与丢帧。

WebSocket 没有拥塞控制。发送速度跟不上产出时，帧会在缓冲区无限堆积，
延迟随时间线性增长直到雪崩 —— 这是 WebSocket 方案最典型的失败模式。

对策：监控待发队列深度，超阈值主动丢弃非关键帧。
宁可画面卡一下，也不能让延迟失控。音频与关键帧永不丢弃。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from .framing import FrameType

log = logging.getLogger(__name__)


@dataclass
class BackpressureStats:
    sent: int = 0
    dropped: int = 0
    peak_depth: int = 0

    @property
    def drop_rate(self) -> float:
        total = self.sent + self.dropped
        return self.dropped / total if total else 0.0


class BackpressurePolicy:
    """按队列深度决定是否丢帧。

    soft_limit: 超过则开始丢非关键帧
    hard_limit: 超过则说明链路已严重拥塞，需上报告警
    """

    def __init__(self, soft_limit: int = 30, hard_limit: int = 90) -> None:
        if soft_limit >= hard_limit:
            raise ValueError("soft_limit 必须小于 hard_limit")
        self.soft_limit = soft_limit
        self.hard_limit = hard_limit
        self.stats = BackpressureStats()

    def should_drop(self, ftype: FrameType, queue_depth: int) -> bool:
        self.stats.peak_depth = max(self.stats.peak_depth, queue_depth)

        if queue_depth < self.soft_limit:
            self.stats.sent += 1
            return False

        if not ftype.is_droppable:
            # 音频与关键帧必须送达：丢音频会断声，丢 IDR 会花屏到下个 GOP
            self.stats.sent += 1
            if queue_depth >= self.hard_limit:
                log.warning("链路严重拥塞，深度 %d，但 %s 不可丢弃", queue_depth, ftype.name)
            return False

        self.stats.dropped += 1
        log.debug("背压丢帧 %s，队列深度 %d", ftype.name, queue_depth)
        return True

    @property
    def is_congested(self) -> bool:
        return self.stats.peak_depth >= self.hard_limit
