import asyncio

import websockets


async def check() -> None:
    async with websockets.connect(
        "ws://127.0.0.1:10095",
        subprotocols=["binary"],
        open_timeout=2,
        close_timeout=2,
        ping_interval=None,
    ):
        pass


asyncio.run(check())
