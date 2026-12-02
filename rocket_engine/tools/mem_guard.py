# -*- coding: utf-8 -*-
"""内存管家：每 15 秒采样一次，只记录，不结束任何进程。

* 日志与暂停标记放在项目的 re_build/ 下，不再依赖系统临时目录；
* 目录或日志被外部清理后会自动重建；
* 阈值按物理内存自适应：warn = max(0.20 GiB, 8%)，critical = max(0.35 GiB, 14%)；
* 只在状态变化、首次采样和每 5 分钟心跳时写日志，避免日志膨胀；
* 暂停：在 re_build/ 下放置 mem_guard.pause，恢复时删除该文件。
"""
from __future__ import annotations

import argparse
import ctypes
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG_DIR = ROOT / "re_build"
LOG_FILE = LOG_DIR / "mem_guard.log"
PAUSE_FILE = LOG_DIR / "mem_guard.pause"


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def read_memory() -> tuple[float, float, int]:
    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("GlobalMemoryStatusEx failed")
    total = status.ullTotalPhys / (1024 ** 3)
    free = status.ullAvailPhys / (1024 ** 3)
    return total, free, int(status.dwMemoryLoad)


def ensure_log_dir() -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


def rotate_log() -> None:
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 2 * 1024 * 1024:
            backup = LOG_FILE.with_suffix(".log.1")
            if backup.exists():
                backup.unlink()
            LOG_FILE.replace(backup)
    except OSError:
        pass


def append(line: str) -> None:
    ensure_log_dir()
    rotate_log()
    try:
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line.rstrip() + "\n")
    except OSError:
        pass


def top_processes(limit: int = 5) -> str:
    try:
        import psutil
    except Exception:
        return ""
    try:
        rows = []
        for process in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                info = process.info
                memory = info.get("memory_info")
                if memory is None:
                    continue
                rows.append((memory.rss, info.get("pid"), info.get("name") or "?"))
            except Exception:
                continue
        rows.sort(reverse=True)
        return " | ".join(
            f"{name}({pid}) {rss / 1024 ** 2:.0f}MB" for rss, pid, name in rows[:limit])
    except Exception:
        return ""


def sample(interval: int) -> None:
    total, free, percent = read_memory()
    warn = max(0.20, total * 0.08)
    critical = max(0.35, total * 0.14)
    if free <= critical:
        state = "CRITICAL"
    elif free <= warn:
        state = "WARN"
    else:
        state = "OK"
    return state, total, free, percent, warn, critical


def main() -> int:
    parser = argparse.ArgumentParser(description="只读内存监控")
    parser.add_argument("--interval", type=float, default=15.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()

    ensure_log_dir()
    append(f"# mem_guard start {datetime.now():%Y-%m-%d %H:%M:%S} "
           f"interval={args.interval:g}s pid={ctypes.windll.kernel32.GetCurrentProcessId()}")

    last_state = None
    last_paused = None
    tick = 0
    while True:
        paused = PAUSE_FILE.exists()
        if paused:
            if last_paused is not True:
                append(f"[{datetime.now():%H:%M:%S}] PAUSED 检测到 {PAUSE_FILE.name}")
            last_paused = True
            if args.once:
                return 0
            time.sleep(max(1.0, args.interval))
            continue
        if last_paused is True:
            append(f"[{datetime.now():%H:%M:%S}] RESUMED 暂停标记已移除")
        last_paused = False

        try:
            state, total, free, percent, warn, critical = sample(args.interval)
        except Exception as exc:  # noqa: BLE001
            append(f"[{datetime.now():%H:%M:%S}] ERROR {exc}")
            if args.once:
                return 1
            time.sleep(max(1.0, args.interval))
            continue

        tick += 1
        if state != last_state or last_state is None or tick % 20 == 0:
            detail = ""
            if state != "OK":
                processes = top_processes()
                if processes:
                    detail = f" top={processes}"
            append(
                f"[{datetime.now():%H:%M:%S}] {state:8s} "
                f"free={free:.2f}GiB/{total:.2f}GiB ({percent}% used) "
                f"warn={warn:.2f} critical={critical:.2f}{detail}")
            last_state = state

        if args.once:
            return 0
        time.sleep(max(1.0, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
