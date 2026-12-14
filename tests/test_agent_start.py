"""The agent process must start however the daemon was started, and say why when it can't."""
import asyncio

import pytest

from lumacode.acp import AcpClient, AcpError
from lumacode.config import with_homebrew


def test_dock_path_gains_homebrew():
    assert with_homebrew("/usr/bin:/bin:/usr/sbin:/sbin") == "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    assert with_homebrew("") == "/opt/homebrew/bin:/usr/local/bin"


def test_terminal_path_is_left_alone():
    p = "/custom/bin:/opt/homebrew/bin:/usr/bin"
    assert with_homebrew(p) == p


def test_dead_agent_says_why(tmp_path):
    err = tmp_path / "stderr.log"
    err.write_text("an older start's error\n")

    async def go():
        c = AcpClient(None, None)
        await c.start(["/bin/sh", "-c", "read x; echo 'env: node: No such file or directory' >&2; exit 127"],
                      str(tmp_path), {}, str(err))
        with pytest.raises(AcpError) as e:
            await c.request("initialize", {}, timeout=10)
        return str(e.value)

    assert asyncio.run(go()) == "agent process exited: env: node: No such file or directory"


def test_dead_agent_without_output(tmp_path):
    async def go():
        c = AcpClient(None, None)
        await c.start(["/bin/sh", "-c", "read x; exit 1"], str(tmp_path), {}, str(tmp_path / "e.log"))
        with pytest.raises(AcpError) as e:
            await c.request("initialize", {}, timeout=10)
        return str(e.value)

    assert asyncio.run(go()) == "agent process exited"
