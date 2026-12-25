---
name: agent-screen
description: Run and test anything that needs a display (games, GUI apps, headed browsers, Electron, emulators) on a private hidden screen with its own mouse and keyboard, never on the user's desktop. Use to launch an app and see it, take screenshots of it, click, type or play it, or when the user wants to watch an agent's test.
---

# agent-screen

Never open test windows on the user's real desktop, and never send input or take
screenshots there, unless the user asks for exactly that. Use a hidden screen:

```bash
agent-screen start NAME                       # 1280x720; --size 1920x1080, --idle 2h
agent-screen run -d NAME -- godot --path .    # -d returns at once and prints a log path
agent-screen wait NAME 'regex'                # until a window's app or title matches
agent-screen shot NAME                        # prints a PNG path: read it
agent-screen click NAME 640 360               # pixels as in the screenshot
agent-screen stop NAME                        # ends the screen and every app on it
```

Without `-d`, `run` waits and passes through output and the exit code (test suites).
Input: `click move drag scroll type key keydown keyup mousedown mouseup look`.
`agent-screen COMMAND -h` has the options.

## Rules
- Name the screen after the project and task (`tdm-aim`), so parallel sessions never share one.
- After `start`, tell the user they can watch with `agent-screen view NAME`. Do not run
  `view` yourself unless asked: it opens a window on their desktop.
- `stop` it when you finish, unless the user is watching or wants to try it (`view NAME --control`).
- One app per screen. A second window halves the first; start a second screen instead.
- Look before and after you act: a click that did nothing is usually a window still loading.

## Games
- A game that captured the mouse ignores positions: turn with `look NAME DX DY`.
- Walk with `keydown NAME w`, then `keyup NAME w`; or `key NAME w --hold 800ms`.
- It shares the user's GPU. Do not leave a heavy game running while you do other work.

## Apps
- Browsers hand over to a running copy with the same profile, which is on the real desktop.
  Always pass a fresh `--user-data-dir=$(mktemp -d)` (Firefox: `--no-remote --profile DIR`).
- Sound goes to a silent sink; `--sound` plays it on the real speakers, so ask first.
- The screen has its own D-Bus: no keyring, portals or saved settings changes. `--real-bus`
  gives the app the desktop's, and single-instance apps may then open there.
- Files and settings are not isolated, only the display. Use temp directories for test data.

Source and tests: `~/Code/agent-screen`. Fix problems there, then run its tests.
