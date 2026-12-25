"""The full battery (eval/battery) on a private copy of LumaCode, never the one in use: python3 eval/everyday/battery.py [task ...]"""
import os, subprocess, sys
from run import HERE, PORT, Luma
code = HERE.parent.parent
with Luma(code, HERE / "runs/home") as d:
    env = {**os.environ, "LUMACODE_HOME": str(d.home), "LUMA_PORT": str(PORT)}
    sys.exit(subprocess.run([str(code / ".venv/bin/python"), "eval/battery/run.py", *(sys.argv[1:] or ["all"])], cwd=code, env=env).returncode)
