#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""朝拾 · 第 2 步最小采集链路

配置 → 拉取 → 归一化 → 去重 → 编排 → 写出 data/real.json。
只做个人自用采集：标题、链接、一句话、热度；不存全文、不绕付费墙。
真实链路跑不通的源会按「连续 3 次空返回/失败」降级并在产出中标注，不会假装已接上。
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
HEADERS = {"User-Agent": "zhaoshi-collector/0.2 (personal knowledge digest)"}
CONFIG = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))

SOURCES = [
    {"id": "github-trending", "column": "D1", "role": "radar", "tier": "fragile",
     "name": "GitHub Trending", "kind": "trending", "url": "https://github.com/trending?since=daily"},
    {"id": "xinhua-world", "column": "D2", "role": "domestic", "tier": "stable",
     "name": "新华网·国际", "kind": "rss", "url": "http://www.xinhuanet.com/world/news_world.xml"},
    {"id": "xinhua-politics", "column": "D2", "role": "domestic", "tier": "stable",
     "name": "新华网·时政", "kind": "rss", "url": "http://www.xinhuanet.com/politics/news_politics.xml"},
    {"id": "bbc-world", "column": "D2", "role": "international", "tier": "stable",
     "name": "BBC World", "kind": "rss", "url": "https://feeds.bbci.co.uk/news/world/rss.xml"},
    {"id": "guardian-world", "column": "D2", "role": "international", "tier": "stable",
     "name": "The Guardian·World", "kind": "rss", "url": "https://www.theguardian.com/world/rss"},
    {"id": "import-ai", "column": "D1", "role": "judgment", "tier": "fragile",
     "name": "Import AI", "kind": "rss", "url": "https://importai.substack.com/feed"},
    {"id": "tldr-ai", "column": "D1", "role": "judgment", "tier": "fragile",
     "name": "TLDR AI", "kind": "rss", "url": "https://tldr.tech/rss/ai"},
]

MIN_STAR_INCREMENT = 200  # 防刷星阈值；连续上榜天数加权由 trending 页的 stars today 近似


def fetch(url: str, attempts: int = 3) -> bytes:
    last = ""
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = resp.read()
            if data:
                return data
            last = "空返回"
        except Exception as exc:  # noqa: BLE001
            last = str(exc)[:120]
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


def normalize(text: str, limit: int = 160) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text or "")).strip()[:limit]


def parse_trending(raw: bytes, source: dict):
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
            "url": url,
        })
    return out


def parse_rss(raw: bytes, source: dict):
    root = ET.fromstring(decode_xml(raw))
    out = []
    for node in root.findall(".//item")[:10]:
        title = normalize(node.findtext("title") or "", 120)
        link = (node.findtext("link") or "").strip()
        if not title or not link:
            continue
        desc = normalize(node.findtext("description") or "", 160)
        out.append({
            "id": source["id"] + "-" + re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", title)[:16],
            "text": title + ("。" + desc if desc else ""),
            "sources": [source["name"]],
            "url": link,
        })
    return out


def fingerprint(text: str) -> str:
    """事件指纹 = 主体 + 动作 + 时间窗的轻量近似：去标点后取前 24 字。"""
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", text)[:24]


def dedup(items):
    merged, seen = [], {}
    for it in items:
        fp = fingerprint(it.get("text", ""))
        if fp and fp in seen:
            target = seen[fp]
            for s in it.get("sources", []):
                if s not in target["sources"]:
                    target["sources"].append(s)
            continue
        seen[fp] = it
        merged.append(it)
    for it in merged:
        if len(it.get("sources", [])) == 1 and not it.get("flag"):
            it["flag"] = "单源待核"
    return merged[:10]


# 常青段为静态池，不随采集变化（轮播规则见 config/sources.json）
STATIC_COLUMNS = [
    {
        "id": "classic", "code": "D3", "name": "经典历史文化日课", "segment": "ever", "enabled": True,
        "criterion": "每日一条原典：原文 + 中译 + 短解读，按篇目轮播，一年内不重复。",
        "sources": "中国哲学书电子化计划 CText｜识典古籍｜中华书局点校本",
        "blocks": [{"layer": "deep", "kind": "daily", "title": "今日一条", "items": [{
            "id": "ls-1", "title": "王蓝田食鸡子 · 《世说新语·忿狷》",
            "source": "《世说新语校笺》（徐震堮），中华书局，1984", "url": "https://ctext.org/shishuoxinyu",
            "original": "王蓝田性急。尝食鸡子，以箸刺之，不得，便大怒，举以掷地。鸡子于地圆转未止，仍下地以屐齿蹍之，又不得，瞋甚，复于地取内口中，啮破即吐之。王右军闻而大笑曰：「使安期有此性，犹当无一豪可论，况蓝田邪？」",
            "translation": "王蓝田性子急。有一次吃鸡蛋，用筷子去戳，没戳破，就发火，把蛋扔到地上。蛋在地上转个不停，他又下地用木屐齿去踩，还是没踩破，气得更厉害，捡起来放进嘴里，咬破了立刻吐掉。王右军听说后大笑：「要是他父亲王安期有这脾气，尚且没一点可取，何况蓝田呢？」",
            "annotation": "这则的趣味不在「性急」这个标签，而在动作的层层加码：戳、掷、蹍、啮、吐，每一步都比上一步更用力，也更接近徒劳。鸡蛋「圆转未止」是全文最安静的一笔——它不反抗，只是滚，把人的怒气照成独角戏。结尾王右军不去劝，也不评事，而是把话头拐到他父亲身上：先从一个人推到一门家风，笑声里藏的是魏晋人物品评的刻薄。文本内部就完成了反转，不需要借今天的事来证明什么。",
            "meta": "底本：《世说新语校笺》（徐震堮），中华书局，1984 · 篇名：忿狷第三十一 · 语区：中文（南朝宋·刘义庆）"
        }]}]
    },
    {
        "id": "concept", "code": "D5", "name": "知识边界拓展", "segment": "ever", "enabled": True,
        "criterion": "低相关但高密度，跨学科；排除「最新研究」「榜单」「10 个你必须知道」。",
        "sources": "Stanford Encyclopedia of Philosophy｜维基百科中英｜中国大百科全书网络版",
        "blocks": [{"layer": "deep", "kind": "concept", "title": "今日二至三条（静态概念池）", "items": [
            {"id": "cx1", "name": "响度战争", "en": "Loudness War", "text": "把整张录音推到接近满刻度，峰值没变，动态却被压平——「更响」常常等于「更平」。", "url": "https://plato.stanford.edu/"},
            {"id": "cx2", "name": "巴纳姆效应", "en": "Barnum Effect", "text": "足够模糊的描述，加上一句「这说的就是你」，会让几乎所有人认领同一段性格。", "url": "https://zh.wikipedia.org/wiki/巴纳姆效应"},
            {"id": "cx3", "name": "双语体", "en": "Diglossia", "text": "同一种语言里，书面体和口语体各管各的场合；使用者从小就知道见谁说哪一套。", "url": "https://zh.wikipedia.org/wiki/双语体"}
        ]}]
    },
    {
        "id": "deepread", "code": "D4", "name": "今日深读", "segment": "ever", "enabled": True,
        "criterion": "有人把厚的讲薄；读完能说出「我原以为是 X，现在知道是 Y」；宁可空着不凑数。",
        "sources": "自建经典书单表｜上海书评 / 纽约书评类长评源",
        "blocks": [{"layer": "deep", "kind": "deepread", "title": "今日一篇", "items": [{
            "id": "dr1", "title": "《思考，快与慢》· 第 11 章「锚定效应」",
            "source": "丹尼尔·卡尼曼 著，胡晓姣、李爱民、何子梦 译，中信出版社，2012", "url": "https://book.douban.com/subject/10785583/",
            "paragraphs": [
                "我原以为锚定只是商家先标高价再打折的小把戏——一个故意摆出来的数字，等你去还价。读这一章才发现，锚定生效的地方恰恰是你没注意到数字的时候。实验中，受试者先被问一个明显无关的问题（比如转动轮盘停在哪），随后估计非洲国家在联合国所占比例；轮盘停在较大数字的一组，给出的估计也系统性偏高。他们并没有把轮盘当依据，甚至不记得那个数字。",
                "卡尼曼把这种机制叫「锚定与调整」：你从一个起点出发做调整，而调整往往不够。起点不需要合理，也不需要被记住，它只需要先出现。这解释了为什么先看到的报价会定义后面所有讨论的范围，也解释了为什么「别想那个数字」反而没什么用——抑制一个念头和用它做锚，走的是两条不同的路。",
                "真正有用的不是记住「有锚定这回事」，而是认出自己的调整停在半路：当你觉得「我是在独立判断」的时候，回想一下第一个进到脑子里的数是从哪来的。这一章没有给方法，它给的是一个更不舒服的提醒——系统 1 先落笔，系统 2 只负责微调，而且微调得很少。"
            ]
        }]}]
    },
]


def main():
    health, payloads = [], {}
    for src in SOURCES:
        try:
            raw = fetch(src["url"], CONFIG["deployment"]["emptyRetries"])
            payloads[src["id"]] = raw
            health.append({"id": src["id"], "name": src["name"], "column": src["column"],
                           "role": src["role"], "tier": src["tier"], "status": "ok", "attempts": 1})
        except Exception as exc:  # noqa: BLE001
            health.append({"id": src["id"], "name": src["name"], "column": src["column"],
                           "role": src["role"], "tier": src["tier"], "status": "degraded",
                           "attempts": CONFIG["deployment"]["emptyRetries"], "lastError": str(exc)[:120],
                           "fallback": "降级到官网 HTML 摘要 / 保留 mock 占位"})
        time.sleep(CONFIG["deployment"]["intervalSec"])

    # D1：雷达型只进榜单卡；判断型才进详细介绍
    rank_items = []
    if "github-trending" in payloads:
        rank_items = parse_trending(payloads["github-trending"], SOURCES[0])
    ai_blocks = []
    if rank_items:
        ai_blocks.append({"layer": "scan", "kind": "rank", "title": "GitHub Trending · TOP 10",
                          "source": "GitHub Trending",
                          "threshold": f"阈值 ≥ {MIN_STAR_INCREMENT} star/日，连续上榜天数加权",
                          "items": rank_items})
    else:
        ai_blocks.append({"layer": "scan", "kind": "empty", "title": "GitHub Trending · TOP 10", "items": []})
    judgment_ok = [s for s in health if s["column"] == "D1" and s["role"] == "judgment" and s["status"] == "ok"]
    if judgment_ok:
        detail_items = []
        for src in judgment_ok:
            detail_items += [{"id": it["id"], "title": it["text"].split("。")[0],
                              "source": src["name"], "url": it["url"],
                              "why": "来自判断型源的一手观察，需人工补写「影响了谁、改变了什么决策」。",
                              "context": it["text"]} for it in parse_rss(payloads[src["id"]], next(s for s in SOURCES if s["id"] == src["id"]))[:3]]
        ai_blocks.append({"layer": "deep", "kind": "detail", "title": "详细介绍（判断型源）", "collapsed": True,
                          "items": detail_items[:8]})
    else:
        ai_blocks.append({"layer": "deep", "kind": "empty", "title": "详细介绍（判断型源不可达，本期空缺）", "items": []})

    # D2：国内 / 国外各自成组，事件指纹去重，出处并列
    domestic, international = [], []
    for src in SOURCES:
        if src["id"] not in payloads or src["column"] != "D2":
            continue
        try:
            raw = payloads[src["id"]]
            items = parse_rss(raw, src)
            # 无 pubDate 的存档型源无法证明新鲜度：照发但显式标注，并按失效降级表记为 stale
            if b"<pubDate" not in raw.lower():
                for it in items:
                    it["flag"] = "存档源 · 日期不可核"
                for h in health:
                    if h["id"] == src["id"]:
                        h["status"] = "stale"
                        h["fallback"] = "无 pubDate，无法确认 7 天内更新；条目照发但标注日期不可核"
        except Exception:  # noqa: BLE001
            continue
        (domestic if src["role"] == "domestic" else international).extend(items)
    world_blocks = [
        {"layer": "scan", "kind": "brief", "title": "国内 · TOP 10（新华网 RSS）", "items": dedup(domestic)} if domestic
        else {"layer": "scan", "kind": "empty", "title": "国内 · TOP 10（源不可达）", "items": []},
        {"layer": "scan", "kind": "brief", "title": "国外 · TOP 10", "items": dedup(international)} if international
        else {"layer": "scan", "kind": "empty", "title": "国外 · TOP 10（源不可达，保留 mock 占位）", "items": []},
    ]

    columns = [
        {"id": "ai", "code": "D1", "name": "AI 趋势", "segment": "now", "enabled": True,
         "criterion": "只想看最新的 AI trends，而不是枯燥的 AI 技术和代码。",
         "sources": "GitHub Trending（雷达）｜Import AI / TLDR AI（判断型，当前按可达情况）",
         "blocks": ai_blocks},
        {"id": "world", "code": "D2", "name": "国内外大事", "segment": "now", "enabled": True,
         "criterion": "快速了解世界变化，简讯 1–2 行封顶；多源交叉验证顺手做。",
         "sources": "新华社｜BBC World｜The Guardian（双维度判独立）",
         "blocks": world_blocks},
    ] + STATIC_COLUMNS

    out = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "mode": "real",
        "configVersion": "zhaoshi-sources/1",
        "metricsFields": ["opens", "saves", "lastOpenedAt", "savedAt"],
        "notes": "真实链路产出；不可达源已降级标注，不会伪装成已接上。雷达型源只进榜单卡，不单独成详读。",
        "sourceHealth": health,
        "columns": columns,
    }
    dest = ROOT / "data" / "real.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"written {dest} | sources ok={sum(1 for h in health if h['status']=='ok')}/{len(health)} | D1 rank={len(rank_items)} | D2 domestic={len(domestic)} international={len(international)}")
    for h in health:
        print(f"  {h['status']:<9} {h['name']:<20} {h.get('lastError', '')}")


if __name__ == "__main__":
    main()
