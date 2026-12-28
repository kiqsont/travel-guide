# encoding: utf-8
"""L2 筛选打分：硬过滤 + 软打分 + 初判价值，输出候选价值表 JSON。

用法：
  python l2_score.py --requirement req.json --candidates cand.json [--out valuation.json]

输入：
  --requirement  需求字段 JSON（destination / days / travel_style / month / budget / crowd 等）
  --candidates   候选清单 JSON（每篇含 extracted 结构化字段，由 LLM 抽取）

输出：
  --out 候选价值表 JSON（每篇含 hard_filter / scores / matched_dims / initial_value，
        并携带原文 text + extracted 全文，供人工审核直接看原文）。
  --qualified-out 合格候选全集 JSON（通过硬过滤、initial_value != "无" 的文章，
        含 text + extracted 全文，供 L3 直接引用，无需回查 candidates 或重新拉取）。

软打分权重（默认，可调）：玩法 0.35 / 出行类型 0.10 / 月份 0.15 / 预算 0.10 / 互动 0.15 / 时效 0.15；天数不再硬性 >=，支持 ±3 天浮动；月份软衰减（差 1 个月 0.8）；玩法缺失中性 0.5；非 UGC 互动按「权威度×信息量」；正文不足 200 字或未命中 ≥2 类信息视为「低信息量」。
"""
from __future__ import annotations

import argparse
import json
import math
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

# ============ 归一化定义 ============

# 玩法标签相近组：候选抽取值若命中某组，视为该玩法
# 注意：自驾/包车/报团等「出行方式」已移出玩法，归入 TRAVEL_TYPE_GROUPS（出行类型），避免玩法误判冲突
STYLE_GROUPS: dict[str, list[str]] = {
    "自由行": ["自由行", "自助游", "自由", "独立游"],
    "亲子": ["亲子", "带娃", "遛娃", "家庭游"],
    "情侣": ["情侣", "蜜月", "二人", "约会"],
    "闺蜜": ["闺蜜", "姐妹", "姐妹游"],
    "独自": ["独自", "一个人", "独行", "背包", "solo"],
    "摄影": ["摄影", "拍照", "出片", "旅拍"],
    "徒步": ["徒步", "户外", "登山", "爬山", "穿越", "徒步游"],
    "骑行": ["骑行", "骑车", "单车"],
    "露营": ["露营", "帐篷", "野营"],
    "度假": ["度假", "休闲", "躺平", "慢游"],
    "citywalk": ["citywalk", "城市漫步", "city walk"],
    "美食": ["美食", "吃货", "探店", "逛吃"],
    "穷游": ["穷游", "特种兵", "省钱", "低预算"],
}

# 出行类型（四种，独立于玩法）：自驾 / 公共交通 / 包车 / 报团
# 候选抽取值若命中某组，视为该类型
TRAVEL_TYPE_GROUPS: dict[str, list[str]] = {
    "自驾": ["自驾", "自驾游", "开车", "驾车", "租车", "取车"],
    "公共交通": ["公共交通", "公交", "地铁", "高铁", "动车", "火车", "班车", "大巴", "客车", "飞机", "航班", "机场", "打车", "出租车"],
    "包车": ["包车", "专车", "拼车", "司机", "代驾", "包司机", "包车游"],
    "报团": ["报团", "跟团", "团游", "旅行团", "一日团", "参团", "跟团游"],
}

# 季节 -> 月份
SEASON_MONTHS: dict[str, list[int]] = {
    "春": [3, 4, 5],
    "夏": [6, 7, 8],
    "秋": [9, 10, 11],
    "冬": [12, 1, 2],
}

# 预算档位别名
BUDGET_LEVELS = ["穷游", "经济", "中等", "舒适", "豪华"]
BUDGET_ALIASES: dict[str, list[str]] = {
    "穷游": ["穷游", "省钱", "低预算", "2000以内", "2千以内", "预算2千", "低消费"],
    "经济": ["经济", "平价", "性价比", "2-5千", "3000", "5000以内", "预算几千"],
    "中等": ["中等", "中等预算", "5千-1万", "5000-10000", "预算1万以内"],
    "舒适": ["舒适", "高端", "1-2万", "预算2万以内", "轻奢"],
    "豪华": ["豪华", "奢华", "2万以上", "不限预算", "高端定制"],
}

# 软打分权重（玩法/出行类型/月份/预算/互动/时效）
W_STYLE, W_TYPE, W_MONTH, W_BUDGET, W_ENGAGE, W_FRESH = 0.35, 0.10, 0.15, 0.10, 0.15, 0.15

# 初判「高」的 total 门槛；匹配维度展示门槛（单维分 ≥ 该值才列入 matched_dims）
HIGH_THRESHOLD = 0.6
MATCH_DIM_THRESHOLD = 0.8

# 商业/营销启发式标记（不参与打分，只提示人工降权）。命中即 commercial=true，
# 命中组名写入 commercial_hints。关键词偏保守，避免误伤正常攻略（如仅提「民宿/酒店」不判）。
COMMERCIAL_GROUPS: dict[str, list[str]] = {
    "招募组队": ["组队", "结伴", "拼团", "拼车", "领队", "带队", "私家团", "定制团"],
    "商业导流": ["联系我们", "联系电话", "加微信", "加V", "报名", "预约", "团购", "入驻", "合作", "点击链接", "扫码"],
    "导流指向": ["入群", "进群", "加群", "私信", "主页", "关注", "戳我"],
}

# 月份软衰减阶梯（与需求月份的最小环形距离 d → 分）与下限
MONTH_DECAY = {1: 0.8, 2: 0.5, 3: 0.3}
MONTH_FLOOR = 0.1

# 时效衰减阶梯（发布距参考日期的月数 → 分）与下限
FRESHNESS_BANDS = ((6, 1.0), (12, 0.9), (24, 0.7), (36, 0.5))
FRESHNESS_FLOOR = 0.3

# 预算差一档扣分
BUDGET_STEP = 0.3

# 天数浮动：需求天数 ± DAY_FLOAT 内的候选均视为可参考（如需求 4 天，2~6 天都保留）
DAY_FLOAT = 3

# 正文信息密度门槛：字数低于该值 或 未命中足够信息类别，视为「低信息量」，不判「高」
LOW_INFO_LEN = 200

# 信息类别关键词：命中 ≥2 组才视为「信息丰富」（能覆盖行程/交通/价格/时间中的至少两类）
INFO_KEYWORDS: dict[str, list[str]] = {
    "行程": ["day", "d1", "d2", "d3", "d4", "第一", "第二天", "行程", "路线", "安排", "出发", "返程"],
    "交通": ["自驾", "高铁", "动车", "火车", "包车", "拼车", "打车", "大巴", "公交", "地铁",
             "飞机", "停车", "导航", "车程", "接驳", "公里", "高速", "观光车"],
    "价格": ["门票", "免费", "元", "¥", "价格", "预算", "费用", "人均", "性价比"],
    "时间": ["上午", "下午", "傍晚", "晚上", "开放时间", "观赏时间", "观赏期", "最佳观赏", "日出", "日落", "旺季", "淡季"],
}


def _info_rich(text: str) -> bool:
    """正文是否信息丰富：命中「行程/交通/价格/时间」四类中至少两类。"""
    t = (text or "").lower()
    hits = 0
    for group in INFO_KEYWORDS.values():
        if any(k in t for k in group):
            hits += 1
    return hits >= 2


def _commercial_hints(title: str, text: str) -> list[str]:
    """商业/营销启发式：命中 COMMERCIAL_GROUPS 任一关键词即返回组名。
    只作人工降权提示，不参与打分。标题 + 正文合并检测。"""
    hay = f"{title or ''}\n{text or ''}".lower()
    return [group for group, kws in COMMERCIAL_GROUPS.items() if any(k.lower() in hay for k in kws)]

# 互动量评分：UGC（小红书/B站）按点赞对数缩放；非 UGC（官网/新闻/携程）无点赞数据，
# 按「平台权威度 × 信息量」给分
UGC_PLATFORMS = {"xiaohongshu", "bilibili"}
LIKES_CAP = 10000.0  # 点赞数达到该值即互动维度满分

# 非 UGC 平台权威度（用于互动维度的替代评分；未列出的平台默认 0.6）
NON_UGC_AUTHORITY = {
    "news.qq.com": 0.85,
    "nfnews": 0.85,
    "topnews": 0.8,
    "trip.com": 0.75,
    "toutiao": 0.6,
}


# ============ 解析辅助 ============

def _to_int(value, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    m = re.search(r"\d+", str(value))
    return int(m.group()) if m else default


def _style_of(text) -> str:
    """把玩法描述归一到标准标签（未命中返回空串）。"""
    if not text:
        return ""
    t = str(text).strip()
    for std, aliases in STYLE_GROUPS.items():
        for a in aliases:
            if a in t:
                return std
    return t  # 未命中已知组，原样返回（供后续字符串比对）


def _travel_type_of(text) -> str:
    """把出行方式描述归一到四种类型之一（自驾/公共交通/包车/报团；未命中返回空串或原串）。"""
    if not text:
        return ""
    t = str(text).strip()
    for std, aliases in TRAVEL_TYPE_GROUPS.items():
        for a in aliases:
            if a in t:
                return std
    return t  # 未命中已知类型，原样返回（供字符串比对）


def _months_of(value) -> list[int]:
    """把「适宜月份」解析成月份列表。支持 [7,8] / '7月' / '夏季' / '7-9月'。"""
    if value is None:
        return []
    if isinstance(value, (int, float)):
        return [int(value)]
    if isinstance(value, list):
        out: list[int] = []
        for v in value:
            out.extend(_months_of(v))
        return sorted(set(out))
    s = str(value).strip()
    out: list[int] = []
    # 季节
    for season, months in SEASON_MONTHS.items():
        if season in s:
            out.extend(months)
    # 范围 7-9
    rng = re.search(r"(\d{1,2})\s*[-—~到]\s*(\d{1,2})", s)
    if rng:
        a, b = int(rng.group(1)), int(rng.group(2))
        if 1 <= a <= 12 and 1 <= b <= 12:
            if a <= b:
                out.extend(range(a, b + 1))
            else:  # 跨年，如 12-2
                out.extend(range(a, 13))
                out.extend(range(1, b + 1))
    # 单个月份
    m = re.search(r"(\d{1,2})\s*月", s)
    if m:
        mm = int(m.group(1))
        if 1 <= mm <= 12:
            out.append(mm)
    return sorted(set(out))


def _budget_of(text) -> str:
    """把预算描述归一到 5 档之一（未命中返回空串）。"""
    if not text:
        return ""
    t = str(text).strip()
    for lvl, aliases in BUDGET_ALIASES.items():
        for a in aliases:
            if a in t:
                return lvl
    return t


def _engage_score(platform: str, likes, text: str = "") -> float:
    """互动量评分（0~1）：UGC 按点赞对数缩放；非 UGC 无点赞数据，
    改按「平台权威度 × 信息量」给分（0.24–0.85），替代原先恒定的中性 0.5。"""
    if platform in UGC_PLATFORMS:
        n = _to_int(likes)
        if n <= 0:
            return 0.0
        return round(min(1.0, math.log10(1 + n) / math.log10(1 + LIKES_CAP)), 3)
    authority = NON_UGC_AUTHORITY.get(platform, 0.6)
    info = min(1.0, len((text or "").strip()) / 300.0)
    return round(authority * (0.4 + 0.6 * info), 3)


def _parse_date(value) -> str:
    """把日期字符串解析为 YYYY-MM-DD；无法解析返回空串。"""
    if not value:
        return ""
    s = str(value).strip()
    if not s:
        return ""
    m = re.search(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    return ""


def _freshness_score(publish_time, req_date_range) -> float:
    """时效性评分（0~1）：按发布时间到「参考日期」的月数衰减。

    参考日期 = max(需求日期段开始日, 今天)——回溯查询（如今天 12 月查「11 月底」）时
    用「今天」做基准，避免把已经过去的内容误判成最新。
    - 无发布时间 → 中性 0.5（不惩罚，很多权威来源无明确时间）。
    - 阶梯见 FRESHNESS_BANDS，超出取 FRESHNESS_FLOOR。
    """
    pub = _parse_date(publish_time)
    if not pub:
        return 0.5
    now = datetime.now()
    ref_dt = now
    req_d = _parse_date(req_date_range)
    if req_d:
        try:
            req_dt = datetime.strptime(req_d, "%Y-%m-%d")
            ref_dt = max(req_dt, now)  # 取较晚者，回溯查询时落到「今天」
        except ValueError:
            pass
    try:
        pub_dt = datetime.strptime(pub, "%Y-%m-%d")
    except ValueError:
        return 0.5
    age_months = (ref_dt.year - pub_dt.year) * 12 + (ref_dt.month - pub_dt.month)
    if age_months < 0:
        age_months = 0  # 未来时间（时钟偏差），视为最新
    for months, score in FRESHNESS_BANDS:
        if age_months <= months:
            return score
    return FRESHNESS_FLOOR


# ============ 打分核心 ============

def _style_score(req_style: str, cand_style_raw) -> float:
    req = _style_of(req_style)
    cand = _style_of(cand_style_raw)
    if not cand:
        return 0.5  # 未知（中性，不再因玩法缺失扣分）
    if req and cand == req:
        return 1.0
    if req and cand in STYLE_GROUPS.get(req, []):
        return 1.0
    # 需求玩法是「自由行」这种宽泛概念时，候选任何具体玩法标签（摄影/亲子/度假/美食等）
    # 都属于自由行的子集，视为兼容而非冲突（避免把赏秋摄影帖、亲子线误判为不匹配）。
    if req == "自由行" and cand in STYLE_GROUPS:
        return 0.9
    # 未命中已知组的字符串模糊比对
    if req and cand and (req in cand or cand in req):
        return 0.8
    return 0.0  # 玩法冲突


def _travel_type_score(req_type, req_style, cand_type_raw) -> float:
    """出行类型评分：需求未指定类型 → 中性 0.5（不做限制，所有候选取同样分）；
    需求指定类型 → 匹配 1.0，显式冲突 0.0，候选未标注 0.5。

    注：不再对「自由行 × 报团」做额外归零——包车组队 / 领队自由行常被抽成「报团」，
    需求未明确指定出行方式时不应一票否决，统一按 0.5 中性处理。"""
    req = _travel_type_of(req_type)
    cand = _travel_type_of(cand_type_raw)
    if not req:
        return 0.5  # 输入未要求出行类型 → 不做任何限制，取同样的分数
    if not cand:
        return 0.5  # 候选未标注类型，不因此扣分
    if cand == req:
        return 1.0
    return 0.0  # 出行类型冲突（需求指定了类型，候选是另一种）


def _month_distance(a: int, b: int) -> int:
    """环形月份距离（12 月与 1 月视为相邻，距离 1）。"""
    d = abs(a - b) % 12
    return min(d, 12 - d)


def _month_score(req_month, cand_month) -> float:
    req_months = _months_of(req_month)
    cand_months = _months_of(cand_month)
    if not req_months:
        return 0.5  # 需求无月份，不因月份扣分
    if not cand_months:
        return 0.5  # 候选未标注适宜月份
    if any(m in cand_months for m in req_months):
        return 1.0
    # 软衰减：允许前后浮动一个月
    d = min(_month_distance(m, c) for m in req_months for c in cand_months)
    return MONTH_DECAY.get(d, MONTH_FLOOR)


def _budget_score(req_budget: str, cand_budget_raw) -> float:
    req = _budget_of(req_budget)
    cand = _budget_of(cand_budget_raw)
    if not req:
        return 0.5
    if not cand:
        return 0.5
    if req == cand:
        return 1.0
    if req in BUDGET_LEVELS and cand in BUDGET_LEVELS:
        diff = abs(BUDGET_LEVELS.index(req) - BUDGET_LEVELS.index(cand))
        return max(0.0, 1.0 - BUDGET_STEP * diff)
    return 0.4


def _destination_match(req_dest, req_keywords, cand_dest) -> bool:
    """目的地宽松匹配：需求目的地/关键词是否出现在候选目的地字符串中。"""
    if not cand_dest:
        return True  # 候选未抽取到目的地，宽松放行
    cand = str(cand_dest)
    needles = []
    if req_dest:
        needles.append(str(req_dest))
    if req_keywords:
        needles.extend([str(k) for k in req_keywords])
    for n in needles:
        if n and (n in cand or cand in n):
            return True
    return False


def score_one(req: dict, item: dict) -> dict:
    ext = item.get("extracted") or {}

    req_dest = req.get("destination", "")
    req_keywords = req.get("destination_keywords", [])
    req_days = _to_int(req.get("days", 0))
    day_float = _to_int(req.get("day_float"), DAY_FLOAT)
    cand_dest = ext.get("destination", "")
    cand_days = _to_int(ext.get("days", 0))

    # 硬过滤
    dest_ok = _destination_match(req_dest, req_keywords, cand_dest)
    # 天数：不再要求候选天数 >= 需求天数，允许 ±day_float 浮动（需求 4 天 → 1~7 天均可参考）
    if cand_days and req_days:
        days_ok = abs(cand_days - req_days) <= day_float
    else:
        days_ok = None  # 未知，不硬淘汰
    days_note = ""
    if days_ok is None:
        days_note = f"候选天数未知（需求 {req_days} 天）"
    elif days_ok:
        days_note = f"候选 {cand_days} 天在需求 {req_days} 天 ±{day_float} 浮动内"
    else:
        days_note = f"候选 {cand_days} 天超出需求 {req_days} 天 ±{day_float} 浮动"

    # 软打分
    s_style = _style_score(req.get("travel_style", ""), ext.get("travel_style", ""))
    s_type = _travel_type_score(req.get("travel_type", ""), req.get("travel_style", ""), ext.get("travel_type", ""))
    s_month = _month_score(req.get("month"), ext.get("month"))
    s_budget = _budget_score(req.get("budget", ""), ext.get("budget", ""))
    s_engage = _engage_score(item.get("platform", ""),
                             item.get("metrics", {}).get("likes", 0),
                             item.get("text", ""))
    s_fresh = _freshness_score(item.get("publish_time", ""), req.get("date_range", ""))
    total = round(
        W_STYLE * s_style + W_TYPE * s_type + W_MONTH * s_month
        + W_BUDGET * s_budget + W_ENGAGE * s_engage + W_FRESH * s_fresh,
        3,
    )

    # 信息密度门槛：字数不足 或 未命中足够信息类别，均视为「低信息量」，不判「高」
    text_min_len = _to_int(req.get("text_min_len"), LOW_INFO_LEN)
    text_len = len((item.get("text") or "").strip())
    low_info = text_len < text_min_len or not _info_rich(item.get("text", ""))

    # 匹配维度
    dims = []
    if s_style >= MATCH_DIM_THRESHOLD:
        dims.append("玩法")
    if s_type >= MATCH_DIM_THRESHOLD:
        dims.append("出行类型")
    if s_month >= MATCH_DIM_THRESHOLD:
        dims.append("月份")
    if s_budget >= MATCH_DIM_THRESHOLD:
        dims.append("预算")
    if s_engage >= MATCH_DIM_THRESHOLD:
        dims.append("互动")
    if s_fresh >= MATCH_DIM_THRESHOLD:
        dims.append("时效")

    # 商业/营销标记：只作人工降权提示，不参与打分
    commercial_hints = _commercial_hints(item.get("title", ""), item.get("text", ""))

    # 初判价值
    if not dest_ok:
        initial = "无"
    elif days_ok is False:
        initial = "无"
    elif low_info:
        initial = "一般"  # 信息量不足，不判「高」
    elif total >= HIGH_THRESHOLD:
        initial = "高"
    else:
        initial = "一般"

    return {
        "id": item.get("id", ""),
        "title": item.get("title", ""),
        "platform": item.get("platform", ""),
        "channel": item.get("channel", ""),
        "author": item.get("author", ""),
        "url": item.get("url", ""),
        "metrics": item.get("metrics", {}),
        "publish_time": item.get("publish_time", ""),
        "media_type": item.get("media_type", ""),
        # 原文全文 + 结构化抽取：随价值表一并保留，供人工审核与 L3 直接引用，
        # 避免 L3 阶段回查 candidates 或重新拉取原文。
        "text": item.get("text", ""),
        "extracted": ext,
        "hard_filter": {
            "destination_match": dest_ok,
            "days_cover": days_ok,
            "days_note": days_note,
        },
        "scores": {
            "style": round(s_style, 3),
            "type": round(s_type, 3),
            "month": round(s_month, 3),
            "budget": round(s_budget, 3),
            "engage": round(s_engage, 3),
            "fresh": round(s_fresh, 3),
            "total": total,
        },
        "matched_dims": dims,
        "low_info": low_info,
        "commercial": bool(commercial_hints),
        "commercial_hints": commercial_hints,
        "initial_value": initial,
        "user_label": "",  # 人工标注：高 / 一般 / 无价值
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="L2 筛选打分")
    parser.add_argument("--requirement", required=True, help="需求字段 JSON 文件路径")
    parser.add_argument("--candidates", required=True, help="候选清单 JSON 文件路径")
    parser.add_argument("--out", help="价值表输出 JSON 文件路径（可选）")
    parser.add_argument("--qualified-out", help="合格候选全集输出 JSON 文件路径（通过硬过滤的文章，含 text + extracted 全文，供 L3 引用）")
    args = parser.parse_args()

    req = json.loads(Path(args.requirement).read_text(encoding="utf-8"))
    cand = json.loads(Path(args.candidates).read_text(encoding="utf-8"))
    items = cand.get("items", [])

    scored = []
    for it in items:
        scored.append(score_one(req, it))

    # 价值等级排序：高 → 一般 → 无，同档内按 total 降序
    value_rank = {"高": 0, "一般": 1, "无": 2}
    scored.sort(key=lambda r: (value_rank.get(r["initial_value"], 9), -r["scores"]["total"]))

    # 排序后重新编号，保证价值表序号连续可读
    for i, row in enumerate(scored, start=1):
        row["seq"] = i

    result = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "requirement": req,
        "count": len(scored),
        "items": scored,
    }

    out_json = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(out_json, encoding="utf-8")
        print(f"已写入 {args.out}", file=__import__("sys").stderr)

    # 合格候选全集：通过硬过滤（initial_value != "无"）的全部文章，
    # 每条已携带 text + extracted 全文，L3 直接读这份即可，无需回查 candidates / 重新拉取。
    if args.qualified_out:
        qualified = [r for r in scored if r["initial_value"] != "无"]
        q_payload = {
            "schema_version": "1.0",
            "generated_at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
            "requirement": req,
            "total": len(scored),
            "count": len(qualified),
            "excluded_count": len(scored) - len(qualified),
            "items": qualified,
        }
        Path(args.qualified_out).write_text(
            json.dumps(q_payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"已写入合格候选 {args.qualified_out}（{len(qualified)}/{len(scored)} 篇）",
              file=__import__("sys").stderr)

    print(out_json)


if __name__ == "__main__":
    main()
