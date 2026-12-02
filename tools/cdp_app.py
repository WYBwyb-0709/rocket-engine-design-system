# -*- coding: utf-8 -*-
"""极简 Chrome DevTools Protocol 工具：打开页面、等待渲染、截图、求值。

前置：Chrome 已用 --headless --remote-debugging-port=9224 启动。
用法：
  python tools/cdp_app.py open http://127.0.0.1:8765/ --out shot.png --width 1500 --height 960
  python tools/cdp_app.py shot --out shot.png
  python tools/cdp_app.py eval "document.title"
  python tools/cdp_app.py list
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from websockets.sync.client import connect


class CDP:
    def __init__(self, ws_url: str):
        self.ws = connect(ws_url, max_size=64 * 1024 * 1024)
        self.next_id = 1
        self.events: list[dict] = []

    def call(self, method: str, params: dict | None = None, timeout: float = 30.0):
        message_id = self.next_id
        self.next_id += 1
        self.ws.send(json.dumps({"id": message_id, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = self.ws.recv(timeout=max(0.1, deadline - time.time()))
            payload = json.loads(raw)
            if payload.get("id") == message_id:
                if "error" in payload:
                    raise RuntimeError(f"{method}: {payload['error']}")
                return payload.get("result", {})
            self.events.append(payload)
        raise TimeoutError(method)

    def drain(self, seconds: float = 0.3) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                raw = self.ws.recv(timeout=max(0.01, deadline - time.time()))
            except TimeoutError:
                break
            self.events.append(json.loads(raw))

    def eval(self, expression: str):
        result = self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        })
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"].get("text", "JS error"))
        return result.get("result", {}).get("value")

    def wait_for(self, expression: str, expected, timeout: float = 20.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                value = self.eval(expression)
            except Exception:
                value = None
            if callable(expected):
                if expected(value):
                    return True
            elif value == expected:
                return True
            time.sleep(0.25)
        return False

    def screenshot(self, out: Path) -> None:
        result = self.call("Page.captureScreenshot", {
            "format": "png", "fromSurface": True, "captureBeyondViewport": False,
        }, timeout=60.0)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(base64.b64decode(result["data"]))

    def close(self) -> None:
        self.ws.close()


def http_json(path: str, method: str = "GET") -> dict:
    request = urllib.request.Request(f"http://127.0.0.1:9224{path}", method=method)
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def find_target(name: str = "") -> dict:
    pages = [item for item in http_json("/json/list") if item.get("type") == "page"]
    if name:
        pages = [item for item in pages if name in item.get("url", "")] or pages
    if not pages:
        raise SystemExit("没有可用的页面 target")
    return pages[0]


def connect_target(name: str = "") -> CDP:
    target = find_target(name)
    cdp = CDP(target["webSocketDebuggerUrl"])
    cdp.call("Page.enable")
    cdp.call("Runtime.enable")
    cdp.call("Log.enable")
    return cdp


def print_errors(cdp: CDP) -> None:
    errors = []
    for event in cdp.events:
        if event.get("method") == "Runtime.exceptionThrown":
            details = event["params"].get("exceptionDetails", {})
            errors.append(details.get("text", "exception"))
        elif event.get("method") == "Log.entryAdded":
            entry = event["params"].get("entry", {})
            if entry.get("level") in ("error", "warning"):
                errors.append(f"{entry.get('level')}: {entry.get('text')}")
    if errors:
        print("PAGE_ISSUES:")
        for item in errors:
            print("  " + item.replace("\n", " ")[:300])


def cmd_open(args) -> int:
    target = http_json("/json/new?about:blank", method="PUT")
    cdp = CDP(target["webSocketDebuggerUrl"])
    cdp.call("Page.enable")
    cdp.call("Runtime.enable")
    cdp.call("Log.enable")
    cdp.call("Network.enable")
    cdp.call("Network.setCacheDisabled", {"cacheDisabled": True})
    cdp.call("Emulation.setDeviceMetricsOverride", {
        "width": args.width, "height": args.height, "deviceScaleFactor": 1, "mobile": False,
    })
    cdp.call("Page.navigate", {"url": args.url})
    if not cdp.wait_for("document.readyState", "complete", timeout=25.0):
        print("WARN: readyState 未到 complete")
    cdp.wait_for("document.querySelectorAll('#param-body .field').length", lambda v: isinstance(v, int) and v >= 20, timeout=25.0)
    time.sleep(args.settle)
    cdp.screenshot(Path(args.out))
    print(f"saved {args.out} size={Path(args.out).stat().st_size}")
    print("fields=", cdp.eval("document.querySelectorAll('#param-body .field').length"))
    print("title=", cdp.eval("document.title"))
    print_errors(cdp)
    cdp.close()
    return 0


def cmd_reload(args) -> int:
    cdp = connect_target(args.match)
    cdp.call("Network.enable")
    cdp.call("Network.setCacheDisabled", {"cacheDisabled": True})
    cdp.call("Page.reload", {"ignoreCache": True})
    time.sleep(0.6)
    cdp.wait_for("document.readyState", "complete", timeout=25.0)
    cdp.wait_for("document.querySelectorAll('#param-body .field').length",
                 lambda v: isinstance(v, int) and v >= 20, timeout=25.0)
    time.sleep(args.settle)
    print("reloaded")
    print("fields=", cdp.eval("document.querySelectorAll('#param-body .field').length"))
    print("ink3=", cdp.eval("getComputedStyle(document.documentElement).getPropertyValue('--ink-3').trim()"))
    print_errors(cdp)
    cdp.close()
    return 0


def cmd_shot(args) -> int:
    cdp = connect_target(args.match)
    if args.width and args.height:
        cdp.call("Emulation.setDeviceMetricsOverride", {
            "width": args.width, "height": args.height, "deviceScaleFactor": 1, "mobile": False,
        })
        time.sleep(0.4)
    cdp.screenshot(Path(args.out))
    print(f"saved {args.out} size={Path(args.out).stat().st_size}")
    print_errors(cdp)
    cdp.close()
    return 0


def cmd_setfile(args) -> int:
    cdp = connect_target(args.match)
    document = cdp.call("DOM.getDocument", {"depth": 0})
    node = cdp.call("DOM.querySelector", {
        "nodeId": document["root"]["nodeId"], "selector": args.selector,
    })
    if not node.get("nodeId"):
        print("NODE_NOT_FOUND")
        cdp.close()
        return 1
    cdp.call("DOM.setFileInputFiles", {
        "files": [str(Path(args.path).resolve())], "nodeId": node["nodeId"],
    })
    time.sleep(0.3)
    cdp.eval(f"document.querySelector({json.dumps(args.selector)}).dispatchEvent(new Event('change', {{bubbles: true}})); 'dispatched'")
    time.sleep(args.settle)
    print("file=", args.path)
    print_errors(cdp)
    cdp.close()
    return 0


def cmd_download(args) -> int:
    target_dir = Path(args.dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    before = {item.name for item in target_dir.iterdir()}
    cdp = connect_target(args.match)
    try:
        cdp.call("Page.setDownloadBehavior", {
            "behavior": "allow", "downloadPath": str(target_dir.resolve()),
        })
    except Exception:
        cdp.call("Browser.setDownloadBehavior", {
            "behavior": "allow", "downloadPath": str(target_dir.resolve()),
            "eventsEnabled": True,
        })
    cdp.eval(args.click)
    deadline = time.time() + args.timeout
    saved = []
    while time.time() < deadline:
        current = {item.name for item in target_dir.iterdir()}
        new = [name for name in current - before if not name.endswith(".crdownload")]
        if new:
            saved = new
            pending = [name for name in current - before if name.endswith(".crdownload")]
            if not pending:
                break
        time.sleep(0.4)
    for name in saved:
        path = target_dir / name
        print(f"saved {path} size={path.stat().st_size}")
    if not saved:
        print("NO_DOWNLOAD")
    print_errors(cdp)
    cdp.close()
    return 0 if saved else 1


def cmd_eval(args) -> int:
    cdp = connect_target(args.match)
    value = cdp.eval(args.expression)
    print(json.dumps(value, ensure_ascii=False, indent=2))
    print_errors(cdp)
    cdp.close()
    return 0


def cmd_list(args) -> int:
    for item in http_json("/json/list"):
        print(item.get("type"), item.get("id"), item.get("url"))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    p_open = sub.add_parser("open")
    p_open.add_argument("url")
    p_open.add_argument("--out", required=True)
    p_open.add_argument("--width", type=int, default=1500)
    p_open.add_argument("--height", type=int, default=960)
    p_open.add_argument("--settle", type=float, default=0.8)
    p_open.set_defaults(func=cmd_open)

    p_shot = sub.add_parser("shot")
    p_shot.add_argument("--out", required=True)
    p_shot.add_argument("--match", default="")
    p_shot.add_argument("--width", type=int, default=0)
    p_shot.add_argument("--height", type=int, default=0)
    p_shot.set_defaults(func=cmd_shot)

    p_reload = sub.add_parser("reload")
    p_reload.add_argument("--match", default="")
    p_reload.add_argument("--settle", type=float, default=0.8)
    p_reload.set_defaults(func=cmd_reload)

    p_file = sub.add_parser("setfile")
    p_file.add_argument("--selector", required=True)
    p_file.add_argument("--path", required=True)
    p_file.add_argument("--match", default="")
    p_file.add_argument("--settle", type=float, default=1.5)
    p_file.set_defaults(func=cmd_setfile)

    p_download = sub.add_parser("download")
    p_download.add_argument("--click", required=True)
    p_download.add_argument("--dir", required=True)
    p_download.add_argument("--match", default="")
    p_download.add_argument("--timeout", type=float, default=60.0)
    p_download.set_defaults(func=cmd_download)

    p_eval = sub.add_parser("eval")
    p_eval.add_argument("expression")
    p_eval.add_argument("--match", default="")
    p_eval.set_defaults(func=cmd_eval)

    p_list = sub.add_parser("list")
    p_list.set_defaults(func=cmd_list)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
