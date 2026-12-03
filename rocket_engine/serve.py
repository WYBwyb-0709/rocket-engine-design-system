# -*- coding: utf-8 -*-
"""云端 / 无图形入口：启动 FastAPI 任务服务（macOS / Linux / Windows 通用）。

本地回环（默认）：
    python serve.py

容器 / 云端：
    ROCKET_TOKEN=<secret> python serve.py --host 0.0.0.0 --port 8000

安全约定：监听非回环地址时必须提供 token；服务端还会校验
``Authorization: Bearer <token>``，方便脚本与独立前端调用。
"""
from __future__ import annotations

import argparse
import os
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="火箭发动机设计系统 · 云端任务服务")
    parser.add_argument("--host", default=os.environ.get("ROCKET_HOST", "127.0.0.1"),
                        help="监听地址（默认 127.0.0.1；容器内用 0.0.0.0）")
    parser.add_argument("--port", type=int, default=int(os.environ.get("ROCKET_PORT", "8000")),
                        help="监听端口（默认 8000）")
    parser.add_argument("--token", default=os.environ.get("ROCKET_TOKEN")
                        or os.environ.get("RE_TOKEN") or "",
                        help="访问 token（默认读取 ROCKET_TOKEN）")
    parser.add_argument("--no-token", action="store_true",
                        help="显式关闭 token（仅限本机开发）")
    parser.add_argument("--cors", default=os.environ.get("ROCKET_CORS_ORIGINS", ""),
                        help="允许的跨域来源，逗号分隔；留空表示不启用 CORS")
    parser.add_argument("--forwarded-allow-ips",
                        default=os.environ.get("ROCKET_FORWARDED_ALLOW_IPS", "127.0.0.1"),
                        help="信任的代理地址（反向代理/负载均衡后面设为 *）")
    parser.add_argument("--log-level", default=os.environ.get("ROCKET_LOG_LEVEL", "info"),
                        choices=["critical", "error", "warning", "info", "debug", "trace"])
    args = parser.parse_args(argv)

    host = args.host.strip()
    token = "" if args.no_token else args.token.strip()
    loopback = host in ("127.0.0.1", "::1", "localhost")
    if not token and not loopback:
        print("拒绝启动：监听非回环地址时必须提供 ROCKET_TOKEN 或 --token；"
              "如仅本机开发请监听 127.0.0.1。", file=sys.stderr)
        return 2

    if token:
        os.environ["ROCKET_TOKEN"] = token
    if args.cors:
        os.environ["ROCKET_CORS_ORIGINS"] = args.cors
    os.environ["ROCKET_CLOUD"] = "1"
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

    import uvicorn

    from server import app

    print(f"云端任务服务：http://{host}:{args.port}")
    print(f"访问 token：{'已启用（通过 ROCKET_TOKEN / --token 提供）' if token else '未启用（仅限本机）'}")
    uvicorn.run(
        app,
        host=host,
        port=args.port,
        log_level=args.log_level,
        access_log=False,
        proxy_headers=True,
        forwarded_allow_ips=args.forwarded_allow_ips,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
