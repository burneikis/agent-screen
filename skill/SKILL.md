---
name: agent-screen
description: Run, screenshot and control GUI apps, games and headed browsers on a private hidden screen instead of the user's desktop. Use for any test that needs a display.
---

# agent-screen

Never open test windows, send input or take screenshots on the user's real desktop unless asked.

```bash
agent-screen start NAME                     # 1280x720, or --size 1920x1080
agent-screen run -d NAME -- godot --path .  # prints a log path; without -d, waits and passes output through
agent-screen wait NAME 'regex'              # until a window's app or title matches
agent-screen shot NAME                      # prints a PNG path
agent-screen click NAME 640 360             # screenshot pixels
agent-screen stop NAME                      # also ends its apps
```

Also `move drag scroll type key keydown keyup mousedown mouseup look windows`; see `agent-screen COMMAND -h`.

- Name screens after project and task (`tdm-aim`). One app per screen: windows tile.
- After `start`, tell the user: `agent-screen view NAME` to watch, `--control` to take over, `agent-screen wall` for all screens. Do not run these yourself unless asked.
- `stop` when done, unless the user is using it.
- Games that capture the mouse: turn with `look NAME DX DY`, walk with `key NAME w --hold 800ms`.
- Browsers: pass a fresh profile (`--user-data-dir=$(mktemp -d)`), or they open on the real desktop.
- Sound is silent (`--sound` to hear it) and D-Bus is private, so no keyring or portals (`--real-bus`).
- Files are not isolated: use temp dirs for test data.

Source: https://github.com/burneikis/agent-screen
