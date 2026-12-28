#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""食宿实价核查工具（配合 references/food-lodging.md）。

两个子命令，不含任何网络请求，只做"该查什么"和"查回来怎么算达标"：

  plan   生成探查清单：每道菜 / 每个住宿片区，给出点评/美团/携程的 site: 检索式
         + 高德/小红书深链。主 agent 拿着这张表逐条 WebSearch / Edge 采集。
  merge  把采集回来的多份 JSON 聚合，跑「≥2 源 + 人均差 ≤30%」判定，
         输出 food_lodging.json，并打印缺口（无评分 / 单源 / 被拦 / 核价过期）。

用法：
  python food_lodging.py plan --cities "大理,丽江" \
      --areas "大理:才村,大理:双廊" --cates "酸辣鱼,腊排骨火锅" --out plan.md

  python food_lodging.py merge --inputs tier1.json tier2.json --out food_lodging.json

采集文件（--inputs）里每条按下面的宽松格式即可，多源就写多个 item：
  {"kind":"food","city":"丽江","name":"腊排骨火锅","platform":"大众点评",
   "rating":4.4,"price_low":35,"price_high":55,"url":"https://...","verified_at":"2026-12-12"}
  或 {"kind":"lodging","city":"香格里拉","area":"独克宗","name":"某民宿",
     "rating":{"美团":4.6,"携程":4.8},"price_low":150,"price_high":350,
     "urls":{"美团":"...","携程":"..."},"blocked":"点评滑块"}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

PRICE_SPREAD_LIMIT = 0.30   # 两源人均差 ≤30% 才算一致
STALE_DAYS = 30             # 核价超过 30 天视为过期
RATING_GAP_LIMIT = 0.5      # 两平台评分差 >0.5（5 分制）视为分歧，不算达标
FOOD_PLATFORMS = ("大众点评", "美团")
LODGING_PLATFORMS = ("大众点评", "美团", "携程")


# ---------- plan ----------

def dianping_q(city: str, target: str) -> str:
    return 'site:dianping.com "%s" "%s" 人均' % (city, target)


def meituan_q(city: str, target: str) -> str:
    return 'site:meituan.com "%s" "%s" 团购 人均' % (city, target)


def ctrip_q(city: str, area: str) -> str:
    return 'site:hotels.ctrip.com "%s" "%s" 民宿 价格' % (city, area)


def dianping_q_lodging(city: str, area: str) -> str:
    return 'site:dianping.com "%s" "%s" 酒店 价格' % (city, area)


def meituan_q_lodging(city: str, area: str) -> str:
    return 'site:meituan.com "%s" "%s" 酒店 价格' % (city, area)


def amap_link(city: str, target: str) -> str:
    return "https://ditu.amap.com/search?query=" + quote("%s %s" % (city, target))


def xhs_link(city: str, target: str) -> str:
    return "https://www.xiaohongshu.com/search_result?keyword=" + quote("%s %s" % (city, target))


def parse_pairs(raw: str):
    """"大理:才村, 大理:双廊" -> [("大理","才村"), ("大理","双廊")]"""
    out = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        if ":" in part:
            city, area = part.split(":", 1)
            out.append((city.strip(), area.strip()))
        else:
            out.append((part, ""))
    return out


def cmd_plan(args):
    cities = [c.strip() for c in (args.cities or "").split(",") if c.strip()]
    cates = [c.strip() for c in (args.cates or "").split(",") if c.strip()]
    areas = parse_pairs(args.areas)

    if not cities:
        sys.exit("food_lodging: plan 需要 --cities（逗号分隔的城市列表）")
    if not cates and not areas:
        sys.exit("food_lodging: plan 至少要给 --cates（美食）或 --areas（住宿片区）之一")

    # --cates 支持两种写法：
    #   "酸辣鱼,湖鱼"            → 与所有城市做笛卡尔积
    #   "大理:酸辣鱼,丽江:腊排骨"  → 按城市对单点，不做组合（推荐，避免 64 项噪声）
    if any(":" in c for c in cates):
        cate_pairs = parse_pairs(",".join(cates))
    else:
        cate_pairs = [(city, cate) for city in cities for cate in cates]

    rows = []
    for city, cate in cate_pairs:
        rows.append({
            "kind": "food", "city": city, "area": "",
            "target": cate,
            "queries": {
                "大众点评": dianping_q(city, cate),
                "美团": meituan_q(city, cate),
                "携程": "",
            },
            "links": {
                "高德": amap_link(city, cate),
                "小红书": xhs_link(city, cate),
            },
        })
    for city, area in areas:
        target = area or city
        rows.append({
            "kind": "lodging", "city": city, "area": area,
            "target": target,
            "queries": {
                "大众点评": dianping_q_lodging(city, target),
                "美团": meituan_q_lodging(city, target),
                "携程": ctrip_q(city, area or city),
            },
            "links": {
                "高德": amap_link(city, target),
                "小红书": xhs_link(city, target),
            },
        })

    payload = {
        "generated_at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "row_count": len(rows),
        "food_count": sum(1 for r in rows if r["kind"] == "food"),
        "lodging_count": sum(1 for r in rows if r["kind"] == "lodging"),
        "rows": rows,
    }

    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = ["# 食宿实价探查清单", "",
             "共 %d 项（美食 %d / 住宿 %d）。每项按「点评 → 美团 → 携程」顺序检索，"
             "能拿到数字就停，拿不到再上 Edge 采集。" % (len(rows), payload["food_count"], payload["lodging_count"]),
             "",
             "| # | 对象 | 类型 | 城市 | 大众点评检索式 | 美团检索式 | 携程检索式 |",
             "|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        q = r["queries"]
        lines.append("| %d | %s | %s | %s | `%s` | `%s` | %s |" % (
            i, r["target"], "美食" if r["kind"] == "food" else "住宿", r["city"],
            q["大众点评"], q["美团"], ("`%s`" % q["携程"]) if q["携程"] else "—"))
    lines += ["", "## 位置 / 口碑深链（L0，取证失败时给用户点）", ""]
    for i, r in enumerate(rows, 1):
        lines.append("- **%s·%s**：高德 %s ｜ 小红书 %s" % (
            r["city"], r["target"], r["links"]["高德"], r["links"]["小红书"]))
    text = "\n".join(lines) + "\n"

    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
        print("written %s（%d 项）" % (args.out, len(rows)))
    else:
        print(text)


# ---------- merge ----------

def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"\d+(?:\.\d+)?", str(v))
    return float(m.group()) if m else None


def _price_range(it):
    low, high = _num(it.get("price_low")), _num(it.get("price_high"))
    if low is None and high is None:
        raw = str(it.get("price") or "")
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", raw)]
        if len(nums) >= 2:
            low, high = min(nums[0], nums[1]), max(nums[0], nums[1])
        elif nums:
            low = high = nums[0]
    if low is None:
        return None, None
    if high is None:
        high = low
    return min(low, high), max(low, high)


def norm_item(it):
    kind = it.get("kind") or "food"
    city = (it.get("city") or "").strip()
    area = (it.get("area") or "").strip()
    name = (it.get("name") or it.get("target") or "").strip()
    if not name:
        return None
    ratings, urls = {}, {}
    r = it.get("rating")
    if isinstance(r, dict):
        for k, v in r.items():
            if _num(v) is not None:
                ratings[k] = _num(v)
    elif r is not None and it.get("platform"):
        ratings[it["platform"]] = _num(r)
    for k, v in (it.get("urls") or {}).items():
        if v:
            urls[k] = v
    if it.get("url") and it.get("platform"):
        urls.setdefault(it["platform"], it["url"])
    low, high = _price_range(it)
    return {
        "kind": kind, "city": city, "area": area, "name": name,
        "price_low": low, "price_high": high,
        "platform": it.get("platform") or "",
        "ratings": {k: v for k, v in ratings.items() if v is not None},
        "urls": urls,
        "verified_at": it.get("verified_at") or "",
        "evidence": list(it.get("evidence") or []),
        "blocked": it.get("blocked"),
    }


def is_consistent(prices):
    """价格一致性：只有 ≥2 个平台都给了价才谈"打架"，按平台中位数两两比 ≤30%。
    单源或只有一方给价 → 无冲突可判，返回 True（单源问题由 status 表达）。"""
    mids = [(lo + hi) / 2 for lo, hi in prices.values() if lo and hi]
    if len(mids) < 2:
        return True
    return (max(mids) - min(mids)) / min(mids) <= PRICE_SPREAD_LIMIT


def cmd_merge(args):
    items = {}
    for path in args.inputs:
        p = Path(path)
        if not p.is_file():
            sys.exit("food_lodging: 找不到输入文件 %s" % path)
        data = json.loads(p.read_text(encoding="utf-8"))
        raw = data.get("items", data) if isinstance(data, dict) else data
        for it in raw:
            n = norm_item(it)
            if not n:
                continue
            key = (n["kind"], n["city"], n["area"], n["name"])
            tgt = items.setdefault(key, {
                "kind": n["kind"], "city": n["city"], "area": n["area"], "name": n["name"],
                "price_low": None, "price_high": None, "prices": {}, "ratings": {}, "urls": {},
                "verified_at": "", "evidence": [], "blocked": None,
            })
            tgt["ratings"].update(n["ratings"])
            tgt["urls"].update(n["urls"])
            for k in ("price_low", "price_high"):
                v = n[k]
                if v is not None:
                    tgt[k] = v if tgt[k] is None else min(tgt[k], v) if k == "price_low" else max(tgt[k], v)
            if n["price_low"] is not None:
                tgt["prices"][n["platform"] or "_all"] = (n["price_low"], n["price_high"] or n["price_low"])
            if n["verified_at"] > tgt["verified_at"]:
                tgt["verified_at"] = n["verified_at"]
            tgt["evidence"] += n["evidence"]
            if n["blocked"]:
                tgt["blocked"] = n["blocked"]

    today = date.today()
    out_items, gaps = [], {"qualified": [], "inconsistent": [], "rating_conflict": [],
                           "single": [], "none": [], "stale": [], "blocked": []}
    for tgt in items.values():
        ratings = tgt["ratings"]
        low, high = tgt["price_low"], tgt["price_high"]
        consistent = is_consistent(tgt.get("prices") or {})
        rating_gap = (max(ratings.values()) - min(ratings.values())) if len(ratings) >= 2 else 0.0
        stale = False
        if tgt["verified_at"]:
            try:
                d = datetime.strptime(tgt["verified_at"], "%Y-%m-%d").date()
                stale = (today - d).days > STALE_DAYS
            except ValueError:
                pass
        if rating_gap > RATING_GAP_LIMIT:
            status = "rating_conflict"
        elif len(ratings) >= 2:
            status = "qualified" if consistent else "inconsistent"
        elif len(ratings) == 1:
            status = "single"
        else:
            status = "none"
        rec = {
            "kind": tgt["kind"], "city": tgt["city"], "area": tgt["area"], "name": tgt["name"],
            "price_low": low, "price_high": high,
            "rating": ratings, "urls": tgt["urls"],
            "sources": sorted(ratings.keys()),
            "rating_gap": round(rating_gap, 1),
            "consistent": consistent,
            "verified_at": tgt["verified_at"],
            "status": status,
            "blocked": tgt["blocked"],
            "evidence": sorted(set(tgt["evidence"])),
        }
        out_items.append(rec)
        if stale:
            gaps["stale"].append(rec)
        if status == "none":
            gaps["none"].append(rec)
        elif status == "single":
            gaps["single"].append(rec)
        elif status == "inconsistent":
            gaps["inconsistent"].append(rec)
        elif status == "rating_conflict":
            gaps["rating_conflict"].append(rec)
        else:
            gaps["qualified"].append(rec)
        if tgt["blocked"]:
            gaps["blocked"].append(rec)

    out_items.sort(key=lambda r: (r["kind"], r["city"], r["area"], r["name"]))
    payload = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "goal": "第三章住宿/美食：每条须有数字评分（平台）+ 链接；≥2 源且人均差 ≤30% 才算达标",
        "items": out_items,
        "summary": {
            "total": len(out_items),
            "qualified": len(gaps["qualified"]),
            "inconsistent": len(gaps["inconsistent"]),
            "rating_conflict": len(gaps["rating_conflict"]),
            "single_source": len(gaps["single"]),
            "no_rating": len(gaps["none"]),
            "stale": len(gaps["stale"]),
            "blocked": len(gaps["blocked"]),
        },
    }

    dst = Path(args.out)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    s = payload["summary"]
    print("written %s" % dst)
    print("共 %d 项：达标 %d ｜ 价格打架 %d ｜ 评分分歧 %d ｜ 单源 %d ｜ 无评分 %d ｜ 核价过期 %d ｜ 被拦 %d" % (
        s["total"], s["qualified"], s["inconsistent"], s["rating_conflict"],
        s["single_source"], s["no_rating"], s["stale"], s["blocked"]))
    for label, key in (("价格打架（两源人均差 >30%，正文写区间并注明两源报价）", "inconsistent"),
                       ("评分分歧（两平台评分差 >1.5，正文两行都写）", "rating_conflict"),
                       ("无评分（须写「平台暂无评分」+ 深链）", "none"),
                       ("单源（进备选池标「单源」）", "single"),
                       ("核价过期（>%d 天，需重核）" % STALE_DAYS, "stale")):
        if gaps[key]:
            print("\n[%s]" % label)
            for r in gaps[key]:
                print("  - %s·%s %s" % (r["city"], (r["area"] + " " if r["area"] else ""), r["name"]))
    if gaps["blocked"]:
        print("\n[被平台拦截，附录须写明]")
        for r in gaps["blocked"]:
            print("  - %s %s：%s" % (r["city"], r["name"], r["blocked"]))
    return 0


def main():
    ap = argparse.ArgumentParser(description="食宿实价核查（plan / merge）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="生成检索式与深链探查清单")
    p.add_argument("--cities", required=True, help="逗号分隔，如 \"大理,丽江,香格里拉\"")
    p.add_argument("--areas", default="", help="住宿片区，如 \"大理:才村,大理:双廊\"")
    p.add_argument("--cates", default="", help="美食品类，如 \"酸辣鱼,腊排骨火锅\"")
    p.add_argument("--out", default="", help="输出 md 路径；不给则打印")
    p.add_argument("--json-out", default="", help="同时输出 json 清单")
    p.set_defaults(func=cmd_plan)

    m = sub.add_parser("merge", help="聚合采集结果并判定达标")
    m.add_argument("--inputs", nargs="+", required=True, help="一份或多份采集 json")
    m.add_argument("--out", required=True, help="输出 food_lodging.json")
    m.set_defaults(func=cmd_merge)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main() or 0)
