"""Minimal ACP (Agent Client Protocol) client over a subprocess's stdio, JSON-RPC 2.0 NDJSON."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Awaitable, Callable

log = logging.getLogger("lumacode.acp")

RequestHandler = Callable[[str, dict], Awaitable[dict]]
NotifyHandler = Callable[[str, dict], Awaitable[None]]


class AcpError(RuntimeError):
    pass


class AcpClient:
    def __init__(self, on_request: RequestHandler, on_notify: NotifyHandler):
        self.on_request = on_request
        self.on_notify = on_notify
        self.proc: asyncio.subprocess.Process | None = None
        self._next = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._reader: asyncio.Task | None = None
        self._wlock = asyncio.Lock()

    async def start(self, argv: list[str], cwd: str, env: dict, stderr_path: str) -> None:
        self._stderr = open(stderr_path, "ab")
        self._stderr_from = self._stderr.seek(0, 2)  # the file is shared by every start of this chat's agent
        self.proc = await asyncio.create_subprocess_exec(
            *argv, cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=self._stderr, limit=1 << 25)
        self._reader = asyncio.create_task(self._read_loop())

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def _write(self, msg: dict) -> None:
        async with self._wlock:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode())
            await self.proc.stdin.drain()

    async def request(self, method: str, params: dict, timeout: float | None = None) -> dict:
        self._next += 1
        mid = self._next
        fut = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        await self._write({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(mid, None)

    async def notify(self, method: str, params: dict) -> None:
        await self._write({"jsonrpc": "2.0", "method": method, "params": params})

    async def _serve_request(self, msg: dict) -> None:
        try:
            result = await self.on_request(msg["method"], msg.get("params") or {})
            reply = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
        except NotImplementedError:
            reply = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "method not found"}}
        except Exception as e:  # never leave the agent hanging
            log.exception("request handler failed")
            reply = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32603, "message": str(e)}}
        if self.alive:
            await self._write(reply)

    async def _read_loop(self) -> None:
        while True:
            line = await self.proc.stdout.readline()
            if not line:
                break
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "method" in msg and "id" in msg:
                asyncio.create_task(self._serve_request(msg))
            elif "method" in msg:
                try:
                    await self.on_notify(msg["method"], msg.get("params") or {})
                except Exception:
                    log.exception("notify handler failed")
            elif "id" in msg:
                fut = self._pending.get(msg["id"])
                if fut and not fut.done():
                    if "error" in msg:
                        fut.set_exception(AcpError(json.dumps(msg["error"])[:500]))
                    else:
                        fut.set_result(msg.get("result") or {})
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(AcpError("agent process exited" + self._last_words()))

    def _last_words(self) -> str:
        """What the agent printed last before it died: usually the reason."""
        try:
            with open(self._stderr.name, "rb") as f:
                f.seek(self._stderr_from)
                lines = [x.strip() for x in f.read().decode(errors="replace").splitlines() if x.strip()]
        except (OSError, AttributeError):
            return ""
        return f": {lines[-1][:300]}" if lines else ""

    async def close(self) -> None:
        if self.proc is not None:
            if self.proc.returncode is None:
                try:
                    if self.proc.stdin and not self.proc.stdin.is_closing():
                        self.proc.stdin.close()
                    await asyncio.wait_for(self.proc.wait(), 1)
                except (asyncio.TimeoutError, OSError):
                    pass
            if self.proc.returncode is None:
                self.proc.terminate()
                try:
                    await asyncio.wait_for(self.proc.wait(), 2)
                except asyncio.TimeoutError:
                    self.proc.kill()
                    try:
                        await asyncio.wait_for(self.proc.wait(), 1)
                    except asyncio.TimeoutError:
                        pass
            # close the transport while the loop is alive, else its __del__ fails on a closed loop
            t = getattr(self.proc, "_transport", None)
            if t is not None:
                t.close()
        if self._reader:
            self._reader.cancel()
            try:
                await self._reader
            except (asyncio.CancelledError, Exception):
                pass
