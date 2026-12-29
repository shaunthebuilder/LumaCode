"""Paths and constants shared by the daemon, CLI and MCP server."""
import os
from pathlib import Path

HARNESS = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("LUMACODE_HOME") or Path.home() / "Library" / "Application Support" / "LumaCode")
SESSIONS = DATA / "sessions"
APPROVALS = DATA / "approvals.jsonl"
AUDIT = DATA / "audit.log"
PROFILE = DATA / "profile.md"
PROFILE_EXAMPLE = HARNESS / "memory" / "profile.example.md"
QWEN_HOME = DATA / "qwen-home"
SKILLS = DATA / "skills"
LOG_FILE = DATA / "lumad.log"
PID_FILE = DATA / "lumad.pid"
LAUNCHD_TEMPLATE = HARNESS / "launchd" / "lumacode.plist.template"
LAUNCHD_LABEL = "io.github.shaunthebuilder.lumacode"
QWEN_SH = HARNESS / "qwen.sh"
QWEN_HOME_TEMPLATE = HARNESS / "templates" / "qwen-settings.json"
PYTHON = HARNESS / ".venv" / "bin" / "python"
SRT = HARNESS / "vendor" / "node_modules" / ".bin" / "srt"
SHIMS = HARNESS / "lumacode" / "shims"  # commands that need help to work inside a chat's sandbox
HOST = "127.0.0.1"
PORT = int(os.environ.get("LUMA_PORT", "7788"))
CONTEXT_FILE = "HARNESS.md"
TOKEN_FILE = DATA / "api.token"
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}


def with_homebrew(path: str) -> str:
    """PATH with Homebrew's folder in it. An app opened from the Dock hands the daemon only the system folders,
    and the sandbox launcher (srt) finds node through PATH, so without this every chat dies at its first prompt."""
    if "/opt/homebrew/bin" in path.split(":"):
        return path
    return ":".join(["/opt/homebrew/bin", "/usr/local/bin"] + [d for d in path.split(":") if d and d != "/usr/local/bin"])


def ensure_token() -> str:
    """Create api.token in the data home (32 hex, mode 600) if missing; return it."""
    import secrets
    if not TOKEN_FILE.exists():
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(16))
    os.chmod(TOKEN_FILE, 0o600)
    return TOKEN_FILE.read_text().strip()

STATE_SECTIONS = ["Goal", "Now", "Next", "Run", "Decisions", "Rejected", "Gotchas", "Unverified", "Map"]
APPROVAL_SECTIONS = {"Decisions", "Rejected", "profile"}


def ensure_profile() -> None:
    """Seed the data-home profile from memory/profile.example.md on first run."""
    if not PROFILE.exists() and PROFILE_EXAMPLE.exists():
        PROFILE.parent.mkdir(parents=True, exist_ok=True)
        PROFILE.write_text(PROFILE_EXAMPLE.read_text())
