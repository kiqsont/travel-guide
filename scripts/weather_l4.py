#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""weather_l4.py — L4 天气数据层（多地点 + 日期段 + 未来/过去双轨）

用法示例：
    python weather_l4.py --cities "从化,新丰,南雄,广州" --start 2026-11-27 --end 2026-11-30
    python weather_l4.py --cities "韶关" --start 2026-12-10 --end 2026-12-13 --format text
    python weather_l4.py --cities "北京" --start 2026-12-07 --end 2026-12-10 --format json

数据源（零付费，免 key）：
    - 未来 / 近几天（含今天）→ Open-Meteo forecast（有降水概率、体感、风、日出日落）
    - 过去（ERA5 已发布）→ Open-Meteo archive（历史实况：实际降水、实测最高最低温）

双轨判定（按日期段与「今天」的关系）：
    - 全过去且最晚日期早于「今天 - ERA5_LAG 天」→ archive（历史实况）
    - 其余（全未来 / 跨今天 / 过去但 ERA5 尚未发布）→ forecast
      （forecast 用 past_days 回溯最多 92 天、forecast_days 前瞻最多 16 天）

仅使用 Python 标准库，无需安装任何第三方依赖。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

TIMEOUT = 20
UA = "weather-l4-skill/1.0 (+python-urllib)"
GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

# ERA5 历史实况通常有约 5 天延迟，保守取 6 天
ERA5_LAG_DAYS = 6
# forecast 接口的 past_days / forecast_days 上限
MAX_PAST_DAYS = 92
MAX_FORECAST_DAYS = 16

# 「城市名:纬度,经度」里的坐标对（split_cities 用来保护其中的逗号）
_COORD_RE = re.compile(r":(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)")

# WMO Weather interpretation codes -> 中文/英文
WMO_ZH = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
    45: "雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨",
    56: "冻毛毛雨", 57: "强冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "小阵雨", 81: "阵雨", 82: "强阵雨",
    85: "小阵雪", 86: "大阵雪",
    95: "雷阵雨", 96: "雷阵雨伴小冰雹", 99: "雷阵雨伴大冰雹",
}
WMO_EN = {
    0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Dense drizzle",
    56: "Freezing drizzle", 57: "Heavy freezing drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    66: "Freezing rain", 67: "Heavy freezing rain",
    71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Rain showers", 81: "Moderate rain showers", 82: "Violent rain showers",
    85: "Snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Heavy thunderstorm",
}
WMO_EMOJI = {
    0: "☀️", 1: "🌤️", 2: "⛅", 3: "☁️",
    45: "🌫️", 48: "🌫️",
    51: "🌦️", 53: "🌦️", 55: "🌧️", 56: "🌧️", 57: "🌧️",
    61: "🌦️", 63: "🌧️", 65: "🌧️", 66: "🌧️", 67: "🌧️",
    71: "🌨️", 73: "❄️", 75: "❄️", 77: "❄️",
    80: "🌦️", 81: "🌧️", 82: "🌧️", 85: "🌨️", 86: "❄️",
    95: "⛈️", 96: "⛈️", 99: "⛈️",
}
WEEKDAY_ZH = ["一", "二", "三", "四", "五", "六", "日"]
WEEKDAY_EN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# 蒲福风级（km/h 上限）
BEAUFORT_KMH = [1, 5, 11, 19, 28, 38, 49, 61, 74, 88, 102, 117]

# 中国旅游常用地点坐标表（Open-Meteo 中文 geocoding 对县市名解析很差，
# 会串省或查不到，故对常用地点直接内置精确坐标兜底）
CN_COORDS = {
    "广州": (23.13, 113.26), "深圳": (22.54, 114.06), "从化": (23.55, 113.59),
    "韶关": (24.81, 113.60), "新丰": (24.05, 114.20), "翁源": (24.35, 114.13),
    "南雄": (25.12, 114.31), "坪田": (25.11, 114.55), "帽子峰": (25.10, 114.36),
    "乳源": (24.78, 113.28), "连州": (24.78, 112.38), "英德": (24.19, 113.40),
    "乐昌": (25.13, 113.35), "始兴": (24.95, 114.06), "清远": (23.68, 113.06),
    "北京": (39.90, 116.41), "上海": (31.23, 121.47), "杭州": (30.27, 120.15),
    "南京": (32.06, 118.80), "成都": (30.57, 104.07), "重庆": (29.56, 106.55),
    "西安": (34.34, 108.94), "昆明": (25.04, 102.71), "大理": (25.61, 100.27),
    "丽江": (26.86, 100.23), "西双版纳": (22.01, 100.80), "桂林": (25.27, 110.29),
    "贵阳": (26.65, 106.63), "武汉": (30.59, 114.31), "长沙": (28.23, 112.94),
    "厦门": (24.48, 118.09), "青岛": (36.07, 120.38), "哈尔滨": (45.80, 126.53),
    "沈阳": (41.80, 123.43), "三亚": (18.25, 109.51), "海口": (20.04, 110.32),
    "拉萨": (29.65, 91.14), "乌鲁木齐": (43.83, 87.62), "伊宁": (43.92, 81.28),
    "喀什": (39.47, 75.99),
}


class WeatherError(Exception):
    """可预期的、面向用户的错误。"""


def http_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                              "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise WeatherError(f"HTTP {exc.code} — {url.split('?')[0]}") from exc
    except urllib.error.URLError as exc:
        raise WeatherError(f"网络不可达（{exc.reason}）— 请检查网络或代理") from exc
    except TimeoutError as exc:
        raise WeatherError("请求超时（20s）") from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise WeatherError(f"响应不是合法 JSON：{raw[:120]}") from exc


def wmo_text(code, lang="zh"):
    table = WMO_ZH if lang == "zh" else WMO_EN
    return table.get(code, f"未知({code})")


def wmo_emoji(code):
    return WMO_EMOJI.get(code, "🌡️")


def beaufort(kmh):
    if kmh is None:
        return None
    for level, upper in enumerate(BEAUFORT_KMH):
        if kmh < upper:
            return str(level)
    return "12"


def weekday_of(date_str, lang="zh"):
    try:
        idx = datetime.strptime(date_str[:10], "%Y-%m-%d").weekday()
    except ValueError:
        return "?"
    return (WEEKDAY_ZH if lang == "zh" else WEEKDAY_EN)[idx]


def to_int(value):
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def geocode(city, lang="zh"):
    """纯 Open-Meteo geocoding 兜底（中文县市名可能不准）。"""
    url = (GEO_URL + "?" + urllib.parse.urlencode(
        {"name": city, "count": 1, "language": lang, "format": "json"}))
    data = http_json(url)
    rows = data.get("results") or []
    if not rows:
        raise WeatherError(f"找不到地点「{city}」")
    top = rows[0]
    admin_parts = []
    for key in ("admin1", "admin2"):
        val = (top.get(key) or "").strip()
        if val and val != top.get("name"):
            admin_parts.append(val)
    return {
        "city": city,
        "name": top.get("name"),
        "admin": " · ".join(admin_parts) or top.get("country"),
        "country": top.get("country"),
        "lat": to_float(top.get("latitude")),
        "lon": to_float(top.get("longitude")),
        "timezone": top.get("timezone"),
    }


def split_cities(raw):
    """按逗号切分地点列表，但「城市名:纬度,经度」里的那个逗号不能当分隔符。

    例：'香格里拉:27.82,99.70,丽江' → ['香格里拉:27.82,99.70', '丽江']
    """
    raw = (raw or "").strip()
    if not raw:
        return []
    tmp = _COORD_RE.sub(lambda m: ":%s;%s" % (m.group(1), m.group(2)), raw)
    return [p.strip().replace(";", ",") for p in tmp.split(",") if p.strip()]


def resolve_city(spec, lang="zh"):
    """解析一个地点：支持「城市名」「城市名:纬度,经度」两种写法，内置坐标表优先。"""
    spec = (spec or "").strip()
    if not spec:
        raise WeatherError("地点为空")
    if ":" in spec:
        name, coords = spec.split(":", 1)
        name = name.strip()
        lat_s, lon_s = [p.strip() for p in coords.split(",")]
        try:
            lat, lon = float(lat_s), float(lon_s)
        except ValueError:
            raise WeatherError(f"坐标格式错误「{spec}」，应为 纬度,经度")
        return {"city": name or spec, "name": name, "admin": "自定义坐标",
                "country": None, "lat": lat, "lon": lon, "timezone": None}
    if spec in CN_COORDS:
        lat, lon = CN_COORDS[spec]
        return {"city": spec, "name": spec, "admin": "内置坐标",
                "country": "中国", "lat": lat, "lon": lon, "timezone": None}
    return geocode(spec, lang)


# --------------------------------------------------------------------------- #
# 数据源一：Open-Meteo forecast（未来 + 回溯）
# --------------------------------------------------------------------------- #

FORECAST_DAILY = ",".join([
    "weather_code", "temperature_2m_max", "temperature_2m_min",
    "apparent_temperature_max", "apparent_temperature_min",
    "precipitation_probability_max", "precipitation_sum",
    "wind_speed_10m_max", "wind_gusts_10m_max",
    "sunrise", "sunset", "uv_index_max",
])


def forecast_fetch(loc, dates, lang):
    """一次调用覆盖日期段内的全部日期（past_days 回溯 + forecast_days 前瞻）。"""
    today = date.today()
    past_days = max((today - dates[0]).days, 0) if dates[0] < today else 0
    forecast_days = max((dates[-1] - today).days + 1, 1) if dates[-1] >= today else 1
    past_days = min(past_days, MAX_PAST_DAYS)
    forecast_days = min(forecast_days, MAX_FORECAST_DAYS)

    params = {
        "latitude": loc["lat"], "longitude": loc["lon"],
        "daily": FORECAST_DAILY,
        "timezone": "auto",
        "wind_speed_unit": "kmh",
        "past_days": past_days,
        "forecast_days": forecast_days,
    }
    url = FORECAST_URL + "?" + urllib.parse.urlencode(params)
    data = http_json(url)
    d = data.get("daily") or {}
    return _parse_daily(d, "forecast")


def _parse_daily(d, source):
    times = d.get("time") or []
    rows = []
    for i, t in enumerate(times):
        code = (d.get("weather_code") or [None])[i]
        rows.append({
            "date": t,
            "code": code,
            "temp_max": to_int((d.get("temperature_2m_max") or [None])[i]),
            "temp_min": to_int((d.get("temperature_2m_min") or [None])[i]),
            "feels_max": to_int((d.get("apparent_temperature_max") or [None])[i]),
            "precip_prob": to_int((d.get("precipitation_probability_max") or [None])[i]),
            "precip_mm": to_float((d.get("precipitation_sum") or [None])[i]),
            "wind_kmh": to_float((d.get("wind_speed_10m_max") or [None])[i]),
            "gust_kmh": to_float((d.get("wind_gusts_10m_max") or [None])[i]),
            "uv": to_int((d.get("uv_index_max") or [None])[i]),
            "sunrise": _hhmm((d.get("sunrise") or [None])[i]),
            "sunset": _hhmm((d.get("sunset") or [None])[i]),
            "source": source,
        })
    return rows


def _hhmm(iso):
    """ISO 时间 -> 'HH:MM'。"""
    if not iso:
        return None
    return iso[11:16] if "T" in iso else iso[-5:]


# --------------------------------------------------------------------------- #
# 数据源二：Open-Meteo archive（历史实况）
# --------------------------------------------------------------------------- #

ARCHIVE_DAILY = ",".join([
    "weather_code", "temperature_2m_max", "temperature_2m_min",
    "precipitation_sum", "rain_sum", "snowfall_sum",
    "wind_speed_10m_max", "wind_gusts_10m_max",
])


def archive_fetch(loc, dates, lang):
    params = {
        "latitude": loc["lat"], "longitude": loc["lon"],
        "start_date": dates[0].isoformat(),
        "end_date": dates[-1].isoformat(),
        "daily": ARCHIVE_DAILY,
        "timezone": "auto",
        "wind_speed_unit": "kmh",
    }
    url = ARCHIVE_URL + "?" + urllib.parse.urlencode(params)
    data = http_json(url)
    d = data.get("daily") or {}
    rows = []
    times = d.get("time") or []
    for i, t in enumerate(times):
        code = (d.get("weather_code") or [None])[i]
        rows.append({
            "date": t,
            "code": code,
            "temp_max": to_int((d.get("temperature_2m_max") or [None])[i]),
            "temp_min": to_int((d.get("temperature_2m_min") or [None])[i]),
            "feels_max": None,
            "precip_prob": None,
            "precip_mm": to_float((d.get("precipitation_sum") or [None])[i]),
            "rain_mm": to_float((d.get("rain_sum") or [None])[i]),
            "snow_mm": to_float((d.get("snowfall_sum") or [None])[i]),
            "wind_kmh": to_float((d.get("wind_speed_10m_max") or [None])[i]),
            "gust_kmh": to_float((d.get("wind_gusts_10m_max") or [None])[i]),
            "uv": None,
            "sunrise": None,
            "sunset": None,
            "source": "archive",
        })
    return rows


# --------------------------------------------------------------------------- #
# 编排
# --------------------------------------------------------------------------- #

def pick_source(dates):
    """按日期段与今天的关系，返回每段日期的数据源决策。

    返回 (source, dates)：source 为 'archive' 或 'forecast'，dates 为需取数的日期列表。
    """
    today = date.today()
    all_past = all(d < today for d in dates)
    if all_past and dates[-1] <= today - timedelta(days=ERA5_LAG_DAYS):
        return "archive", dates
    return "forecast", dates


def fetch_city(loc, dates, lang):
    source, dates = pick_source(dates)
    if source == "archive":
        rows = archive_fetch(loc, dates, lang)
    else:
        rows = forecast_fetch(loc, dates, lang)
    # 只保留日期段内的（forecast 可能返回更宽范围）
    wanted = {d.isoformat() for d in dates}
    rows = [r for r in rows if r["date"] in wanted]
    return rows


def build(cities, start, end, lang):
    today = date.today()
    if end < start:
        raise WeatherError("结束日期早于开始日期")

    dates = [start + timedelta(days=i) for i in range((end - start).days + 1)]

    locations = []
    daily = []
    sources_used = set()
    notes = []

    for city in cities:
        loc = resolve_city(city, lang)
        locations.append(loc)
        try:
            rows = fetch_city(loc, dates, lang)
        except WeatherError as exc:
            notes.append(f"地点「{city}」取数失败：{exc}")
            continue
        for r in rows:
            r["city"] = loc["city"]   # 用解析后的名字，别把「名:纬,经」原样写进行数据
            r["weekday"] = weekday_of(r["date"], lang)
            r["weather"] = wmo_text(r["code"], lang)
            r["emoji"] = wmo_emoji(r["code"])
            r["wind_scale"] = beaufort(r["wind_kmh"])
            sources_used.add(r["source"])
            daily.append(r)

    daily.sort(key=lambda x: (x["date"], x["city"]))

    if len(sources_used) == 1:
        mode = next(iter(sources_used))
    elif not sources_used:
        mode = "none"
    else:
        mode = "mixed"

    if mode == "none":
        notes.append("所有地点取数均失败")

    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "today": today.isoformat(),
        "date_range": {"start": start.isoformat(), "end": end.isoformat()},
        "mode": mode,
        "locations": locations,
        "daily": daily,
        "notes": notes,
    }


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #

def render_text(result, lang="zh"):
    out = []
    out.append(f"📍 天气查询（{result['date_range']['start']} ~ {result['date_range']['end']}）")
    mode_label = {"archive": "历史实况（archive）", "forecast": "预报（forecast）",
                  "mixed": "历史实况 + 预报（mixed）", "none": "无数据"}.get(result["mode"], result["mode"])
    out.append(f"   模式：{mode_label}  |  今天：{result['today']}")
    for n in result["notes"]:
        out.append(f"   ⚠️ {n}")
    out.append("")

    # 按城市分组
    by_city = {}
    for r in result["daily"]:
        by_city.setdefault(r["city"], []).append(r)

    for loc in result["locations"]:
        city = loc["city"]
        rows = by_city.get(city, [])
        admin = f"（{loc['admin']}）" if loc.get("admin") else ""
        out.append(f"■ {city}{admin}")
        if not rows:
            out.append("   （无数据）")
            out.append("")
            continue
        for r in rows:
            temp = f"{r['temp_min']}~{r['temp_max']}°C" if r["temp_min"] is not None else "—"
            if r.get("precip_prob") is not None:
                precip = f"降水概率 {r['precip_prob']}%"
            elif r.get("precip_mm") is not None:
                precip = f"降水量 {r['precip_mm']:.1f}mm"
            else:
                precip = "降水 —"
            wind = f"{r['wind_kmh']:.0f}km/h（{r['wind_scale']}级）" if r["wind_kmh"] is not None else "风 —"
            out.append(f"  {r['date']} 周{r['weekday']}  {r['emoji']} {r['weather']}  {temp}  "
                       f"{precip}  {wind}")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="weather_l4.py",
        description="L4 天气数据层：多地点 + 日期段 + 未来/过去双轨（免 key）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n"
               "  weather_l4.py --cities \"从化,新丰,南雄,广州\" --start 2026-11-27 --end 2026-11-30\n"
               "  weather_l4.py --cities \"韶关\" --start 2026-12-10 --end 2026-12-13 --format text\n")
    p.add_argument("--cities", required=True, help="逗号分隔的城市名列表（如 从化,新丰,南雄）")
    p.add_argument("--start", required=True, help="开始日期 YYYY-MM-DD")
    p.add_argument("--end", help="结束日期 YYYY-MM-DD（默认等于 --start）")
    p.add_argument("--format", "-f", choices=["json", "text"], default="json")
    p.add_argument("--lang", "-L", choices=["zh", "en"], default="zh")
    args = p.parse_args(argv)

    cities = split_cities(args.cities)
    if not cities:
        print("错误：--cities 不能为空", file=sys.stderr)
        return 2

    try:
        start = date.fromisoformat(args.start)
        end = date.fromisoformat(args.end) if args.end else start
    except ValueError:
        print("错误：日期格式应为 YYYY-MM-DD", file=sys.stderr)
        return 2

    try:
        result = build(cities, start, end, args.lang)
    except WeatherError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render_text(result, args.lang))
    return 0


if __name__ == "__main__":
    sys.exit(main())
