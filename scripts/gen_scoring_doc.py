# encoding: utf-8
"""从 l2_score.py 顶部常量自动生成 l2-scoring.md 里的「打分参数」块，单一来源，防文档漂移。

用法：
  python scripts/gen_scoring_doc.py

行为：读取同目录 l2_score.py 的常量，替换 references/l2-scoring.md 中
「<!-- SCORING-PARAMS-START --> ... <!-- SCORING-PARAMS-END -->」之间的内容。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOC = HERE.parent / "references" / "l2-scoring.md"

START = "<!-- SCORING-PARAMS-START -->"
END = "<!-- SCORING-PARAMS-END -->"


def _load_constants() -> dict:
    spec = importlib.util.spec_from_file_location("l2_score", str(HERE / "l2_score.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {
        "W_STYLE": mod.W_STYLE,
        "W_TYPE": mod.W_TYPE,
        "W_MONTH": mod.W_MONTH,
        "W_BUDGET": mod.W_BUDGET,
        "W_ENGAGE": mod.W_ENGAGE,
        "W_FRESH": mod.W_FRESH,
        "HIGH_THRESHOLD": mod.HIGH_THRESHOLD,
        "MATCH_DIM_THRESHOLD": mod.MATCH_DIM_THRESHOLD,
        "DAY_FLOAT": mod.DAY_FLOAT,
        "LOW_INFO_LEN": mod.LOW_INFO_LEN,
        "INFO_KEYWORDS": list(mod.INFO_KEYWORDS.keys()),
        "LIKES_CAP": mod.LIKES_CAP,
        "UGC_PLATFORMS": sorted(mod.UGC_PLATFORMS),
        "NON_UGC_AUTHORITY": mod.NON_UGC_AUTHORITY,
        "MONTH_DECAY": mod.MONTH_DECAY,
        "MONTH_FLOOR": mod.MONTH_FLOOR,
        "FRESHNESS_BANDS": mod.FRESHNESS_BANDS,
        "FRESHNESS_FLOOR": mod.FRESHNESS_FLOOR,
        "BUDGET_STEP": mod.BUDGET_STEP,
        "COMMERCIAL_GROUPS": list(mod.COMMERCIAL_GROUPS.keys()),
    }


def _fmt_freshness(bands, floor) -> str:
    parts = [f"≤{m}月 → {s}" for m, s in bands]
    parts.append(f"更老 → {floor}")
    return " / ".join(parts)


def _fmt_month_decay(decay, floor) -> str:
    parts = [f"差{d}月 → {s}" for d, s in sorted(decay.items())]
    parts.append(f"更远 → {floor}")
    return " / ".join(parts)


def _build_block(c: dict) -> str:
    rows = [
        ("软打分权重", "玩法 {:.2f} / 出行类型 {:.2f} / 月份 {:.2f} / 预算 {:.2f} / 互动 {:.2f} / 时效 {:.2f}".format(
            c["W_STYLE"], c["W_TYPE"], c["W_MONTH"], c["W_BUDGET"], c["W_ENGAGE"], c["W_FRESH"])),
        ("初判「高」total 门槛", str(c["HIGH_THRESHOLD"])),
        ("匹配维度展示门槛", f"单维分 ≥ {c['MATCH_DIM_THRESHOLD']}"),
        ("天数浮动", f"±{c['DAY_FLOAT']} 天"),
        ("信息密度门槛", f"正文 < {c['LOW_INFO_LEN']} 字，或未命中「{'/'.join(c['INFO_KEYWORDS'])}」中 ≥2 类"),
        ("互动满分点赞数 LIKES_CAP", str(int(c["LIKES_CAP"]))),
        ("UGC 平台", "、".join(c["UGC_PLATFORMS"])),
        ("非 UGC 权威度", "、".join(f"{k}:{v}" for k, v in sorted(c["NON_UGC_AUTHORITY"].items())) + "（未列出默认 0.6）"),
        ("月份软衰减", _fmt_month_decay(c["MONTH_DECAY"], c["MONTH_FLOOR"])),
        ("时效衰减（月数）", _fmt_freshness(c["FRESHNESS_BANDS"], c["FRESHNESS_FLOOR"])),
        ("预算差一档扣分", str(c["BUDGET_STEP"])),
        ("商业标记分组", "、".join(c["COMMERCIAL_GROUPS"])),
    ]
    lines = [START, "<!-- 此块由 scripts/gen_scoring_doc.py 从 l2_score.py 常量自动生成，勿手改；改动脚本常量后运行该脚本同步。 -->",
             "| 参数 | 值 |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in rows]
    lines.append(END)
    return "\n".join(lines)


def main() -> None:
    text = DOC.read_text(encoding="utf-8")
    if START not in text or END not in text:
        raise SystemExit(f"未找到标记 {START}/{END}，请先写入 l2-scoring.md")
    head, _, tail = text.partition(START)
    _, _, tail = tail.partition(END)
    block = _build_block(_load_constants())
    DOC.write_text(head + block + tail, encoding="utf-8")
    print(f"已同步打分参数到 {DOC.name}")


if __name__ == "__main__":
    main()
