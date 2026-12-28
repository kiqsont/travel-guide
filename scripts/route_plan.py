#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
L2.5 路线规划推荐（route_plan.py）

职责：L2 筛选完成后，把合格候选（initial_value != "无"）的 extracted.route
聚成「至多 5 条主路线方案」，每个方案标注它由哪些攻略帖支撑（来源清单），
供用户在人工确认环节点开对应攻略帖、确定大致流程，再喂给 L3 生成优质行程。

输入：valuation.json（L2 产物，含 text / extracted / scores / commercial / initial_value）
输出：route_plans.json

算法（确定性，无需 LLM）：
  1. 过滤：initial_value != "无" 且 extracted.route 非空。
  2. 节点抽取：route 按「→」拆顶层节点，展开「()」子点，去尾缀归一化。
     区分顶层节点（主线地名）与子点（景点内部点位），子点参与聚类、不参与命名。
  3. 相似度 = 0.4×起点相似 + 0.6×路线覆盖率（覆盖率高且同进法 → 同方案）。
  4. 凝聚聚类：反复合并平均相似度最高的两簇，直到簇数 ≤ MAX_PLANS 或相似度 < THRESHOLD。
  5. 排序：按「簇平均价值 × 规模」取 top MAX_PLANS 作为推荐方案，其余归 others。
  6. 融合路线：簇内顶层节点按「频次降序（同频按首次出现）」取前 ROUTE_MAX 连主线；
     子点按频次列 alt_stops（补充点位）。

方案命名与推荐理由由 SKILL 流程里的 LLM 在呈现环节校订生成，脚本只给自动名与统计。
"""
import json
import re
import sys
import os
from collections import Counter
from datetime import datetime

# ---------- 可调参数 ----------
MAX_PLANS = 5          # 至多推荐方案数
THRESHOLD = 0.20       # 路线相似度低于此值不合并
ROUTE_MAX = 10         # 融合主线最多节点数
W_VALUE = 0.8          # 方案排序时价值权重
W_SCALE = 0.2          # 方案排序时规模权重
# 地点名尾缀（归一化时去掉，仅剩核心地名）
SUFFIXES = [
    "国家森林公园", "森林公园", "自然保护区", "度假区", "旅游区",
    "风景区", "景区", "林场", "市区",
]
# 泛行政词（精确匹配排除）：不作聚类/命名信号，避免「韶关出发」把市区美食帖吸进主线
GENERIC = {"韶关", "韶关站", "韶关东站", "南雄", "南雄市区", "粤北", "广东", "广州", "深圳"}


def _norm_node(node: str) -> str:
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


def _split_route(route: str):
    """把 route 拆成 (顶层节点列表, 子点列表)。"""
    route = route or ""
    sub_nodes = []
    for block in re.findall(r"[（(]([^（）()]*)[）)]", route):
        for part in re.split(r"[→/、,，]", block):
            n = _norm_node(part)
            if n:
                sub_nodes.append(n)
    top = re.sub(r"[（(][^（）()]*[）)]", "→", route)
    top_nodes = [_norm_node(x) for x in re.split(r"[→/、,，]", top) if _norm_node(x)]
    return top_nodes, sub_nodes


def _lcs(a: str, b: str) -> int:
    """最长公共子串长度（地名短，朴素 DP 足够）。"""
    if not a or not b:
        return 0
    m, n = len(a), len(b)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    best = 0
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            if a[i - 1] == b[j - 1]:
                dp[i][j] = dp[i - 1][j - 1] + 1
                best = max(best, dp[i][j])
    return best


def _node_match(a: str, b: str) -> bool:
    """两个地点是否指同一处/同区域：相等、子串包含，或公共子串 ≥ 2。"""
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    return _lcs(a, b) >= 2


def _route_nodes(route: str):
    """路线参与聚类的节点 = 顶层 + 子点，去泛词。"""
    t, s = _split_route(route)
    nodes = [n for n in t + s if n not in GENERIC]
    # 去重（保序）
    seen, out = set(), []
    for n in nodes:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def _route_sim(ra: str, rb: str) -> float:
    """路线相似度 = 节点覆盖率（相对较长者，去泛词后）。"""
    na, nb = _route_nodes(ra), _route_nodes(rb)
    if not na or not nb:
        return 0.0
    matched = sum(1 for x in na if any(_node_match(x, y) for y in nb))
    return matched / max(len(na), len(nb))


def _cluster_sim(ca, cb, routes) -> float:
    sims = [_route_sim(routes[x["seq"]], routes[y["seq"]]) for x in ca for y in cb]
    return sum(sims) / len(sims) if sims else 0.0


def _agglomerative(items, routes, threshold, max_clusters):
    clusters = [[it] for it in items]
    while len(clusters) > max_clusters:
        best, bi, bj = -1.0, -1, -1
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                s = _cluster_sim(clusters[i], clusters[j], routes)
                if s > best:
                    best, bi, bj = s, i, j
        if best < threshold:
            break
        clusters[bi].extend(clusters[bj])
        del clusters[bj]
    return clusters


def _fold(freq):
    """把互相「真包含」的节点折叠到最高频代表（如「南雄帽子峰」→「帽子峰」）。"""
    items = [n for n, _ in freq.most_common()]
    canon = {}
    for n in items:
        if n in canon:
            continue
        rep = n
        for m in items:
            if m == n:
                continue
            if m in n and len(m) < len(n) and freq[m] >= freq[n]:
                rep = m
                break
        canon[n] = rep
    return canon


def _fold_counter(freq):
    canon = _fold(freq)
    out = Counter()
    for n, c in freq.items():
        out[canon[n]] += c
    return out


def _merge(cluster, routes):
    """融合：主线 = 顶层节点频次排序；alt_stops = 子点频次排序（均去泛词、折叠）。"""
    top_freq, sub_freq = Counter(), Counter()
    for it in cluster:
        t, s = _split_route(routes[it["seq"]])
        for n in t:
            if n not in GENERIC:
                top_freq[n] += 1
        for n in s:
            if n not in GENERIC:
                sub_freq[n] += 1
    top_freq = _fold_counter(top_freq)
    sub_freq = _fold_counter(sub_freq)
    main = [n for n, _ in top_freq.most_common()][:ROUTE_MAX]
    alt = [n for n, _ in sub_freq.most_common() if not any(_node_match(n, m) for m in main)]
    return "→".join(main), alt[:8]


def _auto_name(cluster, routes):
    """自动名：簇内顶层节点频次 top2（去泛词、折叠）。"""
    freq = Counter()
    for it in cluster:
        t, _ = _split_route(routes[it["seq"]])
        for n in t:
            if n not in GENERIC:
                freq[n] += 1
    freq = _fold_counter(freq)
    top = [n for n, _ in freq.most_common(2)]
    return "·".join(top) + "线" if top else "路线方案"


def _days_hint(cluster):
    ds = sorted({(it.get("extracted") or {}).get("days") or 0 for it in cluster} - {0})
    if not ds:
        return ""
    return f"{ds[0]}天" if len(ds) == 1 else f"{min(ds)}-{max(ds)}天"


def build_plans(valuation_path: str, out_path: str,
                max_plans: int = MAX_PLANS, threshold: float = THRESHOLD):
    data = json.load(open(valuation_path, encoding="utf-8"))
    req = data.get("requirement", {})
    items = data.get("items", [])

    cands = [
        it for it in items
        if it.get("initial_value") != "无"
        and (it.get("extracted") or {}).get("route")
    ]
    routes = {it["seq"]: it["extracted"]["route"] for it in cands}

    clusters = _agglomerative(cands, routes, threshold, max_plans)

    def cluster_rank(c):
        avg_total = sum(it["scores"]["total"] for it in c) / len(c)
        return W_VALUE * avg_total + W_SCALE * min(len(c) / 4.0, 1.0)

    clusters.sort(key=cluster_rank, reverse=True)

    plans = []
    for idx, c in enumerate(clusters[:max_plans], 1):
        main_route, alt_stops = _merge(c, routes)
        src = sorted(c, key=lambda it: -it["scores"]["total"])
        plans.append({
            "plan_id": idx,
            "name": _auto_name(c, routes),
            "route": main_route,
            "alt_stops": alt_stops,
            "days_hint": _days_hint(c),
            "score": round(cluster_rank(c), 3),
            "source_count": len(c),
            "commercial_count": sum(1 for it in c if it.get("commercial")),
            "source_seqs": [it["seq"] for it in src],
            "sources": [
                {
                    "seq": it["seq"],
                    "title": it.get("title", ""),
                    "url": it.get("url", ""),
                    "platform": it.get("platform", ""),
                    "initial_value": it.get("initial_value", ""),
                    "commercial": it.get("commercial", False),
                    "commercial_hints": it.get("commercial_hints", []),
                    "total": it.get("scores", {}).get("total", 0),
                    "days": (it.get("extracted") or {}).get("days"),
                    "route": (it.get("extracted") or {}).get("route", ""),
                }
                for it in src
            ],
        })

    others = clusters[max_plans:] if len(clusters) > max_plans else []
    others_out = [
        {
            "name": _auto_name(c, routes),
            "route": _merge(c, routes)[0],
            "source_seqs": sorted(it["seq"] for it in c),
        }
        for c in others
    ]

    out = {
        "schema_version": 1,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "requirement": req,
        "method": "agglomerative(start-weighted coverage)",
        "threshold": threshold,
        "max_plans": max_plans,
        "plan_count": len(plans),
        "qualified_source_count": len(cands),
        "plans": plans,
        "others": others_out,
    }
    json.dump(out, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return out


def main():
    import argparse
    ap = argparse.ArgumentParser(description="L2.5 路线规划推荐")
    ap.add_argument("--valuation", required=True, help="valuation.json 路径")
    ap.add_argument("--out", required=True, help="route_plans.json 输出路径")
    ap.add_argument("--max-plans", type=int, default=MAX_PLANS,
                    help=f"至多保留的方案数（默认 {MAX_PLANS}；L2.4 大区分诊建议传 6-8）")
    ap.add_argument("--threshold", type=float, default=THRESHOLD,
                    help=f"路线相似度合并阈值（默认 {THRESHOLD}）")
    args = ap.parse_args()
    out = build_plans(args.valuation, args.out,
                      max_plans=args.max_plans, threshold=args.threshold)
    print(f"方案数 {out['plan_count']}，合格候选 {out['qualified_source_count']} 篇，其余簇 {len(out['others'])} 个")
    for p in out["plans"]:
        print(f"[{p['plan_id']}] {p['name']} ({p['days_hint']}) score={p['score']} "
              f"来源{p['source_count']}篇(商业{p['commercial_count']}) → {p['route']}")


if __name__ == "__main__":
    main()
