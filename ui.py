"""Presentation for the shared companion window."""

import json
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "companion-art"
MAP_ART = ASSETS / "maps"
BASE, PANEL, WELL = "#101a1e", "#19282d", "#111d22"
TEXT, MUTED, EDGE = "#f2eadc", "#a9bbc0", "#2d434a"
MINT, GOLD, GOLD_EDGE = "#81d6b5", "#e7bd7d", "#735838"
INPUT, HOVER = "#21343b", "#2a4249"
FONT, SEMIBOLD = "Segoe UI", "Segoe UI Semibold"


def button_face(root, fill, rim, base, surface, *, pressed=False):
    scale = 3
    image = Image.new("RGBA", (30 * scale, 28 * scale), surface)
    draw = ImageDraw.Draw(image)
    top = (2 if pressed else 0) * scale
    draw.rounded_rectangle((0, top, 30 * scale - 1, 28 * scale - 1), radius=8 * scale, fill=base)
    draw.rounded_rectangle((0, top, 30 * scale - 1, (28 if pressed else 25) * scale - 1),
                           radius=8 * scale, fill=fill, outline=rim, width=scale)
    return ImageTk.PhotoImage(image.resize((30, 28), Image.Resampling.LANCZOS), master=root)


def configure_buttons(root, style):
    root.button_faces = []
    palettes = (
        ("TButton", INPUT, HOVER, "#45626b", "#081014", TEXT, BASE),
        ("Card.TButton", INPUT, HOVER, "#45626b", "#081014", TEXT, PANEL),
        ("Green.TButton", "#256449", "#307e5a", "#5ab384", "#102d22", "#f1fff7", PANEL),
        ("Red.TButton", "#84392f", "#a2483a", "#d07560", "#401b17", "#fff4ee", PANEL),
    )
    for name, fill, hover, rim, base, foreground, surface in palettes:
        normal = button_face(root, fill, rim, base, surface)
        active = button_face(root, hover, rim, base, surface)
        pressed = button_face(root, fill, rim, base, surface, pressed=True)
        focused = button_face(root, hover, MINT, base, surface)
        disabled = button_face(root, WELL, EDGE, BASE, surface)
        root.button_faces.extend((normal, active, pressed, focused, disabled))
        element = f"Camelas.{name}.border"
        style.element_create(element, "image", normal, ("disabled", disabled), ("pressed", pressed),
                             ("focus", focused), ("active", active), border=(10, 9, 10, 10),
                             padding=(2, 1, 2, 2), sticky="nsew")
        style.layout(name, [(element, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})
        ]})])
        style.configure(name, padding=(12, 5, 12, 7), foreground=foreground, font=(SEMIBOLD, 10))
        style.map(name, padding=[("pressed", (12, 7, 12, 5))], foreground=[("disabled", MUTED)])


def configure_styles(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=(FONT, 10), background=BASE, foreground=TEXT)
    style.configure("TFrame", background=BASE)
    style.configure("TLabel", background=BASE, foreground=MUTED)
    style.configure("Card.TFrame", background=PANEL)
    style.configure("Card.TLabel", background=PANEL, foreground=MUTED)
    style.configure("CardTitle.TLabel", background=PANEL, foreground=TEXT, font=(SEMIBOLD, 12))
    style.configure("Session.TLabel", background=PANEL, foreground=TEXT, font=(SEMIBOLD, 19))
    style.configure("Card.TCheckbutton", background=PANEL, foreground=TEXT, indicatorbackground=WELL,
                    indicatorforeground=MINT, selectcolor=MINT)
    style.map("Card.TCheckbutton", background=[("active", PANEL)])
    configure_buttons(root, style)
    for widget in ("TEntry", "TCombobox"):
        style.configure(widget, fieldbackground=WELL, background=INPUT, foreground=TEXT, insertcolor=TEXT,
                        arrowcolor=TEXT, lightcolor=WELL, darkcolor=WELL, bordercolor=EDGE, padding=(7, 5))
        style.map(widget, fieldbackground=[("readonly", WELL), ("disabled", PANEL)],
                  bordercolor=[("focus", MINT)], foreground=[("disabled", MUTED)],
                  selectbackground=[("readonly", WELL)], selectforeground=[("readonly", TEXT)])
    root.option_add("*TCombobox*Listbox.background", WELL)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", HOVER)
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
    style.configure("Hub.Vertical.TScrollbar", background=EDGE, troughcolor=WELL, bordercolor=WELL, arrowcolor=MUTED,
                    lightcolor=EDGE, darkcolor=EDGE, gripcount=0, arrowsize=10)
    style.map("Hub.Vertical.TScrollbar", background=[("active", HOVER)])
    style.configure("Companion.TNotebook", background=BASE, bordercolor=BASE, lightcolor=BASE, darkcolor=BASE,
                    borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure("Companion.TNotebook.Tab", background=WELL, foreground=MUTED, borderwidth=1,
                    bordercolor=EDGE, lightcolor=WELL, darkcolor=WELL, focuscolor=MINT,
                    padding=(15, 7), font=(SEMIBOLD, 10))
    style.map("Companion.TNotebook.Tab", background=[("selected", PANEL), ("active", INPUT)],
              foreground=[("selected", MINT), ("active", TEXT)],
              lightcolor=[("selected", PANEL)], darkcolor=[("selected", PANEL)],
              padding=[("selected", (15, 7))])


def icon(master, path, size):
    with Image.open(path) as source:
        return ImageTk.PhotoImage(source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS), master=master)


def card(parent):
    return tk.Frame(parent, bg=PANEL, highlightbackground=EDGE, highlightthickness=1)


class MapPanel:
    def __init__(self, parent, tracker):
        self.tracker = tracker
        page = ttk.Frame(parent, padding=(2, 16, 2, 10))
        page.pack(fill="both", expand=True)

        grid = ttk.Frame(page)
        grid.pack(fill="x")
        grid.columnconfigure(0, weight=11, uniform="maps")
        grid.columnconfigure(1, weight=9, uniform="maps")
        artwork = card(grid)
        artwork.configure(highlightbackground=GOLD_EDGE)
        artwork.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self.build_preview(artwork)
        controls = ttk.Frame(grid)
        controls.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self.build_controls(controls)
        self.tracker.enabled.trace_add("write", self.update)
        self.tracker.status.trace_add("write", self.update)
        self.update()

    def build_preview(self, parent):
        self.preview = None
        self.preview_photo = None
        try:
            self.preview_maps = json.loads((MAP_ART / "catalog.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.preview_maps = []

        picker = ttk.Frame(parent, style="Card.TFrame", padding=(12, 10, 12, 2))
        picker.pack(fill="x")
        picker.columnconfigure(1, weight=1)
        ttk.Label(picker, text="Map preview", style="CardTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Label(picker, text="Dungeon", style="Card.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 10))
        self.dungeon_picker = ttk.Combobox(picker, state="readonly" if self.preview_maps else "disabled",
                                           width=1, height=14, values=[dungeon["name"] for dungeon in self.preview_maps])
        self.dungeon_picker.grid(row=1, column=1, sticky="ew")
        self.dungeon_picker.bind("<<ComboboxSelected>>", self.select_dungeon)

        self.floor_label = ttk.Label(picker, text="Floor", style="Card.TLabel")
        self.floor_label.grid(row=2, column=0, sticky="w", padx=(0, 10), pady=(6, 0))
        self.floor_picker = ttk.Combobox(picker, state="readonly", width=1)
        self.floor_picker.grid(row=2, column=1, sticky="ew", pady=(6, 0))
        self.floor_picker.bind("<<ComboboxSelected>>", self.select_floor)
        self.floor_label.grid_remove()
        self.floor_picker.grid_remove()

        self.preview_canvas = tk.Canvas(parent, height=270, width=1, bg=WELL, highlightthickness=0)
        self.preview_canvas.pack(fill="both", expand=True, padx=7, pady=7)
        self.preview_picture = self.preview_canvas.create_image(0, 0, anchor="center")
        self.preview_message = self.preview_canvas.create_text(0, 0, fill=MUTED, text="Map preview unavailable")
        self.preview_canvas.bind("<Configure>", self.draw_preview)
        if self.preview_maps:
            self.dungeon_picker.current(0)
            self.select_dungeon()

    def select_dungeon(self, _event=None):
        dungeon = self.preview_maps[self.dungeon_picker.current()]
        self.preview_floors = dungeon["floors"]
        self.floor_picker.configure(values=[floor["name"] for floor in self.preview_floors])
        self.floor_picker.current(dungeon["entrance"])
        if len(self.preview_floors) > 1:
            self.floor_label.grid()
            self.floor_picker.grid()
        else:
            self.floor_label.grid_remove()
            self.floor_picker.grid_remove()
        self.select_floor()

    def select_floor(self, _event=None):
        floor = self.preview_floors[self.floor_picker.current()]
        try:
            with Image.open(MAP_ART / floor["image"]) as artwork:
                self.preview = artwork.convert("RGB")
        except OSError:
            self.preview = None
        self.draw_preview()

    def draw_preview(self, _event=None):
        canvas = self.preview_canvas
        width, height = canvas.winfo_width(), canvas.winfo_height()
        center = width / 2, height / 2
        canvas.coords(self.preview_message, *center)
        canvas.itemconfigure(self.preview_message, state="hidden" if self.preview else "normal")
        if not self.preview:
            canvas.itemconfigure(self.preview_picture, image="")
            self.preview_photo = None
        elif width > 1 and height > 1:
            image = self.preview.copy()
            image.thumbnail((width, height), Image.Resampling.LANCZOS)
            self.preview_photo = ImageTk.PhotoImage(image, master=canvas)
            canvas.coords(self.preview_picture, *center)
            canvas.itemconfigure(self.preview_picture, image=self.preview_photo)

    def build_controls(self, parent):
        status = card(parent)
        status.pack(fill="x", pady=(0, 12))
        content = ttk.Frame(status, style="Card.TFrame", padding=14)
        content.pack(fill="x")
        ttk.Label(content, text="Live position", style="CardTitle.TLabel").pack(anchor="w")
        self.state = ttk.Label(content, style="Session.TLabel")
        self.state.pack(anchor="w", pady=(7, 0))
        self.detail = ttk.Label(content, style="Card.TLabel", wraplength=265)
        self.detail.pack(anchor="w", pady=(3, 12))
        self.button = ttk.Button(content, command=self.tracker.toggle, cursor="hand2")
        self.button.pack(anchor="w")

        help_card = card(parent)
        help_card.pack(fill="x")
        help_content = ttk.Frame(help_card, style="Card.TFrame", padding=14)
        help_content.pack(fill="x")
        ttk.Label(help_content, text="In a dungeon", style="CardTitle.TLabel").pack(anchor="w")
        row = ttk.Frame(help_content, style="Card.TFrame")
        row.pack(anchor="w", pady=(7, 4))
        tk.Label(row, text="M", fg=GOLD, bg=WELL, font=(SEMIBOLD, 10), padx=8, pady=3).pack(side="left")
        ttk.Label(row, text="or", style="Card.TLabel").pack(side="left", padx=7)
        tk.Label(row, text="/dmpt", fg=GOLD, bg=WELL, font=(SEMIBOLD, 10), padx=7, pady=3).pack(side="left")
        ttk.Label(help_content, text="Open the addon and keep the minimap visible.", style="Card.TLabel",
                  wraplength=250).pack(anchor="w")

    def update(self, *_):
        enabled, message = self.tracker.enabled.get(), self.tracker.status.get()
        area, separator, detail = message.partition("\n")
        state = area if separator else ("Tracking enabled" if enabled else "Tracking disabled")
        detail = detail if separator else (message if message != "Tracking off" else "")
        if getattr(self, "display", None) == (enabled, state, detail):
            return
        self.display = (enabled, state, detail)
        self.state.configure(text=state, foreground=MINT if enabled else MUTED, wraplength=265)
        self.detail.configure(text=detail)
        self.button.configure(text="Disable tracking" if enabled else "Enable tracking",
                              style="Card.TButton" if enabled else "Green.TButton")
