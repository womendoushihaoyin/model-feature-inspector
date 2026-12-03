"""Native Desktop Application Launcher for Model Feature Inspector.

Starts the embedded FastAPI + Uvicorn backend on a free localhost port and
presents the Three.js 3D Inspector inside a native macOS/Windows desktop window
(via pywebview), with one-click fallback to the system browser.
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from inspector.config import DATA_DIR, JOBS_DIR, CACHE_DIR, discover_slicer
from inspector.server import app, set_runtime_url


def _pick_free_port(preferred: int = 8765) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_health(url: str, timeout_s: float = 15.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def _start_server_thread(host: str, port: int) -> uvicorn.Server:
    # log_config=None avoids crashes in windowed PyInstaller apps where sys.stdout is None
    config = uvicorn.Config(
        app=app,
        host=host,
        port=port,
        log_level="warning",
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    return server


def main() -> int:
    parser = argparse.ArgumentParser(description="Model Feature Inspector Desktop App")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--browser", action="store_true", help="Open in default browser instead of native window")
    parser.add_argument("--self-test", action="store_true", help="Verify startup, API health, and exit")
    args, _ = parser.parse_known_args()

    # Ensure writable runtime directories exist (especially inside frozen .app)
    for d in (DATA_DIR, JOBS_DIR, CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)

    port = _pick_free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    set_runtime_url(url)

    server = _start_server_thread("127.0.0.1", port)
    healthy = _wait_for_health(url, timeout_s=15.0)

    if args.self_test:
        disc = discover_slicer()
        print(f"SELF_TEST healthy={healthy} url={url} slicer={disc.name} data_dir={DATA_DIR}")
        server.should_exit = True
        return 0 if healthy else 1

    if not healthy:
        print("Error: embedded backend failed to start.", file=sys.stderr)
        return 1

    if args.browser:
        webbrowser.open(url)
        try:
            while not server.should_exit:
                time.sleep(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
        return 0

    try:
        import webview

        webview.create_window(
            title="Model Feature Inspector — 3D 模型工艺特征体检工具",
            url=url,
            width=1440,
            height=900,
            min_size=(1080, 680),
            background_color="#0b1120",
        )
        webview.start(debug=False)
    except Exception:
        # Fallback cleanly to default browser if webview cannot initialize
        webbrowser.open(url)
        try:
            while not server.should_exit:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    finally:
        server.should_exit = True

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
