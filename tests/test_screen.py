"""End-to-end tests against real hidden screens. Run: python3 -m unittest discover tests"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from agent_screen import paths, wayland  # noqa: E402

COMMAND = os.path.join(ROOT, "bin", "agent-screen")
NAME = f"test-{os.getpid()}"


def call(*args, check=True, **kwargs):
    result = subprocess.run([COMMAND, *args], capture_output=True, text=True, timeout=60, **kwargs)
    if check and result.returncode:
        raise AssertionError(f"{args}: {result.stderr}")
    return result


def until(check, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


def text_of(path):
    with open(path) as file:
        return file.read()


def sinks():
    return subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True, text=True).stdout


class Keys(unittest.TestCase):
    def test_layout(self):
        self.assertEqual(wayland.CHARS["a"], (30, False))
        self.assertEqual(wayland.CHARS["?"], (53, True))
        self.assertEqual(wayland.CHARS["|"], (43, True))
        self.assertEqual(wayland.key_code("F10"), 68)
        for code in range(32, 127):
            self.assertIn(chr(code), wayland.CHARS)

    def test_slices_do_not_nest(self):
        self.assertNotIn("a-b", paths.slice_name("a-b"))


class Screen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        call("start", NAME, "--size", "800x600")

    @classmethod
    def tearDownClass(cls):
        call("stop", NAME)

    def test_never_the_real_desktop(self):
        out = call("run", NAME, "--", "sh", "-c", 'echo "$WAYLAND_DISPLAY|$DISPLAY|$SWAYSOCK"').stdout.strip()
        ours = out.split("|")
        self.assertTrue(all(ours), out)
        for value, var in zip(ours, ("WAYLAND_DISPLAY", "DISPLAY", "SWAYSOCK")):
            self.assertNotEqual(value, os.environ.get(var))

    def test_missing_program_is_named(self):
        with tempfile.TemporaryDirectory() as tools:
            for tool in ("env", "python3"):
                os.symlink(shutil.which(tool), os.path.join(tools, tool))
            result = call("shot", NAME, check=False, env={**os.environ, "PATH": tools})
        self.assertEqual(result.returncode, 1)
        self.assertIn("grim is not installed", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_run_passes_through(self):
        result = call("run", NAME, "--", "sh", "-c", "cat; echo err >&2; exit 7", check=False, input="in")
        self.assertEqual((result.stdout, result.stderr, result.returncode), ("in", "err\n", 7))

    def test_own_bus(self):
        names = call("run", NAME, "--", "busctl", "--user", "--no-pager", "list").stdout
        self.assertIn("org.freedesktop.DBus", names)
        self.assertNotIn("org.freedesktop.systemd1", names)
        self.assertNotIn("activatable", names)

    def test_missing_command(self):
        self.assertIn("command not found", call("run", NAME, "--", "no-such-program", check=False).stderr)

    def test_detached_failure_is_reported(self):
        result = call("run", "-d", NAME, "--", "sh", "-c", "echo broken; exit 3", check=False)
        self.assertIn("broken", result.stderr)
        self.assertEqual(result.returncode, 1)

    def test_bad_input(self):
        self.assertIn("outside", call("click", NAME, "900", "10", check=False).stderr)
        self.assertIn("unknown key", call("key", NAME, "nope", check=False).stderr)
        self.assertIn("both X and Y", call("click", NAME, "5", check=False).stderr)
        self.assertIn("no screen called", call("click", "absent", check=False).stderr)

    def test_start_twice(self):
        self.assertIn("already running", call("start", NAME).stdout)
        self.assertEqual(call("start", NAME, "--size", "640x480", check=False).returncode, 1)

    def test_screenshot_size(self):
        path = call("shot", NAME).stdout.strip()
        with open(path, "rb") as file:
            header = file.read(24)
        os.unlink(path)
        self.assertEqual((int.from_bytes(header[16:20]), int.from_bytes(header[20:24])), (800, 600))

    @unittest.skipUnless(shutil.which("alacritty"), "needs alacritty")
    def test_typing(self):
        with tempfile.TemporaryDirectory() as directory:
            target = os.path.join(directory, "typed")
            call("run", "-d", NAME, "--", "alacritty", "-T", "typing", "-e", "sh", "-c", f"cat > {target}")
            call("wait", NAME, "typing")
            time.sleep(0.5)
            text = "Az09 !@#$%^&*()_+-=[]{}\\|;:'\",.<>/?`~"
            call("type", NAME, text)
            call("key", NAME, "enter")
            call("type", NAME, "h\u00e9llo \u20ac")
            call("key", NAME, "enter", "ctrl+d")
            expected = f"{text}\nh\u00e9llo \u20ac\n"
            until(lambda: os.path.exists(target) and text_of(target) == expected, 4)
            self.assertEqual(text_of(target), expected)

    @unittest.skipUnless(shutil.which("godot"), "needs godot")
    def test_game_input(self):
        out = call("run", "-d", NAME, "--", "godot", "--path", os.path.join(ROOT, "tests", "godot-probe")).stdout
        log = out.strip().split(" in ", 1)[1]
        read = lambda: text_of(log)
        self.assertTrue(until(lambda: "ready" in read(), 20))
        pid = int(call("wait", NAME, "probe").stdout.split("pid ")[1].split()[0])
        try:
            time.sleep(1)
            call("click", NAME, "300", "200")
            self.assertTrue(until(lambda: "button 1 up" in read()))
            time.sleep(0.3)
            call("look", NAME, "120", "-40")
            call("look", NAME, "-20", "0")
            call("keydown", NAME, "w")
            time.sleep(0.3)
            self.assertNotIn("key W up", read())
            call("keyup", NAME, "w")
            self.assertTrue(until(lambda: "key W up" in read()))
            self.assertIn("turned (100.0, -40.0)", read())
        finally:
            os.kill(pid, signal.SIGTERM)


class Wall(unittest.TestCase):
    def setUp(self):
        try:
            from agent_screen import wall
        except paths.ScreenError as error:
            self.skipTest(str(error))
        self.wall = wall

    def test_arrange(self):
        for count in range(1, 8):
            for width, height in ((1600, 400), (400, 1600), (1000, 700)):
                tiles = self.wall.arrange([(1280, 720)] * count, width, height, 40)
                self.assertEqual(len(tiles), count)
                for x, y, w, h in tiles:
                    self.assertTrue(x >= 0 and y >= 0 and x + w <= width + 1 and y + h <= height + 1)
        row = self.wall.arrange([(1280, 720)] * 3, 1600, 400, 40)
        self.assertEqual(len({y for _x, y, _w, _h in row}), 1)

    def test_does_not_keep_screens_alive(self):
        host, watched = NAME + "-host", NAME + "-watched"
        call("start", host)
        try:
            call("run", "-d", host, "--", COMMAND, "wall")
            call("wait", host, "Agent screens")
            call("start", watched, "--idle", "4s")
            self.assertTrue(until(lambda: not os.path.exists(paths.directory(watched)), 15))
        finally:
            call("stop", host)
            call("stop", watched)


class Lifetime(unittest.TestCase):
    def gone(self, name):
        return not os.path.exists(paths.directory(name)) and paths.sink(name) not in sinks()

    def test_stop_ends_apps(self):
        name = NAME + "-stop"
        call("start", name)
        self.assertIn(paths.sink(name), sinks())
        call("run", "-d", name, "--", "sleep", "98765")
        call("stop", name)
        self.assertTrue(until(lambda: self.gone(name)))
        self.assertTrue(until(lambda: subprocess.run(["pgrep", "-fx", "sleep 98765"], capture_output=True).returncode))

    def test_stop_with_an_app_that_will_not_quit(self):
        name = NAME + "-stubborn"
        call("start", name)
        call("run", "-d", name, "--", "sh", "-c", "trap '' TERM; exec sleep 98763")
        stopping = subprocess.Popen([COMMAND, "stop", name], stdout=subprocess.DEVNULL)
        try:
            self.assertTrue(until(lambda: not os.path.exists(paths.path(name, "ctl.sock")), 2))
            self.assertEqual(stopping.wait(9), 0)
            self.assertTrue(self.gone(name))
            self.assertTrue(subprocess.run(["pgrep", "-fx", "sleep 98763"], capture_output=True).returncode)
        finally:
            subprocess.run(["systemctl", "--user", "kill", "-s", "KILL", paths.slice_name(name)], capture_output=True)
            stopping.wait(30)

    def test_idle(self):
        name = NAME + "-idle"
        call("start", name, "--idle", "2s")
        call("run", name, "--", "sleep", "4")  # a foreground run counts as use
        self.assertTrue(os.path.exists(paths.path(name, "ctl.sock")))
        call("run", "-d", name, "--", "sleep", "98764")  # a forgotten app does not
        self.assertTrue(until(lambda: self.gone(name)))
        self.assertTrue(until(lambda: subprocess.run(["pgrep", "-fx", "sleep 98764"], capture_output=True).returncode))

    def test_crash(self):
        name = NAME + "-crash"
        call("start", name)
        subprocess.run(["systemctl", "--user", "kill", "-s", "KILL", paths.unit(name)], check=True)
        self.assertTrue(until(lambda: self.gone(name)))
        call("start", name)
        call("stop", name)


if __name__ == "__main__":
    unittest.main()
