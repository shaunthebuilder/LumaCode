"""What changed, for the window and the Mac app. They used to ask for everything every 4 to 5 seconds: 96% of all
requests. Now each asks once and the answer waits until there's news. The daemon looks for news in its own memory, and
only while somebody is waiting for it."""
from __future__ import annotations

import asyncio
import logging
import secrets
import time

LOOK_EVERY = 0.4
HOLD = 100  # seconds before an answer goes back empty, so a dead connection is noticed
STATUS_EVERY = 10  # the status asks the model server, so less often
log = logging.getLogger("lumad")


class Pulse:
    def __init__(self, rows, parts, status):
        """rows() -> {chat id: its row}; parts() -> {name: value}; status() is awaited."""
        self.rows_now, self.parts_now, self.status_now = rows, parts, status
        self.boot, self.v = secrets.token_hex(4), 0
        self.rows: dict[str, tuple[int, dict]] = {}
        self.gone: dict[str, int] = {}
        self.parts: dict[str, tuple[int, object]] = {}
        self.news: list[tuple[int, dict]] = []
        self.waiting, self.changed = 0, asyncio.Event()
        self.ticker: asyncio.Task | None = None
        self.status_at, self.asking = -1e9, None
        self.closed = False

    def tell(self, item: dict) -> None:
        """Something to say once, such as a finished task. Whoever connects later doesn't hear it."""
        self.v += 1
        self.news = self.news[-19:] + [(self.v, item)]
        self.changed.set()

    def close(self) -> None:
        """Answer everyone now, so a shutdown doesn't wait on them."""
        self.closed = True
        self.changed.set()

    def look(self) -> None:
        v, rows, moved = self.v + 1, self.rows_now(), False
        for sid, row in rows.items():
            if sid not in self.rows or self.rows[sid][1] != row:
                self.rows[sid], moved = (v, row), True
                self.gone.pop(sid, None)
        for sid in [x for x in self.rows if x not in rows]:
            del self.rows[sid]
            self.gone[sid], moved = v, True
        for name, value in self.parts_now().items():
            if name not in self.parts or self.parts[name][1] != value:
                self.parts[name], moved = (v, value), True
        if moved:
            self.v = v
            self.changed.set()

    async def _ask_status(self) -> None:
        try:
            value = await self.status_now()
            if self.parts.get("status", (0, None))[1] != value:
                self.v += 1
                self.parts["status"] = (self.v, value)
                self.changed.set()
        except Exception as e:
            log.info("status: %s", e)

    async def _tick(self) -> None:
        while self.waiting and not self.closed:
            try:
                self.look()
            except Exception:
                log.exception("looking for news failed")
            if time.monotonic() - self.status_at > STATUS_EVERY and (not self.asking or self.asking.done()):
                self.status_at = time.monotonic()
                self.asking = asyncio.create_task(self._ask_status())
            await asyncio.sleep(LOOK_EVERY)

    def since(self, v: int) -> dict:
        return {"v": self.v, "boot": self.boot, "all": v == 0,
                "sessions": [r for n, r in self.rows.values() if n > v],
                "gone": [s for s, n in self.gone.items() if n > v] if v else [],
                "news": [x for n, x in self.news if n > v] if v else [],
                **{k: x for k, (n, x) in self.parts.items() if n > v}}

    async def wait(self, v: int, boot: str = "", hold: float = HOLD) -> dict:
        if boot != self.boot or v > self.v:
            v = 0
        self.look()
        if v == 0 and "status" not in self.parts:
            self.status_at = time.monotonic()
            await self._ask_status()
        end = time.monotonic() + hold
        self.waiting += 1
        try:
            if not self.ticker or self.ticker.done():
                self.ticker = asyncio.create_task(self._tick())
            while self.v <= v and not self.closed and (left := end - time.monotonic()) > 0:
                self.changed.clear()
                try:
                    await asyncio.wait_for(self.changed.wait(), left)
                except asyncio.TimeoutError:
                    pass
        finally:
            self.waiting -= 1
        return self.since(v)
