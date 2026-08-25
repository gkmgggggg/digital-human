"""LLM 流式输出的分句切分。

首帧延迟的关键：不能等 LLM 生成完整回复再送 TTS。每积累到一个可朗读的片段
就立刻切出来送去合成，让 TTS/渲染与 LLM 生成并行。

切分优先级（见 plans/technical-roadmap.md §3.2）：
1. 句末标点 → 立即切
2. 逗号且累计 >= comma_min → 切
3. 累计 >= force_max 无标点 → 强制切，防长句卡顿
4. 首句特殊：>= first_min 即可切，抢首帧时间
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterator

SENTENCE_END = frozenset("。！？；!?;")
CLAUSE_END = frozenset("，,、：:")
# 句末标点后可能紧跟的收尾符，需并入本句而非留给下一句
CLOSERS = frozenset('”"』」）)》】')


class Segmenter:
    """有状态的增量切分器。每个 utterance 用一个新实例。"""

    def __init__(
        self,
        first_min_chars: int = 6,
        comma_min_chars: int = 12,
        force_max_chars: int = 30,
    ) -> None:
        self.first_min = first_min_chars
        self.comma_min = comma_min_chars
        self.force_max = force_max_chars
        self._buf: list[str] = []
        self._emitted = 0
        # 已遇句末标点、等待确认后续是否为收尾符。延迟一个字符换取正确的引号边界。
        self._pending_break = False

    @property
    def is_first(self) -> bool:
        return self._emitted == 0

    @property
    def pending(self) -> str:
        return "".join(self._buf)

    def feed(self, delta: str) -> Iterator[str]:
        """喂入 LLM 增量 token，产出可立即合成的片段。

        delta 长度任意，可能一次含多个句子，因此逐字符处理。
        """
        for ch in delta:
            if self._pending_break:
                self._pending_break = False
                if ch in CLOSERS:
                    # 收尾符属于上一句，并入后再切
                    self._buf.append(ch)
                    if self._min_chars_ok():
                        yield from self._flush()
                    continue
                if self._min_chars_ok():
                    yield from self._flush()
                # 落到下方按普通字符处理 ch

            self._buf.append(ch)
            n = len(self._buf)

            if ch in SENTENCE_END:
                self._pending_break = True
                continue

            if ch in CLAUSE_END and n >= self._clause_min():
                yield from self._flush()
                continue

            if n >= self.force_max:
                yield from self._flush()

    def flush(self) -> Iterator[str]:
        """LLM 生成结束，吐出残留内容。"""
        self._pending_break = False
        yield from self._flush()

    def _min_chars_ok(self) -> bool:
        """首句放宽到 first_min，抢首帧；后续句不设下限。"""
        return len(self._buf) >= self.first_min if self.is_first else True

    def _clause_min(self) -> int:
        """首句在逗号处也用 first_min 判定 —— 否则要等满 comma_min 才切，首帧就晚了。"""
        return self.first_min if self.is_first else self.comma_min

    def _flush(self) -> Iterator[str]:
        text = "".join(self._buf).strip()
        self._buf.clear()
        # 纯标点/空白的片段没有可朗读内容，送 TTS 只会浪费一次合成并引入空音频
        if text and _has_speakable(text):
            self._emitted += 1
            yield text


def _has_speakable(text: str) -> bool:
    """是否含可朗读内容：存在任一非标点、非分隔符的字符。"""
    return any(not unicodedata.category(c).startswith(("P", "Z", "C")) for c in text)
