"""A project's own dev server (npm run dev, flask, uvicorn), started for the chat's preview.

The code is the model's, so it runs behind the same walls as the chat's shell (serve.mjs): no internet, no other port of
this Mac, nothing written outside the project. The shell itself still can't open a port."""
from __future__ import annotations

import collections
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

from .config import HARNESS, PORT, SRT, with_homebrew

SDK = HARNESS / "vendor" / "node_modules" / "@anthropic-ai" / "sandbox-runtime" / "dist" / "index.js"
START_S = 60  # a first bundle of a big app takes its time
_COLOUR = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def answers(port: int, timeout: float = 0.3) -> bool:
    """Does anything on this Mac take a connection on that port? Node's "localhost" is often only ::1."""
    for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        with socket.socket(family) as s:
            s.settimeout(timeout)
            if s.connect_ex((host, port)) == 0:
                return True
    return False


def ports_of(port, more=None) -> list[int]:
    ports = [port, *(more or [])] if isinstance(more or [], list) else [None]
    ports = [int(p) if isinstance(p, str) and p.strip().isdigit() else p for p in ports]
    own = {PORT, int(os.environ.get("LUMA_GW_PORT", "7789"))}
    for p in ports:
        if isinstance(p, bool) or not isinstance(p, int) or not 1024 <= p <= 65535 or p in own:
            raise ValueError("port must be the number the server listens on, from 1024 to 65535"
                             + (f", and not {p}, which is LumaCode's own" if p in own else ""))
    return list(dict.fromkeys(ports))


class Server:
    def __init__(self, command: str, ports: list[int], root: str, walls: dict):
        """walls: the chat's file rules, as its shell has them (Session.walls)."""
        self.command, self.ports, self.root, self.walls = command, ports, root, walls
        self.lines: collections.deque[str] = collections.deque(maxlen=400)
        self.told = self.count = 0
        self.proc: subprocess.Popen | None = None
        self.started, self.used = 0.0, False  # used: something was typed or pressed in it

    @property
    def url(self) -> str:
        return f"http://localhost:{self.ports[0]}/"

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, wait: float = START_S) -> None:
        if not SRT.exists() or not SDK.exists():
            raise ValueError("the sandbox is missing, and a server the model wrote isn't started without it")
        if taken := [p for p in self.ports if answers(p)]:
            raise ValueError(f"port {taken[0]} is in use by another program on this Mac: have the server listen on another one and give that")
        env = {**os.environ, "PATH": with_homebrew(os.environ.get("PATH", "")), "PORT": str(self.ports[0]), "HOST": "127.0.0.1",
               "BROWSER": "none", "PYTHONUNBUFFERED": "1", "NO_COLOR": "1"}
        cfg = {"sdk": str(SDK), "command": self.command, "cwd": self.root, "ports": self.ports, "filesystem": self.walls}
        node = shutil.which("node", path=env["PATH"]) or "node"
        self.proc = subprocess.Popen([node, str(Path(__file__).with_name("serve.mjs")), json.dumps(cfg)], cwd=self.root, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     errors="replace", start_new_session=True)
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        self.started, end = time.time(), time.monotonic() + wait
        while time.monotonic() < end:
            if not self.alive:
                time.sleep(0.1)  # its last words are still on their way
                said = self.tail()
                hint = (f" It may only listen on port {self.ports[0]}, the one you gave, so it has to use that one."
                        if re.search(r"EPERM|Operation not permitted", said) else "")
                raise ValueError(f"the server stopped at once (exit code {self.proc.returncode}).{hint} It said: {said or 'nothing'}")
            if answers(self.ports[0]):
                return
            time.sleep(0.15)
        said = self.tail()
        self.stop()
        raise ValueError(f"nothing answered on port {self.ports[0]} within {wait:.0f} s. Is that the port it listens on? It said: {said or 'nothing'}")

    def _read(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout:
            if line := _COLOUR.sub("", line).rstrip():
                self.lines.append(line[:300])
                self.count += 1

    def tail(self, n: int = 12) -> str:
        return "\n".join(list(self.lines)[-n:])[-1200:]

    def news(self, n: int = 10) -> str:
        """What it printed since the last time this was asked."""
        new, self.told = self.count - self.told, self.count
        return self.tail(min(n, new)) if new > 0 else ""

    def stop(self) -> None:
        if not self.proc:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)  # the launcher leads the group; the sandbox's own shell and the server are in it
        except (ProcessLookupError, PermissionError):
            pass
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            pass
