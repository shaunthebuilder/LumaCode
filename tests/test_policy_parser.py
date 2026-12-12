import os

from lumacode.policy import Ctx, analyse_command, decide_shell, split_commands

PROJ = os.path.expanduser("~/LumaCode/math-mid")


def ctx():
    return Ctx(PROJ)


def test_heredoc_body_dropped():
    parts = split_commands("cat > dbg.swift <<'EOF'\nimport Vision\nlet x = 1\nEOF\nswift dbg.swift")
    assert parts == [["cat", "\x00>dbg.swift"], ["swift", "dbg.swift"]]
    assert split_commands("cat <<-EOF\n\tfoo\n\tEOF\nls") == [["cat"], ["ls"]]
    assert ["cat"] == split_commands("cat <<< hello")[0][:1]


def test_shell_keywords():
    c = ctx()
    assert decide_shell(c, "for f in a b; do echo $f; done").verdict == "allow"
    assert decide_shell(c, "if true; then ls; else echo x; fi").verdict == "allow"
    assert decide_shell(c, "while true; do rm -rf ~; done").verdict == "deny"


def test_command_lookup():
    c = ctx()
    assert decide_shell(c, "command -v git").verdict == "allow"
    assert decide_shell(c, "command sudo ls").verdict == "deny"
    assert decide_shell(c, "type ls; whence ls; mdls x.jpg").verdict == "allow"


def test_sips():
    c = ctx()
    assert decide_shell(c, "sips -g pixelWidth a.jpg").verdict == "allow"
    assert decide_shell(c, "sips -Z 100 a.jpg --out /etc/x.jpg").verdict != "allow"
    assert decide_shell(c, "sips -Z 100 a.jpg --out small.jpg").verdict == "allow"
    assert decide_shell(c, "sips -r 90 ~/.zshrc").verdict == "deny"


def test_interpreter_script_detection():
    ds = analyse_command(ctx(), "swift -module-cache-path ./mcache ocr.swift")
    reasons = " ".join(d.reason for d in ds)
    assert "runs project file ocr.swift" in reasons and "mcache" not in reasons
    assert all(d.verdict == "gray" for d in ds)


def test_real_commands_allowed():
    d = f"{PROJ}/.qwen/tmp/imgs"
    a = (f"du -sh {d}; ls -la {d} | head -60; for f in {d}/*.jpg; do sips -g pixelWidth -g pixelHeight "
         "\"$f\" | tr '\\n' ' '; echo; done | sort | uniq -c | sort -rn | head")
    assert decide_shell(ctx(), a).verdict == "allow"
    assert decide_shell(ctx(), "command -v tesseract; command -v shortcuts; sw_vers -productVersion").verdict == "allow"


def test_dangerous_still_blocked():
    for cmd in ["rm -rf ~", "echo x > ~/.zshrc", "cat ~/.ssh/id_rsa", "cat <<EOF > ~/.zshrc\nalias x=y\nEOF",
                "sudo ls"]:
        assert decide_shell(ctx(), cmd).verdict != "allow", cmd
