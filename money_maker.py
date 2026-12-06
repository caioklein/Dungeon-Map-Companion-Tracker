"""The auction market dashboard in the companion window."""

from datetime import datetime
from pathlib import Path
from queue import Empty
import re
import tkinter as tk
from tkinter import filedialog, font, ttk
from unicodedata import normalize

from crafting import CraftingCatalog
from crafting_cost import CraftingCostWindow
from item_catalog import ItemCatalog
from market_monitor import MarketMonitor
from market_data import DEFAULT_ADDONS_FOLDERS, MarketRow, MarketStore, Quote, market_rows
from price_history import COIN_COLORS, PriceHistory, draw_price, observations, price_parts, price_text
from ui import ASSETS, EDGE, FONT, GOLD, HOVER, INPUT, MINT, MUTED, PANEL, TEXT, WELL, card


RED = "#e89988"
TABLE_SELECTION = "#30544e"
PAGE_SIZE = 200
ALL_ITEMS = "All items"
VIEWS = ("Rising", "Falling", "Favorites", ALL_ITEMS)
ALL_CATEGORIES, ALL_SUBCATEGORIES = "All categories", "All subcategories"
ANY_PRICE, ABOVE_PRICE, BELOW_PRICE = "Any price", "Above", "Below"
ANY_KIND, CRAFTED_ITEMS, RECIPE_ITEMS = "Any kind", "Crafted items", "Recipes"
ALL_PROFESSIONS = "All professions"
SEARCH_ALIASES = {"ores": "ore", "classcodex": "codex", "classcodices": "codex", "codices": "codex"}
TABLE_COLUMNS = (
    ("#0", "Item", 166, "w"), ("category", "Category", 94, "w"), ("price", "Unit buyout", 106, "e"),
    ("change", "Price Δ", 75, "e"), ("units", "Units", 58, "e"), ("stock", "Units Δ", 68, "e"),
    ("signal", "Signal", 74, "center"),
)
NUMERIC_SORT_KEYS = {
    "price": lambda row: row.quote.price,
    "change": lambda row: row.percent,
    "units": lambda row: row.quote.units,
    "stock": lambda row: row.stock_delta,
}


def search_key(text):
    return "".join(character for character in normalize("NFKD", text).casefold() if character.isalnum())


def price_filter_value(text):
    text = text.strip().lower()
    number = re.fullmatch(r"([0-9]{1,10})(?:[.,]([0-9]{1,4}))?(?:\s*(?:g|gold))?", text)
    if number:
        gold, fraction = number.groups()
        return int(gold) * 10000 + int((fraction or "").ljust(4, "0"))
    coins = re.fullmatch(r"(?:([0-9]{1,10})\s*g\s*)?(?:([0-9]{1,10})\s*s\s*)?(?:([0-9]{1,10})\s*c)?", text)
    if coins and text:
        return sum(int(value or 0) * scale for value, scale in zip(coins.groups(), (10000, 100, 1)))


def signal(row):
    if row.delta and row.stock_delta:
        if row.delta > 0 and row.stock_delta < 0:
            return "Tightening"
        if row.delta < 0 and row.stock_delta > 0:
            return "Easing"
    return None


class MoneyMakerPanel:
    def __init__(self, parent, data, smoke=False):
        self.parent = parent
        self.store = self.monitor = self.poll_id = None
        self.saved, self.scans, self.items, self.preferences = {}, {}, {}, {}
        self.saved_at, self.saved_scan_at = 0, 0
        self.addons_folder = None
        self.favorites = set()
        self.catalog = ItemCatalog(ASSETS / "items", parent)
        self.crafting = CraftingCatalog(self.catalog.folder)
        self.catalog_details = {item: self.catalog.details(Quote(item, "", None, None))
                                for item in map(int, self.catalog.items)}
        self.catalog_keys = {item: search_key(details.name) for item, details in self.catalog_details.items()}
        self.item_details = {}
        self.searching = False
        self.search = tk.StringVar(parent)
        self.view = tk.StringVar(parent, value=VIEWS[0])
        self.realm = tk.StringVar(parent)
        self.category = tk.StringVar(parent, value=ALL_CATEGORIES)
        self.subcategory = tk.StringVar(parent, value=ALL_SUBCATEGORIES)
        self.price_mode = tk.StringVar(parent, value=ANY_PRICE)
        self.price_target = tk.StringVar(parent)
        self.crafting_kind = tk.StringVar(parent, value=ANY_KIND)
        self.profession = tk.StringVar(parent, value=ALL_PROFESSIONS)
        self.craft_professions = {}
        self.show_professions = False
        self.price_filter_error = False
        self.matched_items = []
        self.sort_column = None
        self.sort_descending = False
        self.page = 0
        self.error = ""
        self.refresh_notice = ""
        self.price_redraw_id = self.history_window = None
        self.crafting_window = None
        self.build_view()
        self.update_professions()
        if not smoke:
            try:
                self.store = MarketStore(data)
                self.preferences = self.store.preferences()
                self.favorites = {item for item in self.preferences.get("favorites", []) if isinstance(item, int)}
                folder = self.preferences.get("addons_folder")
                legacy_file = self.preferences.get("auctionator_file")
                self.addons_folder = Path(folder) if folder else None
                self.monitor = MarketMonitor(self.store, self.addons_folder, Path(legacy_file) if legacy_file else None)
                self.poll_id = parent.after(180, self.poll)
                self.refresh_button.state(("!disabled",))
            except (OSError, TypeError) as error:
                self.error = f"Could not start Money Maker. {error}"
        self.update_markets()

    def build_view(self):
        page = ttk.Frame(self.parent, padding=(2, 12, 2, 8))
        page.pack(fill="both", expand=True)
        source = ttk.Frame(page)
        source.pack(fill="x")
        ttk.Label(source, text="Auction market", font=("Segoe UI Semibold", 12), foreground=TEXT).pack(side="left")
        self.market_picker = ttk.Combobox(source, textvariable=self.realm, state="readonly", width=19)
        self.market_picker.pack(side="left", padx=(12, 8))
        self.market_picker.bind("<<ComboboxSelected>>", self.update_market)
        self.folder_button = ttk.Button(source, text="Select AddOns folder", command=self.choose_addons_folder)
        self.folder_button.pack(side="right")
        self.refresh_button = ttk.Button(source, text="Refresh Auctionator", command=self.refresh_data, state="disabled")
        self.refresh_button.pack(side="right", padx=(0, 6))
        self.status = ttk.Label(page, text="Looking for Auctionator data…", font=(FONT, 9))
        self.status.pack(anchor="w", pady=(4, 9), fill="x")

        stats = ttk.Frame(page)
        stats.pack(fill="x", pady=(0, 9))
        self.metrics = []
        for column, (label, color) in enumerate((("Priced items", TEXT), ("Rising", MINT), ("Falling", RED), ("Stock data", GOLD))):
            stats.columnconfigure(column, weight=1, uniform="market")
            metric = card(stats)
            metric.grid(row=0, column=column, sticky="ew", padx=(0, 6) if column < 3 else 0)
            ttk.Label(metric, text=label, style="Card.TLabel").pack(anchor="w", padx=11, pady=(6, 0))
            number = ttk.Label(metric, text="—", style="CardTitle.TLabel", foreground=color)
            number.pack(anchor="w", padx=11, pady=(0, 6))
            self.metrics.append(number)

        controls = ttk.Frame(page)
        controls.pack(fill="x", pady=(0, 6))
        ttk.Label(controls, text="View").pack(side="left")
        view_picker = ttk.Combobox(controls, values=VIEWS, textvariable=self.view, state="readonly", width=11)
        view_picker.pack(side="left", padx=(6, 14))
        view_picker.bind("<<ComboboxSelected>>", self.filter_items)
        ttk.Label(controls, text="Find item").pack(side="left", padx=(0, 6))
        ttk.Entry(controls, textvariable=self.search, width=13).pack(side="left", fill="x", expand=True)
        self.search.trace_add("write", self.search_items)

        categories = ttk.Frame(page)
        categories.pack(fill="x", pady=(0, 6))
        ttk.Label(categories, text="Category").pack(side="left")
        self.category_picker = ttk.Combobox(categories, textvariable=self.category, state="readonly", width=18)
        self.category_picker.pack(side="left", padx=(6, 14))
        self.category_picker.bind("<<ComboboxSelected>>", self.change_category)
        ttk.Label(categories, text="Subcategory").pack(side="left")
        self.subcategory_picker = ttk.Combobox(categories, textvariable=self.subcategory, state="disabled", width=24)
        self.subcategory_picker.pack(side="left", padx=(6, 0))
        self.subcategory_picker.bind("<<ComboboxSelected>>", self.filter_items)
        self.build_crafting_filters(page)

        listing = ttk.Frame(page)
        listing.pack(fill="both", expand=True)
        self.table = ttk.Treeview(listing, columns=("category", "price", "change", "units", "stock", "signal"),
                                  show="tree headings", height=3, selectmode="browse", style="Market.Treeview")
        self.table.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(listing, orient="vertical", command=self.table.yview, style="Hub.Vertical.TScrollbar")
        scrollbar.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=lambda first, last: self.scroll_prices(scrollbar, first, last))
        for name, label, width, align in TABLE_COLUMNS:
            self.table.heading(name, text=label, anchor=align, command=lambda column=name: self.sort_by(column))
            self.table.column(name, width=width, minwidth=width, anchor=align, stretch=name == "#0")
        self.table.tag_configure("rising", foreground=MINT)
        self.table.tag_configure("falling", foreground=RED)
        self.table.bind("<<TreeviewSelect>>", self.show_item)
        self.table.bind("<Button-3>", lambda event: self.open_crafting_menu(event, self.table.identify_row(event.y)))
        for event in ("<Configure>", "<B1-Motion>", "<ButtonRelease-1>"):
            self.table.bind(event, self.schedule_price_redraw, add="+")
        style = ttk.Style(page)
        style.configure("Market.Treeview", background=WELL, fieldbackground=WELL, foreground=TEXT,
                        rowheight=28, bordercolor=EDGE, borderwidth=1)
        style.map("Market.Treeview", background=[("selected", TABLE_SELECTION)], foreground=[("selected", TEXT)])
        style.configure("Market.Treeview.Heading", background=PANEL, foreground=TEXT, relief="flat")
        style.map("Market.Treeview.Heading", background=[("pressed", HOVER), ("active", INPUT)])
        # Treeview applies text colors to whole rows. Draw the buyout cell separately
        # so each coin can have its own color while the table retains its native values.
        self.price_cells = tk.Canvas(self.table, bg=WELL, borderwidth=0, highlightthickness=0)
        self.table_font = font.Font(self.parent, family=FONT, size=10)
        self.price_cells.bind("<MouseWheel>", self.scroll_from_price)
        self.price_cells.bind("<Motion>", self.hover_price)
        self.price_cells.bind("<Button-1>", self.click_price)
        self.price_cells.bind("<Button-3>", lambda event: self.open_crafting_menu(event, self.row_at_price(event)))
        self.crafting_menu = tk.Menu(self.table, tearoff=False, background=PANEL, foreground=TEXT,
                                     activebackground=HOVER, activeforeground=TEXT)
        self.crafting_menu.add_command(label="Crafting cost…", command=self.open_crafting_cost)

        footer = ttk.Frame(page)
        footer.pack(fill="x", pady=(5, 6))
        self.page_label = ttk.Label(footer, font=(FONT, 9))
        self.page_label.pack(side="left")
        self.next_button = ttk.Button(footer, text="Next", command=lambda: self.change_page(1))
        self.next_button.pack(side="right")
        self.previous_button = ttk.Button(footer, text="Previous", command=lambda: self.change_page(-1))
        self.previous_button.pack(side="right", padx=(0, 5))

        detail = card(page)
        detail.pack(fill="x")
        detail.columnconfigure(0, weight=1)
        self.item_title = ttk.Label(detail, style="CardTitle.TLabel", compound="left")
        self.item_title.grid(row=0, column=0, sticky="w", padx=10, pady=(6, 0))
        self.item_detail = tk.Text(detail, bg=PANEL, fg=MUTED, font=(FONT, 9), height=1, width=1, wrap="none",
                                   borderwidth=0, highlightthickness=0, padx=0, pady=0, takefocus=False, state="disabled")
        self.item_detail.grid(row=1, column=0, sticky="ew", padx=10, pady=(2, 6))
        for color in COIN_COLORS:
            self.item_detail.tag_configure(color, foreground=color)
        self.chart = tk.Canvas(detail, width=90, height=38, bg=PANEL, highlightthickness=0)
        self.chart.grid(row=0, column=1, rowspan=2, padx=(4, 6))
        self.chart.bind("<Button-1>", lambda _event: self.open_price_history())
        self.history_button = ttk.Button(detail, text="Price history", style="Card.TButton", command=self.open_price_history)
        self.history_button.grid(row=0, column=2, rowspan=2, padx=(0, 6))
        self.favorite_button = ttk.Button(detail, text="Favorite item", style="Card.TButton", command=self.toggle_favorite)
        self.favorite_button.grid(row=0, column=3, rowspan=2, padx=(0, 8))
        ttk.Label(page, text="Demand signals are estimates based on price and listed supply.",
                  font=(FONT, 9)).pack(anchor="w", pady=(6, 0))

    def build_crafting_filters(self, parent):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(0, 6))
        ttk.Label(row, text="Price").pack(side="left")
        price_picker = ttk.Combobox(row, textvariable=self.price_mode, values=(ANY_PRICE, ABOVE_PRICE, BELOW_PRICE),
                                    width=9, state="readonly")
        price_picker.pack(side="left", padx=(6, 5))
        price_picker.bind("<<ComboboxSelected>>", self.change_price_filter)
        self.price_entry = ttk.Entry(row, textvariable=self.price_target, width=10, state="disabled")
        self.price_entry.pack(side="left", padx=(0, 13))
        self.price_target.trace_add("write", self.filter_items)
        ttk.Label(row, text="Crafting").pack(side="left")
        kind_picker = ttk.Combobox(row, textvariable=self.crafting_kind, values=(ANY_KIND, CRAFTED_ITEMS, RECIPE_ITEMS),
                                   width=12, state="readonly")
        kind_picker.pack(side="left", padx=(6, 5))
        kind_picker.bind("<<ComboboxSelected>>", self.change_crafting_kind)
        self.profession_picker = ttk.Combobox(row, textvariable=self.profession, width=16, state="readonly")
        self.profession_picker.pack(side="left")
        self.profession_picker.bind("<<ComboboxSelected>>", self.change_profession)

    def change_price_filter(self, _event=None):
        active = self.price_mode.get() != ANY_PRICE
        self.price_entry.configure(state="normal" if active else "disabled")
        if active:
            self.price_entry.focus_set()
        self.filter_items()

    def update_professions(self):
        outputs, recipes = self.crafting.output_professions, self.crafting.recipe_professions
        kind = self.crafting_kind.get()
        if kind == CRAFTED_ITEMS:
            self.craft_professions = outputs
        elif kind == RECIPE_ITEMS:
            self.craft_professions = recipes
        else:
            self.craft_professions = outputs | recipes
            for item in outputs.keys() & recipes.keys():
                self.craft_professions[item] = tuple(sorted(set(outputs[item]) | set(recipes[item])))
        professions = sorted({name for labels in self.craft_professions.values() for name in labels})
        self.profession_picker.configure(values=(ALL_PROFESSIONS, *professions))
        if self.profession.get() not in professions:
            self.profession.set(ALL_PROFESSIONS)

    def change_crafting_kind(self, _event=None):
        self.update_professions()
        self.change_profession()

    def change_profession(self, _event=None):
        was_filtering = self.show_professions
        self.show_professions = self.crafting_kind.get() != ANY_KIND or self.profession.get() != ALL_PROFESSIONS
        if self.show_professions and not was_filtering and self.view.get() in ("Rising", "Falling"):
            self.view.set(ALL_ITEMS)
        self.update_headings()
        self.filter_items()

    def choose_addons_folder(self):
        if not self.monitor:
            return
        start = self.addons_folder
        if start is None or not start.is_dir():
            start = next((path for path in DEFAULT_ADDONS_FOLDERS if path.is_dir()), None)
        options = {"initialdir": str(start)} if start else {}
        selected = filedialog.askdirectory(parent=self.parent, title="Select your WoW Interface/AddOns folder",
                                            mustexist=True, **options)
        if not selected:
            return
        folder = Path(selected)
        if folder.name.casefold() != "addons" or folder.parent.name.casefold() != "interface" or not folder.is_dir():
            self.status.configure(text="Choose the AddOns folder inside your WoW client's Interface folder.")
            return
        self.addons_folder = folder
        self.preferences["addons_folder"] = str(folder)
        self.preferences.pop("auctionator_file", None)
        self.status.configure(text="Finding saved Auctionator data in this WoW installation…")
        self.save_preferences()
        self.monitor.set_addons_folder(folder)

    def refresh_data(self):
        if not self.monitor:
            return
        self.refresh_button.state(("disabled",))
        self.status.configure(text="Reading the latest Auctionator data…")
        self.monitor.refresh()

    def save_preferences(self):
        if self.store:
            try:
                self.store.save_preferences(self.preferences)
            except OSError as error:
                self.status.configure(text=f"Preferences could not be saved. {error}")

    def poll(self):
        changed = False
        try:
            while True:
                kind, value = self.monitor.events.get_nowait()
                if kind == "scans":
                    self.scans = value
                    self.error = ""
                    self.refresh_notice = ""
                elif kind == "saved":
                    (markets, self.saved_scan_at), self.saved_at = value
                    if self.addons_folder and not self.saved and markets and self.realm.get() not in markets:
                        self.realm.set(min(markets))
                    self.saved = markets
                    self.error = ""
                    self.refresh_notice = ""
                elif kind == "refreshed":
                    self.refresh_button.state(("!disabled",))
                    self.error = value
                    self.refresh_notice = "" if value else datetime.now().strftime("Checked at %H:%M:%S · ")
                else:
                    self.error = value
                changed = True
        except Empty:
            pass
        if changed:
            self.update_markets()
        self.poll_id = self.parent.after(180, self.poll)

    def update_markets(self):
        markets = sorted(self.saved.keys() | self.scans.keys())
        self.market_picker.configure(values=markets, state="readonly" if markets else "disabled")
        if markets and self.realm.get() not in markets:
            latest = max((values[-1] for values in self.scans.values()), key=lambda scan: scan.stamp, default=None)
            self.realm.set(latest.realm if latest else markets[0])
        self.update_market()

    def update_market(self, _event=None):
        realm = self.realm.get()
        scans = self.scans.get(realm, [])
        saved = self.saved.get(realm, {})
        prefer_saved = False
        if scans and saved:
            last_capture = scans[-1].stamp
            if self.saved_scan_at:
                prefer_saved = last_capture < self.saved_scan_at <= self.saved_at
            elif last_capture < self.saved_at:
                captured_day = datetime.fromtimestamp(last_capture).date()
                prefer_saved = any(entry.series and entry.series[-1][0] > captured_day for entry in saved.values())
        self.items = market_rows(saved, scans, prefer_saved=prefer_saved)
        market_details = {item: self.catalog.details(row.quote) for item, row in self.items.items()}
        for item in self.favorites - (self.items.keys() | self.catalog_details.keys()):
            market_details[item] = self.catalog.details(Quote(item, "", None, None))
        self.item_details = self.catalog_details | market_details
        self.search_keys = self.catalog_keys | {item: search_key(details.name) for item, details in market_details.items()}
        self.update_category_choices()
        if scans and not prefer_saved:
            stamp = datetime.fromtimestamp(scans[-1].stamp).strftime("%d %b, %H:%M")
            basis = "vs. previous saved scan" if len(scans) > 1 else "vs. prior observed day where available"
            status = f"Last saved scan · {stamp} · {basis}"
        elif saved:
            stamp = datetime.fromtimestamp(self.saved_scan_at or self.saved_at).strftime("%d %b, %H:%M")
            label = "Auctionator scan started" if self.saved_scan_at else "Auctionator file last saved"
            status = f"{label} · {stamp}"
        else:
            status = ("Run an Auctionator scan in WoW, then type /reload to save it." if self.addons_folder else
                      "Run an Auctionator scan or select your WoW AddOns folder.")
        self.status.configure(text=self.error or self.refresh_notice + status)
        priced = [row for row in self.items.values() if row.quote.price is not None]
        counts = (len(priced), sum((row.delta or 0) > 0 for row in priced),
                  sum((row.delta or 0) < 0 for row in priced), sum(row.quote.units is not None for row in priced))
        for widget, count in zip(self.metrics, counts):
            widget.configure(text=f"{count:,}")
        self.filter_items(reset=False)
        if self.crafting_window and self.crafting_window.window.winfo_exists():
            self.crafting_window.market = realm
            self.crafting_window.refresh()

    def update_category_choices(self):
        categories = sorted({item.category for item in self.item_details.values()}, key=str.casefold)
        self.category_picker.configure(values=(ALL_CATEGORIES, *categories), state="readonly" if categories else "disabled")
        if self.category.get() not in categories:
            self.category.set(ALL_CATEGORIES)
        self.update_subcategory_choices()

    def update_subcategory_choices(self):
        active = self.category.get()
        subcategories = sorted({item.subcategory for item in self.item_details.values()
                                if item.category == active and item.subcategory}, key=str.casefold)
        self.subcategory_picker.configure(values=(ALL_SUBCATEGORIES, *subcategories),
                                          state="readonly" if subcategories else "disabled")
        if self.subcategory.get() not in subcategories:
            self.subcategory.set(ALL_SUBCATEGORIES)

    def change_category(self, _event=None):
        self.subcategory.set(ALL_SUBCATEGORIES)
        self.update_subcategory_choices()
        self.filter_items()

    def search_items(self, *_args):
        searching = bool(self.search.get().strip())
        if searching and not self.searching:
            self.view.set(ALL_ITEMS)
        self.searching = searching
        self.filter_items()

    def filter_items(self, *_args, reset=True):
        price_mode = self.price_mode.get()
        price_limit = price_filter_value(self.price_target.get()) if price_mode != ANY_PRICE else None
        self.price_filter_error = price_mode != ANY_PRICE and price_limit is None
        if self.price_filter_error:
            self.matched_items = []
            self.show_page()
            return
        query = search_key(self.search.get())
        query = SEARCH_ALIASES.get(query, query)
        item_id = query.removeprefix("item")
        if len(item_id) <= 10 and item_id.isascii() and item_id.isdecimal():
            exact_id = int(item_id)
        else:
            exact_id = None
        view = self.view.get()
        category, subcategory = self.category.get(), self.subcategory.get()
        profession = self.profession.get()
        if view == "Rising":
            items = (item for item, row in self.items.items() if (row.delta or 0) > 0)
        elif view == "Falling":
            items = (item for item, row in self.items.items() if (row.delta or 0) < 0)
        elif view == "Favorites":
            items = self.favorites
        else:
            items = self.item_details

        self.matched_items = []
        for item in items:
            details = self.item_details[item]
            if category != ALL_CATEGORIES and details.category != category:
                continue
            if subcategory != ALL_SUBCATEGORIES and details.subcategory != subcategory:
                continue
            if self.show_professions:
                professions = self.craft_professions.get(item, ())
                if not professions or (profession != ALL_PROFESSIONS and profession not in professions):
                    continue
            if price_limit is not None:
                price = self.market_price(item)
                if price is None or (price_mode == ABOVE_PRICE and price <= price_limit) or (
                    price_mode == BELOW_PRICE and price >= price_limit
                ):
                    continue
            if item == exact_id or query in self.search_keys[item]:
                self.matched_items.append(item)
        if self.sort_column is not None:
            self.sort_matches()
        elif view in ("Rising", "Falling"):
            self.matched_items.sort(key=lambda item: self.items[item].percent, reverse=view == "Rising")
        elif query:
            word = re.compile(rf"\b{re.escape(query)}\b")
            self.matched_items.sort(key=lambda item: (item != exact_id, self.search_keys[item] != query,
                                                      not self.search_keys[item].startswith(query),
                                                      not word.search(self.item_details[item].name.casefold()),
                                                      self.search_keys[item], item))
        else:
            self.matched_items.sort(key=lambda item: (self.search_keys[item], item))
        if reset:
            self.page = 0
        self.show_page()

    def sort_by(self, column):
        self.sort_descending = not self.sort_descending if column == self.sort_column else column in NUMERIC_SORT_KEYS
        self.sort_column = column
        self.update_headings()
        self.filter_items()

    def update_headings(self):
        arrow = " ▼" if self.sort_descending else " ▲"
        for name, label, _, _ in TABLE_COLUMNS:
            if name == "category" and self.show_professions:
                label = "Profession"
            self.table.heading(name, text=label + arrow if name == self.sort_column else label)

    def row_category(self, item):
        if self.show_professions:
            return " / ".join(self.craft_professions.get(item, ()))
        return self.item_details[item].category

    def sort_matches(self):
        column = self.sort_column
        row_key = NUMERIC_SORT_KEYS.get(column, signal)
        known, missing = [], []
        # Keep ties alphabetical and keep unavailable values at the bottom in either direction.
        for item in sorted(self.matched_items, key=lambda item: (self.item_details[item].name.casefold(), item)):
            details = self.item_details[item]
            if column == "#0":
                value = details.name.casefold()
            elif column == "category":
                value = self.row_category(item).casefold()
            else:
                row = self.items.get(item)
                value = row_key(row) if row else None
            if value is None:
                missing.append(item)
            else:
                known.append((value, item))
        known.sort(key=lambda entry: entry[0], reverse=self.sort_descending)
        self.matched_items = [item for _, item in known] + missing

    def change_page(self, direction):
        self.page += direction
        self.show_page()

    def scroll_prices(self, scrollbar, first, last):
        scrollbar.set(first, last)
        self.schedule_price_redraw()

    def scroll_from_price(self, event):
        self.table.event_generate("<MouseWheel>", delta=event.delta)
        return "break"

    def schedule_price_redraw(self, _event=None):
        if self.price_redraw_id is None:
            self.price_redraw_id = self.table.after_idle(self.draw_price_cells)

    def draw_price_cells(self):
        self.price_redraw_id = None
        canvas, table = self.price_cells, self.table
        canvas.delete("all")
        items = list(self.visible_rows)
        start = max(0, int(table.yview()[0] * len(items)) - 1)
        selected = table.selection()
        top = None
        for iid in items[start:]:
            cell = table.bbox(iid, "price")
            if not cell:
                if top is not None:
                    break
                continue
            x, y, width, height = cell
            if top is None:
                top = y
                canvas.place(x=x, y=top, width=width, height=table.winfo_height() - top - 2)
            offset = y - top
            if iid in selected:
                canvas.create_rectangle(0, offset, width, offset + height, fill=TABLE_SELECTION, outline="")
            draw_price(canvas, width - 5, offset + height / 2, self.visible_rows[iid].quote.price,
                       self.table_font, right=True)
        if top is None:
            canvas.place_forget()

    def row_at_price(self, event):
        return self.table.identify_row(self.price_cells.winfo_y() + event.y)

    def hover_price(self, event):
        row = self.visible_rows.get(self.row_at_price(event))
        self.price_cells.configure(cursor="hand2" if row and (row.series or row.quote.price is not None) else "")

    def click_price(self, event):
        item = self.row_at_price(event)
        if item:
            self.table.selection_set(item)
            self.table.focus(item)
            self.table.focus_set()
            self.open_price_history()

    def open_price_history(self):
        selection = self.table.selection()
        row = self.visible_rows.get(selection[0]) if selection else None
        if not row or (not row.series and row.quote.price is None):
            return
        if self.history_window and self.history_window.winfo_exists():
            self.history_window.destroy()
        item = self.item_details[row.quote.item]
        picture = self.catalog.picture(item.icon, size=25)
        history = PriceHistory(self.parent, item.name, picture, self.realm.get(), row)
        self.history_window = history.window

    def market_price(self, item):
        row = self.items.get(item)
        return row.quote.price if row else None

    def material_details(self, item):
        return self.item_details.get(item) or self.catalog.details(Quote(item, "", None, None))

    def open_crafting_menu(self, event, iid):
        if iid and int(iid) in self.crafting.crafts:
            self.table.selection_set(iid)
            self.table.focus(iid)
            try:
                self.crafting_menu.tk_popup(event.x_root, event.y_root)
            finally:
                self.crafting_menu.grab_release()

    def open_crafting_cost(self):
        selection = self.table.selection()
        if not selection:
            return
        item = int(selection[0])
        if item not in self.crafting.crafts:
            return
        if self.crafting_window and self.crafting_window.window.winfo_exists():
            self.crafting_window.window.destroy()
        self.crafting_window = CraftingCostWindow(self.parent, item, self.crafting, self.material_details,
                                                  self.market_price, self.realm.get(), self.profession.get())

    def show_page(self):
        selected = self.table.selection()
        count = len(self.matched_items)
        self.page = min(max(self.page, 0), max(count - 1, 0) // PAGE_SIZE)
        start, end = self.page * PAGE_SIZE, min((self.page + 1) * PAGE_SIZE, count)
        self.visible_rows = {}
        self.table.delete(*self.table.get_children())
        for item_id in self.matched_items[start:end]:
            row = self.items.get(item_id)
            if row is None:
                row = MarketRow(Quote(item_id, "", None, None), None, None, ())
            quote = row.quote
            item = self.item_details[quote.item]
            iid = str(quote.item)
            self.visible_rows[iid] = row
            name = f"★ {item.name}" if quote.item in self.favorites else item.name
            tag = "rising" if (row.delta or 0) > 0 else "falling" if (row.delta or 0) < 0 else ""
            self.table.insert("", "end", iid=iid, text=name, image=self.catalog.picture(item.icon), tags=(tag,), values=(
                self.row_category(item_id), price_text(quote.price), f"{row.percent:+.1f}%" if row.percent is not None else "—",
                f"{quote.units:,}" if quote.units is not None else "—",
                f"{row.stock_delta:+,}" if row.stock_delta is not None else "—", signal(row) or "—"))
        self.previous_button.configure(state="normal" if start else "disabled")
        self.next_button.configure(state="normal" if end < count else "disabled")
        if self.price_filter_error:
            page_label = "Enter a price such as 2g 30s or 2.30 gold."
        else:
            page_label = f"{start + 1:,}–{end:,} of {count:,}" if count else "No matching items"
        self.page_label.configure(text=page_label)
        if self.visible_rows:
            self.table.selection_set(selected[0] if selected and selected[0] in self.visible_rows else next(iter(self.visible_rows)))
        self.table.yview_moveto(0)
        self.show_item()

    def show_item(self, _event=None):
        selection = self.table.selection()
        row = self.visible_rows.get(selection[0]) if selection else None
        self.chart.delete("all")
        self.schedule_price_redraw()
        can_expand = bool(row and (row.series or row.quote.price is not None))
        self.history_button.configure(state="normal" if can_expand else "disabled")
        self.chart.configure(cursor="hand2" if can_expand else "")
        self.favorite_button.configure(state="normal" if row and self.store else "disabled",
                                       text="Remove favorite" if row and row.quote.item in self.favorites else "Favorite item")
        self.item_detail.configure(state="normal")
        self.item_detail.delete("1.0", "end")
        if not row:
            self.item_title.configure(text="No item selected", image="")
            self.item_detail.configure(state="disabled")
            return
        quote = row.quote
        item = self.item_details[quote.item]
        picture = self.catalog.picture(item.icon, size=25)
        self.item_title.configure(text=f"  {item.name}" if picture else item.name, image=picture)
        professions = " / ".join(self.craft_professions.get(quote.item, ()))
        classification = professions or " · ".join(part for part in (item.category, item.subcategory) if part)
        self.item_detail.insert("end", f"{classification}  ·  ")
        delta = row.delta
        if delta is not None:
            if delta > 0:
                self.item_detail.insert("end", "+")
            for text, color in price_parts(delta):
                self.item_detail.insert("end", text, (color,))
            self.item_detail.insert("end", f" ({row.percent:+.1f}%)")
        elif quote.price is not None:
            self.item_detail.insert("end", "Price change unavailable")
        elif quote.item in self.items:
            self.item_detail.insert("end", "No current buyout recorded")
        else:
            self.item_detail.insert("end", "No Auctionator price recorded for this market")
        if quote.listings is not None:
            self.item_detail.insert("end", f" · {quote.listings:,} listings")
        self.item_detail.configure(state="disabled")
        points = [price for _, price, _ in observations(row.series)[-14:]]
        if len(points) > 1:
            low, high = min(points), max(points)
            coords = [(4 + 82 * i / (len(points) - 1), 30 - 22 * (price - low) / max(high - low, 1))
                      for i, price in enumerate(points)]
            self.chart.create_line(*coords, fill=MINT if points[-1] >= points[0] else RED, width=2)

    def toggle_favorite(self):
        selection = self.table.selection()
        if selection:
            item = int(selection[0])
            self.favorites.symmetric_difference_update({item})
            self.preferences["favorites"] = sorted(self.favorites)
            self.save_preferences()
            self.filter_items(reset=False)

    def close(self):
        if self.price_redraw_id is not None:
            self.table.after_cancel(self.price_redraw_id)
        if self.poll_id is not None:
            self.parent.after_cancel(self.poll_id)
        if self.monitor:
            self.monitor.stop.set()
            self.monitor.thread.join(timeout=1)
