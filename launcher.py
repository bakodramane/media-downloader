from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn
from PIL import Image, ImageDraw

from backend.autostart import is_autostart_enabled, is_autostart_supported, set_autostart
from backend.main import _open_in_file_manager, app
from backend.paths import get_data_dir

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def setup_logging() -> None:
    log_dir = get_data_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "streamfetch.log"
    handlers: list[logging.Handler] = [logging.FileHandler(log_file, encoding="utf-8")]
    if sys.stdout is not None and not getattr(sys, "frozen", False):
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )


def create_app_icon(size: int = 64) -> Image.Image:
    """Draw a crisp rounded-square indigo/cyan download icon."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded indigo background with subtle cyan accent band
    pad = max(2, size // 16)
    radius = max(8, size // 4)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(99, 102, 241, 255),
    )
    # Subtle bottom highlight
    draw.rounded_rectangle(
        [pad, size // 2, size - pad, size - pad],
        radius=radius,
        fill=(67, 56, 202, 160),
    )

    # White download arrow + base bar
    cx = size // 2
    stroke = max(3, size // 11)
    top_y = int(size * 0.23)
    tip_y = int(size * 0.64)
    wing_y = int(size * 0.46)
    wing_dx = int(size * 0.19)
    bar_y = int(size * 0.77)
    bar_dx = int(size * 0.25)

    white = (255, 255, 255, 255)
    draw.line([(cx, top_y), (cx, tip_y)], fill=white, width=stroke)
    draw.line([(cx - wing_dx, wing_y), (cx, tip_y), (cx + wing_dx, wing_y)], fill=white, width=stroke, joint="curve")
    draw.line([(cx - bar_dx, bar_y), (cx + bar_dx, bar_y)], fill=white, width=stroke)
    return img


def is_server_running(host: str, port: int, timeout: float = 0.6) -> bool:
    url = f"http://{host}:{port}/api/status"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def wait_for_server(host: str, port: int, timeout_s: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if is_server_running(host, port, timeout=0.4):
            return True
        time.sleep(0.2)
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="StreamFetch Portable Desktop Launcher")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--background",
        action="store_true",
        help="Start quietly in the system tray without opening a browser tab.",
    )
    parser.add_argument(
        "--no-tray",
        action="store_true",
        help="Run the HTTP server in the foreground without a system tray icon.",
    )
    args = parser.parse_args()

    setup_logging()
    logger = logging.getLogger("streamfetch.launcher")
    url = f"http://{args.host}:{args.port}"

    # Single-instance check: if already running, just open the web UI and exit cleanly.
    if is_server_running(args.host, args.port):
        logger.info("StreamFetch is already running at %s", url)
        if not args.background:
            webbrowser.open(url)
        return

    config = uvicorn.Config(
        app=app,
        host=args.host,
        port=args.port,
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)

    if args.no_tray:
        if not args.background:
            threading.Thread(
                target=lambda: wait_for_server(args.host, args.port) and webbrowser.open(url),
                daemon=True,
            ).start()
        server.run()
        return

    server_thread = threading.Thread(target=server.run, name="uvicorn-server", daemon=True)
    server_thread.start()

    if wait_for_server(args.host, args.port):
        logger.info("StreamFetch server ready at %s", url)
        if not args.background:
            webbrowser.open(url)
    else:
        logger.warning("Timed out waiting for server at %s", url)

    try:
        import pystray
    except Exception as exc:
        logger.warning("pystray unavailable (%s); staying in foreground.", exc)
        server_thread.join()
        return

    def on_open(_icon, _item) -> None:
        webbrowser.open(url)

    def on_open_downloads(_icon, _item) -> None:
        try:
            out_dir = Path(app.state.storage.get_settings().output_dir).expanduser()
            _open_in_file_manager(out_dir, select_file=False)
        except Exception as exc:
            logger.error("Could not open downloads folder: %s", exc)

    def on_toggle_autostart(icon, _item) -> None:
        try:
            new_state = not is_autostart_enabled()
            set_autostart(new_state, port=args.port)
            icon.update_menu()
            logger.info("Windows auto-start set to %s", new_state)
        except Exception as exc:
            logger.error("Failed toggling auto-start: %s", exc)

    def on_quit(icon, _item) -> None:
        logger.info("Shutting down StreamFetch...")
        server.should_exit = True
        icon.stop()

    menu_items = [
        pystray.MenuItem("Open StreamFetch", on_open, default=True),
        pystray.MenuItem("Open Downloads Folder", on_open_downloads),
    ]
    if is_autostart_supported():
        menu_items.append(
            pystray.MenuItem(
                "Start with Windows",
                on_toggle_autostart,
                checked=lambda _item: is_autostart_enabled(),
            )
        )
    menu_items.extend(
        [
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit StreamFetch", on_quit),
        ]
    )

    tray = pystray.Icon(
        name="StreamFetch",
        icon=create_app_icon(64),
        title=f"StreamFetch ({url})",
        menu=pystray.Menu(*menu_items),
    )

    try:
        tray.run()
    finally:
        server.should_exit = True
        server_thread.join(timeout=5.0)


if __name__ == "__main__":
    # Necessary on Windows when frozen with PyInstaller
    if os.name == "nt":
        import multiprocessing

        multiprocessing.freeze_support()
    main()
