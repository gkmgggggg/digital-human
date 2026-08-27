import asyncio
import struct

from dh_app.media.framing import Frame, FrameType, decode
from dh_app.media.rtc_transport import WebRTCTransport


class FakePeerConnection:
    connectionState = "connected"

    def __init__(self):
        self.handlers = {}

    def on(self, event):
        def register(handler):
            self.handlers[event] = handler
            return handler

        return register

    async def close(self):
        self.connectionState = "closed"


class FakeDataChannel:
    readyState = "open"
    bufferedAmount = 0
    bufferedAmountLowThreshold = 0

    def __init__(self, label):
        self.label = label
        self.handlers = {}
        self.sent = []
        self.closed = False

    def on(self, event):
        def register(handler):
            self.handlers[event] = handler
            return handler

        return register

    def send(self, data):
        self.sent.append(data)

    def close(self):
        self.closed = True
        self.readyState = "closed"


async def make_transport():
    pc = FakePeerConnection()
    transport = WebRTCTransport(pc)  # type: ignore[arg-type]
    audio = FakeDataChannel("audio")
    video = FakeDataChannel("video")
    transport._register_channel(audio)  # type: ignore[arg-type]
    transport._register_channel(video)  # type: ignore[arg-type]
    await transport.start()
    return transport, audio, video


async def test_routes_media_to_separate_channels_with_generation():
    transport, audio, video = await make_transport()
    transport.set_generation(7)
    await transport.send_audio(b"pcm", 1000)
    await transport.send_video_config(b"cfg")
    await transport.send_video(b"idr", 2000, key=True)
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert struct.unpack(">I", audio.sent[0][:4])[0] == 7
    assert decode(audio.sent[0][4:]).type is FrameType.AUDIO
    assert [decode(message[4:]).type for message in video.sent] == [
        FrameType.VIDEO_CONFIG,
        FrameType.VIDEO_KEY,
    ]
    await transport.close()


async def test_accepts_only_valid_microphone_frames():
    transport, audio, _ = await make_transport()
    received = []

    async def handler(pcm, pts_us):
        received.append((pcm, pts_us))

    transport.on_inbound_audio(handler)
    audio.handlers["message"](b"bad")
    audio.handlers["message"](Frame(FrameType.VIDEO_KEY, 0, b"video").encode())
    audio.handlers["message"](Frame(FrameType.MIC_AUDIO, 20_000, b"pcm").encode())
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert received == [(b"pcm", 20_000)]
    await transport.close()


async def test_clear_advances_generation_and_drops_queued_media():
    transport, audio, _ = await make_transport()
    transport.set_generation(4)
    transport.clear()
    await transport.send_audio(b"new", 0)
    await asyncio.sleep(0)

    assert struct.unpack(">I", audio.sent[0][:4])[0] == 5
    await transport.close()
