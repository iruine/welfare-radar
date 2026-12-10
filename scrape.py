#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
welfare-radar 爬虫：聚合 AI 公益中转站/免费模型信息，每小时生成手机可看的 HTML。
数据源（全部公开，失败自动跳过，互不阻塞）：
  1. free-pool-radar  API   https://free-pool-radar.vercel.app/api/live
  2. ai-welfare-hub  README https://raw.githubusercontent.com/wynx1123/ai-welfare-hub/main/README.md
  3. free-ai-models  JSON   https://raw.githubusercontent.com/ClawLabsAI/free-ai-models/main/data/models.json
输出：
  docs/index.html   手机可看主页（GitHub Pages）
  docs/README.md    同内容 markdown
  history/YYYYmmdd-HHMM.json  每次快照（可看站点存活史）
"""

import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone, timedelta

UA = {"User-Agent": "welfare-radar/1.0 (+https://github.com/iruine/welfare-radar)"}
TIMEOUT = 20
HERE = os.path.dirname(os.path.abspath(__file__))
CST = timezone(timedelta(hours=8))


def fetch(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def safe_fetch(label, url):
    """单源拉取，失败返回 None，不阻塞整体。"""
    try:
        raw = fetch(url)
        print("[ok] %s %d bytes" % (label, len(raw)))
        return raw
    except Exception as e:
        print("[skip] %s failed: %s" % (label, str(e)[:120]))
        return None


# ---------------------------------------------------------------- 数据源解析

def parse_free_pool_radar(raw):
    """free-pool-radar API：结构未知时宽容解析，尝试 dict/list。"""
    sites = []
    if not raw:
        return sites
    try:
        j = json.loads(raw)
    except Exception:
        return sites
    items = j if isinstance(j, list) else j.get("data") or j.get("sites") or j.get("items") or []
    if not isinstance(items, list):
        return sites
    for it in items:
        if not isinstance(it, dict):
            continue
        url = str(it.get("url") or it.get("homepage") or it.get("link") or "")
        if not url:
            continue
        sites.append({
            "name": str(it.get("name") or it.get("title") or url),
            "url": url,
            "status": "online" if it.get("status") in (None, "", "online", "up", "alive", "ok") else "offline",
            "grant": str(it.get("grant") or it.get("welcome_bonus") or ""),
            "checkin": str(it.get("checkin") or ""),
            "protocols": str(it.get("protocol") or it.get("protocols") or ""),
            "source": "free-pool-radar",
        })
    return sites


def parse_ai_welfare_hub(raw):
    """ai-welfare-hub README 表格行：| name(url) | status | grant | checkin | protocol |"""
    sites = []
    if not raw:
        return sites
    text = raw.decode("utf-8", "replace")
    for line in text.splitlines():
        if "|" not in line or "http" not in line:
            continue
        m = re.search(r"\[([^\]]+)\]\(((?:https?://)[^)\s]+)\)", line)
        if not m:
            continue
        name, url = m.group(1), m.group(2)
        cells = [c.strip() for c in line.split("|")]
        # 去 name 单元格：表格第一格是 name(url)，其余才是数据
        joined = " | ".join(cells)
        status = "online"
        if "🔴" in joined or "offline" in joined.lower() or "died" in joined.lower():
            status = "offline"
        if "🟡" in joined or "unstable" in joined.lower():
            status = "unstable"
        grant = next((c for c in cells[1:] if re.search(r"赠送|\$|积分|credit|硬币|银狮", c, re.I)), "")
        checkin = next((c for c in cells[1:] if re.search(r"签到|checkin", c, re.I)), "")
        protos = next((c for c in cells[1:] if re.search(r"anthropic|openai|protocol", c, re.I)), "")
        sites.append({
            "name": name, "url": url, "status": status,
            "grant": grant, "checkin": checkin,
            "protocols": protos, "source": "ai-welfare-hub",
        })
    return sites


def parse_free_ai_models(raw):
    """free-ai-models：官方免费层模型清单（Gemini 等官方源）。"""
    if not raw:
        return []
    try:
        j = json.loads(raw)
    except Exception:
        return []
    models = j.get("models") if isinstance(j, dict) else []
    if not isinstance(models, list):
        return []
    out = []
    for m in models:
        if not isinstance(m, dict):
            continue
        out.append({
            "name": str(m.get("name") or m.get("model") or "?"),
            "provider": str(m.get("provider") or ""),
            "limit": str(m.get("free_tier") or m.get("rate_limit") or m.get("limit") or ""),
            "url": str(m.get("url") or m.get("docs") or ""),
            "source": "free-ai-models",
        })
    return out


# ---------------------------------------------------------------- 归一化合并

def merge_sites(all_sites):
    """按域名去重：后源不覆盖前源已有字段；同域多源时状态取最乐观。"""
    merged = {}
    for s in all_sites:
        m = re.match(r"https?://([^/]+)", s["url"])
        dom = m.group(1).lower() if m else s["url"].lower()
        if dom in merged:
            prev = merged[dom]
            order = {"offline": 0, "unstable": 1, "online": 2}
            if order.get(s["status"], 1) > order.get(prev["status"], 1):
                prev["status"] = s["status"]
            for k in ("grant", "checkin", "protocols"):
                if not prev.get(k) and s.get(k):
                    prev[k] = s[k]
            prev["sources"] = prev.get("sources", [prev["source"]]) + [s["source"]]
        else:
            s["sources"] = [s["source"]]
            merged[dom] = s
    return sorted(merged.values(), key=lambda x: (x["status"] != "online", x["name"].lower()))


def guess_protocol(s):
    """给没有协议标注的站猜类型：按 URL/名称关键词。"""
    blob = (s.get("url", "") + " " + s.get("protocols", "") + " " + s.get("name", "")).lower()
    if "anthropic" in blob:
        return "claude"
    if "gemini" in blob or "google" in blob:
        return "gemini"
    if "claude" in blob or "opus" in blob or "sonnet" in blob:
        return "claude"
    return "openai"  # 默认 openai 兼容


def clean_url(u):
    return re.sub(r"[?&](aff|ref|code|invite|utm_source|utm_medium|utm_campaign)=[A-Za-z0-9_%\-]+", "", u).rstrip("?&")


# ---------------------------------------------------------------- HTML 生成

STATUS_ICON = {"online": "🟢", "offline": "🔴", "unstable": "🟡"}
STATUS_TEXT = {"online": "在线", "offline": "离线", "unstable": "不稳"}
GROUP_LABEL = {"claude": "Claude（anthropic）", "gemini": "Gemini", "openai": "GPT/OpenAI 兼容", "other": "其它"}


def render_html(sites, models, updated):
    groups = {"claude": [], "gemini": [], "openai": [], "other": []}
    for s in sites:
        g = guess_protocol(s)
        if g not in groups:
            g = "other"
        groups[g].append(s)
    for g in groups:
        groups[g] = sorted(groups[g], key=lambda x: (x["status"] != "online", x["name"].lower()))

    parts = []
    parts.append("""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI 公益中转站雷达</title>
<style>
body{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;margin:0;padding:12px;background:#0f1115;color:#e6e6e6}
h1{font-size:20px;margin:6px 0 2px}
.sub{color:#888;font-size:12px;margin-bottom:12px}
h2{font-size:15px;margin:18px 0 8px;padding:4px 8px;background:#1a1e27;border-radius:6px}
table{width:100%;border-collapse:collapse;font-size:13px}
td{padding:6px 8px;border-bottom:1px solid #22262f;vertical-align:top;word-break:break-all}
td a{color:#4da3ff;text-decoration:none}
.st{white-space:nowrap;font-weight:bold}
.st-online{color:#4ade80}.st-offline{color:#f87171;text-decoration:line-through}.st-unstable{color:#facc15}
.tag{display:inline-block;font-size:11px;padding:1px 6px;border-radius:9px;margin-right:4px;background:#232936;color:#9aa4b5}
.src{color:#5c6678;font-size:11px}
.sum{background:#1a1e27;border-radius:8px;padding:8px 12px;font-size:13px;margin:10px 0}
</style>
</head>
<body>
<h1>📡 AI 公益中转站雷达</h1>
<div class="sub">每小时自动更新 · 数据来自公开聚合库 · 状态=探测时快照，不代表可用</div>""")
    n_on = len([s for s in sites if s["status"] == "online"])
    parts.append('<div class="sum">共 %d 站 · 🟢 在线 %d · 🔴 离线 %d · 最近更新 %s（北京时间）</div>'
                 % (len(sites), n_on, len(sites) - n_on, updated))
    for g, label in GROUP_LABEL.items():
        rows = groups[g]
        if not rows:
            continue
        parts.append('<h2>%s · %d</h2>' % (label, len(rows)))
        parts.append('<table>')
        for s in rows:
            icon = STATUS_ICON.get(s["status"], "⚪")
            st = STATUS_TEXT.get(s["status"], "未知")
            stcls = "st st-%s" % s["status"]
            u = clean_url(s["url"])
            srcs = " ".join('<span class="src">%s</span>' % x for x in dict.fromkeys(s["sources"]))
            grant = ("<br><span class='tag'>🎁 %s</span>" % s["grant"]) if s.get("grant") else ""
            chk = ("<span class='tag'>📅 %s</span>" % s["checkin"]) if s.get("checkin") else ""
            prot = ("<span class='tag'>%s</span>" % s["protocols"]) if s.get("protocols") else ""
            parts.append('<tr><td><b>%s</b> <span class="%s">%s %s</span><br>'
                         '<a href="%s">%s</a>%s%s%s %s</td></tr>'
                         % (s["name"], stcls, icon, st, u, u, grant, chk, prot, srcs))
        parts.append('</table>')

    if models:
        parts.append('<h2>官方免费模型（free-ai-models）· %d</h2>' % len(models))
        parts.append('<table>')
        for m in models[:40]:
            parts.append('<tr><td><b>%s</b> <span class="tag">%s</span><br>%s</td></tr>'
                         % (m["name"], m.get("provider", ""), m.get("limit", "")))
        parts.append('</table>')
    parts.append('<div class="sub" style="margin-top:16px">来源：free-pool-radar / ai-welfare-hub / free-ai-models · 本项目 <a href="https://github.com/iruine/welfare-radar">github.com/iruine/welfare-radar</a></div>')
    parts.append('</body></html>')
    return "\n".join(parts)


def render_md(sites, updated):
    out = ["# 📡 AI 公益中转站雷达", "",
           "> 每小时自动更新 · 最近更新 %s（北京时间）" % updated, ""]
    for g, label in GROUP_LABEL.items():
        rows = [s for s in sites if guess_protocol(s) == g]
        if not rows:
            continue
        out.append("## %s" % label)
        out.append("")
        for s in rows:
            st = STATUS_ICON.get(s["status"], "⚪")
            out.append("- %s **%s** %s" % (st, s["name"], s["url"]))
            extra = []
            if s.get("grant"):
                extra.append("赠送 " + s["grant"])
            if s.get("checkin"):
                extra.append("签到 " + s["checkin"])
            if s.get("protocols"):
                extra.append(s["protocols"])
            if extra:
                out.append("  - " + " · ".join(extra))
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------- 主流程

def main():
    all_sites = []
    # 1. free-pool-radar
    raw = safe_fetch("free-pool-radar", "https://free-pool-radar.vercel.app/api/live")
    all_sites += parse_free_pool_radar(raw)
    # 2. ai-welfare-hub
    raw = safe_fetch("ai-welfare-hub", "https://raw.githubusercontent.com/wynx1123/ai-welfare-hub/main/README.md")
    all_sites += parse_ai_welfare_hub(raw)
    # 3. free-ai-models
    raw = safe_fetch("free-ai-models", "https://raw.githubusercontent.com/ClawLabsAI/free-ai-models/main/data/models.json")
    models = parse_free_ai_models(raw)

    sites = merge_sites(all_sites)
    now = datetime.now(CST)
    updated = now.strftime("%Y-%m-%d %H:%M")

    docs = os.path.join(HERE, "docs")
    hist = os.path.join(HERE, "history")
    os.makedirs(docs, exist_ok=True)
    os.makedirs(hist, exist_ok=True)

    with open(os.path.join(docs, "index.html"), "w", encoding="utf-8") as f:
        f.write(render_html(sites, models, updated))
    with open(os.path.join(docs, "README.md"), "w", encoding="utf-8") as f:
        f.write(render_md(sites, updated))

    snap = os.path.join(hist, now.strftime("%Y%m%d-%H%M") + ".json")
    with open(snap, "w", encoding="utf-8") as f:
        json.dump({"updated": updated, "sites": sites, "models": models[:40]}, f, ensure_ascii=False, indent=1)

    print("sites=%d online=%d models=%d" % (
        len(sites), len([s for s in sites if s["status"] == "online"]), len(models)))
    print("written: docs/index.html, docs/README.md, %s" % os.path.basename(snap))


if __name__ == "__main__":
    main()
