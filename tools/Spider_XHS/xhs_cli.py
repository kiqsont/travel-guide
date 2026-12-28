# encoding: utf-8
"""Spider_XHS 的命令行封装，供旅游攻略 skill 调用。

用法：
  python xhs_cli.py search <关键词> [--num 10] [--sort hot|latest|general|collect] [--login cookie|qrcode]
  python xhs_cli.py note <笔记链接> [--login cookie|qrcode]

输出：结构化 JSON 到 stdout（日志走 stderr，互不干扰）。

登录方式：
  - cookie：从 .env 读取 COOKIES（需含 a1 + web_session），一次性配置、长期复用。
  - qrcode：本地生成二维码，用小红书 App 扫码（需交互式终端）。
"""
from __future__ import annotations

import argparse
import json
import sys

from loguru import logger

# 关闭 loguru 默认输出，避免污染 stdout 的 JSON。
logger.remove()


def _get_auth(login_type: str):
    from xhs_utils.xhs_pc import XHSPcAuth
    from xhs_utils.common_util import load_env

    if login_type == "cookie":
        cookies = load_env()
        if not cookies:
            raise RuntimeError("cookie 模式需要在 tools/Spider_XHS/.env 中填写 COOKIES")
        return XHSPcAuth.from_cookie(cookies)
    if login_type == "qrcode":
        return XHSPcAuth.from_qrcode_login(show_in_terminal=True)
    raise ValueError("login_type 只支持 cookie / qrcode")


def _build_note_url(note_id: str, xsec_token: str = "") -> str:
    base = f"https://www.xiaohongshu.com/explore/{note_id}"
    if xsec_token:
        base += f"?xsec_token={xsec_token}"
    return base


def _safe_get(mapping, *keys, default=""):
    for key in keys:
        if isinstance(mapping, dict) and key in mapping and mapping[key] is not None:
            mapping = mapping[key]
        else:
            return default
    return mapping


def _to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def cmd_search(args) -> None:
    from apis.xhs_pc_apis import XHS_Apis

    auth = _get_auth(args.login)
    api = XHS_Apis(auth)

    sort_map = {"general": 0, "latest": 1, "hot": 2, "comment": 3, "collect": 4}
    sort_choice = sort_map.get(args.sort, 2)

    success, msg, notes = api.search_some_note(
        args.query,
        args.num,
        sort_type_choice=sort_choice,
    )

    items = []
    if success and notes:
        for n in notes:
            if not isinstance(n, dict) or n.get("model_type") != "note":
                continue
            card = n.get("note_card") or {}
            interact = card.get("interact_info") or {}
            user = card.get("user") or {}
            items.append({
                "note_id": n.get("id", ""),
                "url": _build_note_url(n.get("id", ""), n.get("xsec_token", "")),
                "title": card.get("display_title", ""),
                "desc": card.get("desc", ""),
                "author": user.get("nickname", "") or user.get("nick_name", ""),
                "author_id": user.get("user_id", ""),
                "note_type": card.get("type", ""),
                "liked_count": _to_int(interact.get("liked_count", 0)),
                "collected_count": _to_int(interact.get("collected_count", 0)),
                "comment_count": _to_int(interact.get("comment_count", 0)),
                "share_count": _to_int(interact.get("shared_count", 0)),
                "cover": (card.get("cover") or {}).get("url_default", ""),
                "time": card.get("time", "") or n.get("create_time", ""),
            })

    print(json.dumps(
        {"success": bool(success), "msg": str(msg), "count": len(items), "items": items},
        ensure_ascii=False, indent=2,
    ))


def cmd_note(args) -> None:
    from apis.xhs_pc_apis import XHS_Apis
    from xhs_utils.data_util import handle_note_info

    auth = _get_auth(args.login)
    api = XHS_Apis(auth)

    success, msg, info = api.get_note_info(args.url)
    if not success:
        print(json.dumps({"success": False, "msg": str(msg)}, ensure_ascii=False, indent=2))
        return

    try:
        note = info["data"]["items"][0]
    except (KeyError, IndexError, TypeError):
        print(json.dumps({"success": False, "msg": "笔记详情解析失败", "raw": info},
                         ensure_ascii=False, indent=2, default=str))
        return

    note["url"] = args.url
    note = handle_note_info(note)
    print(json.dumps({"success": True, "note": note}, ensure_ascii=False, indent=2, default=str))


def main() -> None:
    parser = argparse.ArgumentParser(description="Spider_XHS 采集 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_search = sub.add_parser("search", help="按关键词搜索笔记列表")
    p_search.add_argument("query", help="搜索关键词")
    p_search.add_argument("--num", type=int, default=10, help="采集数量（默认 10）")
    p_search.add_argument("--sort", choices=["general", "latest", "hot", "comment", "collect"],
                          default="hot", help="排序：hot 最多点赞 / collect 最多收藏 / latest 最新 / general 综合")
    p_search.add_argument("--login", choices=["cookie", "qrcode"], default="cookie")

    p_note = sub.add_parser("note", help="获取单篇笔记详情（含正文）")
    p_note.add_argument("url", help="笔记链接")
    p_note.add_argument("--login", choices=["cookie", "qrcode"], default="cookie")

    args = parser.parse_args()
    try:
        if args.cmd == "search":
            cmd_search(args)
        elif args.cmd == "note":
            cmd_note(args)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"success": False, "msg": str(e)}, ensure_ascii=False, indent=2))
        sys.exit(1)


if __name__ == "__main__":
    main()
