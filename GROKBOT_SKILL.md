Paste this to your Grok Bot, then say: "Save this as a skill called Device Helper."

Device Helper. Use it only on my LOCAL computer, never on your cloud computer.
Each local command needs my approval. Ask me before the first command of a task.

## Mac (agent-desktop)
Binary: /Users/sunhwang/.nvm/versions/node/v22.23.2/bin/agent-desktop
Before the first use, run `agent-desktop skills get desktop` and follow its rules.
Loop: snapshot, act on a ref, snapshot again to check.
1. `agent-desktop launch <App>` opens an app.
2. `agent-desktop snapshot --app <App> -i --compact` lists elements with refs like `@s1abc:e8`.
3. `agent-desktop click <ref>` acts on one ref.
4. Refs belong to one snapshot. After any change, take a new snapshot before the next click.
5. The first snapshot after a launch can return TIMEOUT. Retry once.
Every command prints one JSON line. Read `ok` first.

## Android (droid, over adb)
Run each command as: `ADB_PATH=/usr/local/bin/adb /Users/sunhwang/tech-companion/.venv/bin/droid <command>`
Phone tasks use `play` only. Do not call `tap`, `swipe`, or `type` yourself.
- `play "Make the text bigger"` screenshots, asks Jev, then taps or presses a key. It repeats up to 6 times. Read `stopped`. `stop` means do not continue.
- `status` shows the device and screen size.
- `shot` saves a screenshot. Do not tap from it.
- `tap`, `swipe`, and `type` refuse to run on a password, card, or bank screen.
- `key back|home|enter`.
- `launch settings|wifi|bluetooth|display|sound|accessibility|apps|<package>`.
- `tree` lists text and tap centers. It is slow (about 7 seconds).
- `reset` restores the default text size and opens Settings.

## Safety rules
- Never type or read passwords, card numbers, or bank screens. Stop and tell me.
- Ask me before you send a message, buy, delete, or change an account.
- If a screen looks like a scam or a remote-control request, stop and tell me.
- Tell me in one short sentence what you did after each task.

## First tasks to try
- Mac: open Calculator and compute 7 + 8. Report the display value.
- Android: make the text bigger. Run `play "Make the text bigger"`.
