#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
L2.5 景点整理（spot_extract.py）

职责：route_plan.py 产出 route_plans.json（≤5 条推荐路线）后，把每条推荐路线
（route 主线 + alt_stops 补充点）里出现的景点**整理去重**，输出 spots.json，
供 LLM 在呈现环节逐景点生成介绍描述（联网实查、可溯源），并作为 L3 行程素材。

输入：route_plans.json
输出：spots.json

规则（确定性，无需 LLM）：
  1. 遍历每个 plan 的 route（按「→」拆顶层节点）与 alt_stops，记录 (plan_id, role, node)。
     role = "核心"（主线节点）/ "补充"（alt_stops 子点）。
  2. 归一化：去空白、去尾缀（森林公园/景区/林场/市区等，与 route_plan.py 一致）。
  3. 过滤：泛行政词 GENERIC 不单列（与 route_plan.py 一致）。
  4. kind 标注：命中「国道/省道/县道/公路/高速」标 "道路"，否则 "地点"——LLM 据此决定
     是否当景点（如「落羽杉公路」虽为道路，但属景观公路，由 LLM 保留为景点）。
  5. 去重：互相「真包含」折叠到最短高频代表（如「南雄帽子峰」→「帽子峰」），其余按
     exact 匹配合并；更细的别名合并（如「岭南红叶世界」≈「新丰红叶世界」）交给 LLM 校订。
  6. 输出 spots[]：name / aliases / kind / role / plans[] / source_seqs[] / source_count
     / intro(空串占位，LLM 回写介绍)。
"""
import json
import re
from collections import Counter
from datetime import datetime

# 与 route_plan.py 保持一致
SUFFIXES = [
    "国家森林公园", "森林公园", "自然保护区", "度假区", "旅游区",
    "风景区", "景区", "林场", "市区",
]
GENERIC = {"韶关", "韶关站", "韶关东站", "南雄", "南雄市区", "粤北", "广东", "广州", "深圳", "广深"}
ROAD_RE = re.compile(r"(国道|省道|县道|高速公路|高速|公路)")


def _norm(node: str) -> str:
    """归一化单个地点名：去空白、去尾缀。"""
    s = re.sub(r"[\s\u3000]+", "", node.strip())
    s = s.strip("。，、·~")
    if not s:
        return ""
    for suf in SUFFIXES:
        if s.endswith(suf) and len(s) > len(suf):
            s = s[: -len(suf)]
            break
    return s


def build_spots(plans_path: str, out_path: str):
    data = json.load(open(plans_path, encoding="utf-8"))
    plans = data.get("plans", [])

    # 逐出现记录 (node, role, plan, seqs)
    recs = []
    for p in plans:
        pid = p["plan_id"]
        seqs = p.get("source_seqs", [])
        for n in re.split(r"[→]", p.get("route", "")):
            nn = _norm(n)
            if nn:
                recs.append({"node": nn, "role": "核心", "plan": pid, "seqs": seqs})
        for n in p.get("alt_stops", []):
            nn = _norm(n)
            if nn:
                recs.append({"node": nn, "role": "补充", "plan": pid, "seqs": seqs})

    # 去泛行政词
    recs = [r for r in recs if r["node"] not in GENERIC]

    # 真包含折叠：互相真包含 → 折叠到最短且频次最高者
    freq = Counter(r["node"] for r in recs)
    nodes_order = [n for n, _ in freq.most_common()]
    canon = {}
    for n in nodes_order:
        rep = n
        for m in nodes_order:
            if m == n:
                continue
            if m in n and len(m) < len(n) and freq[m] >= freq[n]:
                rep = m
                break
        canon[n] = rep

    # 按 canonical 聚合
    agg = {}
    for r in recs:
        c = canon[r["node"]]
        if c not in agg:
            agg[c] = {
                "name": c,
                "aliases": set(),
                "kind": "道路" if ROAD_RE.search(c) else "地点",
                "roles": set(),
                "plans": set(),
                "seqs": set(),
                "count": 0,
            }
        a = agg[c]
        if r["node"] != c:
            a["aliases"].add(r["node"])
        a["roles"].add(r["role"])
        a["plans"].add(r["plan"])
        a["seqs"].update(r["seqs"])
        a["count"] += 1

    spots = []
    for a in agg.values():
        role = "核心" if "核心" in a["roles"] else "补充"
        spots.append({
            "name": a["name"],
            "aliases": sorted(a["aliases"]),
            "kind": a["kind"],
            "role": role,
            "plans": sorted(a["plans"]),
            "source_seqs": sorted(a["seqs"]),
            "source_count": len(a["seqs"]),
            "intro": "",
            "source": "corpus",   # corpus=语料抽出；LLM 补录的漏项改成 external
        })
    # 排序：核心在前，再按覆盖来源数降序，最后按名称
    spots.sort(key=lambda s: (0 if s["role"] == "核心" else 1, -s["source_count"], s["name"]))

    out = {
        "schema_version": 1,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "plan_count": len(plans),
        "spot_count": len(spots),
        "spots": spots,
    }
    json.dump(out, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return out


def main():
    import argparse
    ap = argparse.ArgumentParser(description="L2.5 景点整理去重")
    ap.add_argument("--plans", required=True, help="route_plans.json 路径")
    ap.add_argument("--out", required=True, help="spots.json 输出路径")
    args = ap.parse_args()
    out = build_spots(args.plans, args.out)
    print(f"方案 {out['plan_count']} 条 → 景点 {out['spot_count']} 处")
    for s in out["spots"]:
        alias = f"  别名{s['aliases']}" if s["aliases"] else ""
        print(f"[{s['kind']}/{s['role']}] {s['name']} 方案{s['plans']} 覆盖{s['source_count']}篇{alias}")


if __name__ == "__main__":
    main()
