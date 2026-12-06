"""Public Windows companion for WoW Forever dungeon maps and Auctionator history."""

from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk

import cv2

from money_maker import MoneyMakerPanel
from release_updater import DUNGEON_MAP, UpdatePanel, apply_update_request
from tracker import TrackingSession, set_dpi_awareness
from ui import ASSETS, BASE, GOLD, FONT, TEXT, WELL, MapPanel, configure_styles, icon


TITLE = "Dungeon Map Companion Tracker"


class Companion:
    def __init__(self, root, *, smoke=False):
        self.root = root
        root.title(TITLE)
        root.configure(bg=BASE)
        width = min(890, root.winfo_screenwidth() - 42)
        height = min(726, root.winfo_screenheight() - 75)
        root.geometry(f"{width}x{height}")
        root.minsize(min(740, width), min(615, height))
        configure_styles(root)

        header = tk.Frame(root, bg=WELL, padx=22, pady=12)
        header.pack(fill="x")
        self.emblem = icon(root, ASSETS / "portal.png", 40)
        tk.Label(header, image=self.emblem, bg=WELL).pack(side="left", padx=(0, 12))
        title = tk.Frame(header, bg=WELL)
        title.pack(side="left")
        tk.Label(title, text=TITLE, bg=WELL, fg=TEXT, font=("Georgia", 20)).pack(anchor="w")
        tk.Label(title, text="World of Warcraft Forever", bg=WELL, fg=GOLD, font=(FONT, 9)).pack(anchor="w")

        self.updates = UpdatePanel(root, DUNGEON_MAP, self.close, smoke=smoke)
        self.tabs = ttk.Notebook(root, style="Companion.TNotebook")
        self.tabs.pack(fill="both", expand=True, padx=22, pady=(12, 10))
        self.map_page, self.market_page = ttk.Frame(self.tabs), ttk.Frame(self.tabs)
        self.tabs.add(self.map_page, text="Dungeon Maps")
        self.tabs.add(self.market_page, text="Money Maker")
        self.tabs.enable_traversal()

        self.tracking = TrackingSession(root)
        self.maps = MapPanel(self.map_page, self.tracking)
        app_folder = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
        self.market = MoneyMakerPanel(self.market_page, app_folder / "data", smoke=smoke)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.tracking.set_enabled(True)

    def close(self):
        try:
            self.market.close()
        finally:
            try:
                self.tracking.close()
            finally:
                self.root.destroy()


def main():
    if apply_update_request():
        return
    set_dpi_awareness(-4)
    cv2.setNumThreads(1)
    smoke = "--smoke-test" in sys.argv
    root = tk.Tk()
    if smoke:
        root.withdraw()
    companion = Companion(root, smoke=smoke)
    if smoke:
        try:
            assert [companion.tabs.tab(tab, "text") for tab in companion.tabs.tabs()] == ["Dungeon Maps", "Money Maker"]
            worker = companion.tracking.worker
            assert worker and worker.is_alive()
            assert companion.maps.preview is not None and companion.market.table.winfo_exists()
            companion.tabs.select(companion.market_page)
            root.update_idletasks()
            assert companion.tracking.worker is worker and companion.tracking.enabled.get()
            assert "app" not in sys.modules and "soundcard" not in sys.modules
        finally:
            companion.close()
    else:
        root.mainloop()


if __name__ == "__main__":
    main()
