import asyncio

from dh_app.pipeline.interrupt import InterruptController


def test_generation_increments():
    c = InterruptController()
    assert c.generation == 0
    c.begin("u1")
    assert c.generation == 1
    c.begin("u2")
    assert c.generation == 2


def test_stale_detection():
    """旧代际的在途任务必须能自检出应当丢弃。"""
    c = InterruptController()
    u = c.begin("u1")
    assert not c.is_stale(u.generation)
    c.begin("u2")
    assert c.is_stale(u.generation)


def test_interrupt_marks_and_returns():
    c = InterruptController()
    c.begin("u1")
    v = c.interrupt()
    assert v is not None and v.interrupted and c.interrupted


def test_interrupt_without_utterance():
    assert InterruptController().interrupt() is None


def test_history_records_only_spoken_part():
    """关键：被打断时只记录真正播出的内容，否则模型会误判用户听到了全部。"""
    c = InterruptController()
    u = c.begin("u1")
    u.full_text = "今天天气不错，适合出去走走，您要不要出门看看"
    u.spoken_chars = 7
    c.interrupt()
    assert u.history_text() == "今天天气不错，……（被用户打断）"


def test_history_full_text_when_not_interrupted():
    c = InterruptController()
    u = c.begin("u1")
    u.full_text = "好的没问题。"
    assert u.history_text() == "好的没问题。"


def test_history_when_interrupted_before_speaking():
    c = InterruptController()
    u = c.begin("u1")
    u.full_text = "还没来得及说"
    u.spoken_chars = 0
    c.interrupt()
    assert u.history_text() == "（尚未出声即被打断）"


async def test_subscribers_notified():
    c = InterruptController()
    c.begin("u1")
    ev1, ev2 = c.subscribe(), c.subscribe()
    c.interrupt()
    assert ev1.is_set() and ev2.is_set()


async def test_wait_unblocks_on_interrupt():
    c = InterruptController()
    c.begin("u1")
    task = asyncio.create_task(c.wait())
    await asyncio.sleep(0)
    assert not task.done()
    c.interrupt()
    await asyncio.wait_for(task, timeout=1)


def test_begin_resets_interrupted_flag():
    """新一轮发言不应继承上一轮的中断状态。"""
    c = InterruptController()
    c.begin("u1")
    c.interrupt()
    assert c.interrupted
    c.begin("u2")
    assert not c.interrupted


def test_complete_clears_current_utterance():
    c = InterruptController()
    u = c.begin("u1")
    assert c.complete(u.generation) is u
    assert c.current is None
    assert c.interrupt() is None


def test_unsubscribe():
    c = InterruptController()
    ev = c.subscribe()
    c.unsubscribe(ev)
    c.begin("u1")
    c.interrupt()
    assert not ev.is_set()
