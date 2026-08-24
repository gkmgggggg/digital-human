from dh_app.pipeline.segmenter import Segmenter


def collect(seg: Segmenter, *deltas: str) -> list[str]:
    out = []
    for d in deltas:
        out.extend(seg.feed(d))
    out.extend(seg.flush())
    return out


def test_sentence_end_cuts():
    assert collect(Segmenter(), "今天天气不错。明天会下雨。") == ["今天天气不错。", "明天会下雨。"]


def test_first_sentence_cuts_early():
    """首句达到 first_min 即切，抢首帧时间。"""
    seg = Segmenter(first_min_chars=6, comma_min_chars=12)
    out = collect(seg, "好的没问题，我这就帮您查询一下相关信息。")
    assert out[0] == "好的没问题，"


def test_first_sentence_too_short_not_cut():
    """首句不足 first_min 时不切，避免蹦出一两个字。"""
    seg = Segmenter(first_min_chars=6)
    out = collect(seg, "好。今天天气不错。")
    assert out[0] == "好。今天天气不错。"


def test_comma_needs_min_chars():
    seg = Segmenter(first_min_chars=100, comma_min_chars=12)
    # "你好，" 只有 3 字，不切
    assert collect(seg, "你好，在的") == ["你好，在的"]


def test_force_cut_on_long_run():
    seg = Segmenter(first_min_chars=6, force_max_chars=10)
    out = collect(seg, "一二三四五六七八九十甲乙丙丁")
    assert out[0] == "一二三四五六七八九十"
    assert out[1] == "甲乙丙丁"


def test_closer_stays_with_sentence():
    """句末引号应并入本句，而非留给下一句开头。"""
    seg = Segmenter(first_min_chars=1)
    out = collect(seg, '他说“好的。”然后走了。')
    assert out[0] == '他说“好的。”'
    assert out[1] == "然后走了。"


def test_char_by_char_equals_bulk():
    """逐字符喂入与整块喂入结果必须一致 —— LLM token 边界不可预测。"""
    text = "您好，请问有什么可以帮您的？我们提供多种服务。"
    bulk = collect(Segmenter(), text)
    per_char = collect(Segmenter(), *text)
    assert bulk == per_char


def test_flush_emits_remainder():
    seg = Segmenter(first_min_chars=1)
    out = list(seg.feed("没有标点的残留"))
    assert out == []
    assert list(seg.flush()) == ["没有标点的残留"]


def test_no_empty_segments():
    assert collect(Segmenter(first_min_chars=1), "。。。  。") == []


def test_multiple_sentences_in_one_delta():
    """一个 delta 里含多句时全部切出。"""
    out = collect(Segmenter(first_min_chars=1), "第一句。第二句。第三句。")
    assert out == ["第一句。", "第二句。", "第三句。"]


def test_english_punctuation():
    out = collect(Segmenter(first_min_chars=1), "Hello there! How are you?")
    assert out == ["Hello there!", "How are you?"]


def test_is_first_flips_after_emit():
    seg = Segmenter(first_min_chars=1)
    assert seg.is_first
    list(seg.feed("你好。"))
    list(seg.feed("x"))
    assert not seg.is_first
