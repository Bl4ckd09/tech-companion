# Tech Companion

Tech Companion helps people with low digital literacy use their devices. This repo holds two versions:

- **Grok Bot version (November 2026)**: parents talk to one Grok Bot, and it operates the computer or phone for them. It won 2nd place at Grok Bot Seoul Build Day on 1 November 2026.
- **Web app (August 2026)**: an Android guidance assistant that shows users the next step for supported phone tasks, including making text larger.

## Grok Bot version

Parents talk only to a Chief of Staff bot. It passes each request to one helper:

| Helper | Job | How it works |
|---|---|---|
| PC Helper | Operates the computer | [`agent-desktop`](https://github.com/vercel-labs/agent-desktop), through the macOS accessibility tree |
| Phone Helper | Operates the Android phone | `droid`, the adb command line tool in this repo |
| Home Watch | Reports long quiet daytime hours at home | Two NU-87 boards that watch changes in Wi-Fi traffic, with no camera |

The demo used a MacBook and an Android 13 emulator. PC Helper computed 7 + 8 in Calculator. Phone Helper raised the text size to 1.15.

Home Watch is a prototype, and its code is in a separate private repo. It does not use Wi-Fi CSI and does not detect falls. It alerts the owner and never contacts the parents.

Each local command needs the owner's approval in the Grok desktop app. The helpers are told not to read or type passwords, card numbers, or bank screens. `droid` also checks the screen before it taps, swipes, or types.

- [`GROKBOT_COS_BRIEF.md`](GROKBOT_COS_BRIEF.md): instructions for the Chief of Staff bot
- [`GROKBOT_SKILL.md`](GROKBOT_SKILL.md): the Device Helper skill that the helpers share
- [`grokbot-architecture-page.html`](grokbot-architecture-page.html) and [`grokbot-techstack-page.html`](grokbot-techstack-page.html): diagrams from the event, in Korean

### droid

```sh
uv run droid status
uv run droid launch display
uv run droid play 'Make the text bigger'
uv run droid reset
```

`play` was added after the event, in December 2026. It takes a screenshot, asks TypeSafe's Jev model for the next action, runs it, and repeats up to 6 times. It stops when the goal is done or the screen looks unsafe. `play`, `tap`, `swipe`, and `type` need `TYPESAFE_API_KEY`.

Set `ADB_PATH` if `adb` is not on your path, and `ANDROID_SERIAL` if more than one device is connected. Each command prints one JSON line. `type` supports ASCII only. Run `uv run droid --help` for the full list.

## Web app

Pioneer classifies requests into intents; the orchestrator checks risk before guidance begins. Holo uses Android screenshots to suggest the next on-screen step. Explicit public Android-information lookups can use Tavily search when configured. In normal mode, ADB connects to an Android device for screenshots and actions; demo mode replaces the device, Pioneer routing, and Holo guidance with local simulations (no provider keys or Android device required). Tavily is not used in demo mode.

## Setup and run

Requires Python 3.12+ and `uv`. From this checkout:

```sh
uv sync --dev
cp .env.example .env
TECH_COMPANION_DEMO_MODE=1 uv run uvicorn app.main:app
```

Open `http://127.0.0.1:8000/` to use the demo. For a real Android device, configure the provider keys in `.env` and use ADB; see `.env.example` for the available settings. Do not set demo mode for that path.

## Tests

```sh
uv run pytest -q
```
