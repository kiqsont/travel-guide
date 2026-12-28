#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""travel-guide：把最终攻略 Markdown 渲染成单文件自包含 HTML。

版式不在本文件里：骨架是 templates/guide.html，主题是 templates/guide.css。
改样式改 css、改结构改 html，都不需要动 Python。

用法：
    python md2html.py <输入.md> <输出.html> [--title 标题] [--sub 副标题]
                      [--template 骨架.html] [--css 主题.css] [--check]

  --title     缺省取 md 里第一个一级标题（跳过代码块），再退回输入文件名
  --sub       不传则副标题整块省略
  --template  换骨架（默认 templates/guide.html）
  --css       换主题（默认 templates/guide.css）
  --check     校验 templates/guide.md 的七章是否齐全且顺序正确（另查第一章末尾的
              「本趟景点一览」表）；不合格仍然写出文件，但打印报告并以退出码 3 结束

依赖：markdown 库（python -m pip install markdown）。
"""
import html
import re
import sys
from pathlib import Path
from string import Template

try:
    import markdown
except ImportError:  # pragma: no cover
    sys.exit("缺少依赖：markdown 库。请先执行  python -m pip install markdown")

SKILL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATE = SKILL_DIR / "templates" / "guide.html"
DEFAULT_CSS = SKILL_DIR / "templates" / "guide.css"

# body 的 HTML 结构由这三项扩展 + 标准 Markdown 语法决定（##→h2、表格→table 等）
MD_EXTENSIONS = ["tables", "fenced_code", "sane_lists"]
REQUIRED_KEYS = ("title", "sub", "css", "body")

# 最终攻略的固定七章（见 templates/guide.md）。顺序敏感，关键词从章标题里取。
CHAPTERS = [
    ("一", "出行概览"),
    ("二", "每日"),          # 每日详细行程
    ("三", "住宿"),          # 住宿与美食推荐
    ("四", "倒计时"),        # 倒计时行动清单与预约状态表
    ("五", "避雷"),          # 实用提醒与避雷表
    ("六", "行李"),
    ("七", "天气"),
]

# 第一章末尾「本趟景点一览」表的表头必须同时含这两个词（见 templates/guide.md）
SPOT_TABLE_TOKENS = ("景点", "看什么")


def die(msg):
    sys.exit("md2html: " + msg)


def parse_args(argv):
    if len(argv) < 2:
        die("用法：python md2html.py <输入.md> <输出.html> "
            "[--title 标题] [--sub 副标题] [--template 骨架] [--css 主题] [--check]")
    opts = {"src": argv[0], "dst": argv[1], "title": None, "sub": "",
            "template": None, "css": None, "check": False}
    i = 2
    while i < len(argv):
        key = argv[i]
        if not key.startswith("--"):
            die("多余的参数：%s" % key)
        name = key[2:]
        if name not in opts:
            die("未知参数：%s" % key)
        if name == "check":
            opts["check"] = True
            i += 1
            continue
        if i + 1 >= len(argv):
            die("参数 %s 缺少取值" % key)
        opts[name] = argv[i + 1]
        i += 2
    return opts


def check_structure(md):
    """按 CHAPTERS 校验七章是否齐全、顺序是否正确。返回 (h2 列表, 问题列表)。"""
    h2s = [re.sub(r"^##\s+", "", line).strip()
           for line in md.splitlines() if re.match(r"^##\s+", line)]
    problems = []
    cursor = 0
    for num, kw in CHAPTERS:
        hit = next((i for i in range(cursor, len(h2s)) if kw in h2s[i]), None)
        if hit is not None:
            cursor = hit + 1
            continue
        anywhere = [i for i, h in enumerate(h2s) if kw in h]
        if anywhere:
            problems.append("「%s、%s…」顺序不对：位于第 %d 个二级标题，应在第 %d 位附近"
                            % (num, kw, anywhere[0] + 1, cursor + 1))
        else:
            problems.append("缺章：「%s、%s…」（二级标题里没找到关键词“%s”）"
                            % (num, kw, kw))
    return h2s, problems


def chapter_lines(md, kw):
    """取某个二级标题下的正文行（到下一个二级标题为止）；找不到该章返回 []。"""
    lines = md.splitlines()
    start = None
    for i, line in enumerate(lines):
        if not re.match(r"^##\s+", line):
            continue
        if start is None:
            if kw in line:
                start = i + 1
        else:
            return lines[start:i]
    return lines[start:] if start is not None else []


def check_spot_table(md):
    """第一章末尾的「本趟景点一览」：表头须同时含「景点」与「看什么」。返回问题列表。"""
    sec = chapter_lines(md, CHAPTERS[0][1])
    if not sec:
        return []          # 缺章已由 check_structure 报，不重复
    rows = [ln for ln in sec if ln.strip().startswith("|")]
    if any(all(t in ln for t in SPOT_TABLE_TOKENS) for ln in rows):
        return []
    return ["第一章缺「本趟景点一览」表：需要一张表头含「景点」+「看什么」的表格"
            "（例：| 景点 | 出现在 | 看什么 | 门票 / 停留 |），放在第一章末尾"]


def guess_title(md, src_path):
    """取 md 里首个一级标题；跳过围栏代码块内的 # 行。"""
    in_fence = False
    for line in md.splitlines():
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^#\s+(.+?)\s*#*$", line)
        if m:
            return m.group(1).strip()
    return Path(src_path).stem


def strip_leading_h1(md, title):
    """正文开头的 H1 与页头标题重复时，从正文里去掉它（页头已渲染一次）。"""
    lines = md.splitlines()
    in_fence = False
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped:
            continue
        m = re.match(r"^#\s+(.+?)\s*#*$", line)
        if m and m.group(1).strip() == title:
            del lines[idx]
            if idx < len(lines) and not lines[idx].strip():
                del lines[idx]
            return "\n".join(lines)
        break
    return md


def read_text(path, what):
    p = Path(path)
    if not p.is_file():
        die("%s不存在：%s" % (what, p))
    return p.read_text(encoding="utf-8")


def load_template(path):
    raw = read_text(path, "骨架模板")
    tpl = Template(raw)
    # Python 3.11+ 有 get_identifiers()；3.9/3.10 用正则兜底提取 $var / ${var}
    if hasattr(tpl, "get_identifiers"):
        ids = tpl.get_identifiers()
    else:
        ids = set(re.findall(r"\$\{?(\w+)\}?", raw))
    missing = [k for k in REQUIRED_KEYS if k not in ids]
    if missing:
        die("骨架模板缺少占位符 %s：%s"
            % ("/".join("$" + k for k in missing), path))
    return tpl


def main():
    opts = parse_args(sys.argv[1:])

    md = read_text(opts["src"], "输入文件")

    title = opts["title"] if opts["title"] else guess_title(md, opts["src"])
    title = title.strip() or "旅游攻略"

    tpl_path = opts["template"] or DEFAULT_TEMPLATE
    css_path = opts["css"] or DEFAULT_CSS
    tpl = load_template(tpl_path)
    css = read_text(css_path, "主题样式")

    body = markdown.markdown(strip_leading_h1(md, title), extensions=MD_EXTENSIONS)

    # 纯文本字段一律转义；--sub 为空时整块省略，不留空 div
    sub_block = ""
    if opts["sub"].strip():
        sub_block = '<div class="sub">%s</div>' % html.escape(opts["sub"].strip())

    out = tpl.substitute(
        title=html.escape(title),
        sub=sub_block,
        css=css,
        body=body,
    )

    dst = Path(opts["dst"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(out, encoding="utf-8", newline="\n")
    print("written %s (%d bytes)" % (dst, len(out.encode("utf-8"))))

    if opts["check"]:
        h2s, problems = check_structure(md)
        problems += check_spot_table(md)
        print("[check] 二级标题 %d 个：%s" % (len(h2s), " / ".join(h2s) or "（无）"))
        if problems:
            for p in problems:
                print("[check] [x] " + p)
            print("[check] 不合格：按 templates/guide.md 补齐后重跑")
            sys.exit(3)
        print("[check] [ok] 七章齐全、顺序正确，第一章含本趟景点一览")


if __name__ == "__main__":
    main()
