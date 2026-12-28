# -*- coding: utf-8 -*-
"""把 travel-guide 仓库安装到 WorkBuddy 的 skill 目录（适合下载 zip / 已克隆到别处的情况）。

用法：
  python install.py                  # 安装到当前工作区 .workbuddy/skills/travel-guide
  python install.py --user           # 安装到用户级 ~/.workbuddy/skills/travel-guide
  python install.py --target <目录>  # 指定目录
  python install.py --force          # 目标已存在时覆盖

说明：
  - 不复制 .git / __pycache__ / .env；目标目录已有的 .env 不会被覆盖。
  - 最省事的用法其实是直接 git clone 到 skill 目录，见 README。
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent


def _default_target(user: bool) -> Path:
    if user:
        return Path.home() / ".workbuddy" / "skills" / "travel-guide"
    return Path.cwd() / ".workbuddy" / "skills" / "travel-guide"


def main() -> None:
    ap = argparse.ArgumentParser(description="安装 travel-guide skill")
    ap.add_argument("--target", help="目标 skill 目录")
    ap.add_argument("--user", action="store_true", help="安装到用户级 ~/.workbuddy/skills/")
    ap.add_argument("--force", action="store_true", help="目标已存在时覆盖")
    args = ap.parse_args()

    target = Path(args.target).expanduser() if args.target else _default_target(args.user)
    target = target.resolve()

    if target == SRC:
        print(f"[skip] 仓库已经位于 skill 目录：{target}")
        return

    if target.exists():
        existing = [p for p in target.iterdir() if p.name != ".git"]
        if existing and not args.force:
            print(f"[error] 目标目录已存在且非空：{target}")
            print("        加 --force 覆盖，或删除后重试。")
            sys.exit(2)

    target.parent.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns(
        ".git", "__pycache__", "*.pyc", ".env", ".venv", "venv", "*.log", ".DS_Store",
    )
    shutil.copytree(SRC, target, ignore=ignore, dirs_exist_ok=True)

    print(f"[ok] 已安装到：{target}")
    print("下一步：")
    print(f"  1) pip install -r \"{target / 'requirements.txt'}\"")
    print(f"  2) 复制 {target / 'tools' / 'Spider_XHS' / '.env.example'} 为 .env 并填写 COOKIES")
    print(f"  3) python \"{target / 'scripts' / 'check_env.py'}\"")
    print("  4) 已安装 Node.js（>=18）与 Edge 浏览器")


if __name__ == "__main__":
    main()
