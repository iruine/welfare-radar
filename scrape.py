#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
welfare-radar 爬虫：聚合 AI 公益中转站 + 免费模型池，每小时生成手机可看 HTML。

数据源（全部公开，失败自动跳过互不阻塞）：
  1. free-pool-radar  API   https://free-pool-radar.vercel.app/api/live   模型池 350+ 条
  2. ai-welfare-hub  README https://raw.githubusercontent.com/wynx1123/ai-welfare-hub/main/README.md  公益中转站
  3. free-ai-models  JSON   https://raw.githubusercontent.com/ClawLabsAI/free-ai-models/main/data/models.json  官方免费层

展示策略（手机可读优先）：
  - 模型池只展示关心系列：claude / openai / gemini / kimi，其余折叠（deepseek 归其它）
  - 站点按注册域去重（www/端口/m. 前缀归一）
  - 同 provider+model 去重，状态取最乐观

输出：
  docs/index.html   手机可看主页（GitHub Pages）
  docs/README.md    同内容 markdown
  history/YYYYmmdd-HHMM.json  每次快照
"""

import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone, timedelta

UA = {"User-Agent": "welfare-radar/2.1 (+https://github.com/iruine/welfare-radar)"}
TIMEOUT = 25
HERE = os.path.dirname(os.path.abspath(__file__))
CST = timezone(timedelta(hours=8))

# 关心的模型系列（大小写不敏感，匹配模型名/provider 名）
# deepseek 也滤掉：到处都是，不值得占位
CARE_FAMILIES = ["claude", "gpt", "openai", "gemini", "kimi"]


def fetch(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def safe_fetch(label, url):
    try:
        raw = fetch(url)
        print("[ok] %s %d bytes" % (label, len(raw)))
        return raw
    except Exception as e:
        print("[skip] %s failed: %s" % (label, str(e)[:120]))
        return None


# ================================================================ 数据源 1: free-pool-radar 模型池
def parse_free_pool_radar(raw):
    """350+ 条免费模型/额度池。"""
    if not raw:
        return []
    try:
        j = json.loads(raw)
    except Exception:
        return []
    items = j.get("data") if isinstance(j, dict) else []
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        comp = it.get("compatibility") or {}
        protos = []
        if comp.get("openai"):
            protos.append("openai")
        if comp.get("anthropic"):
            protos.append("anthropic")
        status = "online" if it.get("status") in ("live", "online", "up") else "offline"
        lim = it.get("limits") or {}
        limit_desc = []
        for k, v in lim.items():
            if v is not None and k in ("rpm", "rpd", "tpm", "tpd", "monthlyLimit", "dailyLimit"):
                limit_desc.append("%s=%s" % (k, v))
        out.append({
            "provider": str(it.get("provider") or it.get("providerSlug") or "?"),
            "model": str(it.get("model") or it.get("modelId") or ""),
            "url": str(it.get("providerUrl") or ""),
            "status": status,
            "offer": str(it.get("offerType") or ""),
            "keyless": bool(it.get("keyless")),
            "api_key": bool(it.get("apiKeyRequired")),
            "card": bool(it.get("cardRequired")),
            "limits": "; ".join(limit_desc),
            "protocols": " / ".join(protos),
            "verified": str(it.get("lastVerifiedDisplay") or ""),
            "source": "free-pool-radar",
        })
    return out


# ================================================================ 数据源 2: ai-welfare-hub 公益中转站
def parse_ai_welfare_hub(raw):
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


# ================================================================ 数据源 3: free-ai-models 官方免费层
def parse_free_ai_models(raw):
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


# ================================================================ 去重与分类
def norm_domain(u):
    """规范化域名：去协议/路径/端口/www/m.，得唯一注册域键。"""
    if not u:
        return ""
    u = u.strip().lower()
    u = re.sub(r"^https?://", "", u)
    u = u.split("/")[0].split("?")[0].split("#")[0]
    if ":" in u and u.rsplit(":", 1)[1].isdigit():
        port = u.rsplit(":", 1)[1]
        if port in ("80", "443"):
            u = u.rsplit(":", 1)[0]
    u = re.sub(r"^www\.|^ww\.|^m\.", "", u)
    return u


def merge_sites(all_sites):
    """按注册域去重（中转站类）：www/端口/路径差异合并；同域多源状态取最乐观。"""
    merged = {}
    for s in all_sites:
        dom = norm_domain(s["url"])
        if not dom:
            continue
        if dom in merged:
            prev = merged[dom]
            order = {"offline": 0, "unstable": 1, "online": 2}
            if order.get(s["status"], 1) > order.get(prev["status"], 1):
                prev["status"] = s["status"]
            for k in ("grant", "checkin", "protocols"):
                if not prev.get(k) and s.get(k):
                    prev[k] = s[k]
            # 名称：优先保留非镜像名
            prev_name = prev.get("name", "")
            s_name = s.get("name", "")
            if not prev_name:
                prev["name"] = s_name
            elif ("镜像" in prev_name or "mirror" in prev_name.lower()) and "镜像" not in s_name and "mirror" not in s_name.lower() and s_name:
                prev["name"] = s_name
            prev["sources"] = list(dict.fromkeys(prev.get("sources", [prev["source"]]) + [s["source"]]))
        else:
            s["sources"] = [s["source"]]
            merged[dom] = s
    return sorted(merged.values(), key=lambda x: (x["status"] != "online", x["name"].lower()))


def norm_model_key(m):
    """模型去重键：provider+model 归一化。"""
    prov = str(m.get("provider", "")).strip().lower()
    model = str(m.get("model", "")).strip().lower()
    model = re.sub(r"\s+", "", model)
    return (prov, model)


def dedup_pool(pool):
    """模型池去重：同 provider+同 model 只留一条（状态最乐观、信息最全）。"""
    best = {}
    for m in pool:
        key = norm_model_key(m)
        if not key[0] and not key[1]:
            continue
        if key in best:
            prev = best[key]
            order = {"offline": 0, "unstable": 1, "online": 2}
            if order.get(m["status"], 1) > order.get(prev["status"], 1):
                prev["status"] = m["status"]
            for k in ("limits", "offer", "protocols", "url", "verified"):
                if not prev.get(k) and m.get(k):
                    prev[k] = m[k]
        else:
            best[key] = m
    return sorted(best.values(), key=lambda x: (x["status"] != "online", x["provider"].lower()))


def family_of(model, provider, protocols):
    """判定模型归属系列：claude/openai/gemini/kimi/其它（deepseek 也归其它，不值得占位）。"""
    blob = ("%s %s %s" % (model, provider, protocols)).lower()
    if "claude" in blob or "anthropic" in protocols.lower():
        return "claude"
    if "gemini" in blob or "google" in blob:
        return "gemini"
    if "kimi" in blob or "moonshot" in blob:
        return "kimi"
    if "gpt" in blob or "openai" in blob or "openai" in protocols.lower():
        return "openai"
    return "other"  # deepseek 及一切其它


def clean_url(u):
    return re.sub(r"[?&](aff|ref|code|invite|utm_source|utm_medium|utm_campaign|utm_content)=[A-Za-z0-9_%\-]+", "", u).rstrip("?&")


# ================================================================ HTML 生成
STATUS_ICON = {"online": "🟢", "offline": "🔴", "unstable": "🟡"}
STATUS_TEXT = {"online": "在线", "offline": "离线", "unstable": "不稳"}
FAMILY_LABEL = {"claude": "Claude", "openai": "GPT/OpenAI", "gemini": "Gemini", "kimi": "Kimi", "other": "其它"}


def render_html(sites, pool, models, updated):
    # 模型池按关心系列分组
    fam_groups = {f: [] for f in FAMILY_LABEL}
    for m in pool:
        f = family_of(m["model"], m["provider"], m["protocols"])
        fam_groups.setdefault(f, []).append(m)

    # 站点按协议分组
    site_groups = {f: [] for f in FAMILY_LABEL}
    for s in sites:
        blob = (s.get("protocols", "") + " " + s.get("name", "") + " " + s.get("url", "")).lower()
        if "anthropic" in blob or "claude" in blob:
            site_groups["claude"].append(s)
        elif "gemini" in blob or "google" in blob:
            site_groups["gemini"].append(s)
        elif "kimi" in blob or "moonshot" in blob:
            site_groups["kimi"].append(s)
        else:
            site_groups["openai"].append(s)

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
details{margin:4px 0}
summary{cursor:pointer;font-weight:bold;color:#4da3ff}
</style>
</head>
<body>
<h1>📡 AI 公益中转站雷达</h1>
<div class="sub">每小时自动更新 · 数据来自公开聚合源 · 状态=探测时快照</div>""")

    n_on = len([s for s in sites if s["status"] == "online"])
    pool_on = len([m for m in pool if m["status"] == "online"])
    parts.append('<div class="sum">公益站 %d（🟢%d）· 免费模型 %d（🟢%d）· 更新 %s</div>'
                 % (len(sites), n_on, len(pool), pool_on, updated))

    # 1. 公益中转站（按系列）
    for f, label in FAMILY_LABEL.items():
        rows = site_groups.get(f, [])
        if not rows:
            continue
        rows.sort(key=lambda x: (x["status"] != "online", x["name"].lower()))
        parts.append('<h2>🏪 %s 站 · %d</h2>' % (label, len(rows)))
        parts.append('<table>')
        for s in rows:
            icon = STATUS_ICON.get(s["status"], "⚪")
            st = STATUS_TEXT.get(s["status"], "未知")
            stcls = "st st-%s" % s["status"]
            u = clean_url(s["url"])
            srcs = " ".join('<span class="src">%s</span>' % x for x in s.get("sources", []))
            grant = ("<br><span class='tag'>🎁 %s</span>" % s["grant"]) if s.get("grant") else ""
            chk = ("<span class='tag'>📅 %s</span>" % s["checkin"]) if s.get("checkin") else ""
            prot = ("<span class='tag'>%s</span>" % s["protocols"]) if s.get("protocols") else ""
            parts.append('<tr><td><b>%s</b> <span class="%s">%s %s</span><br>'
                         '<a href="%s">%s</a>%s%s%s %s</td></tr>'
                         % (s["name"], stcls, icon, st, u, u, grant, chk, prot, srcs))
        parts.append('</table>')

    # 2. 免费模型池（五系优先，其它折叠）
    parts.append('<h2>🎛 免费模型池 · %d 条 · 免Key %d · Claude兼容 %d</h2>'
                 % (len(pool),
                    sum(1 for m in pool if m.get("keyless")),
                    sum(1 for m in pool if "anthropic" in m.get("protocols", ""))))
    for f, label in FAMILY_LABEL.items():
        if f == "other":
            continue
        rows = fam_groups.get(f, [])
        if not rows:
            continue
        rows.sort(key=lambda x: (x["status"] != "online", x.get("keyless", False), x["model"].lower()))
        parts.append('<details%s><summary>%s 系列模型（%d）</summary><table>'
                     % (" open" if f in ("claude", "openai") else "", label, len(rows)))
        for m in rows:
            icon = STATUS_ICON.get(m["status"], "⚪")
            keyless = "🔑免Key " if m.get("keyless") else ""
            card = "💳要卡 " if m.get("card") else ""
            lim = ("<span class='tag'>%s</span>" % m["limits"]) if m.get("limits") else ""
            url = m.get("url") or ""
            parts.append('<tr><td>%s <b>%s</b> <span class="tag">%s</span> <span class="tag">%s</span>%s%s%s'
                         % (icon, m["model"], m["provider"], m["offer"], keyless, card, lim))
            if url:
                parts.append('<br><a href="%s">%s</a>' % (clean_url(url), clean_url(url)))
            parts.append('</td></tr>')
        parts.append('</table></details>')
    other_rows = fam_groups.get("other", [])
    if other_rows:
        parts.append('<details><summary>⚪ 其它系列模型（%d · 点击展开）</summary><table>' % len(other_rows))
        for m in other_rows:
            icon = STATUS_ICON.get(m["status"], "⚪")
            keyless = "🔑免Key " if m.get("keyless") else ""
            lim = ("<span class='tag'>%s</span>" % m["limits"]) if m.get("limits") else ""
            url = m.get("url") or ""
            parts.append('<tr><td>%s <b>%s</b> <span class="tag">%s</span> <span class="tag">%s</span>%s%s'
                         % (icon, m["model"], m["provider"], m["offer"], keyless, lim))
            if url:
                parts.append('<br><a href="%s">%s</a>' % (clean_url(url), clean_url(url)))
            parts.append('</td></tr>')
        parts.append('</table></details>')

    # 3. 官方免费模型
    if models:
        parts.append('<h2>🏛 官方免费模型（free-ai-models）· %d</h2>' % len(models))
        parts.append('<table>')
        for m in models[:40]:
            parts.append('<tr><td><b>%s</b> <span class="tag">%s</span><br>%s</td></tr>'
                         % (m["name"], m.get("provider", ""), m.get("limit", "")))
        parts.append('</table>')

    parts.append('<div class="sub" style="margin-top:16px">来源：free-pool-radar / ai-welfare-hub / free-ai-models · '
                 '<a href="https://github.com/iruine/welfare-radar">github.com/iruine/welfare-radar</a></div>')
    parts.append('</body></html>')
    return "\n".join(parts)


def render_md(sites, pool, updated):
    out = ["# 📡 AI 公益中转站雷达", "",
           "> 每小时自动更新 · 最近更新 %s（北京时间）" % updated, ""]
    out.append("## 免费模型池（%d 条）" % len(pool))
    for m in pool:
        if family_of(m["model"], m["provider"], m["protocols"]) == "other":
            continue
        st = STATUS_ICON.get(m["status"], "⚪")
        keyless = " 免Key" if m.get("keyless") else ""
        out.append("- %s **%s** %s%s %s" % (st, m["model"], m["offer"], keyless, m.get("url", "")))
    out.append("")
    out.append("## 公益中转站")
    site_groups = {f: [] for f in FAMILY_LABEL}
    for s in sites:
        blob = (s.get("protocols", "") + " " + s.get("name", "") + " " + s.get("url", "")).lower()
        if "anthropic" in blob or "claude" in blob:
            site_groups["claude"].append(s)
        elif "gemini" in blob or "google" in blob:
            site_groups["gemini"].append(s)
        elif "kimi" in blob or "moonshot" in blob:
            site_groups["kimi"].append(s)
        else:
            site_groups["openai"].append(s)
    for g, label in FAMILY_LABEL.items():
        if g == "other":
            continue
        rows = site_groups.get(g, [])
        out.append("### %s" % label)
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


# ================================================================ 主流程
def main():
    all_sites = []
    raw = safe_fetch("free-pool-radar", "https://free-pool-radar.vercel.app/api/live")
    pool = dedup_pool(parse_free_pool_radar(raw))
    raw = safe_fetch("ai-welfare-hub", "https://raw.githubusercontent.com/wynx1123/ai-welfare-hub/main/README.md")
    all_sites += parse_ai_welfare_hub(raw)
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
        f.write(render_html(sites, pool, models, updated))
    with open(os.path.join(docs, "README.md"), "w", encoding="utf-8") as f:
        f.write(render_md(sites, pool, updated))

    snap = os.path.join(hist, now.strftime("%Y%m%d-%H%M") + ".json")
    with open(snap, "w", encoding="utf-8") as f:
        json.dump({"updated": updated, "sites": sites, "pool": pool, "models": models[:40]}, f, ensure_ascii=False, indent=1)

    print("sites=%d online=%d pool=%d pool_online=%d models=%d" % (
        len(sites), len([s for s in sites if s["status"] == "online"]),
        len(pool), len([m for m in pool if m["status"] == "online"]), len(models)))
    print("written: docs/index.html, docs/README.md, %s" % os.path.basename(snap))


if __name__ == "__main__":
    main()
