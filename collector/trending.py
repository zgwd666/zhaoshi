#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub 官方当日日榜 · 唯一取数口径（硬门槛版）

铁律（用户明确要求，不可放宽）：
  1. 条目只来自 GitHub 官方页面 https://github.com/trending?since=daily
     及其等价官方入口；不使用归档 JSON、本地快照、上一期、第三方聚合、
     搜索 API 代理榜来充当榜单条目。
  2. 必须解析出 >= MIN_ITEMS 条真实仓库卡片，否则抛 TrendingError 失败。
     宁可整栏失败，也不摆一份不完整的榜。
  3. star 增量阈值只用于排序加权，绝不用于削减条目——官方榜上今日增量
     较低的项目同样是官方榜的真实成员，砍掉就会凭空造出"空数据"。

GitHub 页面 class 带 tmp- 前缀且随版本变化，故选择器多重兜底。
"""
from __future__ import annotations

import re
import time
import urllib.request
from dataclasses import dataclass, field

from bs4 import BeautifulSoup

TRENDING_URLS = [
    "https://github.com/trending?since=daily",
    "https://github.com/trending",
    "https://github.com/trending?since=daily&spoken_language_code=",
]
MIN_ITEMS = 10
TOP_N = 10
RETRIES = 3
TIMEOUT = 20

# 阈值只做排序加权，不做过滤
STAR_WEIGHT_FLOOR = 200
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


class TrendingError(RuntimeError):
    """官方日榜取数失败。调用方必须原样暴露，不得降级替代。"""


@dataclass
class Repo:
    name: str
    url: str
    desc: str
    stars_total: int = 0
    stars_today: int = 0
    language: str = ""
    language_color: str = ""
    contribs: list = field(default_factory=list)


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read()


def fetch_official_page() -> tuple[bytes, str]:
    """依次尝试官方入口，每个入口重试 RETRIES 次。返回 (html, 命中的url)。"""
    errors = []
    for url in TRENDING_URLS:
        for i in range(RETRIES):
            try:
                raw = _get(url)
                if raw and len(raw) > 20000:
                    return raw, url
                errors.append(f"{url} 返回过小({len(raw) if raw else 0}B)")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{url} 第{i+1}次: {str(exc)[:120]}")
            if i < RETRIES - 1:
                time.sleep(2)
    raise TrendingError("GitHub 官方日榜三个入口均取数失败 :: " + " | ".join(errors[-6:]))


def _num(text: str) -> int:
    m = re.search(r"([\d,]+)", text or "")
    return int(m.group(1).replace(",", "")) if m else 0


def parse_cards(raw: bytes) -> list[Repo]:
    """解析仓库卡片。选择器多重兜底，应对 GitHub 的 tmp- class 漂移。"""
    soup = BeautifulSoup(raw.decode("utf-8", "replace"), "html.parser")

    cards = soup.select("article.Box-row")
    if not cards:
        cards = soup.select("article[class*='Box-row']")
    if not cards:
        cards = [a for a in soup.select("article") if a.select_one("h2 a")]
    if not cards:
        # 最后兜底：从仓库链接反查容器
        seen, anchors = set(), []
        for a in soup.select("h2 a[href]"):
            href = a.get("href", "")
            if href.count("/") == 2 and href.startswith("/") and href not in seen:
                seen.add(href)
                anchors.append(a)
        cards = [a.find_parent("article") or a for a in anchors]

    out: list[Repo] = []
    for art in cards:
        a = art.select_one("h2 a") or (art if art.name == "a" else None)
        if not a:
            continue
        href = a.get("href", "")
        if not href.startswith("/") or href.count("/") != 2:
            continue
        name = re.sub(r"\s+", "", a.get_text(" ", strip=True)).replace(" / ", "/")
        if not name or "/" not in name:
            continue

        p = art.select_one("p")
        desc = re.sub(r"\s+", " ", p.get_text(" ", strip=True)) if p else ""

        # star 总数与今日增量：class 漂移时按文本特征兜底
        total, today = 0, 0
        star_host = art.select_one("span.d-inline-block.float-sm-right") \
            or art.select_one("[class*='float-sm-right']")
        if star_host:
            txt = star_host.get_text(" ", strip=True)
            total = _num(txt)
            m = re.search(r"([\d,]+)\s*stars?\s+(?:today|this)", txt, re.I)
            if m:
                today = _num(m.group(1))
            else:
                m2 = re.search(r"([+-][\d,]+)", txt.replace(" ", ""))
                if m2:
                    today = abs(_num(m2.group(1)))
        if not today:
            m3 = re.search(r"([\d,]+)\s*stars?\s+today",
                           art.get_text(" ", strip=True), re.I)
            if m3:
                today = _num(m3.group(1))

        lang, lang_color = "", ""
        lang_el = art.select_one("[itemprop='programmingLanguage']") \
            or art.select_one("span[class*='color-fg-muted']")
        if lang_el:
            lang = lang_el.get_text(" ", strip=True)
            dot = art.select_one("span[class*='color']")
            if dot and dot.get("style"):
                lang_color = dot.get("style", "")

        out.append(Repo(
            name=name,
            url="https://github.com" + href,
            desc=desc or "（官方页未提供一句话描述）",
            stars_total=total,
            stars_today=today,
            language=lang,
            language_color=lang_color,
        ))
    return out


def get_daily_top(n: int = TOP_N) -> tuple[list[dict], str]:
    """返回 (前n条 dict, 命中的官方url)。不足 MIN_ITEMS 条直接抛错。"""
    raw, url = fetch_official_page()
    repos = parse_cards(raw)
    if len(repos) < MIN_ITEMS:
        raise TrendingError(
            f"GitHub 官方日榜解析仅得 {len(repos)} 条（硬门槛 {MIN_ITEMS} 条），"
            f"来源 {url}；按约定不做任何替代取数，本栏判失败。"
        )
    # 阈值只加权不过滤：今日增量高者靠前，低增量仍保留
    repos.sort(key=lambda r: (r.stars_today >= STAR_WEIGHT_FLOOR, r.stars_today),
               reverse=True)
    items = []
    for i, r in enumerate(repos[:n], 1):
        inc = r.stars_today
        items.append({
            "rank": i,
            "id": "gh-" + re.sub(r"[^A-Za-z0-9]", "-", r.name).lower()[:36],
            "name": r.name,
            "desc": r.desc,
            "star": f"+{inc / 1000:.1f}k" if inc >= 1000 else (f"+{inc}" if inc else "—"),
            "starsToday": inc,
            "starsTotal": r.stars_total,
            "language": r.language,
            "languageColor": r.language_color,
            "url": r.url,
        })
    return items, url


if __name__ == "__main__":
    import json
    items, src = get_daily_top()
    print(f"SOURCE {src}")
    print(f"COUNT {len(items)}")
    print(json.dumps(items, ensure_ascii=False, indent=2))
