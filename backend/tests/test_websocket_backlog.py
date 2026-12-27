import asyncio

from backend.src.api.websocket import MAX_UNCONFIRMED, ConnectionManager


class Viewer:
    def __init__(self):
        self.got = []

    async def accept(self):
        pass

    async def send_text(self, text):
        self.got.append(text)


def _broadcast(manager, count):
    async def run():
        for step in range(count):
            await manager.broadcast({"step": step})
            await asyncio.sleep(0)
    asyncio.run(run())


def test_a_viewer_that_falls_behind_skips_ahead_instead_of_queueing_old_updates():
    manager, viewer = ConnectionManager(), Viewer()
    asyncio.run(manager.connect(viewer))
    manager.confirm(viewer)
    _broadcast(manager, 50)
    assert len(viewer.got) == MAX_UNCONFIRMED
    for _ in range(MAX_UNCONFIRMED):
        manager.confirm(viewer)
    asyncio.run(asyncio.sleep(0))
    _broadcast(manager, 1)
    assert len(viewer.got) == MAX_UNCONFIRMED + 1


def test_a_viewer_that_never_confirms_still_gets_every_update():
    manager, viewer = ConnectionManager(), Viewer()  # a page loaded before this change
    asyncio.run(manager.connect(viewer))
    _broadcast(manager, 50)
    assert len(viewer.got) == 50
