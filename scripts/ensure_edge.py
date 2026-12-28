# encoding: utf-8
"""L1 登录态前置：确保 Edge 浏览器在运行（扩展依赖 Edge 进程存活才能连上）。

背景：WorkBuddy 浏览器扩展通过 native messaging 与 Edge 通信，Edge 一旦退出，
扩展 service worker 停止、连接断开，browsers_list 就只剩内置浏览器(browser_id=1)。
因此 B站字幕、小红书这类需要登录态的采集，开工前必须先拉起 Edge。

用法：
  python ensure_edge.py                # 检测 + 未运行则前台启动（打开窗口，可靠）
  python ensure_edge.py --check-only   # 只检测不启动，输出 running 状态

注：Edge 的 --no-startup-window 后台模式实测不稳定（进程拉起后立即退出），
故默认用前台启动（无参数），保证扩展 service worker 能正常起来并连上 native host。

输出（JSON）：
  {"running": true|false, "started": true|false, "edge_exe": "...", "msg": "..."}
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

PROC_NAME = "msedge.exe"


def _edge_running() -> bool:
    """检测 Edge 进程是否在运行。"""
    try:
        out = subprocess.run(
            ["tasklist"], capture_output=True, text=True,
            encoding="utf-8", errors="ignore", timeout=30,
        )
        return PROC_NAME in out.stdout.lower()
    except Exception:
        return False


def _find_edge() -> str:
    """定位 Edge 可执行文件，返回路径（找不到返回空串）。"""
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    candidates = [
        os.path.join(pf86, r"Microsoft\Edge\Application", PROC_NAME),
        os.path.join(pf, r"Microsoft\Edge\Application", PROC_NAME),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return ""


def _start_edge(exe: str) -> tuple[bool, str]:
    """前台启动 Edge（无参数，可靠）。返回 (是否成功, 错误信息)。"""
    try:
        # 非阻塞启动；stdout/stderr 丢到 DEVNULL，避免卡住
        subprocess.Popen(
            [exe],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            close_fds=True,
        )
        return True, ""
    except Exception as e:
        return False, str(e)


def main() -> None:
    parser = argparse.ArgumentParser(description="确保 Edge 浏览器在运行（登录态采集前置）")
    parser.add_argument("--check-only", action="store_true", help="只检测不启动")
    parser.add_argument("--wait", type=int, default=8, help="启动后等待秒数（默认 8）")
    args = parser.parse_args()

    result = {
        "running": False,
        "started": False,
        "edge_exe": "",
        "msg": "",
    }

    if _edge_running():
        result["running"] = True
        result["msg"] = "Edge 已在运行，无需启动"
        print(json.dumps(result, ensure_ascii=False))
        return

    if args.check_only:
        result["running"] = False
        result["msg"] = "Edge 未运行（--check-only 不启动）"
        print(json.dumps(result, ensure_ascii=False))
        return

    exe = _find_edge()
    if not exe:
        result["msg"] = "未找到 Edge 可执行文件（msedge.exe）"
        print(json.dumps(result, ensure_ascii=False))
        sys.exit(1)

    result["edge_exe"] = exe
    ok, err = _start_edge(exe)
    if not ok:
        result["msg"] = f"启动失败: {err}"
        print(json.dumps(result, ensure_ascii=False))
        sys.exit(1)

    # 等进程起来
    for _ in range(args.wait):
        time.sleep(1)
        if _edge_running():
            result["running"] = True
            result["started"] = True
            result["msg"] = "Edge 已启动（前台窗口）"
            print(json.dumps(result, ensure_ascii=False))
            return

    result["msg"] = f"启动命令已发出，但 {args.wait}s 内未检测到进程"
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(1)


if __name__ == "__main__":
    main()
