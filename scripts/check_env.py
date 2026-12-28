# -*- coding: utf-8 -*-
"""travel-guide 离线自检：检查依赖包、工具文件、Node、Edge、小红书 Cookie 是否就绪。

用法：
  python scripts/check_env.py
退出码：0 全部通过（允许 WARN）；1 存在 FAIL。
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"

results: list[tuple[str, str, str]] = []  # (level, name, detail)


def add(level: str, name: str, detail: str = "") -> None:
    results.append((level, name, detail))


def check_pkg(module: str, pip_name: str | None = None) -> None:
    ok = importlib.util.find_spec(module) is not None
    add("OK" if ok else "FAIL", f"python 包 {pip_name or module}",
        "" if ok else f"缺依赖，执行 pip install -r requirements.txt")


def main() -> None:
    # 1) Python 版本
    v = sys.version_info
    add("OK" if v >= (3, 9) else "FAIL", f"Python {v.major}.{v.minor}.{v.micro}",
        "" if v >= (3, 9) else "需要 Python >= 3.9")

    # 2) 核心文件
    for rel in [
        "SKILL.md",
        "references/l2-scoring.md",
        "references/spot-picking.md",
        "references/route-plan.md",
        "references/food-lodging.md",
        "references/l3-generation.md",
        "references/l4-weather.md",
        "references/tas-export.md",
        "templates/guide.md",
        "templates/guide.html",
        "templates/guide.css",
        "scripts/md2html.py",
        "tools/Spider_XHS/xhs_cli.py",
        "tools/Spider_XHS/.env.example",
        "tools/Spider_XHS/node_modules/crypto-js/package.json",
        "tools/bilibili/bili_cli.py",
        "tools/travel-agent-skill/scripts/generate_travel_web.py",
    ]:
        p = ROOT / rel
        add("OK" if p.is_file() else "FAIL", f"文件 {rel}", "" if p.is_file() else "缺失，仓库不完整")

    # 3) Python 依赖
    for mod, pip_name in [
        ("markdown", "markdown"),
        ("requests", "requests"),
        ("loguru", "loguru"),
        ("dotenv", "python-dotenv"),
        ("curl_cffi", "curl_cffi"),
        ("cryptography", "cryptography"),
        ("execjs", "PyExecJS"),
    ]:
        check_pkg(mod, pip_name)

    # 4) Node.js（小红书签名依赖）
    node = shutil.which("node")
    if node:
        try:
            ver = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
        except Exception:
            ver = "?"
        add("OK", f"Node.js {ver}", node)
    else:
        add("FAIL", "Node.js", "未找到 node，小红书签名需要 Node.js >= 18")

    # 5) 小红书 Cookie
    env_path = TOOLS / "Spider_XHS" / ".env"
    if not env_path.is_file():
        add("WARN", "小红书 Cookie", "未配置 tools/Spider_XHS/.env（复制 .env.example 并填 COOKIES）")
    else:
        text = env_path.read_text(encoding="utf-8", errors="ignore")
        has_a1 = "a1=" in text
        has_session = "web_session=" in text
        if has_a1 and has_session:
            add("OK", "小红书 Cookie", "已配置（a1 + web_session）")
        else:
            add("WARN", "小红书 Cookie", "COOKIES 缺少 a1 或 web_session，可能已失效/不完整")

    # 6) Edge（B站字幕 / 登录态页面）
    edge_candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path("/Applications/Microsoft Edge.app"),
    ]
    if any(p.exists() for p in edge_candidates) or shutil.which("msedge"):
        add("OK", "Microsoft Edge", "已安装")
    else:
        add("WARN", "Microsoft Edge", "未检测到；B站字幕需通过 WorkBuddy 扩展操控本机 Edge")

    # 输出
    width = max(len(n) for _, n, _ in results) + 2
    for level, name, detail in results:
        print(f"[{level:<4}] {name:<{width}} {detail}".rstrip())
    fails = sum(1 for lv, _, _ in results if lv == "FAIL")
    warns = sum(1 for lv, _, _ in results if lv == "WARN")
    print(f"\n合计：{len(results)} 项，FAIL {fails}，WARN {warns}")
    if fails:
        print("有 FAIL 项：按提示补齐后重跑。")
        sys.exit(1)
    print("环境就绪，可以开始使用 travel-guide。")


if __name__ == "__main__":
    main()
