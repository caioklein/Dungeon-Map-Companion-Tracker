"""Compare a recipe's material cost and output value using the selected market."""

import tkinter as tk
from tkinter import ttk

from price_history import price_parts
from ui import BASE, FONT, MINT, PANEL, SEMIBOLD, TEXT, card


def replace_price(container, amount, right=False):
    for label in container.winfo_children():
        label.destroy()
    value = ttk.Frame(container, style="Card.TFrame")
    value.pack(side="right" if right else "left")
    for text, color in price_parts(amount):
        ttk.Label(value, text=text, style="Card.TLabel", foreground=color, font=(SEMIBOLD, 10)).pack(side="left")


class CraftingCostWindow:
    def __init__(self, parent, item, recipe_catalog, details, buyout, market, profession):
        self.item, self.catalog, self.details, self.buyout = item, recipe_catalog, details, buyout
        self.crafts = recipe_catalog.crafts[item]
        self.market = market
        name = details(item).name
        self.window = tk.Toplevel(parent)
        self.window.title(f"Crafting cost · {name}")
        self.window.transient(parent.winfo_toplevel())
        self.window.configure(bg=BASE)
        width = min(760, self.window.winfo_screenwidth() - 48)
        height = min(485, self.window.winfo_screenheight() - 80)
        self.window.geometry(f"{width}x{height}")
        self.window.minsize(min(width, 580), min(height, 370))
        self.window.bind("<Escape>", lambda _event: self.window.destroy())
        page = ttk.Frame(self.window, padding=(16, 12))
        page.pack(fill="both", expand=True)
        ttk.Label(page, text=name, font=(SEMIBOLD, 17), foreground=TEXT).pack(anchor="w")
        self.recipe_note = ttk.Label(page, font=(FONT, 9))
        self.recipe_note.pack(anchor="w", pady=(2, 8))

        controls = ttk.Frame(page)
        controls.pack(fill="x", pady=(0, 8))
        self.recipe_picker = ttk.Combobox(controls, state="readonly", width=39, values=[
            f"{' / '.join(craft.professions)} · {craft.name}" for craft in self.crafts
        ])
        initial_recipe = next((index for index, craft in enumerate(self.crafts) if profession in craft.professions), 0)
        self.recipe_picker.current(initial_recipe)
        self.recipe_picker.bind("<<ComboboxSelected>>", self.refresh)
        if len(self.crafts) > 1:
            self.recipe_picker.pack(side="left", padx=(0, 10))
        self.expand = tk.BooleanVar(self.window)
        ttk.Checkbutton(controls, text="Craft intermediate materials", variable=self.expand,
                        command=self.refresh).pack(side="left")

        material_card = card(page)
        material_card.pack(fill="both", expand=True)
        headings = ttk.Frame(material_card, style="Card.TFrame", padding=(10, 6))
        columns = (("Material", 27, "w"), ("Qty", 6, "e"), ("Unit buyout", 15, "e"), ("Subtotal", 15, "e"))
        widths = []
        for column, (label, column_width, anchor) in enumerate(columns):
            headings.columnconfigure(column, weight=int(column == 0))
            heading = ttk.Label(headings, text=label, width=column_width, anchor=anchor, style="Card.TLabel",
                                font=(SEMIBOLD, 10))
            heading.grid(row=0, column=column, sticky="ew")
            widths.append(heading.winfo_reqwidth())
        scroll = ttk.Scrollbar(material_card, style="Hub.Vertical.TScrollbar")
        headings.pack(fill="x", padx=(0, scroll.winfo_reqwidth()))
        scroll.pack(side="right", fill="y")
        self.canvas = tk.Canvas(material_card, bg=PANEL, height=70, highlightthickness=0, yscrollcommand=scroll.set)
        self.canvas.pack(fill="both", expand=True)
        scroll.configure(command=self.canvas.yview)
        self.rows = ttk.Frame(self.canvas, style="Card.TFrame", padding=(10, 0))
        row_window = self.canvas.create_window((0, 0), window=self.rows, anchor="nw")
        for column, width in enumerate(widths):
            self.rows.columnconfigure(column, minsize=width, weight=int(column == 0))
        self.rows.bind("<Configure>", lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(row_window, width=event.width))

        totals = ttk.Frame(page)
        totals.pack(fill="x", pady=(8, 6))
        self.summary = []
        for index in range(3):
            totals.columnconfigure(index, uniform="totals", weight=1)
            metric = card(totals)
            metric.grid(row=0, column=index, sticky="ew", padx=(0, 6) if index < 2 else 0)
            label = ttk.Label(metric, style="Card.TLabel")
            label.pack(anchor="w", padx=10, pady=(5, 1))
            price = ttk.Frame(metric, style="Card.TFrame")
            price.pack(fill="x", padx=10, pady=(0, 5))
            self.summary.append((label, price))

        footer = ttk.Frame(page)
        footer.pack(fill="x")
        close_button = ttk.Button(footer, text="Close", command=self.window.destroy)
        close_button.pack(side="right", padx=(8, 0))
        self.note = ttk.Label(footer, font=(FONT, 9), wraplength=width - 150)
        self.note.pack(side="left", fill="x", expand=True)
        footer.bind("<Configure>", lambda event: self.note.configure(
            wraplength=max(1, event.width - close_button.winfo_reqwidth() - 8)))
        self.window.bind("<MouseWheel>", lambda event: self.canvas.yview_scroll(-int(event.delta / 120), "units"))
        self.refresh()

    def refresh(self, _event=None):
        craft = self.crafts[self.recipe_picker.current()]
        yield_label = f"Base yield {craft.output} per craft" if craft.variable_yield else f"Makes {craft.output} per craft"
        self.recipe_note.configure(text=" · ".join(filter(None, (" / ".join(craft.professions), yield_label, self.market))))
        for child in self.rows.winfo_children():
            child.destroy()

        amounts = self.catalog.requirements(self.item, craft, self.expand.get())
        known_cost, missing = 0, 0
        for index, (item, count) in enumerate(sorted(amounts.items(), key=lambda entry: self.details(entry[0]).name.casefold())):
            unit = self.buyout(item)
            subtotal = unit * count if unit is not None else None
            known_cost += subtotal or 0
            missing += subtotal is None
            ttk.Label(self.rows, text=self.details(item).name, style="Card.TLabel").grid(row=index, column=0, sticky="ew", pady=2)
            ttk.Label(self.rows, text=f"{count:,}", width=6, anchor="e", style="Card.TLabel").grid(row=index, column=1, sticky="ew")
            for column, amount in ((2, unit), (3, subtotal)):
                price = ttk.Frame(self.rows, style="Card.TFrame")
                price.grid(row=index, column=column, sticky="ew")
                replace_price(price, amount, right=True)

        buyout = self.buyout(self.item)
        sale_value = buyout * craft.output if buyout is not None else None
        difference = sale_value - known_cost if sale_value is not None and not missing else None
        cost = known_cost if missing < len(amounts) else None
        for (label, container), (text, price) in zip(self.summary, (
            ("Known material cost" if missing else "Material cost", cost),
            ("Estimated sale value", sale_value), ("Gross difference", difference),
        )):
            label.configure(text=text)
            replace_price(container, price)
        gross_label = self.summary[-1][0]
        gross_label.configure(foreground=MINT if difference is not None and difference > 0 else
                              "#e89988" if difference is not None and difference < 0 else TEXT)
        messages = []
        if missing:
            messages.append(f"{missing} material price{'s' if missing != 1 else ''} missing from Auctionator.")
        if sale_value is None:
            messages.append("No market buyout for the crafted item.")
        if not messages:
            messages.append("Batch values use market buyouts before Auction House fees.")
        if self.expand.get():
            messages.append("Intermediates with multiple recipes or variable yields are priced as purchases.")
        self.note.configure(text=" ".join(messages))
