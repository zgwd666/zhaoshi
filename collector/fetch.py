#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""朝拾 · 每日采集（第 2 步 + D2 多源验证门槛）

配置 → 拉取 → 归一化 → 事件指纹聚类 → 独立源计数 → 三型分歧 → 编排 → 校验闸门 → 写出 data/real.json。

安全约定：
- 不在本文件、仓库或日志中保存任何个人 PAT；定时推送由 GitHub Actions 内置 GITHUB_TOKEN 完成。
- 只存标题、链接、摘要与合理长度摘录；不存全文、不绕付费墙。
- 校验失败时保留上一版 real.json，不覆盖。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
STATIC_POOLS = json.loads((ROOT / "config" / "static_pools.json").read_text(encoding="utf-8"))
HEADERS = {"User-Agent": "zhaoshi-collector/0.3 (personal knowledge digest)"}
MIN_STAR_INCREMENT = 200
INDEPENDENCE_THRESHOLD = CONFIG["independence"]["threshold"]

JUDGMENT_FEEDS = {
    "Import AI": "https://importai.substack.com/feed",
    "TLDR AI": "https://tldr.tech/rss/ai",
    "One Useful Thing": "https://www.oneusefulthing.org/feed",
}


# ---------- 基础工具 ----------
def fetch(url: str) -> bytes:
    last = ""
    attempts = int(os.environ.get("ZHAOSHI_RETRIES", CONFIG["deployment"]["emptyRetries"]))
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = resp.read()
            if data:
                return data
            last = "空返回"
        except Exception as exc:  # noqa: BLE001
            last = str(exc)[:90]
        if i < attempts - 1:
            time.sleep(CONFIG["deployment"]["intervalSec"])
    raise RuntimeError(last)


def decode_xml(raw: bytes) -> str:
    m = re.search(rb'encoding=["\']([\w-]+)["\']', raw[:256], re.I)
    enc = m.group(1).decode("ascii", "ignore") if m else "utf-8"
    try:
        return raw.decode(enc)
    except (LookupError, UnicodeDecodeError):
        return raw.decode("utf-8", "replace")


def normalize(text: str, limit: int = 170) -> str:
    cleaned = re.sub(r"<!\[CDATA\[|\]\]>", "", text or "")
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()[:limit]


def fingerprint(text: str) -> str:
    """事件指纹的轻量近似：归一化后取前 22 字，同一事件多源聚为一簇。"""
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", text)[:22]


def safe_url(u: str) -> str:
    """日志/产出不保留任何带 userinfo 的凭据型 URL。"""
    return re.sub(r"//[^/@\s]+@", "//***@", u or "")


# ---------- 解析 ----------
def parse_trending(raw: bytes):
    soup = BeautifulSoup(raw.decode("utf-8", "replace"), "html.parser")
    out = []
    for art in soup.select("article.Box-row")[:10]:
        a = art.select_one("h2 a")
        if not a:
            continue
        name = normalize(a.get_text(" ", strip=True), 80).replace(" / ", "/")
        href = a.get("href", "")
        url = "https://github.com" + href if href.startswith("/") else href
        p = art.select_one("p")
        desc = normalize(p.get_text(" ", strip=True)) if p else "（页面未提供一句话描述）"
        star_el = art.select_one("span.d-inline-block.float-sm-right")
        star_txt = normalize(star_el.get_text(" ", strip=True), 40) if star_el else ""
        m = re.search(r"([\d,]+)\s*stars", star_txt)
        stars = int(m.group(1).replace(",", "")) if m else 0
        if stars < MIN_STAR_INCREMENT:
            continue
        out.append({
            "id": "gh-" + re.sub(r"[^A-Za-z0-9]", "-", name).lower()[:36],
            "name": name,
            "desc": desc + "；今日榜上变化，来源为 GitHub Trending。",
            "star": f"+{stars / 1000:.1f}k" if stars >= 1000 else f"+{stars}",
            "url": safe_url(url),
        })
    return out


def parse_rss(raw: bytes, src: dict):
    root = ET.fromstring(decode_xml(raw))
    stale = b"<pubDate" not in raw.lower()
    out = []
    for node in root.findall(".//item")[:12]:
        title = normalize(node.findtext("title") or "", 120)
        link = safe_url((node.findtext("link") or "").strip())
        if not title or not link:
            continue
        desc = normalize(node.findtext("description") or "", 150)
        out.append({
            "id": src["id"] + "-" + re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", title)[:14],
            "text": title + ("。" + desc if desc else ""),
            "sources": [src["display_name"]],
            "source_meta": [{"name": src["display_name"], "role": src["role"],
                             "group": src["independence_group"], "stale": stale}],
            "url": link,
            "role": src["role"],
            "group": src["independence_group"],
            "group_name": src.get("group", ""),
            "stale": stale,
        })
    return out


# ---------- D2：聚类 / 独立源计数 / 分歧 / 门槛 ----------
def conflict_of(items):
    texts = [it["text"] for it in items]
    joined = " ".join(texts)
    numbers = set()
    for t in texts:
        numbers.update(re.findall(r"\d+(?:\.\d+)?", t)[:8])
    if len(numbers) >= 4:
        nums = sorted(numbers)[:6]
        return "事实冲突：" + " / ".join(nums) + "（并列两家数据，时间待核）"
    if re.search(r"责任|归咎|谁之过|说法不一", joined):
        return "归因冲突：各方说法不一"
    if re.search(r"同比|环比|口径|统计范围", joined):
        return "口径冲突：两家对统计口径的说法不一"
    return ""


def tokens_of(text):
    """中文按二元切分 + 英文词 + 数字，作为跨媒体同事件的相似度特征。"""
    segs = re.findall(r"[\u4e00-\u9fff]+", text)
    toks = set()
    for seg in segs:
        for i in range(len(seg) - 1):
            toks.add(seg[i:i + 2])
    toks.update(w.lower() for w in re.findall(r"[A-Za-z]{3,}", text))
    toks.update(re.findall(r"\d+", text)[:6])
    return toks


def cluster_and_gate(items, limit=10):
    # 同一事件在不同媒体标题措辞不同，不能只用标题前缀做键；用 token 相似度聚簇。
    raw_clusters = []
    for it in items:
        toks = tokens_of(it["text"])
        best, best_score = None, 0.0
        for c in raw_clusters:
            inter = len(toks & c["_tokens"])
            union = len(toks | c["_tokens"]) or 1
            score = inter / union
            if inter >= 3 and score >= 0.25 and score > best_score:
                best, best_score = c, score
        if best:
            best["_members"].append(it)
            best["_tokens"] |= toks
        else:
            raw_clusters.append({"_members": [it], "_tokens": set(toks)})
    buckets = [c["_members"] for c in raw_clusters]
    clusters = []
    for members in buckets:
        groups = {m["group"] for m in members}
        independent = len(groups)
        roles = {m["role"] for m in members}
        sources = []
        for m in members:
            for s in m["source_meta"]:
                if s["name"] not in [x["name"] for x in sources]:
                    sources.append(s)
        sources.sort(key=lambda s: 0 if s["role"] in ("official", "anchor") else 1)
        cluster = {
            "id": "d2-" + re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", members[0]["text"])[:18],
            "text": members[0]["text"],
            "sources": [s["name"] for s in sources],
            "url": members[0]["url"],
            "independent_count": independent,
            "roles": sorted(roles),
            "divergence": conflict_of(members),
        }
        if any(s["stale"] for s in sources):
            cluster["flag"] = "日期待核"
        if independent < INDEPENDENCE_THRESHOLD:
            cluster["flag"] = "单源待核"
        clusters.append(cluster)
    clusters.sort(key=lambda c: (-c["independent_count"], -len(c["roles"]), c["id"]))
    top = [c for c in clusters if c["independent_count"] >= INDEPENDENCE_THRESHOLD][:limit]
    candidates = [c for c in clusters if c["independent_count"] < INDEPENDENCE_THRESHOLD][:limit]
    return top, candidates


# ---------- 闸门校验：失败不覆盖上一版 ----------
def validate(obj):
    assert obj.get("mode") == "real", "mode 不是 real"
    cols = obj.get("columns") or []
    assert len(cols) >= 5, "栏目数不足"
    ids = [c["id"] for c in cols]
    assert len(ids) == len(set(ids)), "栏目 id 重复"
    for c in cols:
        assert c.get("code") and c.get("name") and c.get("segment") in ("now", "ever"), f"栏目元数据异常 {c.get('id')}"
        for b in c["blocks"]:
            for it in b["items"]:
                assert it.get("id"), "条目缺 id"
                assert it.get("title") or it.get("text") or it.get("name"), "条目缺内容"
                if b.get("kind") in ("brief", "candidate"):
                    assert it.get("sources"), "简讯条目缺出处"
    world = next(c for c in cols if c["id"] == "world")
    for b in world["blocks"]:
        if b["kind"] == "brief" and "TOP 10" in b["title"]:
            for it in b["items"]:
                assert it.get("independent_count", 0) >= INDEPENDENCE_THRESHOLD, "TOP10 中出现未达独立源门槛的条目"
    return True


# ---------- 主流程 ----------
def main():
    health = []
    trending_raw = None
    try:
        trending_raw = fetch("https://github.com/trending?since=daily")
        health.append({"id": "github-trending", "name": "GitHub Trending", "column": "D1",
                       "role": "radar", "tier": "fragile", "status": "ok", "attempts": 1})
    except Exception as exc:  # noqa: BLE001
        health.append({"id": "github-trending", "name": "GitHub Trending", "column": "D1",
                       "role": "radar", "tier": "fragile", "status": "degraded", "attempts": 3,
                       "lastError": str(exc)[:90]})

    d2_sources = [dict(s, group=g["group"]) for g in CONFIG["groups"]
                  if g.get("column") == "D2" for s in g["sources"] if isinstance(s, dict)]
    polling = [s for s in d2_sources if s["type"] in ("rss", "atom")]
    d2_items = []
    for src in polling:
        try:
            raw = fetch(src["url"])
            items = parse_rss(raw, src)
            status = "stale" if items and all(i["stale"] for i in items) else "ok"
            health.append({"id": src["id"], "name": src["display_name"], "column": "D2",
                           "group": src["group"], "role": src["role"],
                           "independence_group": src["independence_group"],
                           "tier": src["tier"], "status": status, "attempts": 1,
                           "degrade_to": src["degrade_to"], "rights_note": src["rights_note"]})
            d2_items.extend(items)
        except Exception as exc:  # noqa: BLE001
            health.append({"id": src["id"], "name": src["display_name"], "column": "D2",
                           "group": src["group"], "role": src["role"],
                           "independence_group": src["independence_group"],
                           "tier": src["tier"], "status": "degraded", "attempts": 3,
                           "lastError": str(exc)[:90], "degrade_to": src["degrade_to"]})
        time.sleep(CONFIG["deployment"]["intervalSec"])

    for src in d2_sources:
        if src["type"] not in ("rss", "atom"):
            health.append({"id": src["id"], "name": src["display_name"], "column": "D2",
                           "group": src["group"], "role": src["role"],
                           "independence_group": src["independence_group"], "tier": src["tier"],
                           "status": "registered", "attempts": 0,
                           "note": "page/api 型源已登记，最小链路不轮询；按 degrade_to 人工补位",
                           "rights_note": src["rights_note"]})

    # D1
    rank = parse_trending(trending_raw) if trending_raw else []
    judgment_items = []
    for name, url in JUDGMENT_FEEDS.items():
        try:
            raw = fetch(url)
            src = {"id": re.sub(r"\W", "", name).lower(), "display_name": name, "role": "judgment",
                   "independence_group": "judgment"}
            parsed = parse_rss(raw, src)[:3]
            judgment_items.extend(parsed)
            health.append({"id": src["id"], "name": name, "column": "D1", "role": "judgment",
                           "tier": "fragile", "status": "ok", "attempts": 1})
        except Exception as exc:  # noqa: BLE001
            health.append({"id": re.sub(r"\W", "", name).lower(), "name": name, "column": "D1",
                           "role": "judgment", "tier": "fragile", "status": "degraded", "attempts": 3,
                           "lastError": str(exc)[:90]})
        time.sleep(CONFIG["deployment"]["intervalSec"])

    ai_blocks = []
    if rank:
        ai_blocks.append({"layer": "scan", "kind": "rank", "title": "GitHub Trending · TOP 10",
                          "source": "GitHub Trending",
                          "threshold": f"阈值 ≥ {MIN_STAR_INCREMENT} star/日，连续上榜天数加权", "items": rank})
    else:
        ai_blocks.append({"layer": "scan", "kind": "empty", "title": "GitHub Trending · TOP 10（源不可达）", "items": []})
    if judgment_items:
        ai_blocks.append({"layer": "deep", "kind": "detail", "title": "详细介绍（判断型源）", "collapsed": True,
                          "items": [{"id": it["id"], "title": it["text"].split("。")[0], "source": it["sources"][0],
                                     "url": it["url"],
                                     "why": "来自判断型源的一手观察，需人工补写「影响了谁、改变了什么决策」。",
                                     "context": it["text"]} for it in judgment_items[:8]]})
    else:
        ai_blocks.append({"layer": "deep", "kind": "empty", "title": "详细介绍（判断型源不可达，本期空缺）", "items": []})

    # D2 国内 / 国外各自聚簇、计数、门槛
    domestic_items = [i for i in d2_items if i.get("group_name") == "domestic"]
    global_items = [i for i in d2_items if i.get("group_name") == "global"]
    d_top, d_cand = cluster_and_gate(domestic_items)
    g_top, g_cand = cluster_and_gate(global_items)

    def brief_block(title, items, kind, coverage):
        return {"layer": "scan", "kind": kind, "title": title, "items": items, "coverage": coverage}

    world_coverage = {
        "domestic": {"top": len(d_top), "target": 10, "candidates": len(d_cand),
                     "degradedRoles": sorted({h["role"] for h in health if h.get("group") == "domestic" and h["status"] == "degraded"})},
        "global": {"top": len(g_top), "target": 10, "candidates": len(g_cand),
                   "degradedRoles": sorted({h["role"] for h in health if h.get("group") == "global" and h["status"] == "degraded"})},
    }
    world_blocks = [
        brief_block("国内 · TOP 10", d_top, "brief" if d_top else "empty", world_coverage["domestic"]),
        brief_block("国内 · 候补 · 待核", d_cand, "candidate" if d_cand else "empty", world_coverage["domestic"]),
        brief_block("国外 · TOP 10", g_top, "brief" if g_top else "empty", world_coverage["global"]),
        brief_block("国外 · 候补 · 待核", g_cand, "candidate" if g_cand else "empty", world_coverage["global"]),
    ]

    columns = [
        {"id": "ai", "code": "D1", "name": "AI 趋势", "segment": "now", "enabled": True,
         "criterion": "只想看最新的 AI trends，而不是枯燥的 AI 技术和代码。",
         "sources": "GitHub Trending（雷达）｜Import AI / TLDR AI / One Useful Thing（判断型）", "blocks": ai_blocks},
        {"id": "world", "code": "D2", "name": "国内外大事", "segment": "now", "enabled": True,
         "criterion": "国内外各 TOP10 每条须 ≥2 独立源；单源簇进候补待核区。",
         "sources": "新华社｜中新社｜澎湃｜第一财经｜财新｜界面｜三联｜Reuters/AP｜BBC｜Guardian｜Al Jazeera｜France 24｜DW｜联合国/欧盟/NASA", "blocks": world_blocks},
    ] + STATIC_POOLS

    ok = sum(1 for h in health if h["status"] == "ok")
    degraded = sum(1 for h in health if h["status"] == "degraded")
    stale = sum(1 for h in health if h["status"] == "stale")
    out = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "mode": "real",
        "configVersion": "zhaoshi-sources/2",
        "metricsFields": ["opens", "saves", "lastOpenedAt", "savedAt"],
        "notes": "D2 已按事件指纹聚类 + 独立源计数门槛产出；单源簇不占 TOP10，只在候补待核区。降级不静默放宽门槛。",
        "coverage": world_coverage,
        "sourceHealth": health,
        "columns": columns,
    }

    tmp = ROOT / "data" / "real.json.tmp"
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        validate(json.loads(tmp.read_text(encoding="utf-8")))
    except Exception as exc:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        print(f"VALIDATION FAILED: {exc}；保留上一版 real.json")
        raise SystemExit(1)
    os.replace(tmp, ROOT / "data" / "real.json")
    print(f"OK {out['generatedAt']} | sources ok={ok} stale={stale} degraded={degraded} registered={sum(1 for h in health if h['status']=='registered')} | D1 rank={len(rank)} judgment={len(judgment_items)} | D2 top {len(d_top)}/{len(g_top)} candidates {len(d_cand)}/{len(g_cand)}")


if __name__ == "__main__":
    main()
