# encoding: utf-8
"""L1 合并去重：把多通道候选清单合并为统一 candidates.json。

用法：
  python merge.py --inputs xhs.json bili.json search.json --out candidates.json
      [--xhs-limit 10] [--bili-limit 3] [--search-limit 7] [--total-limit 30]

行为：
  1. 读取每个输入文件的 items[]，统一 schema。
  2. 按 url 去重（url 为空则按 title 去重），重复保留互动量最高的一条。
  3. 把相对时间（如「2天前」）换算为绝对日期 YYYY-MM-DD（发布时间的规范化兜底）。
  4. 按 channel 归组裁剪：spider_xhs(小红书) / bili_search(B站) / web_search(搜索引擎)；
     未登记的 channel 走 --other-limit，不会被静默丢弃。
  5. 总候选数 ≤ total-limit（超出时按「互动×信息量」混合分截断，长文更优先）。
"""
from __future__ import annotations

import argparse
import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

# channel -> 平台上限（可由命令行覆盖）
CHANNEL_LIMITS_DEFAULT = {
    "spider_xhs": 10,   # 小红书
    "bili_search": 3,   # B站（字幕/简介篇幅长，少而精）
    "web_search": 7,    # 搜索引擎
}


def _to_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _likes_of(item: dict) -> int:
    return _to_int((item.get("metrics") or {}).get("likes", 0))


def _text_len(item: dict) -> int:
    return len((item.get("text") or "").strip())


def _rank_key(item: dict) -> float:
    """裁剪排序键：信息量优先（正文长度，300 字封顶按 1.0，权重 6.0），
    互动（点赞对数缩放）仅作同量级内的次序与 tie-break。

    口径：长文（≥300 字）基础 6.0 分，点赞最多再 +4.0（1 万赞封顶）；
    短文的长度分被压得很低，除非字数充足，否则靠点赞也难翻盘。
    全 0 赞通道（搜索引擎）退化为按正文长度排序。
    """
    quality = min(1.0, _text_len(item) / 300.0)
    engage = math.log10(1 + _likes_of(item))
    return round(6.0 * quality + engage, 3)


def _normalize_publish_time(raw) -> str:
    """把发布时间规范化为 YYYY-MM-DD。绝对日期原样保留；相对时间（X天前等）换算成日期。"""
    if not raw:
        return ""
    s = str(raw).strip()
    if not s:
        return ""
    # 已是绝对日期（YYYY-MM-DD 或 YYYY/MM/DD，可带时分秒）
    m = re.search(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    # 相对时间：X天前 / X小时前 / X周前 / X个月前 / X年前
    rel = re.search(r"(\d+)\s*(天前|小时前|周前|个?月前|年前)", s)
    if rel:
        n = int(rel.group(1))
        unit = rel.group(2)
        if unit == "小时前":
            days = 0
        elif unit == "天前":
            days = n
        elif unit == "周前":
            days = n * 7
        elif unit.endswith("月前"):
            days = n * 30
        else:  # 年前
            days = n * 365
        dt = datetime.now() - timedelta(days=days)
        return dt.strftime("%Y-%m-%d")
    return s  # 无法解析，原样保留


def _dedup(items: list[dict]) -> list[dict]:
    """按 url（无 url 则 title）去重，重复保留互动量最高的一条。"""
    seen: dict[str, dict] = {}
    for it in items:
        key = (it.get("url") or "").strip() or ("title:" + (it.get("title") or "").strip())
        if not key.strip():
            continue
        if key not in seen or _likes_of(it) > _likes_of(seen[key]):
            seen[key] = it
    return list(seen.values())


def main() -> None:
    parser = argparse.ArgumentParser(description="L1 合并去重")
    parser.add_argument("--inputs", nargs="+", required=True, help="输入候选 JSON 文件（一个或多个）")
    parser.add_argument("--out", help="合并结果输出 JSON 文件路径")
    parser.add_argument("--xhs-limit", type=int, default=CHANNEL_LIMITS_DEFAULT["spider_xhs"])
    parser.add_argument("--bili-limit", type=int, default=CHANNEL_LIMITS_DEFAULT["bili_search"])
    parser.add_argument("--search-limit", type=int, default=CHANNEL_LIMITS_DEFAULT["web_search"])
    parser.add_argument("--other-limit", type=int, default=5, help="未登记 channel 的保留上限（默认 5）")
    parser.add_argument("--total-limit", type=int, default=30)
    args = parser.parse_args()

    limits = {
        "spider_xhs": args.xhs_limit,
        "bili_search": args.bili_limit,
        "web_search": args.search_limit,
    }

    all_items: list[dict] = []
    errors: list[str] = []
    for path in args.inputs:
        p = Path(path)
        if not p.exists():
            errors.append(f"输入文件不存在：{path}")
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            errors.append(f"解析失败 {path}: {e}")
            continue
        if isinstance(data, dict):
            items = data.get("items", [])
        elif isinstance(data, list):
            items = data
        else:
            items = []
        for it in items:
            # 统一 schema + 规范化发布时间
            it["publish_time"] = _normalize_publish_time(it.get("publish_time", ""))
            all_items.append(it)

    # 去重（保留互动量最高）
    items = _dedup(all_items)

    # 按 channel 归组裁剪（组内按点赞降序取前 N）
    groups: dict[str, list[dict]] = {}
    for it in items:
        groups.setdefault(it.get("channel", "web_search"), []).append(it)
    kept: list[dict] = []
    for ch, group in groups.items():
        limit = limits.get(ch, args.other_limit)
        group.sort(key=_rank_key, reverse=True)
        kept.extend(group[:limit])

    # 总候选截断
    kept.sort(key=_rank_key, reverse=True)
    if len(kept) > args.total_limit:
        kept = kept[:args.total_limit]

    payload = {
        "success": True,
        "schema_version": "1.0",
        "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "count": len(kept),
        "errors": errors,
        "items": kept,
    }
    out_json = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(out_json, encoding="utf-8")
    print(out_json)


if __name__ == "__main__":
    main()
