"""Follow KubeSopt Node Lab allocations in a real terminal.

    python scripts/terminal.py                # live stream + capacity header
    python scripts/terminal.py --once         # print a snapshot and exit
    python scripts/terminal.py --url http://node-lab:8100

Press Ctrl+C to stop. The dashboard shows the same feed in its Node Lab tab.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from simulation import format_event, render_report  # noqa: E402

RESET = "\033[0m"
DIM = "\033[2m"
BOLD = "\033[1m"
COLORS = {
    "ok": "\033[32m",
    "info": "\033[36m",
    "warn": "\033[33m",
    "error": "\033[31m",
}


def enable_ansi() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        kernel32.GetConsoleMode(handle, ctypes.byref(mode))
        kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:  # noqa: BLE001 - not a real console
        pass


def colorize(event: dict) -> str:
    color = COLORS.get(str(event.get("level", "info")), "")
    return f"{color}{format_event(event)}{RESET}"


def fetch_state(url: str) -> dict | None:
    try:
        response = requests.get(f"{url}/state", timeout=5)
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        return None


def print_header(url: str) -> bool:
    state = fetch_state(url)
    if state is None:
        print(f"{COLORS['error']}node lab is not reachable at {url}{RESET}")
        print(f"{DIM}start it with: uvicorn node_service:app --port 8100{RESET}")
        return False
    print(f"{BOLD}{url}{RESET}")
    print(render_report(state))
    print(f"{DIM}{'-' * 78}{RESET}")
    return True


def follow(url: str) -> int:
    if not print_header(url):
        return 1

    cursor = 0
    started = time.monotonic()
    try:
        with requests.get(
            f"{url}/stream", params={"since": cursor}, stream=True, timeout=(5, 60)
        ) as response:
            response.raise_for_status()
            for raw in response.iter_lines(decode_unicode=True):
                if raw is None:
                    continue
                if not raw or raw.startswith(":"):
                    if time.monotonic() - started > 5:
                        print(f"{DIM}[heartbeat] lab stream alive{RESET}")
                        started = time.monotonic()
                    continue
                if raw.startswith("id: "):
                    continue
                if not raw.startswith("data: "):
                    continue
                try:
                    event = json.loads(raw[6:])
                except json.JSONDecodeError:
                    continue
                print(colorize(event), flush=True)
                if time.monotonic() - started > 15:
                    header = fetch_state(url)
                    if header:
                        print(f"{DIM}{render_report(header)}{RESET}")
                    started = time.monotonic()
    except KeyboardInterrupt:
        print(f"\n{DIM}stopped{RESET}")
        return 0
    except requests.RequestException as exc:
        print(f"{COLORS['error']}stream failed: {exc}{RESET}")
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="KubeSopt Node Lab terminal")
    parser.add_argument("--url", default=os.getenv("KUBESOPT_LAB_URL", "http://localhost:8100"))
    parser.add_argument("--once", action="store_true", help="print a snapshot and exit")
    parser.add_argument("--events", type=int, default=20, help="events shown with --once")
    args = parser.parse_args()

    enable_ansi()
    url = args.url.rstrip("/")

    if args.once:
        state = fetch_state(url)
        if state is None:
            print(f"{COLORS['error']}node lab is not reachable at {url}{RESET}")
            return 1
        print(render_report(state))
        for event in state.get("events", [])[-max(1, args.events):]:
            print(colorize(event))
        return 0

    return follow(url)


if __name__ == "__main__":
    sys.exit(main())
