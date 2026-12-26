# -*- coding: utf-8 -*-
"""
GitHub 官方当日日榜解析（加固版）—— 供 collector/fetch.py 调用。

设计原则（对应用户硬要求）：
1. 只认官方当日页 https://github.com/trending?since=daily，不做任何替代源。
2. 解析不到 >=10 条真实卡片 = 失败，抛 TrendingShortError，由上层重试/报错；
   绝不用快照、上期、归档、代理榜凑数，绝不返回空列表当成功。
3. 选择器多重兜底：GitHub 前端 class 带 tmp- 前缀且会随版本变动，
   单一 class 依赖极易把"抓到了"误判成"0 条"。
4. star 增量阈值只用于排序加权与展示，不用于削减条目数
   （原 MIN_STAR_INCREMENT=200 会在冷门日把榜单砍到不足 10 条）。
"""
import re
import urllib.request

TRENDING_URL = "https://github.com/trending?since=daily"
# 等价的官方入口，仅用于主入口解析不足时的同源自证（仍是官方当日页，不算替代源）
OFFICIAL_ALIASES = [
    "https://github.com/trending?since=daily",
    "https://github.com/trending",
    "https://github.com/trending?since=daily&spoken_language_code=",
]
TOP_N = 10
MIN_REQUIRED = 10
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


class TrendingShortError(RuntimeError):
    """官方页可访问但解析出的真实卡片不足 10 条——属解析问题，禁止降级取数。"""


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _stars_of(art):
    """取"今日新增 star"。多重兜底，避免 class 变动导致整体归零。"""
    # 1) 原有稳定锚点
    el = art.select_one("span.d-inline-block.float-sm-right")
    # 2) 任一 span 文本含 'stars today' / 'stars this week'
    if el is None:
        for sp in art.select("span"):
            txt = sp.get_text(" ", strip=True)
            if re.search(r"stars?\s+(today|this week)", txt, re.I):
                el = sp
                break
    # 3) 全卡片文本兜底
    txt = (el.get_text(" ", strip=True) if el else art.get_text(" ", strip=True))
    m = re.search(r"([\d,]+)\s*stars?", txt)
    return int(m.group(1).replace(",", "")) if m else 0


def _total_of(art):
    """仓库累计 star（官方页在 Stargazers 链接里）。"""
    a = art.select_one('a[href$="/stargazers"]') or art.select_one("a.Link--muted")
    if a:
        m = re.search(r"([\d,]+)", a.get_text(" ", strip=True))
        if m:
            return int(m.group(1).replace(",", ""))
    return 0


def parse_trending_harden(raw, top_n=TOP_N):
    """解析官方日榜 HTML，返回 top_n 条真实卡片；不足 MIN_REQUIRED 条抛错。"""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(raw, "html.parser")

    cards = soup.select("article.Box-row")
    if not cards:  # 结构大改时的兜底：按 h2 a[href^=/] 反查行容器
        anchors = [a for a in soup.select("h2 a") if a.get("href", "").count("/") == 2]
        cards = [a.find_parent("article") or a.find_parent("div") for a in anchors]
        cards = [c for c in cards if c is not None]

    out = []
    for art in cards:
        h = art.select_one("h2 a")
        if not h:
            continue
        href = h.get("href", "")
        if href.count("/") != 2:      # 只认 /owner/repo
            continue
        repo = href.strip("/")
        name = repo.split("/")[-1]
        inc = _stars_of(art)
        total = _total_of(art)
        lang_el = art.select_one("span[itemprop='programmingLanguage']") or art.select_one(
            "span.repo-language-color") and art.select_one("span.repo-language-color").find_next_sibling("span")
        lang = lang_el.get_text(" ", strip=True) if lang_el else ""
        p = art.select_one("p")
        desc = p.get_text(" ", strip=True) if p else ""
        out.append({
            "rank": len(out) + 1,
            "repo": repo,
            "name": name,
            "url": "https://github.com" + href if href.startswith("/") else href,
            "star_inc": inc,
            "star_inc_text": f"+{inc / 1000:.1f}k" if inc >= 1000 else f"+{inc}",
            "stars": total,
            "language": lang,
            "desc": desc,
        })

    if len(out) < MIN_REQUIRED:
        raise TrendingShortError(
            f"GitHub 官方当日页解析仅得 {len(out)} 条真实卡片（需 >={MIN_REQUIRED}）。"
            f"按硬门槛不做任何替代取数，请修正解析规则后重试。"
        )
    return out[:top_n]


def fetch_official(top_n=TOP_N, retries=3):
    """对官方入口循环重试，直到拿到 >=10 条真实卡片。只走官方页。"""
    last = None
    for url in OFFICIAL_ALIASES:
        for i in range(retries):
            try:
                raw = _get(url)
                return parse_trending_harden(raw, top_n=top_n), url
            except Exception as e:      # noqa: BLE001 抓取失败与解析失败都继续重试
                last = e
    raise TrendingShortError(f"官方日榜 {retries}×{len(OFFICIAL_ALIASES)} 次尝试均失败：{last}")


if __name__ == "__main__":
    import json
    import sys
    try:
        items, src = fetch_official()
    except TrendingShortError as e:
        print(f"FAIL {e}", file=sys.stderr)
        raise SystemExit(1)
    print(f"OK source={src} items={len(items)}")
    for it in items:
        print(f"{it['rank']:>2}. {it['repo']:32} {it['star_inc_text']:>7}  {it['desc'][:44]}")
    json.dump(items, open("trending_check.json", "w"), ensure_ascii=False, indent=1)
