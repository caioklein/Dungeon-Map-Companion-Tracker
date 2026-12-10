import ctypes
from ctypes import wintypes
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from threading import Event, Thread
from time import monotonic
import tkinter as tk
from tkinter import ttk

from mss import MSS
from mss.exception import ScreenShotError
import numpy as np

from vision import FloorFallback, LayoutReader, ReferenceCatalog, surveyed_layer, surveyed_position


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def bind(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


get_foreground = bind(user32, "GetForegroundWindow", wintypes.HWND)
window_process = bind(user32, "GetWindowThreadProcessId", wintypes.DWORD,
                      wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
open_process = bind(kernel32, "OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
process_path = bind(kernel32, "QueryFullProcessImageNameW", wintypes.BOOL,
                    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
close_handle = bind(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
get_client_rect = bind(user32, "GetClientRect", wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
client_to_screen = bind(user32, "ClientToScreen", wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.POINT))
get_root = bind(user32, "GetAncestor", wintypes.HWND, wintypes.HWND, wintypes.UINT)
show_window = bind(user32, "ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
set_window_pos = bind(user32, "SetWindowPos", wintypes.BOOL, wintypes.HWND, wintypes.HWND,
                      ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
get_style = bind(user32, "GetWindowLongW", wintypes.LONG, wintypes.HWND, ctypes.c_int)
set_style = bind(user32, "SetWindowLongW", wintypes.LONG, wintypes.HWND, ctypes.c_int, wintypes.LONG)
set_dpi_awareness = bind(user32, "SetProcessDpiAwarenessContext", wintypes.BOOL, wintypes.HANDLE)


def is_forever(window):
    pid = wintypes.DWORD()
    window_process(window, ctypes.byref(pid))
    process = open_process(0x1000, False, pid.value)  # Query executable path only.
    if not process:
        return False
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if not process_path(process, 0, buffer, ctypes.byref(size)):
            return False
        path = Path(buffer.value)
        return path.name.casefold() == "wow.exe" and path.parent.name.casefold() == "_forever_"
    finally:
        close_handle(process)


def window_bounds(window):
    rect = wintypes.RECT()
    origin = wintypes.POINT()
    if get_client_rect(window, ctypes.byref(rect)) and client_to_screen(window, ctypes.byref(origin)):
        if rect.right >= 640 and rect.bottom >= 360:
            return origin.x, origin.y, rect.right, rect.bottom
    return None


class Marker:
    SIZE = 28
    TRANSPARENT = "#010203"

    def __init__(self, root):
        window = tk.Toplevel(root)
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-transparentcolor", self.TRANSPARENT)
        window.configure(bg=self.TRANSPARENT)
        marker = tk.Canvas(window, width=self.SIZE, height=self.SIZE, highlightthickness=0,
                           borderwidth=0, background=self.TRANSPARENT)
        marker.pack()
        marker.create_polygon(14, 2, 26, 14, 14, 26, 2, 14, fill="#06171c")
        marker.create_polygon(14, 5, 23, 14, 14, 23, 5, 14, fill="#61f5d8")
        marker.create_oval(11, 11, 17, 17, fill="#e9fff8", outline="")
        window.update_idletasks()
        self.hwnd = get_root(window.winfo_id(), 2)
        # Transparent to mouse, excluded from the task switcher, never activated.
        set_style(self.hwnd, -20, get_style(self.hwnd, -20) | 0x20 | 0x80 | 0x08000000)
        window.deiconify()
        window.update_idletasks()
        show_window(self.hwnd, 0)
        self.window = window
        self.visible = False

    def move(self, x, y):
        self.visible = True
        set_window_pos(self.hwnd, -1, x - self.SIZE // 2, y - self.SIZE // 2,
                       self.SIZE, self.SIZE, 0x0010 | 0x0040)

    def hide(self):
        if self.visible:
            show_window(self.hwnd, 0)
            self.visible = False


def watch(catalog, stop, updates):
    matcher = None
    areas = None
    fallback = None
    active_floor = None
    reader = LayoutReader()
    previous_window = None
    previous_bounds = None
    valid_window = False
    last_idle_scan = 0

    try:
        with MSS() as screens:
            while not stop.is_set():
                start = monotonic()
                window = get_foreground()
                if window != previous_window:
                    previous_window = window
                    valid_window = bool(window and is_forever(window))
                bounds = window_bounds(window) if valid_window else None
                if bounds != previous_bounds:
                    previous_bounds = bounds
                    reader.reset()
                    if matcher:
                        matcher.suspend()
                    if fallback:
                        fallback.reset()

                if not bounds:
                    updates.put(("Waiting for the WoW Forever window.", None))
                    stop.wait(0.25)
                    continue

                if reader.last is None and start - last_idle_scan < 0.40:
                    stop.wait(0.10)
                    continue
                last_idle_scan = start
                left, top, width, height = bounds
                capture = np.asarray(screens.grab({"left": left, "top": top, "width": width, "height": height}))
                view = np.ascontiguousarray(capture[:, :, :3])
                layout = reader.read(view)
                if layout is None:
                    if matcher:
                        matcher.suspend()
                    if fallback:
                        fallback.reset()
                    updates.put(("Open the dungeon map in WoW and keep the minimap visible.", None))
                    stop.wait(0.10)
                    continue

                selection = (layout.instance, 0 if layout.surveyed else layout.floor)
                if selection != active_floor:
                    if matcher:
                        matcher.suspend()
                    active_floor = selection
                    if layout.surveyed:
                        matcher, areas = catalog.survey(layout.instance)
                        fallback = None
                    else:
                        matcher, areas = catalog.matcher(*selection), None
                        fallback = FloorFallback(catalog, *selection)
                    updates.put(("Loading the selected dungeon floor.", None))
                if not matcher:
                    updates.put(("No tracking reference for the selected floor.", None))
                    stop.wait(0.25)
                    continue

                title = catalog.instances[str(layout.instance)]["name"] if areas else catalog.title(*selection)
                x0, y0, x1, y1 = layout.minimap.pixels(width, height)
                minimap = view[y0:y1, x0:x1]
                position = matcher.locate(minimap, layout.radius)
                if position is None:
                    other = fallback and fallback.locate(minimap, layout.radius)
                    message = (f"Switch to Floor {other} to see your position." if other
                               else "Matching the visible minimap terrain.")
                    updates.put((f"{title}\n{message}", None))
                else:
                    if fallback:
                        fallback.reset()
                    if areas:
                        layer = surveyed_layer(position, matcher.previous.layer, areas)
                        point, message = surveyed_position(layout, position, layer, areas)
                        title = f"{title} · {areas[layer]['name']}"
                    else:
                        point = layout.art_position(*position)
                        message = "Your position is outside the visible part of the map."
                    if point:
                        x, y = point
                        updates.put((f"{title}\nTracking your position.", (window, bounds, left + round(x * width),
                                                                  top + round(y * height), monotonic())))
                    else:
                        updates.put((f"{title}\n{message}", None))
                stop.wait(max(0.025, 0.15 - (monotonic() - start)))
    except (ScreenShotError, OSError, ValueError) as error:
        updates.put((f"Capture stopped. {error}", None))


class TrackingSession:
    def __init__(self, root):
        self.root = root
        self.marker = Marker(root)
        self.updates = SimpleQueue()
        self.stop = None
        self.worker = None
        self.point = None
        self.enabled = tk.BooleanVar(root, value=False)
        self.status = tk.StringVar(root, value="Tracking off")
        self.poll_id = root.after(40, self.tick)

    def set_enabled(self, enabled):
        self.enabled.set(enabled)
        if enabled:
            if self.worker is None or not self.worker.is_alive():
                self.start()
            return
        if self.stop:
            self.stop.set()
        self.point = None
        self.marker.hide()
        self.status.set("Tracking off")

    def start(self):
        try:
            catalog = ReferenceCatalog()
        except (OSError, ValueError):
            self.enabled.set(False)
            self.status.set("The bundled dungeon catalog could not be loaded.")
            return
        self.point = None
        self.stop = Event()
        self.updates = SimpleQueue()
        self.worker = Thread(target=watch, args=(catalog, self.stop, self.updates), daemon=True)
        self.worker.start()
        self.status.set("Waiting for the WoW Forever window.")

    def toggle(self):
        self.set_enabled(not self.enabled.get())

    def tick(self):
        if self.worker and not self.worker.is_alive() and self.stop.is_set():
            self.worker = None
            if self.enabled.get():
                self.start()
        if self.enabled.get() and self.stop and not self.stop.is_set():
            try:
                while True:
                    status, point = self.updates.get_nowait()
                    self.status.set(status)
                    self.point = point
            except Empty:
                pass
            if self.worker and not self.worker.is_alive():
                self.enabled.set(False)
                self.point = None
        if self.enabled.get() and self.point:
            window, bounds, x, y, observed = self.point
            if get_foreground() == window and monotonic() - observed < 0.65 and window_bounds(window) == bounds:
                self.marker.move(x, y)
            else:
                self.marker.hide()
        else:
            self.marker.hide()
        self.poll_id = self.root.after(40, self.tick)

    def close(self):
        self.set_enabled(False)
        self.root.after_cancel(self.poll_id)
        self.marker.window.destroy()


class Tracker:
    def __init__(self, root):
        self.root = root
        self.session = TrackingSession(root)
        root.title("Dungeon Map Position Tracker")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        content = ttk.Frame(root, padding=16)
        content.grid(sticky="nsew")
        ttk.Label(content, text="Dungeon Map Position Tracker", font=("Segoe UI", 12, "bold")).grid(
            row=0, column=0, sticky="w")
        ttk.Label(content, textvariable=self.session.status, wraplength=460).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(16, 12))
        self.button = ttk.Button(content, command=self.session.toggle)
        self.button.grid(row=3, column=0, sticky="w")
        self.session.enabled.trace_add("write", self.update_button)
        self.session.set_enabled(True)

    def update_button(self, *_):
        self.button.configure(text="Stop" if self.session.enabled.get() else "Start")

    def close(self):
        self.session.close()
        self.root.destroy()


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify-reference"]:
        catalog = ReferenceCatalog()
        for instance, dungeon in catalog.instances.items():
            for floor in dungeon["floors"]:
                catalog.matcher(int(instance), int(floor))
        raise SystemExit(0)
    set_dpi_awareness(-4)  # Per-monitor v2, before creating or capturing any windows.
    app = tk.Tk()
    Tracker(app)
    app.mainloop()
