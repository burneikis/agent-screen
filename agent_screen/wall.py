"""A window that stays open and shows a live preview of every running screen."""
import os
import subprocess
import threading

from . import cli, paths

try:
    import gi
    for library, version in (("Gtk", "4.0"), ("Gdk", "4.0"), ("Gsk", "4.0"), ("Graphene", "1.0")):
        gi.require_version(library, version)
    from gi.repository import Gdk, Gio, GLib, Graphene, Gsk, Gtk, Pango
except (ImportError, ValueError) as error:
    raise paths.ScreenError("the wall needs GTK 4. Install with: sudo pacman -S --needed gtk4 python-gobject") from error

FRAME_PAUSE = 0.2  # seconds between previews of one screen
GAP, PADDING = 8, 6
CSS = f".tile {{ padding: {PADDING}px; }}"


def arrange(sizes: list[tuple[int, int]], width: float, height: float, chrome: float) -> list[tuple[float, ...]]:
    """Place pictures of these sizes in the grid that shows them largest, as x, y, width, height.
    Each tile is its picture plus `chrome` pixels of label below and padding around."""
    best, best_area = [], -1.0
    for columns in range(1, len(sizes) + 1):
        rows = -(-len(sizes) // columns)
        cell_w, cell_h = (width - GAP * (columns + 1)) / columns, (height - GAP * (rows + 1)) / rows
        tiles, area = [], 0.0
        for index, (w, h) in enumerate(sizes):
            row, column = divmod(index, columns)
            scale = max(0.0, min((cell_w - 2 * PADDING) / w, (cell_h - chrome) / h))
            tile_w, tile_h = w * scale + 2 * PADDING, h * scale + chrome
            in_row = min(columns, len(sizes) - row * columns)
            left = (width - in_row * (cell_w + GAP) + GAP) / 2  # centers a short last row
            tiles.append((left + column * (cell_w + GAP) + (cell_w - tile_w) / 2,
                          GAP + row * (cell_h + GAP) + (cell_h - tile_h) / 2, tile_w, tile_h))
            area += w * h * scale * scale
        if area > best_area:
            best, best_area = tiles, area
    return best


class Fit(Gtk.LayoutManager):
    def do_measure(self, _widget, orientation, _for_size):
        return (240, 960, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (180, 600, -1, -1)

    def do_allocate(self, widget, width, height, _baseline):
        tiles = list(widget)
        if not tiles:
            return
        chrome = max(t.measure(Gtk.Orientation.VERTICAL, -1)[0] for t in tiles)
        for tile, (x, y, w, h) in zip(tiles, arrange([t.size for t in tiles], width, height, chrome)):
            w, h = (max(size, tile.measure(way, -1)[0]) for size, way in
                    ((int(w), Gtk.Orientation.HORIZONTAL), (int(h), Gtk.Orientation.VERTICAL)))
            tile.allocate(w, h, -1, Gsk.Transform().translate(Graphene.Point().init(int(x), int(y))))


class Tile(Gtk.Button):
    def __init__(self, name: str, size: tuple[int, int]):
        self.picture = Gtk.Picture(vexpand=True, can_shrink=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(self.picture)
        box.append(Gtk.Label(label=name, ellipsize=Pango.EllipsizeMode.END,
                             tooltip_text="Click to watch, Ctrl+click to control"))
        super().__init__(child=box)
        self.name, self.size = name, size
        for style in ("flat", "tile"):
            self.add_css_class(style)


class Wall(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="com.massivesponge.AgentScreen")
        self.window = None
        self.screens: dict[tuple[str, int], threading.Event] = {}  # set the event to end its thread
        self.visible = threading.Event()

    def do_activate(self) -> None:
        if self.window:
            return self.window.present()
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.grid = Gtk.Box()
        self.grid.set_layout_manager(Fit())
        self.stack = Gtk.Stack()
        self.stack.add_named(Gtk.Label(label="No agent screens running"), "empty")
        self.stack.add_named(self.grid, "grid")
        self.window = Gtk.ApplicationWindow(application=self, title="Agent screens", child=self.stack,
                                            default_width=960, default_height=600)
        self.window.connect("notify::suspended", self.suspend)
        self.visible.set()
        self.scan()
        GLib.timeout_add(500, self.scan)
        self.window.present()

    def suspend(self, *_args) -> None:
        (self.visible.clear if self.window.is_suspended() else self.visible.set)()

    def scan(self) -> bool:
        live = set()
        for name in cli.names():
            try:  # the time tells a restarted screen from the old one
                live.add((name, os.stat(paths.path(name, "ctl.sock")).st_mtime_ns))
            except OSError:
                pass
        for key in self.screens.keys() - live:
            self.screens.pop(key).set()
        for key in sorted(live - self.screens.keys()):
            ended = self.screens[key] = threading.Event()
            threading.Thread(target=self.follow, args=(key, ended), daemon=True).start()
        if not self.screens:
            self.stack.set_visible_child_name("empty")
        return True

    def follow(self, key: tuple[str, int], ended: threading.Event) -> None:
        """Every request to a screen counts as use, so make only one and then capture from its
        sway directly. Otherwise an open wall would keep all screens from idling out."""
        try:
            info = paths.request(key[0], "info")
        except (OSError, paths.ScreenError):
            GLib.idle_add(self.forget, key)  # the next scan tries again
            return
        tile = Tile(key[0], (info["width"], info["height"]))
        GLib.idle_add(self.add, tile, ended)
        env, last = cli.app_env(info, False), None
        while not ended.wait(FRAME_PAUSE):
            self.visible.wait()
            try:
                grim = subprocess.run(["grim", "-t", "ppm", "-"], env=env, capture_output=True, timeout=5)
            except subprocess.TimeoutExpired:
                continue
            frame = grim.stdout
            if grim.returncode == 0 and frame != last:
                last = frame
                _magic, size, _depth, pixels = frame.split(b"\n", 3)
                width, height = map(int, size.split())
                texture = Gdk.MemoryTexture.new(width, height, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(pixels), width * 3)
                GLib.idle_add(tile.picture.set_paintable, texture)
        GLib.idle_add(self.remove, tile)

    def forget(self, key: tuple[str, int]) -> None:
        self.screens.pop(key, None)  # returns nothing: GLib repeats an idle call that returns a true value

    def add(self, tile: Tile, ended: threading.Event) -> None:
        if ended.is_set():
            return
        tile.connect("clicked", self.open)
        before = None
        for other in self.grid:
            if other.name < tile.name:
                before = other
        self.grid.insert_child_after(tile, before)
        self.stack.set_visible_child_name("grid")

    def remove(self, tile: Tile) -> None:
        if tile.get_parent():
            self.grid.remove(tile)

    def open(self, tile: Tile) -> None:
        keyboard = self.window.get_display().get_default_seat().get_keyboard()
        control = keyboard and keyboard.get_modifier_state() & Gdk.ModifierType.CONTROL_MASK
        viewer = Gio.Subprocess.new([cli.PROGRAM, "view", tile.name, *(["--control"] if control else [])],
                                    Gio.SubprocessFlags.STDERR_PIPE)
        viewer.communicate_utf8_async(None, None, self.closed)

    def closed(self, viewer: Gio.Subprocess, result: Gio.AsyncResult) -> None:
        message = viewer.communicate_utf8_finish(result)[2].strip()
        if message:
            Gtk.AlertDialog(message="Could not open the viewer", detail=message).show(self.window)


def main() -> int:
    if not Gtk.init_check():
        raise paths.ScreenError("the wall needs a display")
    return Wall().run([])
