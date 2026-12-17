from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from app.android.adb import AdbClient, AdbError
from app.android.device import normalized_to_pixels
from app.android.jev import play, screen_unsafe


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise AdbError(message)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="droid")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    shot = commands.add_parser("shot")
    shot.add_argument("-o", "--output")
    tap = commands.add_parser("tap")
    tap.add_argument("x", type=int)
    tap.add_argument("y", type=int)
    tap.add_argument("--norm", action="store_true")
    swipe = commands.add_parser("swipe")
    for axis in ("x1", "y1", "x2", "y2"):
        swipe.add_argument(axis, type=int)
    swipe.add_argument("--ms", type=int, default=300)
    swipe.add_argument("--norm", action="store_true")
    for command, argument in (("type", "text"), ("key", "name"), ("launch", "target")):
        commands.add_parser(command).add_argument(argument)
    commands.add_parser("tree")
    commands.add_parser("reset")
    play_cmd = commands.add_parser("play")
    play_cmd.add_argument("goal")
    play_cmd.add_argument("--steps", type=int, default=6)

    try:
        args = parser.parse_args(argv)
        client = AdbClient(adb_path=os.environ.get("ADB_PATH") or "adb", serial=os.environ.get("ANDROID_SERIAL"))
        if args.command == "status":
            device = client.selected_device()
            width, height = client.screen_dimensions()
            result = {"ok": True, "serial": device.serial, "model": device.model, "width": width, "height": height}
        elif args.command == "shot":
            image = client.screenshot()
            width, height = client.screen_dimensions(image)
            path = Path(args.output).expanduser().absolute() if args.output else Path.home() / "droid-out" / f"shot-{time.time_ns() // 1_000_000}.png"
            if not args.output:
                path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(image)
            result = {"ok": True, "path": str(path), "width": width, "height": height}
        elif args.command in ("tap", "swipe", "type") and screen_unsafe(client.screenshot()):
            result = {"ok": False, "error": "unsafe screen"}
        elif args.command in ("tap", "swipe"):
            coords = (args.x, args.y) if args.command == "tap" else (args.x1, args.y1, args.x2, args.y2)
            if args.norm:
                if any(not 0 <= value <= 1000 for value in coords):
                    raise AdbError("Normalized coordinates must be between 0 and 1000")
                width, height = client.screen_dimensions()
                coords = tuple(value for index in range(0, len(coords), 2) for value in normalized_to_pixels(coords[index], coords[index + 1], width, height))
            if args.command == "tap":
                x, y = coords
                client.tap(x, y)
                result = {"ok": True, "action": "tap", "x": x, "y": y}
            else:
                if args.ms < 0:
                    raise AdbError("Swipe duration must not be negative")
                x1, y1, x2, y2 = coords
                client.swipe(x1, y1, x2, y2, args.ms)
                result = {"ok": True, "action": "swipe", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "ms": args.ms}
        elif args.command == "type":
            client.type_text(args.text)
            result = {"ok": True, "action": "type", "chars": len(args.text)}
        elif args.command == "key":
            client.key(args.name)
            result = {"ok": True, "action": "key", "name": args.name}
        elif args.command == "launch":
            client.launch(args.target)
            result = {"ok": True, "action": "launch", "target": args.target}
        elif args.command == "play":
            result = play(client, args.goal, args.steps)
        elif args.command == "tree":
            elements = client.ui_elements()
            result = {"ok": True, "count": len(elements), "elements": elements}
        else:
            client.reset_font_scale()
            client.home()
            client.launch_settings()
            result = {"ok": True, "action": "reset"}
    except (AdbError, OSError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result))
    return 0 if result["ok"] else 1
