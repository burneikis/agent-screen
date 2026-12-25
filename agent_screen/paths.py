"""Names and paths shared by the command and the daemon."""
import json
import os
import re
import socket

BASE = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "agent-screen")
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}")

# Anything here would point an app at the user's real desktop.
DESKTOP_VARS = ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "DISPLAY", "SWAYSOCK", "I3SOCK", "XAUTHORITY",
                "DESKTOP_STARTUP_ID", "XDG_ACTIVATION_TOKEN")


class ScreenError(Exception):
    pass


def check_name(name: str) -> str:
    if not NAME.fullmatch(name):
        raise ScreenError(f"bad screen name {name!r}: use letters, digits, - and _ (40 at most)")
    return name


def directory(name: str) -> str:
    return os.path.join(BASE, name)


def path(name: str, file: str) -> str:
    return os.path.join(BASE, name, file)


def unit(name: str) -> str:
    return f"agent-screen-{name}.service"


def slice_name(name: str) -> str:
    # A plain "-" nests slices, so stopping "a" would also stop "a-b".
    return "agentscreen-" + name.replace("-", "\\x2d") + ".slice"


def sink(name: str) -> str:
    return f"agent-screen-{name}"


def clean_env(env: dict) -> dict:
    return {k: v for k, v in env.items() if k not in DESKTOP_VARS}


def connect(name: str) -> socket.socket:
    client = socket.socket(socket.AF_UNIX)
    try:
        client.connect(path(name, "ctl.sock"))
    except OSError:
        client.close()
        raise ScreenError(f"no screen called {name!r}. Start it with: agent-screen start {name}") from None
    return client


def request(name: str, op: str, **args) -> dict:
    with connect(name) as client:
        return ask(client, op, **args)


def ask(client: socket.socket, op: str, **args) -> dict:
    client.sendall(json.dumps({"op": op, **args}).encode() + b"\n")
    with client.makefile("rb") as stream:
        line = stream.readline()
    if not line:
        raise ScreenError("the screen stopped while it handled this")
    reply = json.loads(line)
    if "error" in reply:
        raise ScreenError(reply["error"])
    return reply
