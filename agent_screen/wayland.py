"""A virtual mouse and keyboard for one Wayland display.

Speaks the wire protocol directly, so there is nothing to install. One connection
stays open for the life of the screen: held keys stay held between commands, and
apps never see the devices come and go.
"""
import os
import socket
import struct
import subprocess
import threading
import time

BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112, "back": 0x113, "forward": 0x114}

_ROWS = [(2, "1234567890-=", "!@#$%^&*()_+"), (16, "qwertyuiop[]", "QWERTYUIOP{}"),
         (30, "asdfghjkl;'`", 'ASDFGHJKL:"~'), (43, "\\zxcvbnm,./", "|ZXCVBNM<>?")]
CHARS = {" ": (57, False), "\n": (28, False), "\t": (15, False)}
for _first, _plain, _shifted in _ROWS:
    for _i, (_a, _b) in enumerate(zip(_plain, _shifted)):
        CHARS[_a], CHARS[_b] = (_first + _i, False), (_first + _i, True)

KEYS = {"esc": 1, "escape": 1, "backspace": 14, "tab": 15, "enter": 28, "return": 28, "ctrl": 29,
        "control": 29, "shift": 42, "alt": 56, "space": 57, "capslock": 58, "rctrl": 97, "ralt": 100,
        "rshift": 54, "home": 102, "up": 103, "pageup": 104, "left": 105, "right": 106, "end": 107,
        "down": 108, "pagedown": 109, "insert": 110, "delete": 111, "super": 125, "meta": 125,
        "plus": 13, "minus": 12, "f11": 87, "f12": 88, **{f"f{n}": 58 + n for n in range(1, 11)}}
MODIFIERS = {42: 1, 54: 1, 29: 4, 97: 4, 56: 8, 100: 8, 125: 64}


def key_code(name: str) -> int:
    if name.lower() in KEYS:
        return KEYS[name.lower()]
    if len(name) == 1 and name.lower() in CHARS:
        return CHARS[name.lower()][0]
    raise ValueError(f"unknown key {name!r}. Use a character or one of: {', '.join(sorted(KEYS))}")


def _string(text: str) -> bytes:
    data = text.encode() + b"\0"
    return struct.pack("<I", len(data)) + data + b"\0" * (-len(data) % 4)


def _fixed(value: float) -> int:
    return round(value * 256)


class Input:
    def __init__(self, socket_path: str):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(socket_path)
        self.lock = threading.RLock()
        self.next_id = 2
        self.globals: dict[str, int] = {}
        self.held: set[int] = set()
        self.registry = self._new()
        self._send(1, 1, struct.pack("<I", self.registry))
        self._roundtrip()
        seat = self._bind("wl_seat", 1)
        pointers = self._bind("zwlr_virtual_pointer_manager_v1", 1)
        keyboards = self._bind("zwp_virtual_keyboard_manager_v1", 1)
        self.pointer, self.keyboard = self._new(), self._new()
        self._send(pointers, 0, struct.pack("<II", seat, self.pointer))
        self._send(keyboards, 0, struct.pack("<II", seat, self.keyboard))
        keymap = subprocess.run(["xkbcli", "compile-keymap", "--layout", "us"], check=True,
                                capture_output=True).stdout + b"\0"
        fd = os.memfd_create("keymap")
        try:
            os.write(fd, keymap)
            self._send(self.keyboard, 0, struct.pack("<II", 1, len(keymap)), fd)
            self._roundtrip()
        finally:
            os.close(fd)

    # Wire protocol

    def _new(self) -> int:
        self.next_id += 1
        return self.next_id - 1

    def _send(self, target: int, opcode: int, body: bytes = b"", fd: int | None = None) -> None:
        message = struct.pack("<II", target, (len(body) + 8) << 16 | opcode) + body
        if fd is None:
            self.sock.sendall(message)
        else:
            socket.send_fds(self.sock, [message], [fd])

    def _read(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            part = self.sock.recv(size - len(data))
            if not part:
                raise ConnectionError("the display closed the connection")
            data += part
        return data

    def _roundtrip(self) -> None:
        """Waits until the compositor has handled everything sent so far."""
        callback = self._new()
        self._send(1, 0, struct.pack("<I", callback))
        while True:
            target, word = struct.unpack("<II", self._read(8))
            body = self._read((word >> 16) - 8)
            opcode = word & 0xFFFF
            if target == callback:
                return
            if target == 1 and opcode == 0:
                raise ConnectionError("Wayland error: " + body[12:].rstrip(b"\0").decode(errors="replace"))
            if target == self.registry and opcode == 0:
                name, length = struct.unpack_from("<II", body)
                self.globals[body[8:7 + length].decode()] = name

    def _bind(self, interface: str, version: int) -> int:
        if interface not in self.globals:
            raise ConnectionError(f"the display does not offer {interface}")
        new = self._new()
        self._send(self.registry, 0, struct.pack("<I", self.globals[interface]) + _string(interface)
                   + struct.pack("<II", version, new))
        return new

    @staticmethod
    def _now() -> int:
        return int(time.monotonic() * 1000) & 0xFFFFFFFF

    # Mouse

    def _frame(self) -> None:
        self._send(self.pointer, 4)
        self._roundtrip()

    def move(self, x: float, y: float, width: int, height: int) -> None:
        with self.lock:
            self._send(self.pointer, 1, struct.pack("<IIIII", self._now(), int(x), int(y), width, height))
            self._frame()

    def move_by(self, dx: float, dy: float) -> None:
        with self.lock:
            self._send(self.pointer, 0, struct.pack("<Iii", self._now(), _fixed(dx), _fixed(dy)))
            self._frame()

    def button(self, name: str, down: bool) -> None:
        with self.lock:
            self._send(self.pointer, 2, struct.pack("<III", self._now(), BUTTONS[name], down))
            self._frame()

    def scroll(self, steps: int, horizontal: bool = False) -> None:
        with self.lock:
            for _ in range(abs(steps)):
                sign = 1 if steps > 0 else -1
                self._send(self.pointer, 5, struct.pack("<I", 0))
                self._send(self.pointer, 7, struct.pack("<IIii", self._now(), horizontal, _fixed(15 * sign), sign))
                self._frame()
                time.sleep(0.02)

    # Keyboard

    def key(self, code: int, down: bool) -> None:
        with self.lock:
            (self.held.add if down else self.held.discard)(code)
            self._send(self.keyboard, 1, struct.pack("<III", self._now(), code, down))
            if code in MODIFIERS:
                mask = 0
                for held in self.held:
                    mask |= MODIFIERS.get(held, 0)
                self._send(self.keyboard, 2, struct.pack("<IIII", mask, 0, 0, 0))
            self._roundtrip()

    def chord(self, codes: list[int], hold: float) -> None:
        for code in codes:
            self.key(code, True)
        time.sleep(hold)
        for code in reversed(codes):
            self.key(code, False)

    def type(self, text: str, delay: float) -> None:
        for char in text:
            code, shift = CHARS[char]
            self.chord([42, code] if shift else [code], 0.01)
            time.sleep(delay)
