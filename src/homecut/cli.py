"""`homecut` (start it and open the browser), `homecut serve` (the backend
only: `[--host] [--port] [--reload] [--open]`) and `homecut doctor`."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import time


def _app_factory():
    from .api.app import create_app

    return create_app()


def _answers(url: str) -> bool:
    """Whether Homecut is already running there."""
    import httpx

    try:
        r = httpx.get(f"{url}/api/system", timeout=0.6)
        return r.status_code == 200 and "engine" in r.json()
    except (httpx.HTTPError, ValueError):
        return False


def _open_when_up(url: str) -> None:
    """Open the page in the browser as soon as the server answers."""
    import webbrowser

    def wait() -> None:
        for _ in range(150):
            if _answers(url):
                webbrowser.open(url)
                return
            time.sleep(0.2)

    threading.Thread(target=wait, daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="homecut", description="Homecut: family films from your own footage, made locally")
    sub = parser.add_subparsers(dest="command")
    for name, text in (("start", "start Homecut and open it in the browser (what `homecut` alone does)"),
                       ("serve", "run the backend (API + built web app)")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--host", default=None)
        cmd.add_argument("--port", type=int, default=None)
        cmd.add_argument("--reload", action="store_true", help="restart on code changes (development)")
        cmd.add_argument("--log-level", default="info")
        if name == "start":
            cmd.add_argument("--no-browser", action="store_true", help="do not open the browser")
        else:
            cmd.add_argument("--open", action="store_true", help="open the browser once it is up")
    sub.add_parser("doctor", help="check that the tools and models Homecut needs are installed")
    args = parser.parse_args(argv if argv is not None else sys.argv[1:] or ["start"])
    if args.command is None:
        args = parser.parse_args(["start"])

    if args.command == "doctor":
        from .doctor import run

        return run()

    if args.command in ("start", "serve"):
        import uvicorn

        from .config import get_settings

        if args.port:
            os.environ["HOMECUT_PORT"] = str(args.port)
        settings = get_settings()
        logging.basicConfig(
            level=args.log_level.upper(),
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            datefmt="%H:%M:%S",
        )
        logging.getLogger("httpx").setLevel(logging.WARNING)  # its one line a request is noise here
        host = args.host or settings.host
        port = args.port or settings.port
        url = f"http://{host}:{port}"
        browser = (args.command == "start" and not args.no_browser) or (args.command == "serve" and args.open)
        if args.command == "start" and _answers(url):
            # Already running (another window, an earlier start): show it, do not start a second one.
            print(f"Homecut is already running on {url}")
            if browser:
                import webbrowser

                webbrowser.open(url)
            return 0
        print(f"Homecut on {url}  (engine: {settings.engine}, films in {settings.projects_dir})")
        if args.command == "start":
            print("Leave this window open while you work. Ctrl+C stops Homecut.")
        if browser:
            _open_when_up(url)
        uvicorn.run(
            "homecut.cli:_app_factory",
            factory=True,
            host=host,
            port=port,
            reload=args.reload,
            reload_dirs=[os.path.dirname(__file__)] if args.reload else None,
            log_level=args.log_level,
            access_log=False,
            # Open pages hold an event stream for as long as they live: without a limit,
            # a stopping server waits for them forever and keeps feeding them stale state.
            timeout_graceful_shutdown=3,
        )
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
