#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立校验闸门：供 workflow 在推送前调用，失败则不覆盖/不提交。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch import validate  # noqa: E402

path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "data" / "real.json"
obj = json.loads(path.read_text(encoding="utf-8"))
validate(obj)
print(f"VALID OK {path.name}: {len(obj['columns'])} columns")
