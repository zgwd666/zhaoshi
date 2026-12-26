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

# 硬门槛：GitHub 官方日榜必须满 10 条真实条目，否则拒绝提交（宁可不更新，不推空榜）
MIN = 10
bad = []
for col in obj.get("columns", []):
    for blk in col.get("blocks", []):
        if blk.get("type") == "rank" or "trending" in json.dumps(blk, ensure_ascii=False)[:400]:
            items = blk.get("items") or []
            gh = [i for i in items if str(i.get("url", "")).startswith("https://github.com/")]
            if gh and len(gh) < MIN:
                bad.append(f"{col.get('id')}/{blk.get('type')}: GitHub 条目仅 {len(gh)} 条 < {MIN}")
if bad:
    print("VALID FAIL: GitHub 日榜未达硬门槛，拒绝提交 ->", "; ".join(bad))
    sys.exit(1)

print(f"VALID OK {path.name}: {len(obj['columns'])} columns")
