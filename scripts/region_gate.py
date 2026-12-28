#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
L2.4 景点分诊开关（region_gate.py）

职责：判断本次要不要插一道「先选景点、再精采」的闸门。
场景：用户只说「我想去云南」，没点名景点。此时 L2.5 直接把合格帖聚成「路线方案」会跑偏——
一个省里有好几条互斥走向（滇西北 / 滇南 / 滇西南），用户连「走哪个大区」都没定，
让他选逐日方案等于白选；选完还得重采一次，前面的细致推荐全废。

判定口径（确定性，不做语义猜测）：
  1. requirement.must_visit 非空 → 已点名景点 → 跳过（直接精采 → L2 → L2.5）。
  2. requirement.scope == "city"（单个地级市/县域）→ 跳过：市区景点有限，
     L2.5 的「路线方案 + 景点介绍」已经覆盖了「选哪个点」这件事，再插一闸只是多等一轮。
  3. requirement.scope 为 province / region（省、自治区、川西/甘南/滇西北这类大区）
     → 用户没点名景点，就必须先分诊选点。
  4. scope 缺省 → 用区域主线数兜底：≥3 条互斥走向按 province 处理，否则按 city 处理。

scope 由输入采集阶段（SKILL「输入：需求字段采集」）判定写入 requirement.json；
脚本只管把判定讲清楚、把分诊表摆出来，不生成推荐、不选景点。

输入：requirement.json + region_plans.json（route_plan.py --max-plans 4~5 产出）
输出：region_gate.json
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

COARSE_SCOPES = {"province", "region", "省", "大区", "自治区"}
CITY_SCOPES = {"city", "县", "市", "county"}
FALLBACK_PLAN_COUNT = 3   # scope 缺省时，主线数 ≥ 此值视为大区级目的地


def _nodes(route: str) -> set[str]:
    """把 route 拆成节点集合（去空白、去空段）。"""
    return {n.strip() for n in re.split(r"[→>]", route or "") if n.strip()}


def _overlap(a: set[str], b: set[str]) -> float:
    """覆盖率口径（与 route_plan.py 一致）：共同节点 / 较长者节点数。"""
    if not a or not b:
        return 0.0
    return len(a & b) / max(len(a), len(b))


def evaluate(requirement_path: str, plans_path: str) -> dict:
    req_p, plans_p = Path(requirement_path), Path(plans_path)
    if not req_p.exists():
        raise SystemExit(f"[region_gate] 缺少 {requirement_path}")
    if not plans_p.exists():
        raise SystemExit(f"[region_gate] 缺少 {plans_path}（先用 route_plan.py 产出区域主线）")

    req = json.loads(req_p.read_text(encoding="utf-8"))
    plans = json.loads(plans_p.read_text(encoding="utf-8")).get("plans", []) or []

    must_visit = [str(s).strip() for s in (req.get("must_visit") or []) if str(s).strip()]
    spot_specified = bool(must_visit)
    scope_raw = str(req.get("scope") or "").strip().lower()
    plan_count = len(plans)

    warnings = []
    if not spot_specified and str(req.get("note") or "").strip():
        warnings.append("note 非空但 must_visit 为空：先把 note 里点名的景点解析进 must_visit，再跑本脚本")

    # scope 判定（含兜底）
    if scope_raw in COARSE_SCOPES:
        coarse, scope_used = True, scope_raw
    elif scope_raw in CITY_SCOPES:
        coarse, scope_used = False, scope_raw
    elif scope_raw:
        coarse, scope_used = True, scope_raw          # 未知取值按大区处理，宁可多问一次
        warnings.append(f"未知 scope「{scope_raw}」，按大区（province）处理")
    else:
        coarse = plan_count >= FALLBACK_PLAN_COUNT
        scope_used = "province(推断)" if coarse else "city(推断)"
        if plan_count:
            warnings.append(
                f"requirement 缺 scope，按区域主线数 {plan_count} 推断为 {scope_used}"
            )

    if spot_specified:
        need_pick, decision = False, "skip-spot-specified"
        reason = f"已点名景点（{'、'.join(must_visit)}），直接走精采与 L2.5"
    elif not coarse:
        need_pick, decision = False, "skip-scope-city"
        reason = (f"目的地粒度已到城市/县域（scope={scope_used}），"
                  f"L2.5 的路线方案 + 景点介绍已足够，不单插选点闸门")
    elif plan_count < 2:
        need_pick, decision = False, "skip-single-region"
        reason = (f"区域主线仅 {plan_count} 条，语料只指向一个走向，"
                  f"直接进 L2.5（呈现时仍需给景点介绍）")
    else:
        need_pick, decision = True, "pick"
        reason = (f"未点名景点 + 大区级目的地（scope={scope_used}），"
                  f"语料分散在 {plan_count} 条区域主线上 → 先分诊选点，再精采")

    node_sets = [_nodes(p.get("route", "")) for p in plans]
    pairwise = []
    for i in range(plan_count):
        for j in range(i + 1, plan_count):
            pairwise.append({
                "a": plans[i].get("plan_id"),
                "b": plans[j].get("plan_id"),
                "overlap": round(_overlap(node_sets[i], node_sets[j]), 3),
            })
    pairwise.sort(key=lambda x: x["overlap"])
    min_overlap = pairwise[0]["overlap"] if pairwise else None

    return {
        "schema_version": 1,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "destination": req.get("destination", ""),
        "scope": scope_used,
        "coarse_scope": coarse,
        "days": req.get("days"),
        "must_visit": must_visit,
        "spot_specified": spot_specified,
        "plan_count": plan_count,
        "need_pick": need_pick,
        "decision": decision,
        "reason": reason,
        "min_pair_overlap": min_overlap,
        "pairwise": pairwise,
        "warnings": warnings,
        "plans": [
            {
                "plan_id": p.get("plan_id"),
                "name": p.get("name", ""),
                "route": p.get("route", ""),
                "alt_stops": p.get("alt_stops", []),
                "days_hint": p.get("days_hint", ""),
                "source_count": p.get("source_count", 0),
                "commercial_count": p.get("commercial_count", 0),
            }
            for p in plans
        ],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="L2.4 景点分诊开关")
    ap.add_argument("--requirement", required=True, help="requirement.json 路径")
    ap.add_argument("--plans", required=True, help="region_plans.json 路径")
    ap.add_argument("--out", required=True, help="region_gate.json 输出路径")
    args = ap.parse_args()

    out = evaluate(args.requirement, args.plans)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(("需要分诊选点" if out["need_pick"] else "跳过分诊") + f" [{out['decision']}]")
    print(f"  {out['reason']}")
    print(f"  主线 {out['plan_count']} 条 | 最小路线重叠 {out['min_pair_overlap']}")
    for p in out["plans"]:
        print(f"  [{p['plan_id']}] {p['name']}（{p['days_hint']}，{p['source_count']}篇）{p['route']}")
    for w in out["warnings"]:
        print(f"  ⚠ {w}")


if __name__ == "__main__":
    main()
