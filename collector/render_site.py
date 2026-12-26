# -*- coding: utf-8 -*-
"""朝进·日报 —— GitHub Pages 成品页渲染器
仅消费 GitHub 官方当日日榜数据（data/trending.json），不做任何替代取数。
"""
import json, re, html, datetime, pathlib, sys

# 以「工作目录」为基准（Actions 在仓库根执行），不随脚本所在目录漂移
ROOT = pathlib.Path.cwd()
if not (ROOT / "data").is_dir():
    _p = pathlib.Path(__file__).resolve().parent
    ROOT = _p.parent if (_p.parent / "data").is_dir() else _p
DATA = ROOT / "data"

CN = {
    "mon-tue": "周一至周二", "daily": "每日", "weekly": "每周",
    "python": "Python", "typescript": "TypeScript", "javascript": "JavaScript",
}
FIELD = {
    "dsh": "终端工具", "tui": "终端工具", "vpn": "网络工具", "proxy": "网络工具",
    "ui": "前端设计", "ux": "前端设计", "design": "前端设计", "skill": "AI 工作流",
    "agent": "智能体", "gemini": "大模型", "code-review": "研发效能",
    "api": "接口开发", "auth": "身份认证", "rag": "检索增强",
}

def load():
    p = DATA / "trending.json"
    if not p.exists():
        return None
    o = json.loads(p.read_text(encoding="utf-8"))
    items = o.get("items") or []
    return o, items

def field_of(it):
    key = (it.get("id") or "").lower()
    for k, v in FIELD.items():
        if k in key:
            return v
    lang = (it.get("language") or "").lower()
    return {"python": "Python 生态", "typescript": "前端生态",
            "javascript": "前端生态", "go": "云原生", "rust": "系统编程",
            "dart": "跨端应用"}.get(lang, "开源项目")

def clean_desc(it):
    d = (it.get("desc") or "").strip()
    d = re.sub(r"\s*\(mirror.*?\)\s*", " ", d, flags=re.I)
    d = re.sub(r"\s*-\s*(github|git)\s+repo.*$", "", d).strip()
    if not d or d.lower().startswith(("todo", "tbd")):
        lang = it.get("language") or ""
        d = f"{it.get('name')}（{lang or '多语言'}）——官方页未提供描述，详见仓库 README。"
    if len(d) > 110:
        d = d[:108].rstrip("，,。;； ") + "…"
    return html.escape(d)

def lang_dot(it):
    c = (it.get("languageColor") or "").strip()
    m = re.search(r"#([0-9A-Fa-f]{6})", c)
    color = f"#{m.group(1)}" if m else "#8c9490"
    return f'<span class="dot" style="background:{color}"></span>{html.escape(it.get("language") or "—")}'

def rows(items):
    out = []
    for it in items[:10]:
        name = html.escape(it.get("name") or "")
        url = html.escape(it.get("url") or "#", quote=True)
        out.append(f"""      <li class="row">
        <span class="rk">{it.get('rank','')}</span>
        <div class="bd">
          <div class="t"><a href="{url}" target="_blank" rel="noopener">{name}</a><span class="fd">{field_of(it)}</span></div>
          <p class="ds">{clean_desc(it)}</p>
          <div class="mt"><span class="st">{html.escape(it.get('star') or '')}</span><span class="lg">{lang_dot(it)}</span></div>
        </div>
      </li>""")
    return "\n".join(out)

CSS = """
:root{--paper:#ebe9e2;--ink:#2b2f2c;--sub:#6f746d;--line:#d5d1c7;--seal:#4e635b;--soft:#e3e0d8;
--serif:"Songti SC","STSong","Noto Serif CJK SC","Source Han Serif SC","SimSun",serif;
--sans:"PingFang SC","Hiragino Sans GB","Microsoft YaHei","WenQuanYi Micro Hei",sans-serif}
*{box-sizing:border-box;margin:0;padding:0}
html{-webkit-text-size-adjust:100%}
body{background:var(--paper);color:var(--ink);font-family:var(--serif);line-height:1.9;font-size:16px;padding:0 18px 64px;-webkit-font-smoothing:antialiased}
.wrap{max-width:780px;margin:0 auto}
a{color:inherit;text-decoration:none}
.masthead{text-align:center;padding:44px 0 20px}
.kicker{font-family:var(--sans);font-size:10px;letter-spacing:.34em;color:var(--sub);margin-bottom:16px}
.masthead h1{font-size:clamp(44px,12vw,72px);letter-spacing:.24em;font-weight:700;line-height:1.1;text-indent:.24em}
.en-title{font-family:var(--sans);font-size:12px;letter-spacing:.46em;color:var(--seal);margin-top:12px;text-indent:.46em}
.sub-cn{font-size:13px;letter-spacing:.18em;color:var(--ink);margin-top:18px}
.rule{border:0;border-top:1px solid var(--line);margin:22px 0 0}
.meta{display:flex;flex-wrap:wrap;justify-content:center;gap:6px 14px;font-family:var(--sans);font-size:10px;letter-spacing:.14em;color:var(--sub);padding:12px 0 0}
.meta b{color:var(--seal);font-weight:600}
section{padding:30px 0 0}
.shead{display:flex;align-items:baseline;justify-content:space-between;gap:10px;border-bottom:1px solid var(--line);padding-bottom:8px;margin-bottom:16px}
.shead h2{font-size:20px;letter-spacing:.16em;font-weight:700}
.shead .en{font-family:var(--sans);font-size:9px;letter-spacing:.26em;color:var(--seal);white-space:nowrap}
ol{list-style:none}
.row{display:flex;gap:12px;padding:13px 0;border-bottom:1px dashed var(--line)}
.rk{font-family:Georgia,serif;font-size:17px;color:var(--seal);min-width:20px;text-align:center;line-height:1.5}
.bd{flex:1;min-width:0}
.t{display:flex;align-items:baseline;flex-wrap:wrap;gap:8px}
.t a{font-family:var(--sans);font-size:14.5px;font-weight:600;word-break:break-all}
.fd{font-family:var(--sans);font-size:9px;letter-spacing:.1em;color:var(--seal);background:var(--soft);padding:1px 6px;border-radius:2px;white-space:nowrap}
.ds{font-size:13px;color:var(--ink);line-height:1.75;margin:5px 0 6px;text-align:justify}
.mt{display:flex;gap:12px;align-items:center;font-family:var(--sans);font-size:10.5px;color:var(--sub)}
.st{color:#a8502c;font-weight:600}
.lg{display:inline-flex;align-items:center;gap:4px}
.dot{width:8px;height:8px;border-radius:50%;display:inline-block}
.note{font-family:var(--sans);font-size:10.5px;color:var(--sub);line-height:1.8;background:var(--soft);border-left:2px solid var(--seal);padding:10px 12px;margin-top:14px}
.others{padding:26px 0 0}
.others h3{font-size:14px;letter-spacing:.14em;margin-bottom:10px}
.others a{display:block;font-family:var(--sans);font-size:11.5px;color:var(--sub);padding:6px 0;border-bottom:1px dashed var(--line);word-break:break-all}
.foot{text-align:center;font-family:var(--sans);font-size:9.5px;letter-spacing:.2em;color:var(--sub);padding:36px 0 0;border-top:1px solid var(--line);margin-top:32px}
.foot p{margin:6px 0}
@media(min-width:720px){.wrap{max-width:860px}.row{gap:16px}.ds{font-size:13.5px}}
@media(prefers-color-scheme:dark){
:root{--paper:#1c1f1d;--ink:#d9ddd7;--sub:#8b928b;--line:#333a35;--seal:#8fb3a3;--soft:#242924}
body{-webkit-font-smoothing:antialiased}
.t a{color:#e6eae4}.ds{color:#c8cec6}.st{color:#e08a5c}
}
@media print{body{background:#fff;color:#000}.row{break-inside:avoid}}
"""

def render(o, items, history):
    d = o.get("date") or o.get("day") or o.get("fetched_date") or ""
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
        for k in ("fetched_at", "updated_at", "timestamp", "ts"):
            v = str(o.get(k) or "")
            m = re.search(r"(\d{4})-(\d{2})-(\d{2})", v)
            if m:
                d = m.group(0); break
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
        d = datetime.datetime.now().strftime("%Y-%m-%d")
    try:
        dt = datetime.datetime.strptime(d, "%Y-%m-%d")
        wk = "一二三四五六日"[dt.weekday()]
        cn = f"{dt.year} 年 {dt.month} 月 {dt.day} 日 · 星期{wk}"
    except Exception:
        cn = d
    src = html.escape(o.get("source") or "https://github.com/trending?since=daily", quote=True)
    n = len(items)
    hist = ""
    if history:
        links = "".join(
            f'<a href="archive/{h["date"]}.html">{h["date"]} · {h.get("count","?")} 条</a>'
            for h in history[:30] if h.get("date"))
        if links:
            hist = f'      <div class="others"><h3>往期日榜 · ARCHIVE</h3>{links}</div>\n'
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>朝进·日报 {d} · GitHub 官方日榜</title>
<meta name="description" content="GitHub 官方当日开源日榜 Top{n}，每日 09:05 自动采集发布。">
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
  <header class="masthead">
    <div class="kicker">DAWNWARD · DAILY BRIEF</div>
    <h1>朝进</h1>
    <div class="en-title">DAWNWARD</div>
    <div class="sub-cn">{cn}</div>
    <hr class="rule">
    <div class="meta"><span>刊号 <b>{d.replace('-','')}</b></span><span>数据源 <b>GitHub 官方当日日榜</b></span><span>条目 <b>{n} 条</b></span></div>
  </header>

  <section>
    <div class="shead"><h2>GitHub 日榜</h2><span class="en">TRENDING · TODAY</span></div>
    <ol>
{rows(items)}
    </ol>
    <p class="note">本栏只收录 GitHub 官方当日日榜（since=daily）实抓条目，按官方页面顺序呈现；不使用归档、快照、代理榜或第三方榜单替代。今日官方页返回 {o.get('source_count', n)} 条，取前 {n} 条。数据抓取时间以仓库提交记录为准。</p>
  </section>
{hist}  <div class="foot">
    <p>朝进 · 日报　DAWNWARD DAILY</p>
    <p>源 <a href="{src}" target="_blank" rel="noopener">github.com/trending?since=daily</a>　·　由 GitHub Actions 每日 09:05（北京时间）自动发布</p>
  </div>
</div>
</body>
</html>
"""

def main():
    got = load()
    if not got:
        print("FATAL: 无 trending.json，拒绝发布空页"); return 2
    o, items = got
    if len(items) < 10:
        print(f"FATAL: 仅 {len(items)} 条，不足 10 条，拒绝发布"); return 3
    hist = []
    hp = DATA / "history.json"
    if hp.exists():
        try:
            hist = json.loads(hp.read_text(encoding="utf-8")) or []
        except Exception:
            hist = []
    (ROOT / "index.html").write_text(render(o, items, hist), encoding="utf-8")

    # 归档单日页（薄封装，数据仍以 JSON 为准）
    ad = ROOT / "archive"
    ad.mkdir(exist_ok=True)
    d = o.get("date")
    if d and re.match(r"^\d{4}-\d{2}-\d{2}$", d):
        one = dict(o)
        (ad / f"{d}.html").write_text(render(one, items, []), encoding="utf-8")
    print(f"OK index.html {len(items)} 条 | date={d} | archive={len(hist)} 期")
    return 0

if __name__ == "__main__":
    sys.exit(main())
