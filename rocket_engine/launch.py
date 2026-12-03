# -*- coding: utf-8 -*-
"""桌面入口：启动本地 API，然后用 pywebview（WebView2）打开界面。

浏览器模式：python launch.py --browser
调试模式：python launch.py --debug
"""
from __future__ import annotations

import argparse
import base64
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path


def ensure_standard_streams() -> None:
    """窗口化 exe 没有控制台，sys.stdout/stderr 为 None。

    uvicorn 初始化日志时会调用 sys.stdout.isatty()，必须先补上可写流，
    否则 API 线程会在启动阶段抛 AttributeError。
    """
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def initial_window_rect() -> tuple[int, int, int | None, int | None]:
    """返回不超出工作区、并居中的窗口矩形 (w, h, x, y)。

    仅 Windows 使用 Win32 工作区；macOS / Linux 交给 pywebview 默认定位。
    """
    if os.name != "nt":
        return 1500, 960, None, None
    try:
        import ctypes
        from ctypes import wintypes

        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            work_w = int(rect.right - rect.left)
            work_h = int(rect.bottom - rect.top)
            width = max(1120, min(1500, work_w - 40))
            height = max(720, min(960, work_h - 40))
            x = max(0, (work_w - width) // 2)
            y = max(0, (work_h - height) // 2)
            return width, height, x, y
    except Exception:  # noqa: BLE001
        pass
    return 1500, 960, 0, 0


def _set_dark_titlebar(hwnd: int) -> None:
    """对指定窗口句柄应用深色标题栏，失败时静默忽略。"""
    try:
        import ctypes

        value = ctypes.c_int(1)
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = (
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint,
        )
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
            dwm.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
    except Exception:  # noqa: BLE001
        pass


def apply_dark_titlebar(window) -> None:
    """窗口显示后把原生标题栏切到深色；失败时保持系统默认。"""
    if os.name != "nt":
        return
    native = getattr(window, "native", None)
    if native is None:
        return
    try:
        hwnd = int(native.Handle.ToInt64())
        _set_dark_titlebar(hwnd)
        # shown 之后 WinForms 可能还会重绘一次非客户区，稍后再补一次。
        time.sleep(0.6)
        _set_dark_titlebar(hwnd)
    except Exception:  # noqa: BLE001
        pass


def poll_dark_titlebar(title: str) -> None:
    """兜底：WebView2 初始化慢时 shown 可能晚于窗口出现。

    只读取窗口句柄并设置 DWM 属性，不结束或操作其他窗口。
    """
    if os.name != "nt":
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        deadline = time.time() + 12.0
        while time.time() < deadline:
            hwnd = user32.FindWindowW(None, title)
            if hwnd:
                _set_dark_titlebar(int(hwnd))
                time.sleep(0.8)
                _set_dark_titlebar(int(hwnd))
                return
            time.sleep(0.25)
    except Exception:  # noqa: BLE001
        pass


def pick_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_server(port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.3)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.1)
    return False


class Bridge:
    """pywebview JS 桥：用于弹出原生保存对话框。"""

    def save_file(self, filename: str, data_b64: str):
        try:
            import webview
            if not webview.windows:
                return {"saved": False}
            window = webview.windows[0]
            target = window.create_file_dialog(
                webview.SAVE_DIALOG, save_filename=str(filename or "export.bin"))
            if not target:
                return {"saved": False}
            if isinstance(target, (list, tuple)):
                target = target[0]
            data = base64.b64decode(str(data_b64))
            path = Path(target)
            path.write_bytes(data)
            return {"saved": True, "path": str(path)}
        except Exception as exc:  # noqa: BLE001
            return {"saved": False, "error": str(exc)}


def _preload() -> None:
    """界面加载期间后台预热 trimesh / scipy，避免首次设计多等数秒。"""
    try:
        import design
        design.preload()
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    ensure_standard_streams()
    parser = argparse.ArgumentParser(description="火箭发动机设计系统 v19.0")
    parser.add_argument("--browser", action="store_true", help="使用系统浏览器而不是 pywebview")
    parser.add_argument("--port", type=int, default=0, help="固定端口（默认随机）")
    parser.add_argument("--debug", action="store_true", help="打开 WebView 开发者工具")
    parser.add_argument("--no-token", action="store_true", help="关闭本地 token（仅开发）")
    args = parser.parse_args()

    port = args.port or pick_port()
    token = "" if args.no_token else secrets.token_urlsafe(24)
    if token:
        os.environ["RE_TOKEN"] = token
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

    import uvicorn
    from server import app

    threading.Thread(target=_preload, name="rocket-preload", daemon=True).start()

    config = uvicorn.Config(
        app, host="127.0.0.1", port=port,
        log_level="warning" if not args.debug else "info",
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="rocket-api", daemon=True)
    thread.start()
    if not wait_for_server(port):
        print("本地服务启动失败", file=sys.stderr)
        return 2

    query = f"?token={token}" if token else ""
    url = f"http://127.0.0.1:{port}/{query}"

    if args.browser:
        webbrowser.open(url)
        print(f"界面地址：{url}")
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        server.should_exit = True
        return 0

    try:
        import webview
    except Exception as exc:  # noqa: BLE001
        print(f"pywebview 不可用，回退浏览器：{exc}", file=sys.stderr)
        webbrowser.open(url)
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        server.should_exit = True
        return 0

    bridge = Bridge()
    title = "火箭发动机设计系统 v19.0"
    width, height, x, y = initial_window_rect()
    try:
        window = webview.create_window(
            title,
            url=url,
            width=width,
            height=height,
            x=x,
            y=y,
            min_size=(1120, 720),
            background_color="#08070C",
            text_select=True,
            js_api=bridge,
        )
        window.events.shown += apply_dark_titlebar
        threading.Thread(
            target=poll_dark_titlebar, args=(title,), name="dark-titlebar", daemon=True
        ).start()
        webview.start(debug=bool(args.debug))
    except Exception as exc:  # noqa: BLE001
        print(f"WebView 启动失败，回退浏览器：{exc}", file=sys.stderr)
        webbrowser.open(url)
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    finally:
        server.should_exit = True
        thread.join(timeout=4)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
