#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日榜单归档：把当天的 trending.json 落一份带日期的快照，并生成 history.json。

只做归档，不参与取数，不构成任何"替代源"：
榜单条目永远来自当次官方页实抓；归档仅用于回看往期。
"""
from __future__ import annotations

import json
import pathlib
import datetime

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def main() -> int:
    src = DATA / "trending.json"
    if not src.exists():
        print("ARCHIVE SKIP: data/trending.json 不存在")
        return 0

    obj = json.loads(src.read_text(encoding="utf-8"))
    items = obj.get("items") or []
    if len(items) < 10:
        print(f"ARCHIVE SKIP: 仅 {len(items)} 条，不写入历史（不满 10 条不算一期）")
        return 0

    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
    snap = {
        "date": today,
        "source": obj.get("source"),
        "count": len(items),
        "items": items[:10],
    }
    (DATA / f"trending-{today}.json").write_text(
        json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    hist_path = DATA / "history.json"
    hist = []
    if hist_path.exists():
        try:
            hist = json.loads(hist_path.read_text(encoding="utf-8"))
        except Exception:
            hist = []
    hist = [h for h in hist if h.get("date") != today]
    hist.append({
        "date": today,
        "count": len(items),
        "source": obj.get("source"),
        "top": [{"name": i.get("name"), "star": i.get("star"), "language": i.get("language")}
                for i in items[:10]],
    })
    hist.sort(key=lambda h: h.get("date", ""), reverse=True)
    hist = hist[:90]  # 最多留 90 天索引
    hist_path.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")

    # 清理 30 天以上的逐日快照（索引保留 90 天）
    cutoff = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
    removed = 0
    for p in DATA.glob("trending-*.json"):
        d = p.stem.replace("trending-", "")
        if d < cutoff:
            p.unlink()
            removed += 1
    print(f"ARCHIVE OK {today}: 快照 {len(items)} 条，历史索引 {len(hist)} 期，清理 {removed} 个旧快照")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
