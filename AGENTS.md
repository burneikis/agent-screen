# agent-screen

- `cli.py` is the command, `daemon.py` runs one screen, `wayland.py` is its virtual mouse and keyboard.
- No Python dependencies.
- Never fall back to the caller's display: fail instead.
- Change `skill/SKILL.md` together with the command.
- Before a commit: `python3 -m unittest discover tests`.
- Test the viewer on a second hidden screen, not on the desktop.
