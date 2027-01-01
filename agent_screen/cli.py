"""agent-screen: hidden screens for agents to test apps on, which a person can watch."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from . import daemon, paths
from .paths import ScreenError, ask, connect, request

PROGRAM = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "agent-screen")


def seconds(text: str) -> float:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)?", text)
    if not match:
        raise argparse.ArgumentTypeError(f"{text!r} is not a time like 500ms, 30s, 45m or 2h")
    return float(match[1]) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[match[2] or "s"]


def size(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{2,5})x(\d{2,5})", text)
    if not match:
        raise argparse.ArgumentTypeError(f"{text!r} is not a size like 1280x720")
    return int(match[1]), int(match[2])


def names() -> list[str]:
    try:
        return sorted(n for n in os.listdir(paths.BASE) if os.path.exists(paths.path(n, "ctl.sock")))
    except FileNotFoundError:
        return []


def app_env(info: dict, sound: bool) -> dict:
    env = paths.clean_env(dict(os.environ))
    env.update(info["env"])
    if not sound:
        env.update(info["sound_env"])
    return env


def start(args) -> None:
    name, (width, height) = args.name, args.size or (1280, 720)
    try:
        info = request(name, "info")
    except ScreenError:
        pass
    else:
        if args.size and args.size != (info["width"], info["height"]):
            raise ScreenError(f"{name} is already running at {info['width']}x{info['height']}. Stop it first.")
        print(f"{name} is already running ({info['width']}x{info['height']})")
        return
    subprocess.run(["systemctl", "--user", "reset-failed", paths.unit(name)], capture_output=True)
    os.makedirs(paths.directory(name), mode=0o700, exist_ok=True)
    result = subprocess.run(
        ["systemd-run", "--user", "--quiet", "--collect", f"--unit={paths.unit(name)}",
         "-p", f"ExecStopPost={PROGRAM} _cleanup {name}", "-p", "TimeoutStopSec=10", "-E", f"PATH={os.environ['PATH']}",
         "--", PROGRAM, "_daemon", name, str(width), str(height), str(args.idle)], capture_output=True, text=True)
    if result.returncode:
        raise ScreenError(result.stderr.strip())
    end = time.monotonic() + 20
    while time.monotonic() < end:
        if os.path.exists(paths.path(name, "ctl.sock")):
            print(f"{name} is ready ({width}x{height}). To watch it: agent-screen view {name}")
            return
        if subprocess.run(["systemctl", "--user", "is-active", "--quiet", paths.unit(name)]).returncode:
            break
        time.sleep(0.05)
    log = subprocess.run(["journalctl", "--user", "-u", paths.unit(name), "-n", "30", "-o", "cat", "--no-pager"],
                         capture_output=True, text=True).stdout
    raise ScreenError(f"{name} did not start:\n{log.strip()}")


def run(args) -> int:
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        raise ScreenError("give a command: agent-screen run NAME -- COMMAND")
    if not shutil.which(command[0]):
        raise ScreenError(f"{command[0]}: command not found")
    with connect(args.name) as client:  # an open connection keeps the screen from idling out
        info = ask(client, "hold")
        env = app_env(info, args.sound)
        bus = env.pop("DBUS_SESSION_BUS_ADDRESS")  # systemd-run needs the real one
        env["DBUS_SESSION_BUS_ADDRESS"] = os.environ.get(
            "DBUS_SESSION_BUS_ADDRESS", f"unix:path={os.environ['XDG_RUNTIME_DIR']}/bus")
        # An app that ignores the request to quit is killed after 4 seconds. This must stay well under
        # the service's own TimeoutStopSec, or systemd kills the cleanup that waits for the app.
        argv = ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--slice={paths.slice_name(args.name)}",
                "-p", "TimeoutStopSec=4",
                "--", "env", *([] if args.real_bus else [f"DBUS_SESSION_BUS_ADDRESS={bus}"]), *command]
        if not args.detach:
            child = subprocess.Popen(argv, env=env)
            while True:
                try:
                    return child.wait()
                except KeyboardInterrupt:
                    continue  # the app got it too, and decides
        fd, log = tempfile.mkstemp(prefix="app-", suffix=".log", dir=paths.directory(args.name))
        child = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=fd, stderr=fd, start_new_session=True)
        time.sleep(0.5)
        if child.poll():
            with open(log, errors="replace") as file:
                raise ScreenError(f"{command[0]} exited with code {child.returncode}:\n{file.read()[-2000:]}")
        print(f"started, output in {log}")
        return 0


def shot(args) -> None:
    info = request(args.name, "info")
    output = args.output or os.path.join(
        tempfile.gettempdir(), f"agent-screen-{args.name}-{time.strftime('%H%M%S')}-{time.time_ns() // 10**6 % 1000:03}.png")
    argv = ["grim", *(["-c"] if args.cursor else []), *(["-g", args.region] if args.region else []), output]
    result = subprocess.run(argv, env=app_env(info, False), capture_output=True, text=True)
    if result.returncode:
        raise ScreenError(f"grim: {result.stderr.strip()}")
    print(output)


def find_windows(name: str) -> list[dict]:
    info = request(name, "info")
    tree = json.loads(subprocess.run(["swaymsg", "-s", info["env"]["SWAYSOCK"], "-t", "get_tree", "-r"],
                                     check=True, capture_output=True, text=True).stdout)
    found, nodes = [], [tree]
    while nodes:
        node = nodes.pop()
        nodes += node["nodes"] + node["floating_nodes"]
        if node.get("pid") and node["type"] in ("con", "floating_con"):
            properties = node.get("window_properties") or {}
            found.append({"title": node["name"] or "", "app": node.get("app_id") or properties.get("class") or "",
                          "pid": node["pid"], "focused": node["focused"], **node["rect"]})
    return found


def show_windows(found: list[dict]) -> None:
    for w in found:
        print(f"{w['x']},{w['y']} {w['width']}x{w['height']}  pid {w['pid']}  {w['app']}  {w['title']!r}"
              + ("  focused" if w["focused"] else ""))


def windows(args) -> None:
    show_windows(find_windows(args.name))


def wait(args) -> None:
    end = time.monotonic() + args.timeout
    while True:
        found = [w for w in find_windows(args.name) if re.search(args.pattern, f"{w['app']} {w['title']}", re.I)]
        if found:
            return show_windows(found)
        if time.monotonic() > end:
            raise ScreenError(f"no window matched {args.pattern!r} in {args.timeout:g} seconds")
        time.sleep(0.2)


def view(args) -> int:
    missing = [c for c in ("wayvnc", "vncviewer") if not shutil.which(c)]
    if missing:
        raise ScreenError(f"{' and '.join(missing)} not found. Install with: sudo pacman -S --needed wayvnc tigervnc")
    with connect(args.name) as client:
        ask(client, "hold")
        socket_path = ask(client, "view", control=args.control)["socket"]
        # RemoteResize off: resizing the viewer must never resize the app under test.
        return subprocess.run(["vncviewer", "-RemoteResize=0", "-Shared=1", "-AlertOnFatalError=0",
                               "-ReconnectOnError=0", f"-ViewOnly={int(not args.control)}",
                               socket_path], stderr=subprocess.DEVNULL).returncode


def wall(_args) -> int:
    from . import wall  # only this command needs GTK
    return wall.main()


def list_screens(_args) -> None:
    for name in names():
        try:
            info = request(name, "info")
        except ScreenError:
            continue
        state = "in use" if info["busy"] > 1 else f"idle {info['idle'] / 60:.0f}m of {info['idle_limit'] / 60:.0f}m"
        print(f"{name}  {info['width']}x{info['height']}  {state}")


def stop(args) -> None:
    targets = names() if args.all else [args.name]
    if targets == [None]:
        raise ScreenError("give a name or --all")
    for name in targets:
        known = os.path.exists(paths.directory(name))
        subprocess.run(["systemctl", "--user", "stop", paths.unit(name)], capture_output=True)
        daemon.cleanup(name)
        print(f"{name} stopped" if known else f"{name} was not running")


def env(args) -> None:
    info = request(args.name, "info")
    for name in info["unset"]:
        if name not in info["env"]:
            print(f"unset {name}")
    for key, value in {**info["env"], **info["sound_env"]}.items():
        print(f"export {key}='{value}'")


def send(op: str, *fields: str):
    return lambda args: request(args.name, op, **{f: getattr(args, f) for f in fields}) and None


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="agent-screen", description=__doc__.split(": ", 1)[1])
    commands = top.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def add(name: str, action, help: str, named: bool = True):
        sub = commands.add_parser(name, help=help, description=help)
        if named:
            sub.add_argument("name", type=paths.check_name, metavar="NAME")
        sub.set_defaults(action=action)
        return sub

    def button(sub):
        sub.add_argument("--button", choices=list(daemon.BUTTONS), default="left")

    p = add("start", start, "start a hidden screen")
    p.add_argument("--size", type=size, help="default 1280x720")
    p.add_argument("--idle", type=seconds, default=3600.0, help="stop after this long without use (default 1h)")
    p = add("run", run, "run a program on the screen and wait for it")
    p.add_argument("-d", "--detach", action="store_true", help="return at once, output goes to a log")
    p.add_argument("--sound", action="store_true", help="play its sound on the real speakers")
    p.add_argument("--real-bus", action="store_true", help="use the desktop's D-Bus session (keyring, portals)")
    p.add_argument("command", nargs=argparse.REMAINDER, metavar="-- COMMAND")
    p = add("shot", shot, "save a screenshot and print its path")
    p.add_argument("-o", "--output")
    p.add_argument("--region", help='"X,Y WIDTHxHEIGHT"')
    p.add_argument("--cursor", action="store_true", help="include the mouse pointer")
    add("windows", windows, "list windows")
    p = add("wait", wait, "wait for a window whose app or title matches")
    p.add_argument("pattern", metavar="REGEX")
    p.add_argument("--timeout", type=seconds, default=30.0)

    p = add("click", send("click", "x", "y", "button", "count"), "click, at X Y if given")
    p.add_argument("x", type=float, nargs="?")
    p.add_argument("y", type=float, nargs="?")
    button(p)
    p.add_argument("--count", type=int, default=1, help="2 for a double click")
    p = add("move", send("move", "x", "y"), "move the pointer to X Y")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)
    p = add("look", send("move", "x", "y", "relative", "steps"), "move the mouse by DX DY, for games that capture it")
    p.add_argument("x", type=float, metavar="DX")
    p.add_argument("y", type=float, metavar="DY")
    p.add_argument("--steps", type=int, default=10)
    p.set_defaults(relative=True)
    p = add("drag", send("drag", "x1", "y1", "x2", "y2", "button"), "drag from X1 Y1 to X2 Y2")
    for field in ("x1", "y1", "x2", "y2"):
        p.add_argument(field, type=float)
    button(p)
    p = add("scroll", send("scroll", "steps", "horizontal"), "scroll by wheel steps, positive is down")
    p.add_argument("steps", type=int)
    p.add_argument("--horizontal", action="store_true")
    for name, down in (("mousedown", True), ("mouseup", False)):
        p = add(name, send("button", "button", "down"), f"{'hold' if down else 'release'} a mouse button")
        button(p)
        p.set_defaults(down=down)
    p = add("key", send("key", "chords", "hold"), "press keys in order, such as ctrl+s enter")
    p.add_argument("chords", nargs="+", metavar="KEY")
    p.add_argument("--hold", type=seconds, default=0.03, help="how long each stays down, such as 500ms")
    for name, down in (("keydown", True), ("keyup", False)):
        p = add(name, send("hold_keys", "keys", "down"), f"{'hold' if down else 'release'} keys")
        p.add_argument("keys", nargs="+", metavar="KEY")
        p.set_defaults(down=down)
    p = add("type", send("type", "text", "delay"), "type text")
    p.add_argument("text")
    p.add_argument("--delay", type=seconds, default=0.01, help="pause between characters")

    p = add("view", view, "watch the screen in a window on the real desktop")
    p.add_argument("--control", action="store_true", help="also send your mouse and keyboard to it")
    add("wall", wall, "keep a window open with live previews of all screens", named=False)
    add("env", env, 'print its environment, for eval "$(agent-screen env NAME)"')
    add("list", list_screens, "list running screens", named=False)
    p = add("stop", stop, "stop a screen and everything on it", named=False)
    p.add_argument("name", nargs="?", type=paths.check_name, metavar="NAME")
    p.add_argument("--all", action="store_true")
    return top


def main() -> int:
    argv = sys.argv[1:]
    if argv[:1] == ["_daemon"]:
        return daemon.serve(argv[1], int(argv[2]), int(argv[3]), float(argv[4]))
    if argv[:1] == ["_cleanup"]:
        daemon.cleanup(argv[1])
        return 0
    try:
        args = parser().parse_args(argv)
        if args.cmd == "click" and (args.x is None) != (args.y is None):
            raise ScreenError("click needs both X and Y, or neither")
        return args.action(args) or 0
    except ScreenError as error:
        print(f"agent-screen: {error}", file=sys.stderr)
        return 1
    except FileNotFoundError as error:
        if not error.filename or "/" in str(error.filename):
            raise  # a file, not a program looked up on PATH
        print(f"agent-screen: {error.filename} is not installed, see Install in the README", file=sys.stderr)
        return 1
