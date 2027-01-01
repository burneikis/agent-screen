"""Owns one hidden screen: its sway, message bus, silent audio sink and input devices.

Runs as a systemd user service, so a screen outlives the shell that started it and
everything it launched goes away with it.
"""
import contextlib
import json
import os
import shlex
import shutil
import signal
import socketserver
import subprocess
import threading
import time

from . import paths
from .wayland import BUTTONS, CHARS, Input, key_code


def wait_for(check, seconds: float, what: str):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise RuntimeError(f"{what} did not start in {seconds:.0f} seconds")


def pactl(*args: str) -> str:
    try:
        return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def cleanup(name: str) -> None:
    """Safe to run twice, and after a crash."""
    # First, so a screen whose apps are slow to quit is not listed as running.
    with contextlib.suppress(FileNotFoundError):
        os.unlink(paths.path(name, "ctl.sock"))
    subprocess.run(["systemctl", "--user", "stop", paths.slice_name(name)], capture_output=True)
    for line in pactl("list", "short", "modules").splitlines():
        if f"sink_name={paths.sink(name)} " in line + " ":
            pactl("unload-module", line.split()[0])
    shutil.rmtree(paths.directory(name), ignore_errors=True)


class Screen:
    def __init__(self, name: str, width: int, height: int, idle: float):
        self.name, self.width, self.height, self.idle = name, width, height, idle
        self.children: list[subprocess.Popen] = []
        self.started = self.last_used = time.time()
        self.busy = 0  # open connections: foreground runs and viewers
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.env = paths.clean_env(dict(os.environ))

    def path(self, file: str) -> str:
        return paths.path(self.name, file)

    def spawn(self, *argv: str, log: str) -> subprocess.Popen:
        with open(self.path(log), "ab") as out:
            child = subprocess.Popen(argv, env=self.env, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
        self.children.append(child)
        return child

    def start(self) -> None:
        with open(os.path.join(os.path.dirname(__file__), "sway.config")) as source:
            config = source.read().replace("@SIZE@", f"{self.width}x{self.height}")
        with open(self.path("sway.config"), "w") as target:
            target.write(config)
        self.env.update(WLR_BACKENDS="headless", WLR_LIBINPUT_NO_DEVICES="1", SWAYSOCK=self.path("sway.sock"),
                        XDG_SESSION_TYPE="wayland", XDG_CURRENT_DESKTOP="sway")
        self.env.setdefault("WLR_RENDERER", "gles2")
        self.sway = self.spawn("sway", "-c", self.path("sway.config"), log="sway.log")
        # Ask this sway for its display names. Guessing could find the real desktop.
        display = self.path("display")
        command = f'printf "%s\\n%s\\n" "$WAYLAND_DISPLAY" "$DISPLAY" > {shlex.quote(display + ".new")} && ' \
                  f'mv {shlex.quote(display + ".new")} {shlex.quote(display)}'
        wait_for(lambda: self.sway.poll() is not None or os.path.exists(self.env["SWAYSOCK"]), 10, "sway")
        if self.sway.poll() is not None:
            raise RuntimeError("sway exited")
        subprocess.run(["swaymsg", "-s", self.env["SWAYSOCK"], "exec", command], env=self.env,
                       check=True, capture_output=True)
        wait_for(lambda: os.path.exists(display), 5, "the display")
        with open(display) as file:
            wayland, x11 = file.read().split("\n")[:2]
        if not wayland:
            raise RuntimeError("sway did not name its display")
        for var in ("WLR_BACKENDS", "WLR_LIBINPUT_NO_DEVICES", "WLR_RENDERER"):
            self.env.pop(var, None)
        self.env["WAYLAND_DISPLAY"] = wayland
        if x11:
            self.env["DISPLAY"] = x11
        self.input = Input(os.path.join(os.environ["XDG_RUNTIME_DIR"], wayland))

        # On the real bus, single-instance apps hand over to a window on the real desktop.
        bus = "unix:path=" + self.path("bus")
        self.spawn("dbus-daemon", f"--config-file={os.path.join(os.path.dirname(__file__), 'bus.conf')}",
                   "--nofork", "--nopidfile", "--address=" + bus, log="bus.log")
        wait_for(lambda: os.path.exists(self.path("bus")), 5, "dbus-daemon")

        sink = paths.sink(self.name)
        # Priority 0 keeps the sink from ever becoming the desktop's default output.
        muted = pactl("load-module", "module-null-sink", f"sink_name={sink}",
                      f"sink_properties=device.description={sink} priority.session=0 priority.driver=0")
        self.app_env = {k: self.env[k] for k in ("WAYLAND_DISPLAY", "DISPLAY", "SWAYSOCK", "XDG_SESSION_TYPE",
                                                 "XDG_CURRENT_DESKTOP") if k in self.env}
        self.app_env.update(DBUS_SESSION_BUS_ADDRESS=bus, AGENT_SCREEN=self.name)
        self.sound_env = {"PULSE_SINK": sink, "PIPEWIRE_NODE": sink} if muted else \
            {"PULSE_SERVER": "unix:/nonexistent", "PIPEWIRE_REMOTE": "nonexistent"}

    def watch(self) -> None:
        while not self.stopping.wait(1):
            if self.sway.poll() is not None:
                return
            with self.lock:
                if not self.busy and time.time() - self.last_used > self.idle:
                    print(f"idle for {self.idle:.0f} seconds, stopping", flush=True)
                    return
            for child in [c for c in self.children if c.poll() is not None]:
                self.children.remove(child)

    # Requests

    def handle(self, op: str, args: dict) -> dict:
        action = getattr(self, "do_" + op, None)
        if action is None:
            raise ValueError(f"unknown request {op!r}")
        return action(**args) or {}

    def do_info(self) -> dict:
        return {"name": self.name, "width": self.width, "height": self.height, "started": self.started,
                "idle": time.time() - self.last_used, "idle_limit": self.idle, "busy": self.busy,
                "env": self.app_env, "sound_env": self.sound_env, "unset": list(paths.DESKTOP_VARS)}

    def do_hold(self) -> dict:
        return self.do_info()

    def do_move(self, x: float, y: float, relative: bool = False, steps: int = 1) -> None:
        if relative:
            for _ in range(steps):
                self.input.move_by(x / steps, y / steps)
                time.sleep(0.008)
            return
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise ValueError(f"{x:g},{y:g} is outside the {self.width}x{self.height} screen")
        self.input.move(x, y, self.width, self.height)

    def do_click(self, x: float | None, y: float | None, button: str, count: int) -> None:
        if x is not None:
            self.do_move(x, y)
            time.sleep(0.03)
        for _ in range(count):
            self.input.button(button, True)
            time.sleep(0.03)
            self.input.button(button, False)
            time.sleep(0.05)

    def do_button(self, button: str, down: bool) -> None:
        if button not in BUTTONS:
            raise ValueError(f"unknown button {button!r}")
        self.input.button(button, down)

    def do_drag(self, x1: float, y1: float, x2: float, y2: float, button: str) -> None:
        self.do_move(x1, y1)
        self.input.button(button, True)
        try:
            for step in range(1, 21):
                self.do_move(x1 + (x2 - x1) * step / 20, y1 + (y2 - y1) * step / 20)
                time.sleep(0.01)
        finally:
            self.input.button(button, False)

    def do_scroll(self, steps: int, horizontal: bool) -> None:
        self.input.scroll(steps, horizontal)

    def do_key(self, chords: list[str], hold: float) -> None:
        parsed = [[key_code(k) for k in (["+"] if c == "+" else c.split("+"))] if c != "+" else [42, 13]
                  for c in chords]
        for codes in parsed:
            self.input.chord(codes, hold)
            time.sleep(0.02)

    def do_hold_keys(self, keys: list[str], down: bool) -> None:
        for code in [key_code(k) for k in keys]:
            self.input.key(code, down)

    def do_type(self, text: str, delay: float) -> None:
        if all(char in CHARS for char in text):
            self.input.type(text, delay)
        else:  # wtype makes a keymap that has the characters a US keyboard lacks
            subprocess.run(["wtype", "-d", str(int(delay * 1000)), "-"], input=text, text=True, env=self.env, check=True)

    def do_view(self, control: bool) -> dict:
        socket_path = self.path(f"vnc-{time.monotonic_ns()}.sock")
        argv = ["wayvnc", "-u", "-R", "-e", "-f", "60", "-S", socket_path + ".ctl", "-n", f"agent-screen {self.name}"]
        # Without control the agent's pointer is drawn into the picture.
        child = self.spawn(*argv, *([] if control else ["-d", "-r"]), socket_path, log="wayvnc.log")
        wait_for(lambda: child.poll() is not None or os.path.exists(socket_path), 5, "wayvnc")
        if child.poll() is not None:
            raise RuntimeError(f"wayvnc exited, see {self.path('wayvnc.log')}")
        return {"socket": socket_path}

    def do_stop(self) -> None:
        self.stopping.set()


def serve(name: str, width: int, height: int, idle: float) -> int:
    screen = Screen(name, width, height, idle)

    class Handler(socketserver.StreamRequestHandler):
        def handle(self) -> None:
            with screen.lock:
                screen.busy += 1
            try:
                for line in self.rfile:
                    try:
                        args = json.loads(line)
                        reply = screen.handle(args.pop("op"), args)
                    except Exception as error:
                        reply = {"error": str(error) or type(error).__name__}
                    self.wfile.write(json.dumps(reply).encode() + b"\n")
            except OSError:
                pass  # the command was interrupted
            finally:
                with screen.lock:
                    screen.busy -= 1
                    screen.last_used = time.time()

    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True

    signal.signal(signal.SIGTERM, lambda *_: screen.stopping.set())
    try:
        screen.start()
        # The socket appears last and in one step: it is how `start` knows the screen is ready.
        server = Server(paths.path(name, "ctl.new"), Handler)
        os.rename(paths.path(name, "ctl.new"), paths.path(name, "ctl.sock"))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        screen.watch()
    except Exception as error:
        print(f"failed: {error}", flush=True)
        with contextlib.suppress(OSError), open(paths.path(name, "sway.log"), errors="replace") as log:
            print(log.read()[-2000:], flush=True)
        return 1
    finally:
        cleanup(name)
    return 0
