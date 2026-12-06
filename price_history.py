"""Coin formatting and the expanded Money Maker price chart."""

from datetime import datetime, time
from math import ceil, floor, log10
import tkinter as tk
from tkinter import font, ttk

from ui import BASE, EDGE, FONT, MINT, MUTED, PANEL, SEMIBOLD, TEXT, WELL


COIN_COLORS = ("#f2c75c", "#ccd6e3", "#e69b70")


def price_parts(amount):
    if amount is None:
        return (("—", MUTED),)
    sign = "−" if amount < 0 else ""
    gold, remainder = divmod(abs(amount), 10_000)
    silver, copper = divmod(remainder, 100)
    gold_color, silver_color, copper_color = COIN_COLORS
    if gold:
        return ((f"{sign}{gold:,}g", gold_color), (f" {silver:02d}s", silver_color), (f" {copper:02d}c", copper_color))
    if silver:
        return ((f"{sign}{silver}s", silver_color), (f" {copper:02d}c", copper_color))
    return ((f"{sign}{copper}c", copper_color),)


def price_text(amount):
    return "".join(part for part, _ in price_parts(amount))


def draw_price(canvas, x, y, amount, face, *, right=False, tags=()):
    parts = price_parts(amount)
    if right:
        x -= sum(face.measure(text) for text, _ in parts)
    for text, color in parts:
        canvas.create_text(x, y, text=text, fill=color, anchor="w", font=face, tags=tags)
        x += face.measure(text)


def observations(series):
    points = [(day if isinstance(day, datetime) else datetime.combine(day, time()), price, isinstance(day, datetime))
              for day, price in series if price is not None]
    return sorted(points, key=lambda point: point[0])


def price_ticks(prices):
    low, high = min(prices), max(prices)
    pad = max(1, ceil((high - low) * .12)) if high > low else max(1, ceil(high * .03))
    low, high = max(0, low - pad), high + pad
    step = max(1, (high - low) / 4)
    magnitude = 10 ** floor(log10(step))
    interval = next(factor * magnitude for factor in (1, 2, 5, 10) if factor * magnitude >= step)
    first = low // interval * interval
    return range(first, (high + interval - 1) // interval * interval + 1, interval)


class PriceHistory:
    def __init__(self, parent, name, picture, market, row):
        self.window = tk.Toplevel(parent)
        self.window.title(f"Price history · {name}")
        self.window.configure(bg=BASE)
        self.window.transient(parent.winfo_toplevel())
        width = min(810, self.window.winfo_screenwidth() - 48)
        height = min(495, self.window.winfo_screenheight() - 80)
        self.window.geometry(f"{width}x{height}")
        self.window.minsize(min(width, 540), min(height, 320))
        self.window.bind("<Escape>", lambda _event: self.window.destroy())
        self.points = observations(row.series)
        self.positions = []
        self.hover_index = None
        self.axis_font = font.Font(self.window, family=FONT, size=9)
        self.price_font = font.Font(self.window, family=SEMIBOLD, size=11)
        header = ttk.Frame(self.window, padding=(18, 12, 18, 7))
        header.pack(fill="x")
        ttk.Label(header, text=f" {name}" if picture else name, image=picture, compound="left",
                  font=(SEMIBOLD, 17), foreground=TEXT).pack(anchor="w")
        ttk.Label(header, text=f"Unit buyout history  ·  {market}" if market else "Unit buyout history").pack(anchor="w")
        self.chart = tk.Canvas(self.window, bg=WELL, highlightthickness=1, highlightbackground=EDGE)
        self.chart.pack(fill="both", expand=True, padx=18)
        self.chart.bind("<Configure>", self.draw)
        self.chart.bind("<Motion>", self.hover)
        self.chart.bind("<Leave>", self.clear_hover)
        footer = ttk.Frame(self.window, padding=(18, 8, 18, 10))
        footer.pack(fill="x")
        ttk.Button(footer, text="Close", command=self.window.destroy).pack(side="right")
        if self.points:
            ttk.Label(footer, text="Hover over the chart for the date and exact price.",
                      font=(FONT, 9)).pack(side="left")
        self.window.focus_set()

    def draw(self, event):
        chart = self.chart
        chart.delete("all")
        self.hover_index = None
        width, height = event.width, event.height
        if not self.points:
            chart.create_text(width / 2, height / 2, text="No dated prices for this item.",
                              fill=MUTED, font=(FONT, 11))
            return

        ticks = price_ticks([price for _, price, _ in self.points])
        left = max(self.axis_font.measure(price_text(value)) for value in ticks) + 20
        right, top, bottom = width - 35, 24, height - 42
        self.bounds = left, right, top, bottom
        start, end = self.points[0][0], self.points[-1][0]
        span = (end - start).total_seconds()

        def scale_y(price):
            return bottom - (price - ticks[0]) / (ticks[-1] - ticks[0]) * (bottom - top)

        for price in ticks:
            y = scale_y(price)
            chart.create_line(left, y, right, y, fill=EDGE)
            draw_price(chart, left - 9, y, price, self.axis_font, right=True)
        chart.create_line(left, top, left, bottom, fill=EDGE)

        self.positions = [(left + ((when - start).total_seconds() / span if span else .5) * (right - left), scale_y(price))
                          for when, price, _ in self.points]
        if len(self.positions) > 1:
            chart.create_line(*[coord for point in self.positions for coord in point], fill=MINT, width=2)
        for x, y in self.positions:
            chart.create_oval(x - 3, y - 3, x + 3, y + 3, fill=MINT, outline=WELL)

        same_day = all(full_scan for _, _, full_scan in self.points) and start.date() == end.date()
        date_format = "%H:%M" if same_day else "%d %b" if start.year == end.year else "%d %b %y"
        labels = [when.strftime(date_format) for when, _, _ in self.points]
        last_right = -1
        used_labels = set()
        final_left = right - self.axis_font.measure(labels[-1]) / 2
        for index, (label, (x, _)) in enumerate(zip(labels, self.positions)):
            half = self.axis_font.measure(label) / 2
            center = min(max(x, half + 5), width - half - 5)
            if label in used_labels or center - half < last_right:
                continue
            if index < len(labels) - 1 and center + half + 12 > final_left:
                continue
            chart.create_line(x, bottom, x, bottom + 5, fill=EDGE)
            chart.create_text(center, bottom + 16, text=label, font=self.axis_font, fill=MUTED)
            last_right = center + half + 12
            used_labels.add(label)
        axis = start.strftime("%d %b %Y · Local time") if same_day else "Date"
        chart.create_text((left + right) / 2, height - 10, text=axis, font=self.axis_font, fill=MUTED)

    def clear_hover(self, _event=None):
        self.chart.delete("hover")
        self.hover_index = None

    def hover(self, event):
        if not self.positions:
            return
        left, right, top, bottom = self.bounds
        if not (left - 5 <= event.x <= right + 5 and top - 5 <= event.y <= bottom + 5):
            self.clear_hover()
            return
        index = min(range(len(self.positions)), key=lambda i: (abs(self.positions[i][0] - event.x),
                                                               abs(self.positions[i][1] - event.y)))
        if index == self.hover_index:
            return
        self.clear_hover()
        self.hover_index = index
        x, y = self.positions[index]
        when, price, full_scan = self.points[index]
        label = when.strftime("%d %b %Y · %H:%M:%S · Saved scan") if full_scan else when.strftime("%d %b %Y · Daily price")
        chart = self.chart
        chart.create_line(x, top, x, bottom, fill=MINT, dash=(3, 4), tags="hover")
        chart.create_oval(x - 5, y - 5, x + 5, y + 5, fill=MINT, outline=WELL, tags="hover")
        width = max(self.axis_font.measure(label), self.price_font.measure(price_text(price))) + 24
        box_x = x + 10 if x + width + 10 < chart.winfo_width() - 4 else x - width - 10
        box_y = min(max(y - 24, 4), chart.winfo_height() - 54)
        chart.create_rectangle(box_x, box_y, box_x + width, box_y + 48, fill=PANEL, outline=EDGE, tags="hover")
        chart.create_text(box_x + 12, box_y + 14, text=label, font=self.axis_font, fill=TEXT, anchor="w", tags="hover")
        draw_price(chart, box_x + 12, box_y + 33, price, self.price_font, tags="hover")
