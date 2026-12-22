#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""朝拾 · 每日采集（B1 覆盖修复 + D2 多源验证门槛 + 候补补位）

配置 → 拉取（RSS/Atom + 官网 HTML 摘要）→ 归一化 → 时间锚补全 → 事件指纹聚类
→ 独立源计数 → 三型分歧 → 门槛/候补补位 → 校验闸门 → 写出 data/real.json。

安全约定：
- 不在本文件、仓库或日志中保存任何个人 PAT；定时推送由 GitHub Actions 内置 GITHUB_TOKEN 完成。
- 只存标题、链接、摘要与合理长度摘录；不存全文、不绕付费墙。
- 校验失败时保留上一版 real.json；ZHAOSHI_FINALIZE=0 时只写 real.json.tmp，供 workflow 校验后再 mv。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
STATIC_POOLS = json.loads((ROOT / "config" / "static_pools.json").read_text(encoding="utf-8"))
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; zhaoshi-collector/0.4; personal digest)"}
MIN_STAR_INCREMENT = 200
INDEPENDENCE_THRESHOLD = CONFIG["independence"]["threshold"]
FRESH_DAYS = int(CONFIG["deployment"].get("freshDays", 7))
TOP_N = 10

JUDGMENT_FEEDS = {
    "Import AI": "https://importai.substack.com/feed",
    "TLDR AI": "https://tldr.tech/rss/ai",
    "One Useful Thing": "https://www.oneusefulthing.org/feed",
}

DATE_PATTERNS = [
    re.compile(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})"),
    re.compile(r"(20\d{2})(\d{2})(\d{2})"),
]
PAGE_SELECTORS = "article a, h2 a, h3 a, h4 a, .news-list a, .list a, .title a, li a"


# ---------- 基础工具 ----------
def fetch(url: str) -> bytes:
    last = ""
    attempts = int(os.environ.get("ZHAOSHI_RETRIES", CONFIG["deployment"]["emptyRetries"]))
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=12) as resp:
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


def safe_url(u: str) -> str:
    """日志/产出不保留任何带 userinfo 的凭据型 URL。"""
    return re.sub(r"//[^/@\s]+@", "//***@", u or "")


def find_date(text: str) -> str:
    """从 URL 或页面可见文本中补时间锚，返回 YYYY-MM-DD 或空串。"""
    if not text:
        return ""
    for pat in DATE_PATTERNS:
        m = pat.search(text)
        if m:
            y, mo, d = (int(x) for x in m.groups())
            if 1 <= mo <= 12 and 1 <= d <= 31:
                return f"{y:04d}-{mo:02d}-{d:02d}"
    return ""


def date_flags(anchor: str, pubdate: str = "") -> tuple[bool, str, str]:
    """返回 (可作首发锚点, 日期标记, 锚点说明)。"""
    resolved = anchor or find_date(pubdate)
    if resolved:
        try:
            age = (datetime.now() - datetime.strptime(resolved, "%Y-%m-%d")).days
        except ValueError:
            age = 9999
        if 0 <= age <= FRESH_DAYS:
            return True, "", f"日期锚 {resolved}"
        return False, f"存档源 · 日期陈旧（{resolved}）", f"日期锚 {resolved}（陈旧）"
    return False, "存档源 · 日期不可核", "无可见时间/URL 日期"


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


def _base_item(src: dict, title: str, link: str, desc: str, anchor: str,
               pubdate: str = "") -> dict:
    fresh, date_flag, anchor_note = date_flags(anchor, pubdate)
    return {
        "id": src["id"] + "-" + re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", title)[:14],
        "text": title + ("。" + desc if desc else ""),
        "sources": [src["display_name"]],
        "source_meta": [{"name": src["display_name"], "role": src["role"],
                         "group": src["independence_group"], "stale": not fresh,
                         "dateFlag": date_flag, "anchor": anchor_note}],
        "url": safe_url(link),
        "role": src["role"],
        "group": src["independence_group"],
        "group_name": src.get("group", ""),
        "stale": not fresh,
        "dateFlag": date_flag,
        "dateAnchor": anchor or find_date(pubdate),
        "timeAnchorType": "pubDate" if pubdate else ("url/页面时间" if anchor else "无"),
    }


def parse_rss(raw: bytes, src: dict):
    root = ET.fromstring(decode_xml(raw))
    out = []
    for node in root.findall(".//item")[:12]:
        title = normalize(node.findtext("title") or "", 120)
        link = safe_url((node.findtext("link") or "").strip())
        if not title or not link:
            continue
        desc = normalize(node.findtext("description") or "", 150)
        pubdate = (node.findtext("pubDate") or node.findtext("{http://purl.org/dc/elements/1.1/}date") or "").strip()
        anchor = find_date(link) or find_date(desc) or find_date(pubdate)
        out.append(_base_item(src, title, link, desc, anchor, pubdate))
    return out


def parse_page(raw: bytes, src: dict):
    """官网 HTML 摘要：从首页/栏目页抽标题 + 链接 + 可见时间或 URL 日期。"""
    soup = BeautifulSoup(decode_xml(raw), "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    candidates = soup.select(PAGE_SELECTORS) or soup.find_all("a", href=True)
    seen, out = set(), []
    for a in candidates:
        title = normalize(a.get_text(" ", strip=True), 90)
        href = (a.get("href") or "").strip()
        if not (10 <= len(title) <= 90) or not href or href.startswith(("#", "javascript:")):
            continue
        if title.startswith(("登录", "注册", "下载客户端", "返回顶部")):
            continue
        if title in seen:
            continue
        seen.add(title)
        context = a.parent.get_text(" ", strip=True) if a.parent else ""
        t = a.find("time")
        if t and (t.get("datetime") or t.get_text(strip=True)):
            context = (t.get("datetime") or "") + " " + t.get_text(" ", strip=True) + " " + context
        anchor = find_date(href) or find_date(context)
        out.append(_base_item(src, title, safe_url(urllib.parse.urljoin(src["url"], href)), "", anchor))
        if len(out) >= 10:
            break
    return out


# ---------- D2：聚类 / 独立源计数 / 分歧 / 门槛 / 候补补位 ----------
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


def cluster_and_gate(items, limit=TOP_N):
    raw_clusters = []
    for it in items:
        toks = tokens_of(it["text"])
        best, best_score = None, 0.0
        for c in raw_clusters:
            inter = len(toks & c["_tokens"])
            union = len(toks | c["_tokens"]) or 1
            score = inter / union
            # 放宽到「共享 ≥2 个特征 且 Jaccard ≥0.18」，让不同措辞的同事件报道可聚簇；
            # 独立源门槛仍是 ≥2 独立组，放宽的是聚类召回，不是验证本身。
            if (inter >= 2 or (inter >= 1 and score >= 0.3)) and score >= 0.18 and score > best_score:
                best, best_score = c, score
        if best:
            best["_members"].append(it)
            best["_tokens"] |= toks
        else:
            raw_clusters.append({"_members": [it], "_tokens": set(toks)})

    clusters = []
    for members in [c["_members"] for c in raw_clusters]:
        groups = {m["group"] for m in members}
        roles = {m["role"] for m in members}
        sources = []
        for m in members:
            for s in m["source_meta"]:
                if s["name"] not in [x["name"] for x in sources]:
                    sources.append(s)
        # 首发锚点必须来自可定时源；stale 源只能作第二独立源。
        sources.sort(key=lambda s: (1 if s["stale"] else 0,
                                    0 if s["role"] in ("official", "anchor") else 1))
        fresh = [s for s in sources if not s["stale"]]
        slug = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff\u3040-\u30ff]", "", members[0]["text"])[:18]
        if not slug:  # 空 slug（如纯假名/符号）用稳定哈希兜底，避免重复空 id
            slug = "x" + hashlib.md5(members[0]["text"].encode("utf-8")).hexdigest()[:10]
        cluster = {
            "id": "d2-" + slug,
            "text": members[0]["text"],
            "sources": [s["name"] for s in sources],
            "url": members[0]["url"],
            "independent_count": len(groups),
            "roles": sorted(roles),
            "divergence": conflict_of(members),
            "fresh_anchor": bool(fresh),
            "anchor": fresh[0]["name"] if fresh else "",
            "date_flags": sorted({s["dateFlag"] for s in sources if s["dateFlag"]}),
        }
        if not fresh:
            cluster["flag"] = "存档源 · 日期不可核"
        if len(groups) < INDEPENDENCE_THRESHOLD:
            cluster["flag"] = "单源待核"
        clusters.append(cluster)

    clusters.sort(key=lambda c: (-(c["independent_count"] if c["fresh_anchor"] else 0),
                                 -len(c["roles"]), c["id"]))
    # 已验证：≥2 独立源 且 有可定时的首发锚点。
    verified = [c for c in clusters
                if c["independent_count"] >= INDEPENDENCE_THRESHOLD and c["fresh_anchor"]][:limit]
    verified_ids = {c["id"] for c in verified}
    rest = [c for c in clusters if c["id"] not in verified_ids]

    # 候补补位：TOP10 不足时用候补条目补位，但必须带醒目「单源待核」，且 coverage 仍记真实已验证数。
    filled = []
    if len(verified) < limit:
        for c in rest[:limit - len(verified)]:
            f = dict(c)
            # 补位条目与候补区原条目是同一事件的两处呈现；DOM id 加前缀避免重复，
            # 锚点/存笔记按钮不串位。
            f["id"] = "fill-" + c["id"]
            f["fill"] = True
            f["flag"] = "单源待核"
            f["fillReason"] = ("独立源不足" if c["independent_count"] < INDEPENDENCE_THRESHOLD
                               else "缺可定时首发锚点")
            filled.append(f)
    top = verified + filled
    return top, rest, len(verified), len(filled)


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
                if it.get("fill"):
                    assert it.get("flag") == "单源待核", "候补补位条目缺单源待核徽标"
                else:
                    assert it.get("independent_count", 0) >= INDEPENDENCE_THRESHOLD, "TOP10 中出现未达门槛的已验证条目"
                    assert it.get("fresh_anchor"), "TOP10 已验证条目缺可定时首发锚点"
    cov = obj.get("coverage") or {}
    for g in ("domestic", "global"):
        assert cov.get(g, {}).get("verified", 0) == cov.get(g, {}).get("top", 0), f"{g} coverage Verified 不一致"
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
    d2_items = []
    for src in d2_sources:
        try:
            raw = fetch(src["url"])
            items = parse_rss(raw, src) if src["type"] in ("rss", "atom") else parse_page(raw, src)
            if not items:
                raise RuntimeError("解析后无条目")
            dated = [i for i in items if not i["stale"]]
            status = "ok" if dated else "stale"
            health.append({"id": src["id"], "name": src["display_name"], "column": "D2",
                           "group": src["group"], "role": src["role"],
                           "independence_group": src["independence_group"],
                           "tier": src["tier"], "status": status, "attempts": 1,
                           "method": "rss" if src["type"] in ("rss", "atom") else "html-summary",
                           "dateAnchor": items[0].get("dateAnchor", ""),
                           "degrade_to": src["degrade_to"], "rights_note": src["rights_note"]})
            d2_items.extend(items)
        except Exception as exc:  # noqa: BLE001
            # C4：按 degrade_to 由同组同角色补位尝试；失败则如实 degraded，coverage 标 degradedRoles。
            fallback_ok = False
            for peer in d2_sources:
                if (peer["group"] == src["group"] and peer["role"] == src["role"]
                        and peer["id"] != src["id"] and peer["id"] in {x["id"] for x in health if x.get("status") == "ok"}):
                    fallback_ok = True
                    break
            health.append({"id": src["id"], "name": src["display_name"], "column": "D2",
                           "group": src["group"], "role": src["role"],
                           "independence_group": src["independence_group"],
                           "tier": src["tier"], "status": "degraded", "attempts": 3,
                           "lastError": str(exc)[:90], "degrade_to": src["degrade_to"],
                           "backfilledByPeer": fallback_ok, "rights_note": src["rights_note"]})
        time.sleep(CONFIG["deployment"]["intervalSec"])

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

    domestic_items = [i for i in d2_items if i.get("group_name") == "domestic"]
    global_items = [i for i in d2_items if i.get("group_name") == "global"]
    d_top, d_rest, d_ver, d_fill = cluster_and_gate(domestic_items)
    g_top, g_rest, g_ver, g_fill = cluster_and_gate(global_items)

    def brief_block(title, items, kind, coverage):
        return {"layer": "scan", "kind": kind, "title": title, "items": items, "coverage": coverage}

    def cov(group):
        return {"verified": (d_ver if group == "domestic" else g_ver),
                "top": (d_ver if group == "domestic" else g_ver),
                "filled": (d_fill if group == "domestic" else g_fill),
                "target": TOP_N,
                "candidates": len(d_rest if group == "domestic" else g_rest),
                "degradedRoles": sorted({h["role"] for h in health
                                         if h.get("group") == group and h["status"] == "degraded"})}

    world_coverage = {"domestic": cov("domestic"), "global": cov("global")}
    world_blocks = [
        brief_block("国内 · TOP 10", d_top, "brief" if d_top else "empty", world_coverage["domestic"]),
        brief_block("国内 · 候补 · 待核", d_rest, "candidate" if d_rest else "empty", world_coverage["domestic"]),
        brief_block("国外 · TOP 10", g_top, "brief" if g_top else "empty", world_coverage["global"]),
        brief_block("国外 · 候补 · 待核", g_rest, "candidate" if g_rest else "empty", world_coverage["global"]),
    ]

    columns = [
        {"id": "ai", "code": "D1", "name": "AI 趋势", "segment": "now", "enabled": True,
         "criterion": "只想看最新的 AI trends，而不是枯燥的 AI 技术和代码。",
         "sources": "GitHub Trending（雷达）｜Import AI / TLDR AI / One Useful Thing（判断型）", "blocks": ai_blocks},
        {"id": "world", "code": "D2", "name": "国内外大事", "segment": "now", "enabled": True,
         "criterion": "国内外各 TOP10 每条须 ≥2 独立源且首发锚点可定时；不足时候补补位并标单源待核。",
         "sources": "新华社｜中新社｜澎湃｜第一财经｜财新｜界面｜三联｜央视｜国务院公告｜Reuters/AP｜BBC｜Guardian｜Al Jazeera｜France 24｜DW｜联合国/欧盟/NASA", "blocks": world_blocks},
    ] + STATIC_POOLS

    ok = sum(1 for h in health if h["status"] == "ok")
    degraded = sum(1 for h in health if h["status"] == "degraded")
    stale = sum(1 for h in health if h["status"] == "stale")
    registered = sum(1 for h in health if h["status"] == "registered")
    out = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "mode": "real",
        "configVersion": "zhaoshi-sources/3",
        "metricsFields": ["opens", "saves", "lastOpenedAt", "savedAt"],
        "notes": "D2 已按事件指纹聚类 + 独立源计数 + 可定时首发锚点产出；不足 10 条时候补补位并标单源待核，coverage 仍记真实已验证数。stale 源只作第二独立源，不静默放宽门槛。",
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
    if os.environ.get("ZHAOSHI_FINALIZE", "1") == "0":
        print(f"TMP OK {out['generatedAt']} | sources ok={ok} stale={stale} degraded={degraded} registered={registered} | D1 rank={len(rank)} judgment={len(judgment_items)} | D2 verified {d_ver}/{g_ver} filled {d_fill}/{g_fill} candidates {len(d_rest)}/{len(g_rest)} | 等待 workflow 校验后 mv")
        return
    os.replace(tmp, ROOT / "data" / "real.json")
    print(f"OK {out['generatedAt']} | sources ok={ok} stale={stale} degraded={degraded} registered={registered} | D1 rank={len(rank)} judgment={len(judgment_items)} | D2 verified {d_ver}/{g_ver} filled {d_fill}/{g_fill} candidates {len(d_rest)}/{len(g_rest)}")


if __name__ == "__main__":
    main()
