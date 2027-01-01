# agent-screen

Hidden screens for coding agents. An agent can run a game or GUI app, look at it, click
and type, without touching your desktop. You can watch in a window that cannot disturb it.

```sh
agent-screen start demo
agent-screen run -d demo -- godot --path ~/Code/my-game
agent-screen shot demo          # prints the path of a PNG
agent-screen click demo 640 360
agent-screen view demo          # watch it; --control to take over
agent-screen stop demo
```

`agent-screen wall` opens a window to leave open: live previews of every running screen, sized
to fit. Click one to watch it, Ctrl+click to control it.

`agent-screen -h` lists every command.

## Install

Needs Linux with systemd, sway, grim, wtype, dbus, Python 3.12+ and `xkbcli` (libxkbcommon).
X11 apps need Xwayland, and sound isolation needs `pactl` (libpulse). Watching needs `wayvnc`
and TigerVNC, and the wall needs GTK 4 with PyGObject.

Tested only on Arch Linux with sway 1.12. On Arch:

```sh
sudo pacman -S --needed sway grim wtype dbus python libxkbcommon xorg-xwayland libpulse \
    wayvnc tigervnc gtk4 python-gobject
```

Other distributions have the same tools under other package names. Then, with `~/.local/bin`
on your `PATH`:

```sh
git clone https://github.com/burneikis/agent-screen.git
cd agent-screen
mkdir -p ~/.local/bin
ln -s "$PWD/bin/agent-screen" ~/.local/bin/
```

Link the skill into your agent's skills directory, so the agent knows how to use it:

```sh
mkdir -p ~/.claude/skills && ln -s "$PWD/skill" ~/.claude/skills/agent-screen      # Claude Code
mkdir -p ~/.pi/agent/skills && ln -s "$PWD/skill" ~/.pi/agent/skills/agent-screen  # pi
```

## How it works

Each screen is a systemd user service that runs a private headless sway, with Xwayland for
X11 apps. Rendering uses the real GPU.

- **Input** comes from one virtual mouse and keyboard that live as long as the screen, so
  keys stay held between commands. Relative motion works in games that capture the mouse.
- **Watching** starts a VNC server on a private Unix socket, no network port, and it ends
  with the viewer. Without `--control` the server itself refuses input. Resizing the
  viewer never resizes the screen.
- **Sound** goes to a silent sink per screen.
- **D-Bus** is private, so single-instance apps do not open on your desktop.
- **Cleanup**: `stop`, a crash, or an hour without use (`--idle`) ends the screen and every
  app on it. A foreground `run` or an open viewer counts as use; the wall does not.

It isolates the display, not the machine: apps run as you, with your files.

## Tests

```sh
python3 -m unittest discover tests
```

They start real hidden screens. `tests/godot-probe` is a tiny game that prints its input.
