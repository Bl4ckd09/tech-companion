# droid

Local Android control over adb. Install the project with `uv sync`, then run `uv run droid --help`. Set `ANDROID_SERIAL` when multiple devices are connected and `ADB_PATH` for a non-default adb executable.

```sh
uv run droid play 'Make the text bigger'
uv run droid status
uv run droid shot -o ./screen.png
uv run droid tap 500 500 --norm
uv run droid swipe 500 800 500 200 --norm --ms 300
uv run droid type 'hello world'
uv run droid key back
uv run droid launch wifi
uv run droid tree
uv run droid reset
```

Coordinates are pixels unless `--norm` is set, then each axis runs from 0 to 1000. Normalized tap and swipe read dimensions with `adb shell wm size` without taking a screenshot. `tree` ignores device output after the closing XML hierarchy tag. `shot` defaults to `~/droid-out/shot-<unix-ms>.png`. `type` supports ASCII only. Each command emits one JSON line, including errors, and failures exit with status 1. `play` asks Jev for each step. Set `TYPESAFE_API_KEY`.
