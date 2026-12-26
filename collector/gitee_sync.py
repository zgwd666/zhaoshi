#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gitee_sync — 把 zhaoshi 仓库里的《朝进》日报页面同步到 Gitee，并触发 Pages 更新。

设计要点
- 零第三方依赖：只用标准库 + git CLI（GitHub Actions 的 ubuntu 镜像自带），不装任何包
- 数据只认本地已归档的官方日榜文件，绝不联网抓任何替代源
- 同步内容：index.html / history.html / data/*.json / archive/*.html
- 推送成功后自动调 Gitee Pages 重建接口（免费版不会自动更新，必须显式触发）

用法
  python3 gitee_sync.py                 # 走环境变量 GITEE_TOKEN / GITEE_REPO
  python3 gitee_sync.py --dry-run       # 只准备、不推送，检查路径对不对
  python3 gitee_sync.py --no-pages       # 只推代码，不触发 Pages 重建

需要的 GitHub Actions Secrets / 环境变量
  GITEE_TOKEN   必填，Gitee 私人令牌，勾选 projects + pages 权限
  GITEE_REPO    必填，形如 你的用户名/zhaoshi
  GITEE_BRANCH  选填，默认 master（Gitee 默认分支名）
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

# ---- 同步白名单：只搬这些，不把整个仓库（含 .git、工作流）推过去 ----
FILES = ["index.html", "history.html", "data/trending.json", "data/history.json"]
DIRS = ["archive"]
BRANCH = os.environ.get("GITEE_BRANCH", "master")
API = "https://gitee.com/api/v5"


def log(msg: str) -> None:
    print(f"[gitee-sync] {msg}", flush=True)


def fail(msg: str, code: int = 1) -> None:
    print(f"[gitee-sync][FAIL] {msg}", flush=True)
    sys.exit(code)


def run(cmd: list[str], cwd: str | None = None, timeout: int = 180) -> tuple[int, str]:
    """执行外部命令，返回 (退出码, 合并输出)。不抛异常，便于统一判错。"""
    try:
        p = subprocess.run(cmd, cwd=cwd, timeout=timeout,
                           capture_output=True, text=True)
        return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, "超时"
    except FileNotFoundError:
        return 127, f"命令不存在: {cmd[0]}"


def collect(src: str, dst: str) -> int:
    """按白名单拷贝文件，返回实际拷贝的文件数。缺失的文件跳过而不报错。"""
    n = 0
    for rel in FILES:
        s, d = os.path.join(src, rel), os.path.join(dst, rel)
        if os.path.isfile(s):
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy2(s, d)
            n += 1
        else:
            log(f"跳过（不存在）: {rel}")
    for rel in DIRS:
        sd = os.path.join(src, rel)
        if os.path.isdir(sd):
            shutil.copytree(sd, os.path.join(dst, rel), dirs_exist_ok=True)
            n += sum(len(f) for _, _, f in os.walk(sd))
    return n


def http_json(url: str, method: str = "GET", data: dict | None = None,
              timeout: int = 30) -> tuple[int, object]:
    """极简 HTTP 客户端，避免引入 requests。返回 (状态码, 解析后的 JSON 或原文)。"""
    body = urllib.parse.urlencode(data or {}).encode() if data else None
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Accept", "application/json")
    if body:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "ignore")
            try:
                return r.status, json.loads(raw)
            except json.JSONDecodeError:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "ignore")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def trigger_pages(owner_repo: str, token: str) -> bool:
    """调 Gitee Pages 重建接口。免费版不自动更新，必须显式触发。"""
    owner, repo = owner_repo.split("/", 1)
    url = f"{API}/repos/{owner}/{repo}/pages"
    code, resp = http_json(f"{url}/builds", method="POST",
                           data={"access_token": token, "branch": BRANCH})
    if code in (200, 201):
        log(f"Pages 重建已触发（HTTP {code}）")
        return True
    # 有些账号/仓库只能走 PUT 更新部署分支
    code2, resp2 = http_json(url, method="PUT", data={"access_token": token,
                                                      "branch": BRANCH})
    if code2 in (200, 201):
        log(f"Pages 部署分支已更新（HTTP {code2}）")
        return True
    detail = ""
    for r in (resp, resp2):
        if isinstance(r, dict):
            detail = r.get("message", "")
            if detail:
                break
    log(f"Pages 重建未成功（{code}/{code2}）：{detail or '无明细'}")
    log("常见原因：未实名认证 / 未开通 Pages / 免费版需手动点更新 / 令牌缺 pages 权限")
    return False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.getcwd(), help="zhaoshi 仓库本地路径")
    ap.add_argument("--dry-run", action="store_true", help="只准备不推送")
    ap.add_argument("--no-pages", action="store_true", help="不触发 Pages 重建")
    a = ap.parse_args()

    token = os.environ.get("GITEE_TOKEN", "").strip()
    repo = os.environ.get("GITEE_REPO", "").strip()
    if not a.dry_run and (not token or not repo or "/" not in repo):
        fail("缺少 GITEE_TOKEN 或 GITEE_REPO（格式：用户名/仓库名）")

    src = os.path.abspath(a.src)
    if not os.path.isfile(os.path.join(src, "index.html")):
        fail(f"{src} 下没找到 index.html，--src 指错了？")

    tmp = tempfile.mkdtemp(prefix="gitee-sync-")
    log(f"工作目录 {tmp}")
    n = collect(src, tmp)
    log(f"已收集 {n} 项同步内容")

    # 校验一下榜单不是空的——空榜宁可不推，也不能污染 Gitee 那头
    tj = os.path.join(tmp, "data", "trending.json")
    if os.path.isfile(tj):
        try:
            d = json.load(open(tj, encoding="utf-8"))
            items = d.get("items") or d.get("repos") or []
            if isinstance(items, list) and len(items) < 10:
                fail(f"官方日榜只有 {len(items)} 条，不足 10 条，按硬门槛不推送")
            log(f"榜单数 {len(items)} 条，通过校验")
        except json.JSONDecodeError:
            fail("trending.json 解析失败，不推送")
    else:
        log("警告：没找到 data/trending.json，仍继续推送页面")

    if a.dry_run:
        log("dry-run 结束，未推送。将同步：")
        for root, _, files in os.walk(tmp):
            for f in files:
                log("  " + os.path.relpath(os.path.join(root, f), tmp))
        shutil.rmtree(tmp, ignore_errors=True)
        return

    remote = f"https://oauth2:{token}@gitee.com/{repo}.git"
    cmds = [
        ["git", "init", "-q"],
        ["git", "config", "user.name", "chaobao-bot"],
        ["git", "config", "user.email", "chaobao-bot@users.noreply.github.com"],
        ["git", "checkout", "-qB", BRANCH],
        ["git", "add", "-A"],
        ["git", "commit", "-q", "-m",
         f"docs: 朝进日报同步 {time.strftime('%Y-%m-%d %H:%M')}（官方日榜）"],
        ["git", "remote", "add", "origin", remote],
        ["git", "push", "-q", "-u", "origin", BRANCH, "--force"],
    ]
    for c in cmds:
        code, out = run(c, cwd=tmp)
        if c[1] == "commit" and code != 0 and "nothing to commit" in out:
            log("内容无变化，跳过推送")
            break
        if c[0] == "git" and c[1] == "push" and code != 0:
            safe = out.replace(token, "***")
            fail(f"推送失败：{safe}")
        if code != 0:
            fail(f"步骤 {c[1]} 失败：{out}")
    log(f"已推送到 Gitee：{repo}（{BRANCH}）")

    if not a.no_pages:
        trigger_pages(repo, token)

    shutil.rmtree(tmp, ignore_errors=True)
    log("完成")


if __name__ == "__main__":
    main()
