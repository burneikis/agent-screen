# agent-screen

- `agent_screen/cli.py`: the command. `daemon.py`: one process per screen, owns sway, bus,
  sink and input. `wayland.py`: the virtual devices, speaking the wire protocol directly.
- No Python dependencies.
- Never fall back to the caller's display. If anything about the hidden one is unknown, fail.
- `skill/SKILL.md` is what agents read. Change it together with the command.
- Run `python3 -m unittest discover tests` before a commit.
- To test the viewer, open it on a second hidden screen, not on the desktop.
