#!/usr/bin/env python3
# encoding: utf-8
"""B站内容提取 CLI：免登录搜索 + 登录态字幕转文字。

给 L1 采集直接调用，也可单独当命令行工具用。全部零付费、只依赖 requests。

子命令
------
  collect   多关键词搜索 + 详情补全 → 统一候选清单 JSON（L1 主入口）
  search    单关键词搜索 → 原始条目 JSON（排障/调参用）
  view      单个视频详情（简介全文、cid、统计）
  url       生成 wbi 签名的 player 地址，交给登录态浏览器打开
  sub       player JSON → 带 [mm:ss] 的字幕文本，可回写候选清单
  tracks    列出某视频的字幕轨（判断有没有 ai-zh）

示例
----
  # L1 采集
  python tools/bilibili/bili_cli.py collect \
      --queries "云南旅游攻略,云南自驾攻略" --num 8 --detail-limit 6 \
      --must-contain "云南,大理,丽江,昆明" --out bili_candidates.json

  # 取字幕（三步）
  python tools/bilibili/bili_cli.py url --bvid BV1bx7rztENR
  #   → 浏览器登录态打开打印出的地址，全选复制，落盘 _player.json
  python tools/bilibili/bili_cli.py sub --bvid BV1bx7rztENR \
      --player-json _player.json --candidates bili_candidates.json

接口现状（2026-12 实测，别踩回头路）
------------------------------------
  · 搜索 x/web-interface/search/type 只需首页下发的 buvid3，**不需要登录**。
  · 字幕轨只对登录态返回；且普通 x/player/v2 的 subtitle_url 已是空串，
    必须走 x/player/wbi/v2（w_rid 签名，签名本身不需要 Cookie，用 `url` 子命令生成）。
  · need_login_subtitle:true 才是没登录；false 且 subtitles:[] 表示该视频没有 AI 字幕。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlencode

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36")
REFERER = "https://www.bilibili.com/"

API_SEARCH = "https://api.bilibili.com/x/web-interface/search/type"
API_VIEW = "https://api.bilibili.com/x/web-interface/view"
API_NAV = "https://api.bilibili.com/x/web-interface/nav"
API_PLAYER = "https://api.bilibili.com/x/player/v2"
API_PLAYER_WBI = "https://api.bilibili.com/x/player/wbi/v2"
API_PLAYURL = "https://api.bilibili.com/x/player/playurl"

PLATFORM = "bilibili"
CHANNEL = "bili_search"

# wbi 混淆表（B站前端固定表，2026-12 实测有效）
MIXIN_TABLE = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
               33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61,
               26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36,
               20, 34, 44, 52]

# 攻略味词表：按播放排会混进大量猎奇/风景片，这些词用来把「可执行的攻略」顶上来
GUIDE_WORDS = ("攻略", "行程", "路线", "日游", "几日", "天几晚", "天晚", "人均", "预算",
               "花费", "避坑", "门票", "住宿", "自驾", "自由行", "环线", "怎么玩", "玩转",
               "保姆级", "省钱", "清单", "必去", "推荐")

_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_ENTITIES = {"&amp;": "&", "&quot;": '"', "&#39;": "'", "&lt;": "<", "&gt;": ">"}


# ============ 通用小工具 ============

def _clean(text) -> str:
    """去掉搜索结果的 <em class="keyword"> 高亮标签，反转义常见实体。"""
    s = _TAG_RE.sub("", str(text or ""))
    for k, v in _ENTITIES.items():
        s = s.replace(k, v)
    return s.strip()


def _to_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _ts_to_date(ts) -> str:
    """秒级时间戳 → YYYY-MM-DD（东八区）；非法返回空串。"""
    n = _to_int(ts)
    if n <= 0:
        return ""
    try:
        return datetime.fromtimestamp(n, tz=timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    except (ValueError, OSError, OverflowError):
        return ""


def _dur_to_sec(raw) -> int:
    """把 "11:28" / "1:02:03" / 688 统一成秒。"""
    if isinstance(raw, (int, float)):
        return int(raw)
    parts = [p for p in str(raw or "").split(":") if p != ""]
    if not parts:
        return 0
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return 0
    sec = 0
    for n in nums:
        sec = sec * 60 + n
    return sec


def new_session() -> requests.Session:
    """建会话并访问首页拿 buvid3 —— 没有它搜索接口会返回 -412 风控。"""
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Referer": REFERER,
                      "Accept": "application/json, text/plain, */*"})
    try:
        s.get(REFERER, timeout=20)
    except requests.RequestException as e:
        print(f"[warn] 首页预热失败（可能仍可用）: {e}", file=sys.stderr)
    return s


# ============ wbi 签名 ============

def wbi_mixin() -> str:
    """取 img_key + sub_key 按混淆表重排，得到 32 位 mixin key（不需要登录）。"""
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Referer": REFERER})
    s.get(REFERER, timeout=20)
    img = (s.get(API_NAV, timeout=20).json().get("data") or {}).get("wbi_img") or {}
    ik = img.get("img_url", "").rsplit("/", 1)[-1].split(".")[0]
    sk = img.get("sub_url", "").rsplit("/", 1)[-1].split(".")[0]
    if not ik or not sk:
        raise SystemExit("拿不到 wbi_img（接口改版或风控），无法签名")
    return "".join((ik + sk)[i] for i in MIXIN_TABLE)[:32]


def signed_player_url(aid: int, cid: int, bvid: str) -> str:
    """生成 wbi 签名的 player 地址，交给登录态浏览器打开。"""
    params = {"aid": aid, "cid": cid, "bvid": bvid, "wts": int(time.time())}
    query = urlencode({k: str(params[k]) for k in sorted(params)})
    w_rid = hashlib.md5((query + wbi_mixin()).encode()).hexdigest()
    return f"{API_PLAYER_WBI}?{query}&w_rid={w_rid}"


# ============ 搜索 / 详情 ============

def search(session: requests.Session, query: str, num: int, order: str) -> tuple[list[dict], str]:
    """单关键词搜索，返回 (原始结果列表, 错误信息)。"""
    page_size = 20
    pages = max(1, (num + page_size - 1) // page_size)
    out: list[dict] = []
    for page in range(1, pages + 1):
        params = {"search_type": "video", "keyword": query, "page": page, "order": order}
        data = None
        for attempt in range(3):
            try:
                data = session.get(API_SEARCH, params=params, timeout=25).json()
            except (requests.RequestException, ValueError) as e:
                if attempt == 2:
                    return out, f"关键词「{query}」请求失败: {e}"
                time.sleep(1.0 + attempt)
                continue
            if data.get("code") == 0:
                break
            # -412 / -352 都是风控，重建会话（换 buvid3）再试
            if data.get("code") in (-412, -352) and attempt < 2:
                time.sleep(2.0 + attempt * 2)
                session = new_session()
                continue
            return out, f"关键词「{query}」接口异常: {data.get('code')} {data.get('message')}"
        if not data or data.get("code") != 0:
            continue
        out.extend((data.get("data") or {}).get("result") or [])
        if len(out) >= num:
            break
        time.sleep(0.4)
    return out[:num], ""


def view_detail(session: requests.Session, bvid: str) -> dict:
    """view 接口：补全简介、cid、统计。失败返回空 dict。"""
    try:
        data = session.get(API_VIEW, params={"bvid": bvid}, timeout=25).json()
    except (requests.RequestException, ValueError):
        return {}
    if data.get("code") != 0:
        return {}
    return data.get("data") or {}


def _guide_hits(text: str) -> int:
    """命中的攻略词种类数（0-4 封顶），用于把可执行攻略顶到前面。"""
    t = text or ""
    return min(4, sum(1 for w in GUIDE_WORDS if w in t))


def build_item(raw: dict, det: dict) -> dict:
    """把搜索结果 + 详情拼成统一候选条目（schema 与小红书通道一致）。"""
    bvid = det.get("bvid") or raw.get("bvid") or ""
    stat = det.get("stat") or {}
    pages = det.get("pages") or []
    cid = pages[0].get("cid") if pages else 0
    title = _clean(det.get("title") or raw.get("title"))
    desc = _clean(det.get("desc") or raw.get("description"))
    owner = det.get("owner") or {}
    return {
        "id": f"bili-{bvid}",
        "platform": PLATFORM,
        "channel": CHANNEL,
        "title": title,
        "author": owner.get("name") or _clean(raw.get("author")),
        "author_id": str(owner.get("mid") or raw.get("mid") or ""),
        "url": f"https://www.bilibili.com/video/{bvid}",
        "publish_time": _ts_to_date(det.get("pubdate") or raw.get("pubdate")),
        "metrics": {
            "likes": _to_int(stat.get("like", raw.get("like"))),
            "collects": _to_int(stat.get("favorite", raw.get("favorites"))),
            "comments": _to_int(stat.get("reply", raw.get("review"))),
            "shares": _to_int(stat.get("share")),
            "plays": _to_int(stat.get("view", raw.get("play"))),
            "danmaku": _to_int(stat.get("danmaku", raw.get("video_review"))),
        },
        "media_type": "video",
        "bvid": bvid,
        "aid": _to_int(det.get("aid") or raw.get("aid")),
        "cid": _to_int(cid),
        "pages": len(pages) or _to_int(det.get("videos")) or 1,
        "duration_sec": _to_int(det.get("duration") or _dur_to_sec(raw.get("duration"))),
        "desc": desc,
        "text": (title + "\n" + desc).strip(),
        "guide_hits": _guide_hits(title + " " + desc),
        "has_subtitle": False,
    }


def _rank_key(item: dict) -> float:
    """排序键：播放为主、点赞为辅，再加攻略词加成。

    B站「播放最多」里猎奇向视频占优，纯按播放会挑出风景片而非行程攻略；
    攻略词每命中一类 +2 分，能把「保姆级/几天几晚/避坑/人均」这类内容顶上来。
    """
    m = item.get("metrics") or {}
    return ((_to_int(m.get("plays")) ** 0.5)
            + (_to_int(m.get("likes")) ** 0.5) * 0.5
            + 2.0 * _to_int(item.get("guide_hits")))


# ============ 字幕 ============

def load_flat(path: str) -> dict:
    """读浏览器复制出来的 JSON：先压平换行（复制会把视觉换行带进纯文本节点）。"""
    raw = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    try:
        return json.loads(re.sub(r"\r?\n", "", raw))
    except json.JSONDecodeError:
        # 兜底：剪贴板里可能混进页面其它文字，截取第一个 { 到最后一个 }
        i, j = raw.find("{"), raw.rfind("}")
        if i >= 0 and j > i:
            return json.loads(re.sub(r"\r?\n", "", raw[i:j + 1]))
        raise


def pick_track(data: dict) -> dict | None:
    """挑中文轨；只有 ai-en（中文音轨的机器英译）时返回 None。"""
    subs = (((data.get("data") or {}).get("subtitle") or {}).get("subtitles")) or []
    if not subs:
        return None
    chinese = [s for s in subs if str(s.get("lan", "")).startswith("ai-zh") or s.get("lan") == "zh-CN"]
    if chinese:
        chinese.sort(key=lambda s: s.get("ai_status", 0), reverse=True)
        return chinese[0]
    only = subs[0]
    if only.get("lan") == "ai-en":
        return None
    return only


def fetch_cues(track: dict) -> list:
    url = track.get("subtitle_url") or ""
    if not url:
        raise SystemExit(
            "字幕轨存在但 subtitle_url 为空：普通 player/v2 已不再下发字幕地址，"
            "改用 `url` 子命令生成 wbi 签名地址，交给浏览器登录态打开后再复制")
    if url.startswith("//"):
        url = "https:" + url
    r = requests.get(url, headers={"User-Agent": UA, "Referer": REFERER}, timeout=30)
    r.raise_for_status()
    return (r.json().get("body") or [])


def mmss(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60:02d}:{sec % 60:02d}"


def build_text(cues: list, min_gap: float) -> tuple[str, int]:
    """按停顿分段，段首打 [mm:ss]。返回 (正文, 段数)。"""
    paras, cur, start, prev_end = [], [], None, None
    for c in cues:
        text = (c.get("content") or "").strip()
        if not text:
            continue
        if prev_end is not None and c["from"] - prev_end > min_gap and cur:
            paras.append((start, "".join(cur)))
            cur, start = [], None
        if start is None:
            start = c["from"]
        cur.append(text)
        prev_end = c["to"]
    if cur:
        paras.append((start, "".join(cur)))
    return "\n\n".join(f"[{mmss(a)}] {p}" for a, p in paras), len(paras)


def stats(cues: list) -> dict:
    if not cues:
        return {}
    raw = "".join(c.get("content") or "" for c in cues)
    chars = len(re.sub(r"\s", "", raw))
    span = max(cues[-1]["to"] - cues[0]["from"], 1)
    dups = sum(1 for a, b in zip(cues, cues[1:])
               if (a.get("content") or "").strip() and a.get("content") == b.get("content"))
    return {
        "cues": len(cues),
        "chars": chars,
        "chars_per_sec": round(chars / span, 2),
        "dup_ratio": round(dups / len(cues), 4),
    }


def resolve_ids(bvid: str, aid: int | None, cid: int | None) -> tuple[int, int]:
    """缺 aid/cid 时用 view 接口补（免登录）。"""
    if aid and cid:
        return aid, cid
    r = requests.get(API_VIEW, params={"bvid": bvid},
                     headers={"User-Agent": UA, "Referer": REFERER}, timeout=25)
    data = (r.json() or {}).get("data") or {}
    pages = data.get("pages") or []
    return int(data.get("aid") or 0), int(cid or (pages[0]["cid"] if pages else 0))


def mark_candidates(path: str, bvid: str, *, has_subtitle: bool, status: str,
                    transcript: str = "", max_chars: int = 8000,
                    stats_: dict | None = None) -> None:
    """回写候选清单：字幕在前（贴原文），简介在后（补结构化清单）。"""
    p = Path(path)
    if not p.exists():
        print(f"[warn] 候选文件不存在，跳过回写: {path}", file=sys.stderr)
        return
    payload = json.loads(p.read_text(encoding="utf-8"))
    items = payload.get("items") if isinstance(payload, dict) else payload
    hit = False
    for it in items or []:
        if it.get("bvid") != bvid and it.get("id") != f"bili-{bvid}":
            continue
        hit = True
        it["has_subtitle"] = has_subtitle
        it["subtitle_status"] = status
        if has_subtitle and transcript:
            cut = transcript[:max_chars]
            tail = "" if len(transcript) <= max_chars else "\n\n（字幕过长已截断）"
            desc = (it.get("desc") or "").strip()
            if desc in {"-", "—", "无"}:
                desc = ""
            it["text"] = "\n\n".join(x for x in [
                cut + tail,
                ("【视频简介】\n" + desc) if desc else "",
            ] if x)
            it["subtitle_chars"] = len(transcript)
            it["subtitle_paragraphs"] = (stats_ or {}).get("cues", 0)
    if hit:
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[ok] 已回写 {path}", file=sys.stderr)
    else:
        print(f"[warn] 候选清单里没找到 {bvid}", file=sys.stderr)


# ============ 关键帧（画面通道） ============

def playurl(session: requests.Session, bvid: str, cid: int, qn: int = 64) -> tuple[str, int]:
    """取可直连的 mp4 地址（fnval=1 走 durl，单文件）。返回 (url, 实际清晰度)。

    免登录一般只能拿到 64（720p）；1080p 要登录态，但 playurl 需要 Cookie，
    脚本拿不到 —— 720p 足够读画面上的文字，不要为画质折腾。
    """
    data = session.get(API_PLAYURL, params={"bvid": bvid, "cid": cid, "qn": qn,
                                           "fnval": 1, "fourk": 1}, timeout=25).json()
    if data.get("code") != 0:
        raise SystemExit(f"playurl 异常: {data.get('code')} {data.get('message')}")
    d = data.get("data") or {}
    durl = d.get("durl") or []
    if not durl:
        raise SystemExit("playurl 没有返回 durl（可能是付费/番剧内容）")
    return durl[0]["url"], _to_int(d.get("quality"))


def grab_frame(url: str, ts: int, dst: Path) -> bool:
    """用 ffmpeg 直接对远程流定位抽帧（HTTP Range 秒开，不用下整片）。"""
    r = subprocess.run(
        ["ffmpeg", "-loglevel", "error",
         "-user_agent", UA,
         "-headers", f"Referer: {REFERER}\r\n",
         "-ss", str(ts), "-i", url,
         "-frames:v", "1", "-y", str(dst)],
        capture_output=True,
    )
    if r.returncode != 0 or not dst.exists():
        print(f"[warn] 抽帧失败 t={ts}s: {r.stderr.decode('utf-8', 'ignore')[:120]}",
              file=sys.stderr)
        return False
    return True


def points_from_sub(path: str, step: int, duration: int, max_n: int) -> list[int]:
    """从字幕文本的 [mm:ss] 段落起点取时间点，空档补齐后均匀降采样。

    实测坑：连续口播（有背景音乐垫着）的 cue 之间几乎没有 >1s 的停顿，
    整段会被并成一个大段落——17 分钟的片子只切出 2 个段落起点。
    所以段落起点只能当「锚点」，中间必须按 step 补点，否则抽帧会全挤在头尾。
    """
    stamps = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"\[(\d+):(\d+)\]", line.strip())
        if m:
            stamps.append(int(m.group(1)) * 60 + int(m.group(2)))
    if duration:
        stamps = [t for t in stamps if t <= duration]
    if not stamps:
        return []

    # 1) 段落起点 + 空档补点
    filled = [stamps[0]]
    for t in stamps[1:]:
        prev = filled[-1]
        while t - prev > 2 * step:
            prev += step
            filled.append(prev)
        filled.append(t)

    # 2) 超过上限就均匀降采样（保住首尾，中间等距抽）
    if len(filled) <= max_n:
        return filled
    if max_n <= 1:
        return filled[:1]
    idx = [round(i * (len(filled) - 1) / (max_n - 1)) for i in range(max_n)]
    return sorted({filled[i] for i in idx})


# ============ 子命令 ============

def cmd_frames(args) -> None:
    aid, cid = resolve_ids(args.bvid, args.aid, args.cid)
    session = new_session()
    dur = args.duration
    if not dur:
        det = view_detail(session, args.bvid)
        dur = _to_int(det.get("duration"))
        if not cid:
            pages = det.get("pages") or []
            cid = _to_int(pages[0].get("cid")) if pages else 0

    if args.points:
        points = [int(x) for x in args.points.split(",") if x.strip()]
    elif args.from_sub:
        points = points_from_sub(args.from_sub, args.step, dur, args.max_frames)
    else:
        step = args.step
        points = list(range(step // 2, dur or step * 4, step))[:args.max_frames]

    if not points:
        raise SystemExit("没有可抽的时间点：检查 --points / --from-sub 是否有效")

    url, quality = playurl(session, args.bvid, cid, args.qn)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    made = []
    for ts in points:
        dst = out_dir / f"f_{ts:05d}.png"
        if grab_frame(url, ts, dst):
            made.append({"ts": ts, "mmss": mmss(ts), "file": str(dst.resolve())})

    if not made:
        print(json.dumps({"ok": False, "bvid": args.bvid, "error": "全部抽帧失败"},
                         ensure_ascii=False, indent=2))
        sys.exit(1)

    manifest = {
        "ok": True, "bvid": args.bvid, "aid": aid, "cid": cid,
        "quality": quality, "duration": dur, "count": len(made),
        "frames": made,
        "hint": ("下一步：用 ViewImage 批量读这些帧（一次 3-4 张），只取画面上的文字"
                 "（路线图、行程表、价格、店名、门票），读到后写入 txt 再用 `visual` 回写候选。"),
    }
    mp = out_dir / "frames.json"
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


def cmd_visual(args) -> None:
    """把 ViewImage 读到的画面文字回写候选清单（与字幕并列，不覆盖）。"""
    visual = Path(args.text).read_text(encoding="utf-8", errors="replace").strip()
    if not visual:
        raise SystemExit(f"画面文字文件为空: {args.text}")
    if not args.candidates:
        print(visual)
        return
    p = Path(args.candidates)
    payload = json.loads(p.read_text(encoding="utf-8"))
    items = payload.get("items") if isinstance(payload, dict) else payload
    hit = False
    for it in items or []:
        if it.get("bvid") != args.bvid and it.get("id") != f"bili-{args.bvid}":
            continue
        hit = True
        it["has_visual"] = True
        it["visual_chars"] = len(visual)
        it["visual_frames"] = args.frames
        base = (it.get("text") or "").strip()
        # 画面文字接在字幕/简介之后，单独成节，便于 L2 抽取时区分来源
        it["text"] = "\n\n".join(x for x in [base, "【画面文字】\n" + visual] if x)
    if not hit:
        print(f"[warn] 候选清单里没找到 {args.bvid}", file=sys.stderr)
        sys.exit(1)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "bvid": args.bvid, "visual_chars": len(visual),
                      "frames": args.frames, "written": str(p)}, ensure_ascii=False, indent=2))


def cmd_collect(args) -> None:
    queries = [q.strip() for q in args.queries.split(",") if q.strip()]
    must = [w.strip() for w in args.must_contain.split(",") if w.strip()]
    session = new_session()
    errors: list[str] = []
    seen: dict[str, dict] = {}

    for q in queries:
        raws, err = search(session, q, args.num, args.order)
        if err:
            errors.append(err)
        kept = 0
        for raw in raws:
            bvid = raw.get("bvid") or ""
            if not bvid or bvid in seen:
                continue
            dur = _dur_to_sec(raw.get("duration"))
            if dur and (dur < args.min_duration or dur > args.max_duration):
                continue
            # 地名过滤：B站综合搜索常串味（搜云南出重庆攻略）
            if must:
                blob = _clean(raw.get("title")) + " " + _clean(raw.get("description"))
                if not any(w in blob for w in must):
                    continue
            seen[bvid] = raw
            kept += 1
        print(f"[search] {q}: 命中 {len(raws)} 条，过滤后新增 {kept} 条", file=sys.stderr)
        time.sleep(0.5)

    if not seen:
        payload = {"success": False, "platform": PLATFORM, "channel": CHANNEL,
                   "queries": queries, "count": 0,
                   "errors": errors or ["无可用结果"], "items": []}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        sys.exit(1)

    # 先按「播放 + 攻略词」粗排，只给靠前的 detail-limit 条补详情（省请求）
    raw_by_bvid = {raw["bvid"]: raw for raw in seen.values()}
    provisional = [build_item(raw, {}) for raw in raw_by_bvid.values()]
    provisional.sort(key=_rank_key, reverse=True)

    items: list[dict] = []
    for i, it in enumerate(provisional):
        if i < args.detail_limit:
            det = view_detail(session, it["bvid"])
            time.sleep(0.4)
            items.append(build_item(raw_by_bvid[it["bvid"]], det))
        else:
            items.append(it)
        print(f"[detail] {i + 1}/{len(provisional)} {items[-1]['title'][:28]}", file=sys.stderr)

    items.sort(key=_rank_key, reverse=True)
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


def cmd_search(args) -> None:
    session = new_session()
    raws, err = search(session, args.keyword, args.num, args.order)
    items = [{
        "bvid": r.get("bvid"),
        "aid": r.get("aid"),
        "title": _clean(r.get("title")),
        "author": _clean(r.get("author")),
        "play": _to_int(r.get("play")),
        "like": _to_int(r.get("like")),
        "duration": r.get("duration"),
        "duration_sec": _dur_to_sec(r.get("duration")),
        "pubdate": _ts_to_date(r.get("pubdate")),
        "desc": _clean(r.get("description")),
    } for r in raws]
    print(json.dumps({"ok": not err, "keyword": args.keyword, "error": err,
                      "count": len(items), "items": items}, ensure_ascii=False, indent=2))


def cmd_view(args) -> None:
    session = new_session()
    det = view_detail(session, args.bvid)
    if not det:
        print(json.dumps({"ok": False, "bvid": args.bvid, "error": "view 接口无数据"},
                         ensure_ascii=False, indent=2))
        sys.exit(1)
    pages = det.get("pages") or []
    print(json.dumps({
        "ok": True,
        "bvid": det.get("bvid"),
        "aid": det.get("aid"),
        "title": _clean(det.get("title")),
        "owner": (det.get("owner") or {}).get("name"),
        "duration": det.get("duration"),
        "pubdate": _ts_to_date(det.get("pubdate")),
        "desc": _clean(det.get("desc")),
        "stat": det.get("stat"),
        "pages": [{"page": p.get("page"), "cid": p.get("cid"),
                   "duration": p.get("duration"), "part": p.get("part")} for p in pages],
    }, ensure_ascii=False, indent=2))


def cmd_url(args) -> None:
    aid, cid = resolve_ids(args.bvid, args.aid, args.cid)
    print(signed_player_url(aid, cid, args.bvid))


def cmd_tracks(args) -> None:
    aid, cid = resolve_ids(args.bvid, args.aid, args.cid)
    if args.player_json:
        data = load_flat(args.player_json)
        source = "player-json"
    else:
        r = requests.get(API_PLAYER, params={"aid": aid, "cid": cid},
                         headers={"User-Agent": UA, "Referer": f"{REFERER}video/{args.bvid}"},
                         timeout=25)
        data = r.json()
        source = "api-direct"
    sub = ((data.get("data") or {}).get("subtitle") or {})
    tracks = sub.get("subtitles") or []
    print(json.dumps({
        "bvid": args.bvid, "aid": aid, "cid": cid, "source": source,
        # need_login_subtitle 在 data 顶层：true 是没登录，false 且无轨才是视频本身没字幕
        "need_login_subtitle": (data.get("data") or {}).get("need_login_subtitle"),
        "tracks": [{"lan": t.get("lan"), "lan_doc": t.get("lan_doc"),
                    "ai_status": t.get("ai_status"),
                    "has_url": bool(t.get("subtitle_url"))} for t in tracks],
    }, ensure_ascii=False, indent=2))


def cmd_sub(args) -> None:
    aid, cid = resolve_ids(args.bvid, args.aid, args.cid)

    if args.player_json:
        data = load_flat(args.player_json)
        source = "player-json"
    else:
        r = requests.get(API_PLAYER, params={"aid": aid, "cid": cid},
                         headers={"User-Agent": UA, "Referer": f"{REFERER}video/{args.bvid}"},
                         timeout=25)
        data = r.json()
        source = "api-direct"

    tracks = (((data.get("data") or {}).get("subtitle") or {}).get("subtitles")) or []
    track = pick_track(data)
    if not track:
        reason = "只有 ai-en 轨（中文音轨的机器英译，不能当底稿）" if tracks else (
            "无字幕轨：未登录，或该视频确实没有 AI 字幕")
        print(json.dumps({"ok": False, "bvid": args.bvid, "reason": reason,
                          "action": "保留「标题+简介」兜底，或换一条视频", "source": source},
                         ensure_ascii=False, indent=2))
        if args.candidates:
            mark_candidates(args.candidates, args.bvid, has_subtitle=False, status=reason)
        sys.exit(2)

    try:
        cues = fetch_cues(track)
    except Exception as e:  # 签名 URL 过期、网络抖动都归到这里，别抛栈
        reason = f"字幕下载失败: {type(e).__name__}: {e}"
        print(json.dumps({"ok": False, "bvid": args.bvid, "reason": reason,
                          "action": "重新抓一次 player JSON（签名 URL 有时效）", "source": source},
                         ensure_ascii=False, indent=2))
        if args.candidates:
            mark_candidates(args.candidates, args.bvid, has_subtitle=False, status=reason)
        sys.exit(3)

    body, paras = build_text(cues, args.min_gap)
    st = stats(cues)
    if args.out_txt:
        Path(args.out_txt).write_text(body + "\n", encoding="utf-8")

    if args.candidates:
        mark_candidates(args.candidates, args.bvid, has_subtitle=True,
                        status=f"{track.get('lan')} / {track.get('lan_doc', '')}",
                        transcript=body, max_chars=args.max_chars, stats_=st)

    print(json.dumps({
        "ok": True, "bvid": args.bvid, "aid": aid, "cid": cid, "source": source,
        "track": f"{track.get('lan')} / {track.get('lan_doc', '')}",
        "paragraphs": paras, **st, "out_txt": args.out_txt or "",
        "verdict": ("重复率 0 而字秒比偏高 = 本身语速快，正常处理"
                    if st.get("dup_ratio", 1) < 0.02 and st.get("chars_per_sec", 0) > 5
                    else "指标正常"),
    }, ensure_ascii=False, indent=2))


# ============ 入口 ============

def main() -> None:
    ap = argparse.ArgumentParser(
        prog="bili_cli", description="B站内容提取（免登录搜索 + 登录态字幕）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="子命令：collect / search / view / url / sub / tracks")
    sub_p = ap.add_subparsers(dest="cmd", required=True)

    p = sub_p.add_parser("collect", help="多关键词搜索 + 详情补全 → 统一候选清单")
    p.add_argument("--queries", required=True, help="逗号分隔的搜索关键词")
    p.add_argument("--num", type=int, default=8, help="每个关键词取多少条（默认 8）")
    p.add_argument("--order", default="totalrank",
                   choices=["totalrank", "click", "pubdate", "dm", "stow"],
                   help="排序：totalrank 综合（默认，最贴攻略意图）/ click 播放 / pubdate 最新 / stow 收藏")
    p.add_argument("--min-duration", type=int, default=60, help="最短时长秒（默认 60）")
    p.add_argument("--max-duration", type=int, default=3600, help="最长时长秒（默认 3600）")
    p.add_argument("--detail-limit", type=int, default=12, help="补详情的条数上限（默认 12）")
    p.add_argument("--must-contain", default="",
                   help="逗号分隔的地名/主题词，标题或简介至少命中一个才保留")
    p.add_argument("--out", help="结果输出到 JSON 文件路径")
    p.set_defaults(func=cmd_collect)

    p = sub_p.add_parser("search", help="单关键词搜索（排障用）")
    p.add_argument("keyword")
    p.add_argument("--num", type=int, default=10)
    p.add_argument("--order", default="totalrank",
                   choices=["totalrank", "click", "pubdate", "dm", "stow"])
    p.set_defaults(func=cmd_search)

    p = sub_p.add_parser("view", help="单个视频详情")
    p.add_argument("bvid")
    p.set_defaults(func=cmd_view)

    for name, func, helptext in (("url", cmd_url, "生成 wbi 签名的 player 地址"),
                                 ("tracks", cmd_tracks, "列出字幕轨")):
        p = sub_p.add_parser(name, help=helptext)
        p.add_argument("--bvid", required=True)
        p.add_argument("--aid", type=int)
        p.add_argument("--cid", type=int)
        if name == "tracks":
            p.add_argument("--player-json", help="已抓到的 player JSON（可省）")
        p.set_defaults(func=func)

    p = sub_p.add_parser("frames", help="抽关键帧（远程定位，不用下整片）")
    p.add_argument("--bvid", required=True)
    p.add_argument("--aid", type=int)
    p.add_argument("--cid", type=int)
    p.add_argument("--points", default="", help="逗号分隔的时间点（秒），优先于 --from-sub")
    p.add_argument("--from-sub", help="字幕文本，取其 [mm:ss] 段落起点作时间点")
    p.add_argument("--step", type=int, default=90, help="时间点最小间隔（秒，默认 90）")
    p.add_argument("--max-frames", type=int, default=8, help="最多抽几帧（默认 8，控成本）")
    p.add_argument("--qn", type=int, default=64, help="清晰度：64=720p（默认，免登录上限）/ 80=1080p")
    p.add_argument("--duration", type=int, default=0, help="视频时长秒（可省，自动取）")
    p.add_argument("--out", default="frames", help="输出目录（默认 frames/）")
    p.set_defaults(func=cmd_frames)

    p = sub_p.add_parser("visual", help="把读到的画面文字回写候选清单")
    p.add_argument("--bvid", required=True)
    p.add_argument("--text", required=True, help="画面文字 txt（ViewImage 读帧后写入）")
    p.add_argument("--candidates", help="候选清单 JSON")
    p.add_argument("--frames", type=int, default=0, help="本次读了几帧（记录用）")
    p.set_defaults(func=cmd_visual)

    p = sub_p.add_parser("sub", help="player JSON → 字幕文本（可回写候选清单）")
    p.add_argument("--bvid", required=True)
    p.add_argument("--player-json", help="浏览器登录态复制下来的 player JSON 文件")
    p.add_argument("--aid", type=int)
    p.add_argument("--cid", type=int)
    p.add_argument("--candidates", help="候选清单 JSON，解析成功后回写 text")
    p.add_argument("--out-txt", help="字幕文本另存为 txt")
    p.add_argument("--max-chars", type=int, default=8000, help="回写时字幕截断上限（默认 8000）")
    p.add_argument("--min-gap", type=float, default=1.0, help="超过该间隔另起一段（秒）")
    p.set_defaults(func=cmd_sub)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
