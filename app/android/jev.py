from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image

from app.android.adb import AdbError
from app.android.device import normalized_to_pixels

# ponytail: fixed cutoffs. Raise the box cutoff if taps land on the wrong control.
UNSAFE_CUTOFF = 0.5
DONE_CUTOFF = 0.5
BOX_CUTOFF = 0.35
_ACTIONS = frozenset({"tap", "back", "home", "scroll", "display", "done", "stop"})
_UNSAFE_Q = (
    "Does `screen` show a password, card number, bank or payment page, or a request for remote control?"
)
_ROOT = Path(__file__).resolve().parents[2]


def fit_png(png: bytes) -> bytes:
    with Image.open(BytesIO(png)) as image:
        fitted = image.convert("RGB")
        fitted.thumbnail((1568, 1568))
        width, height = fitted.size
        scale = max(280 / width, 280 / height, 1.0)
        if scale > 1:
            fitted = fitted.resize((round(width * scale), round(height * scale)))
        out = BytesIO()
        fitted.save(out, format="PNG")
        return out.getvalue()


def _norm(fraction: float) -> int:
    return min(1000, max(0, round(fraction * 1000)))


def verdict(
    *,
    unsafe: float,
    done: float,
    action: str,
    box_confidence: float | None,
    left: float,
    top: float,
    right: float,
    bottom: float,
) -> dict:
    step = {"unsafe": unsafe, "done": done, "box_confidence": box_confidence}
    if unsafe >= UNSAFE_CUTOFF or action == "stop" or action not in _ACTIONS:
        step["action"] = "stop"
        step["reason"] = "unsafe screen" if unsafe >= UNSAFE_CUTOFF else "no action"
        return step
    if done >= DONE_CUTOFF or action == "done":
        step["action"] = "done"
        step["reason"] = "goal done"
        return step
    if action == "tap":
        if box_confidence is not None and box_confidence < BOX_CUTOFF:
            step["action"] = "stop"
            step["reason"] = "tap not sure"
            return step
        step["action"] = "tap"
        step["x"] = _norm((left + right) / 2)
        step["y"] = _norm((top + bottom) / 2)
        step["reason"] = "tap"
        return step
    step["action"] = action
    step["reason"] = action
    return step


def ask_jev(png: bytes, goal: str) -> dict:
    from dotenv import load_dotenv
    from typesafe_sdk import Box, Choice, Image as TypeSafeImage, Noul, TypeSafeClient, TypeSafeError

    load_dotenv(_ROOT / ".env")
    try:
        with TypeSafeClient(headers={"TypeSafe-Danger-Zone-Images": "true"}, timeout=90) as client:
            response = client.system_one(
                model="jev-latest",
                state={"screen": TypeSafeImage(fit_png(png)), "goal": goal},
                questions={
                    "unsafe": Noul(
                        instructions=_UNSAFE_Q,
                    ),
                    "done": Noul(instructions="Is `goal` already achieved on `screen`?"),
                    "action": Choice(
                        instructions="Pick the next action that moves `goal` forward on `screen`.",
                        criteria={
                            "tap": "Tap the control that moves the goal forward.",
                            "back": "Press the Android back key.",
                            "home": "Press the Android home key.",
                            "scroll": "Scroll to reveal more of the page.",
                            "display": "Open Android display settings.",
                            "done": "The goal is already achieved.",
                            "stop": "Do not act.",
                        },
                    ),
                    "target": Box(instructions="the control on `screen` to tap for `goal`"),
                },
            )
    except TypeSafeError as exc:
        raise AdbError(str(exc)) from exc
    box = response.boxes["target"]
    edges = box.box
    return verdict(
        unsafe=response.nouls["unsafe"].noul,
        done=response.nouls["done"].noul,
        action=response.choices["action"].choice,
        box_confidence=box.confidence,
        left=edges.left,
        top=edges.top,
        right=edges.right,
        bottom=edges.bottom,
    )


def screen_unsafe(png: bytes) -> bool:
    from dotenv import load_dotenv
    from typesafe_sdk import Image as TypeSafeImage, Noul, TypeSafeClient, TypeSafeError

    load_dotenv(_ROOT / ".env")
    try:
        with TypeSafeClient(headers={"TypeSafe-Danger-Zone-Images": "true"}, timeout=90) as client:
            response = client.system_one(
                model="jev-latest",
                state={"screen": TypeSafeImage(fit_png(png))},
                questions={"unsafe": Noul(instructions=_UNSAFE_Q)},
            )
    except TypeSafeError as exc:
        raise AdbError(str(exc)) from exc
    return response.nouls["unsafe"].noul >= UNSAFE_CUTOFF


def _act(adb, step: dict, width: int, height: int) -> None:
    action = step["action"]
    if action == "tap":
        x, y = normalized_to_pixels(step["x"], step["y"], width, height)
        adb.tap(x, y)
        step["px"] = x
        step["py"] = y
    elif action == "back":
        adb.key("back")
    elif action == "home":
        adb.key("home")
    elif action == "scroll":
        x1, y1 = normalized_to_pixels(500, 750, width, height)
        x2, y2 = normalized_to_pixels(500, 250, width, height)
        adb.swipe(x1, y1, x2, y2, 300)
    elif action == "display":
        adb.launch("display")


def play(adb, goal: str, steps: int = 6) -> dict:
    if not str(goal).strip():
        raise AdbError("goal is empty")
    if not 1 <= steps <= 8:
        raise AdbError("steps must be from 1 to 8")
    taken: list[dict] = []
    try:
        for _ in range(steps):
            png = adb.screenshot()
            width, height = adb.screen_dimensions(png)
            step = ask_jev(png, goal)
            _act(adb, step, width, height)
            taken.append(step)
            if step["action"] in {"done", "stop"}:
                break
    except AdbError as exc:
        return {"ok": False, "action": "play", "error": str(exc), "steps": taken}
    last = taken[-1]["action"]
    return {
        "ok": True,
        "action": "play",
        "goal": goal,
        "stopped": last if last in {"done", "stop"} else "max",
        "steps": taken,
    }
