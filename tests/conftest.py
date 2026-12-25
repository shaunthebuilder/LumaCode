"""The older tests check the questions LumaCode asks ("approvals": "ask"). test_gate.py checks what it settles by itself."""
import os

os.environ.setdefault("LUMA_APPROVALS", "ask")
os.environ.setdefault("LUMA_SECOND", "off")  # test_second.py turns the second reader on
