# encoding: utf-8
"""L1 小红书采集：封装 Spider_XHS，多关键词搜索 + 补正文 + 去重，输出统一候选清单 JSON。

用法：
  python xhs_collect.py --queries "云南旅游攻略,云南自由行,大理丽江5日游" \
      --num 8 --sort hot --with-note --out xhs_candidates.json

输出：候选清单 JSON（写到 --out 指定文件，同时打印到 stdout）。

依赖：Spider_XHS（tools/Spider_XHS/xhs_cli.py）。定位顺序：
  1) 环境变量 TRAVEL_GUIDE_XHS_DIR
  2) skill 自带 <skill>/tools/Spider_XHS（仓库内）
  3) 旧布局：工作区根 <workspace>/tools/Spider_XHS
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

# skill 根 = 本脚本上一级（scripts -> travel-guide）
SKILL_DIR = Path(__file__).resolve().parents[1]
# 旧布局工作区根 = 上溯 4 级（scripts -> travel-guide -> skills -> .workbuddy -> Travel）
WORKSPACE_ROOT = Path(__file__).resolve().parents[4]


def _resolve_xhs_dir() -> Path:
    env = os.environ.get("TRAVEL_GUIDE_XHS_DIR", "").strip()
    cands = ([Path(env)] if env else []) + [
        SKILL_DIR / "tools" / "Spider_XHS",
        WORKSPACE_ROOT / "tools" / "Spider_XHS",
    ]
    for c in cands:
        if (c / "xhs_cli.py").is_file():
            return c
    return cands[0]


XHS_DIR = _resolve_xhs_dir()
XHS_CLI = XHS_DIR / "xhs_cli.py"

PLATFORM = "xiaohongshu"
CHANNEL = "spider_xhs"


def _run_cli(args: list[str], timeout: int = 120) -> dict:
    """调用 xhs_cli.py，返回解析后的 JSON。"""
    cmd = [sys.executable, str(XHS_CLI), *args]
    proc = subprocess.run(cmd, cwd=str(XHS_DIR), capture_output=True, text=True,
                          encoding="utf-8", timeout=timeout)
    if proc.returncode != 0:
        return {"success": False, "msg": f"xhs_cli 退出码 {proc.returncode}: {proc.stderr.strip()[:500]}"}
    try:
        return json.loads(proc.stdout.strip())
    except json.JSONDecodeError as e:
        return {"success": False, "msg": f"xhs_cli 输出解析失败: {e}", "raw": proc.stdout[:500]}


def _to_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _ts_to_date(ts) -> str:
    """把毫秒时间戳转成 YYYY-MM-DD（东八区）；非法返回空串。"""
    n = _to_int(ts)
    if n <= 0:
        return ""
    try:
        return datetime.fromtimestamp(n / 1000, tz=timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    except (ValueError, OSError, OverflowError):
        return ""


def search(query: str, num: int, sort: str) -> list[dict]:
    """单个关键词搜索，返回规范化后的候选列表。"""
    result = _run_cli(["search", query, "--num", str(num), "--sort", sort])
    if not result.get("success"):
        return []
    items = []
    for it in result.get("items", []):
        items.append({
            "id": f"xhs-{it.get('note_id', '')}",
            "platform": PLATFORM,
            "channel": CHANNEL,
            "title": it.get("title", ""),
            "author": it.get("author", ""),
            "author_id": it.get("author_id", ""),
            "url": it.get("url", ""),
            "publish_time": _ts_to_date(it.get("time", "")),
            "metrics": {
                "likes": _to_int(it.get("liked_count", 0)),
                "collects": _to_int(it.get("collected_count", 0)),
                "comments": _to_int(it.get("comment_count", 0)),
                "shares": _to_int(it.get("share_count", 0)),
            },
            "media_type": "note",
            "text": (it.get("title", "") + "\n" + it.get("desc", "")).strip(),
        })
    return items


def fetch_note(url: str) -> tuple[str, str]:
    """取单篇笔记完整正文 + 发布时间，失败返回 ("", "")。

    发布时间来自 note 详情的 upload_time（已规范化为 YYYY-MM-DD HH:MM:SS），取前 10 位日期。
    """
    result = _run_cli(["note", url])
    if not result.get("success"):
        return "", ""
    note = result.get("note") or {}
    desc = note.get("desc", "")
    publish = str(note.get("upload_time", ""))[:10]  # YYYY-MM-DD
    return desc, publish


def dedup(items: list[dict]) -> list[dict]:
    """按 note_id 去重，重复保留互动量最高的一条。"""
    seen: dict[str, dict] = {}
    for it in items:
        key = it["id"]
        likes = it["metrics"]["likes"]
        if key not in seen or likes > seen[key]["metrics"]["likes"]:
            seen[key] = it
    return list(seen.values())


def main() -> None:
    parser = argparse.ArgumentParser(description="L1 小红书采集（封装 Spider_XHS）")
    parser.add_argument("--queries", required=True, help="逗号分隔的搜索关键词")
    parser.add_argument("--num", type=int, default=8, help="每个关键词采集数量（默认 8）")
    parser.add_argument("--sort", choices=["general", "latest", "hot", "comment", "collect"],
                        default="hot", help="排序方式（默认 hot 最多点赞）")
    parser.add_argument("--with-note", action="store_true", help="逐篇调用 note 补完整正文（较慢）")
    parser.add_argument("--note-limit", type=int, default=15, help="补正文的笔记数量上限（默认 15）")
    parser.add_argument("--out", help="结果输出到 JSON 文件路径（可选）")
    args = parser.parse_args()

    if not XHS_CLI.exists():
        print(json.dumps({"success": False, "msg": f"未找到 Spider_XHS: {XHS_CLI}"},
                         ensure_ascii=False, indent=2))
        sys.exit(1)

    queries = [q.strip() for q in args.queries.split(",") if q.strip()]
    all_items: list[dict] = []
    errors: list[str] = []

    for q in queries:
        items = search(q, args.num, args.sort)
        all_items.extend(items)
        if not items:
            errors.append(f"关键词「{q}」无结果")

    # 去重（保留互动量最高）
    items = dedup(all_items)

    # 补正文 + 发布时间
    if args.with_note:
        for i, it in enumerate(items[:args.note_limit]):
            if it["url"]:
                desc, publish = fetch_note(it["url"])
                if desc:
                    it["text"] = (it["title"] + "\n" + desc).strip()
                if publish:
                    it["publish_time"] = publish
                time.sleep(0.5)  # 限速，避免风控
                print(f"[{i+1}/{min(len(items), args.note_limit)}] 已补正文: {it['title'][:30]}",
                      file=sys.stderr)

    payload = {
        "success": True,
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "platform": PLATFORM,
        "channel": CHANNEL,
        "queries": queries,
        "count": len(items),
        "errors": errors,
        "items": items,
    }

    out_json = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(out_json, encoding="utf-8")
        print(f"已写入 {args.out}", file=sys.stderr)
    print(out_json)


if __name__ == "__main__":
    main()
