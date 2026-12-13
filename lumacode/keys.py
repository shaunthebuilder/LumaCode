"""API keys, kept in the macOS Keychain (service "lumacode") and nowhere else.

They are written over stdin, so a key never shows up in a process list, and no error here repeats one."""
from __future__ import annotations

import re
import subprocess

SERVICE = "lumacode"
_NAME = re.compile(r"[a-z0-9-]{1,40}")
_VALUE = re.compile(r"[!-~]{8,512}")
_CACHE: dict[str, str | None] = {}


def _security(args: list[str], stdin: str | None = None) -> tuple[int, str]:
    """The one call to macOS's security tool; tests replace it."""
    try:
        r = subprocess.run(["/usr/bin/security", *args], input=stdin, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return r.returncode, r.stdout


def _check(name: str) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError("a key's name has only small letters, digits and dashes")
    return name


def get(name: str) -> str | None:
    if _check(name) not in _CACHE:
        code, out = _security(["find-generic-password", "-s", SERVICE, "-a", name, "-w"])
        _CACHE[name] = (out.strip() or None) if code == 0 else None
    return _CACHE[name]


def put(name: str, value: str) -> None:
    _check(name)
    value = value.strip() if isinstance(value, str) else ""
    if not _VALUE.fullmatch(value) or '"' in value or "\\" in value:
        raise ValueError("that doesn't look like an API key: it should be one run of letters, digits and symbols")
    code, _ = _security(["-i"], f'add-generic-password -U -s {SERVICE} -a {name} -w "{value}"\n')
    _CACHE.pop(name, None)
    if code != 0 or get(name) != value:  # security -i can report success when a command in it failed
        _CACHE.pop(name, None)
        raise ValueError("the Keychain didn't save the key. Unlock it and try again")


def drop(name: str) -> None:
    _security(["delete-generic-password", "-s", SERVICE, "-a", _check(name)])
    _CACHE.pop(name, None)


def hint(name: str) -> str | None:
    """The last 4 characters, enough to tell two keys apart."""
    k = get(name)
    return "…" + k[-4:] if k else None
