# -*- coding: utf-8 -*-
"""TAS 版式攻略导出 —— 把最终攻略 md 派生的 tas_trip.json 交给 TAS 渲染器出 HTML。

TAS = tools/travel-agent-skill（travel-agent-skill 的 JSON 配置版网页生成器）。
本脚本只做三件事：补齐默认值（normalize）→ 与最终 md 交叉核对数字（cross-check）
→ 调 TAS 渲染器出 HTML。不做内容创作，正文里的判断仍由 LLM 写。

用法:
  python ".workbuddy/skills/travel-guide/scripts/tas_export.py" \
      --trip "<产物目录>/tas_trip.json" \
      --md   "<产物目录>/<目的地>-<日期段>.md" \
      --out  "<产物目录>/<目的地>-<日期段>-TAS.html"

可选:
  --tas PATH        TAS 渲染器路径（默认 <skill>/tools/travel-agent-skill/scripts/generate_travel_web.py）
  --allow-mismatch  逐日开销与 md 不一致时只告警、不中断（默认中断，退出码 3）
  --no-render       只校验 + 核对，不渲染
  --tol RATIO       逐日核对容差比例，默认 0.05（另有 10 元绝对下限）

退出码: 0 成功 / 2 结构校验失败 / 3 与 md 数字不一致 / 4 渲染失败
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from urllib.parse import quote

SKILL_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
# 旧布局：工作区根（scripts -> travel-guide -> skills -> .workbuddy -> workspace）
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))


def _resolve_tas() -> str:
    """TAS 渲染器定位：环境变量 > skill 自带 tools/ > 旧布局工作区 tools/。"""
    env = os.environ.get("TRAVEL_GUIDE_TAS", "").strip()
    cands = ([env] if env else []) + [
        os.path.join(SKILL_DIR, "tools", "travel-agent-skill", "scripts", "generate_travel_web.py"),
        os.path.join(ROOT, "tools", "travel-agent-skill", "scripts", "generate_travel_web.py"),
    ]
    for c in cands:
        if os.path.isfile(c):
            return c
    return cands[0]


DEFAULT_TAS = _resolve_tas()

PLATFORMS = ("12306", "携程", "大众点评", "高德")
STATUSES = ("confirmed", "pending")
PALETTE = ["#FF6B35", "#9B59B6", "#1ABC9C", "#3498DB", "#E74C3C"]


# ---------------------------------------------------------------- normalize
def normalize(data):
    """补默认值，让 LLM 只写有信息量的字段。返回 (data, warnings)。"""
    w = []
    trip = data.setdefault("trip", {})

    if not data.get("team"):
        data["team"] = [{"name": "我"}]
        w.append("team 缺失，已按单人『我』补齐")
    n_team = len(data["team"])

    days = data.get("days") or []
    for i, d in enumerate(days):
        d.setdefault("day", i + 1)
        d.setdefault("theme", "")
        d.setdefault("color", PALETTE[i % len(PALETTE)])
        items = d.get("items") or []
        d["items"] = items
        for it in items:
            it["cost"] = int(round(float(it.get("cost", 0) or 0)))
            it.setdefault("icon", "📍")
            it.setdefault("status", "pending")
            if not it.get("for"):
                it["for"] = list(range(n_team)) if n_team > 1 else []
            it["for"] = [int(x) for x in it["for"] if 0 <= int(x) < n_team]
    data["days"] = days

    for f in data.get("foods") or []:
        if isinstance(f.get("price"), (int, float)):
            f["price"] = str(f["price"]) + "元"
        f.setdefault("keyword", (trip.get("name", "") + " " + f.get("name", "")).strip())
    data["foods"] = data.get("foods") or []

    for b in data.get("budget") or []:
        b["cost"] = int(round(float(b.get("cost", 0) or 0)))
    data["budget"] = data.get("budget") or []

    if not data.get("platforms"):
        kw = quote(trip.get("name", "旅行") + " 美食")
        data["platforms"] = [
            {"name": "12306", "url": "https://www.12306.cn/", "icon": "🚄", "hover_color": "#EE4D2D"},
            {"name": "携程", "url": "https://hotels.ctrip.com/", "icon": "🏨", "hover_color": "#1E90D7"},
            {"name": "大众点评", "url": "https://www.dianping.com/", "icon": "🍜", "hover_color": "#FFC300"},
            {"name": "小红书", "url": "https://www.xiaohongshu.com/search_result?keyword=" + kw,
             "icon": "📕", "hover_color": "#FF2442"},
            {"name": "高德", "url": "https://ditu.amap.com/", "icon": "🗺", "hover_color": "#29A1FF"},
        ]
        w.append("platforms 缺失，已用 12306/携程/点评/小红书/高德 默认五项补齐")

    data["tips"] = [str(t) for t in (data.get("tips") or [])]
    data["checklist"] = [str(c) for c in (data.get("checklist") or [])]

    if not trip.get("days"):
        trip["days"] = len(days)
    if not trip.get("name"):
        w.append("trip.name 为空，标题会很难看")
    if not trip.get("from_to"):
        w.append("trip.from_to 为空，页头『交通』一格会是空")
    return data, w


# ---------------------------------------------------------------- validate
def validate(data):
    e = []
    trip = data.get("trip") or {}

    if not data.get("days"):
        e.append("days 为空：至少要有 1 天")
    if not data.get("foods"):
        e.append("foods 为空：TAS 版式有『必吃美食』整块，至少 3 条")
    if not data.get("budget"):
        e.append("budget 为空：TAS 版式有预算条，至少 2 项")
    if not isinstance(trip.get("budget"), (int, float)):
        e.append("trip.budget 必须是数字（人均预估总花费，整数）")

    days = data.get("days") or []
    if trip.get("days") and trip["days"] != len(days):
        e.append("trip.days=%s 与 days 实际天数 %d 不一致" % (trip["days"], len(days)))

    seen = set()
    for i, d in enumerate(days):
        tag = "days[%d]" % i
        if not isinstance(d.get("day"), int) or d["day"] < 1:
            e.append("%s.day 必须是 ≥1 的整数" % tag)
        elif d["day"] in seen:
            e.append("%s.day=%d 重复" % (tag, d["day"]))
        else:
            seen.add(d["day"])
        if not str(d.get("theme") or "").strip():
            e.append("%s.theme 为空（每日主题，如『南雄银杏 · 坪田古村』）" % tag)
        if not d.get("items"):
            e.append("%s.items 为空（每天至少 3 个行程项）" % tag)
        for j, it in enumerate(d.get("items") or []):
            t2 = "%s.items[%d]" % (tag, j)
            if not str(it.get("title") or "").strip():
                e.append("%s.title 为空" % t2)
            if not str(it.get("desc") or "").strip():
                e.append("%s.desc 为空（写时间 + 关键参数：车次/时长/价格带/评分）" % t2)
            if it.get("platform") not in PLATFORMS:
                e.append("%s.platform=%r 不在 %s 内（TAS 只认这四家）" % (t2, it.get("platform"), "/".join(PLATFORMS)))
            if it.get("status") not in STATUSES:
                e.append("%s.status=%r 必须是 confirmed/pending" % (t2, it.get("status")))
            if not isinstance(it.get("cost"), int) or it["cost"] < 0:
                e.append("%s.cost 必须是 ≥0 的整数（人均，单位元）" % t2)

    for i, f in enumerate(data.get("foods") or []):
        for k in ("name", "shop", "price", "keyword"):
            if not str(f.get(k) or "").strip():
                e.append("foods[%d].%s 为空" % (i, k))

    for i, b in enumerate(data.get("budget") or []):
        if not str(b.get("label") or "").strip():
            e.append("budget[%d].label 为空（≤6 字，如『往返大交通』）" % i)
        if not isinstance(b.get("cost"), int) or b["cost"] < 0:
            e.append("budget[%d].cost 必须是 ≥0 的整数" % i)

    if len(data.get("tips") or []) < 3:
        e.append("tips 少于 3 条（省钱/避雷提醒）")
    if len(data.get("checklist") or []) < 3:
        e.append("checklist 少于 3 条（出发清单）")
    return e


# ---------------------------------------------------------------- md 交叉核对
MONEY = re.compile(r"¥\s*([\d,]+(?:\.\d+)?)")
ROW_DAY = re.compile(r"^\|\s*D(\d+)\s*\|")
DAY_COST = re.compile(r"今日开销[^\n]{0,14}?¥\s*([\d,]+(?:\.\d+)?)")


def _num(s):
    return float(s.replace(",", ""))


def parse_md_day_costs(md_text):
    """从最终 md 取逐日人均开销。

    优先章一速览表（行首 | D1 |，取该行倒数第二个 ¥ 值 = 当日开销，最后一个是累计）；
    回退章二每日引言里的「今日开销** ¥1,040」。返回 ({day: cost}, 来源说明)。
    """
    table = {}
    for line in md_text.splitlines():
        m = ROW_DAY.match(line.strip())
        if not m:
            continue
        nums = [_num(x) for x in MONEY.findall(line)]
        if len(nums) >= 2:
            table[int(m.group(1))] = nums[-2]
    if table:
        return table, "章一速览表"

    seq = [_num(x) for x in DAY_COST.findall(md_text)]
    if seq:
        return {i + 1: v for i, v in enumerate(seq)}, "章二『今日开销』"
    return {}, "未找到"


# ---------------------------------------------------------------- render
def render(tas_path, trip_path, out_path):
    cmd = [sys.executable, tas_path, "--input", trip_path, "--output", out_path, "--no-open"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.stderr.write((r.stdout or "") + (r.stderr or ""))
        raise RuntimeError("TAS 渲染器退出码 %d" % r.returncode)
    return (r.stdout or "").strip()


def main():
    ap = argparse.ArgumentParser(description="TAS 版式攻略导出")
    ap.add_argument("--trip", required=True, help="tas_trip.json 路径")
    ap.add_argument("--md", help="最终攻略 md 路径（用于逐日开销核对）")
    ap.add_argument("--out", required=True, help="输出 HTML 路径")
    ap.add_argument("--tas", default=DEFAULT_TAS, help="TAS 渲染器路径")
    ap.add_argument("--allow-mismatch", action="store_true", help="与 md 不一致时只告警")
    ap.add_argument("--no-render", action="store_true", help="只校验不渲染")
    ap.add_argument("--tol", type=float, default=0.05, help="逐日核对容差比例，默认 0.05")
    a = ap.parse_args()

    if not os.path.isfile(a.trip):
        sys.exit("[ERR] 找不到 %s" % a.trip)
    if not os.path.isfile(a.tas) and not a.no_render:
        sys.exit("[ERR] 找不到 TAS 渲染器 %s" % a.tas)

    with open(a.trip, "r", encoding="utf-8") as f:
        data = json.load(f)

    data, warns = normalize(data)
    errs = validate(data)
    for w in warns:
        print("[WARN] " + w)
    if errs:
        print("\n[FAIL] tas_trip.json 结构校验未通过（%d 处）：" % len(errs))
        for x in errs:
            print("  - " + x)
        sys.exit(2)

    total = sum(sum(it["cost"] for it in d["items"]) for d in data["days"])
    print("[OK] 结构校验通过：%d 天 / %d 个行程项 / %d 家美食 / 人均合计 ¥%d"
          % (len(data["days"]), sum(len(d["items"]) for d in data["days"]),
             len(data["foods"]), total))

    # ---- 与 md 交叉核对
    code = 0
    if a.md:
        if not os.path.isfile(a.md):
            print("[WARN] 找不到 md %s，跳过核对" % a.md)
        else:
            with open(a.md, "r", encoding="utf-8") as f:
                md = f.read()
            md_cost, src = parse_md_day_costs(md)
            if not md_cost:
                print("[WARN] md 里没解析出逐日开销（速览表 / 今日开销），跳过核对")
            else:
                bad = []
                print("[CHK] 逐日核对（来源：%s）" % src)
                for d in data["days"]:
                    got = sum(it["cost"] for it in d["items"])
                    exp = md_cost.get(d["day"])
                    if exp is None:
                        print("  D%-2d  md 无数据  TAS ¥%d" % (d["day"], got))
                        continue
                    diff = got - exp
                    tol = max(10.0, exp * a.tol)
                    flag = "ok" if abs(diff) <= tol else "DIFF"
                    if flag == "DIFF":
                        bad.append((d["day"], exp, got, diff))
                    print("  D%-2d  md ¥%-6s TAS ¥%-6s %+7.0f  %s" % (d["day"], int(exp), got, diff, flag))
                if bad and len(md_cost) >= len(data["days"]) - 1:
                    msg = "逐日开销与 md 不一致（容差 %.0f%%）：%s" % (
                        a.tol * 100, "、".join("D%d %+d" % (x[0], x[3]) for x in bad))
                    if a.allow_mismatch:
                        print("[WARN] " + msg)
                    else:
                        print("[FAIL] " + msg)
                        print("  → 修 tas_trip.json 的 cost 重跑；确认 md 本身有区间价/口径差异可加 --allow-mismatch")
                        code = 3
                else:
                    print("[OK] 逐日开销与 md 一致")

                budget_sum = sum(b["cost"] for b in data["budget"])
                if abs(budget_sum - data["trip"]["budget"]) > max(50, data["trip"]["budget"] * 0.1):
                    print("[WARN] 预算分类合计 ¥%d 与 trip.budget ¥%d 差得较多（预算条比例会失真）"
                          % (budget_sum, data["trip"]["budget"]))

    if code == 0 and not a.no_render:
        out_path = os.path.abspath(a.out)
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(suffix=".trip.json", dir=os.path.dirname(out_path))
        os.close(fd)
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            info = render(a.tas, tmp, out_path)
        except Exception as ex:  # noqa: BLE001
            print("[FAIL] 渲染失败：%s" % ex)
            sys.exit(4)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        print(info)
        print("[OK] TAS 版式攻略 -> %s" % out_path)

    sys.exit(code)


if __name__ == "__main__":
    main()
