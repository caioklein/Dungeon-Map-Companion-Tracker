"""Read Auctionator history and store completed scans and favorites locally."""

from dataclasses import astuple, dataclass, replace
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import zlib


SCAN_EPOCH = date(2020, 1, 1)
LUA_TOKEN = re.compile(rb'\s*(?:--[^\r\n]*\s*)*("[^"\\]*(?:\\[\s\S][^"\\]*)*"|[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|[a-zA-Z_]\w*|[{}\[\],=;])')
LUA_ESCAPE = re.compile(rb"\\(\d{1,3}|x[0-9a-fA-F]{2}|z\s*|\r?\n|[\s\S])")
ESCAPES = {b"a": b"\a", b"b": b"\b", b"f": b"\f", b"n": b"\n", b"r": b"\r", b"t": b"\t", b"v": b"\v",
           b'"': b'"', b"\\": b"\\", b"\n": b"\n", b"\r\n": b"\n"}


def lua_string(token):
    def unescape(match):
        part = match[1]
        if part.isdigit():
            return bytes([int(part)])
        if len(part) == 3 and part.startswith(b"x"):
            return bytes.fromhex(part[1:].decode("ascii"))
        if part.startswith(b"z"):
            return b""
        return ESCAPES.get(part, part)
    return LUA_ESCAPE.sub(unescape, token[1:-1])


def lua_database(raw, variable=b"AUCTIONATOR_PRICE_DATABASE", *, optional=False):
    """Read the saved table as literal data without executing the Lua file."""
    start = re.search(rb"(?m)^" + re.escape(variable) + rb"\s*=", raw)
    if not start:
        if optional:
            return {}
        raise ValueError("Auctionator has no saved price database yet.")
    offset = start.end()

    def token():
        nonlocal offset
        match = LUA_TOKEN.match(raw, offset)
        if not match:
            raise ValueError("Auctionator's price database is incomplete.")
        offset = match.end()
        return match[1]

    def value(part):
        if part == b"{":
            result, index = {}, 1
            part = token()
            while part != b"}":
                if part == b"[":
                    key = value(token())
                    if token() != b"]" or token() != b"=":
                        raise ValueError("Invalid Auctionator table key.")
                    entry = value(token())
                elif part.isalpha() and part not in (b"true", b"false", b"nil"):
                    key = part
                    if token() != b"=":
                        raise ValueError("Invalid Auctionator table field.")
                    entry = value(token())
                else:
                    key, entry = index, value(part)
                    index += 1
                result[key] = entry
                part = token()
                if part in (b",", b";"):
                    part = token()
                elif part != b"}":
                    raise ValueError("Invalid Auctionator table separator.")
            return result
        if part.startswith(b'"'):
            return lua_string(part)
        if part in (b"true", b"false", b"nil"):
            return {b"true": True, b"false": False, b"nil": None}[part]
        try:
            return int(part)
        except ValueError:
            return float(part)

    database = value(token())
    if optional and database is None:
        return {}
    if not isinstance(database, dict):
        raise ValueError("Expected an Auctionator price database table.")
    return database


class Cbor:
    """The integer, text, byte string and table types in Auctionator's CBOR export."""

    def __init__(self, data):
        self.data = data
        self.offset = 0

    def take(self, size):
        start = self.offset
        self.offset += size
        if self.offset > len(self.data):
            raise ValueError("Truncated Auctionator CBOR export.")
        return self.data[start:self.offset]

    def read(self):
        major, form = divmod(self.take(1)[0], 32)
        size = form if form < 24 else int.from_bytes(self.take(1 << (form - 24)), "big") if form <= 27 else None
        if major in (0, 1) and size is not None:
            return size if major == 0 else -1 - size
        if major in (2, 3):
            return self.take(size) if size is not None else b"".join(self.entries(size))
        if major == 4:
            return list(self.entries(size))
        if major == 5:
            return dict(self.entries(size, pairs=True))
        if major == 7 and form in (20, 21, 22):
            return (False, True, None)[form - 20]
        if major == 7 and form in (25, 26, 27):
            import struct
            width = 1 << (form - 24)
            return struct.unpack({25: ">e", 26: ">f", 27: ">d"}[form], size.to_bytes(width, "big"))[0]
        raise ValueError("Unrecognized value in Auctionator's CBOR export.")

    def entries(self, size, pairs=False):
        count = 0
        while size is None or count < size:
            if size is None and self.data[self.offset:self.offset + 1] == b"\xff":
                self.take(1)
                return
            key = self.read()
            yield (key, self.read()) if pairs else key
            count += 1


@dataclass(frozen=True)
class Quote:
    item: int
    name: str
    price: int | None
    units: int | None
    listings: int | None = None
    icon: int | None = None
    class_id: int | None = None
    subclass_id: int | None = None


@dataclass(frozen=True)
class History:
    quote: Quote
    previous: int | None
    previous_units: int | None
    series: tuple


@dataclass(frozen=True)
class Scan:
    realm: str
    stamp: int
    quotes: dict
    origin: str = "full"


@dataclass(frozen=True)
class MarketRow:
    quote: Quote
    previous: int | None
    previous_units: int | None
    series: tuple

    @property
    def delta(self):
        if self.quote.price is not None and self.previous is not None:
            return self.quote.price - self.previous

    @property
    def percent(self):
        if self.delta is not None and self.previous:
            return 100 * self.delta / self.previous

    @property
    def stock_delta(self):
        if self.quote.units is not None and self.previous_units is not None:
            return self.quote.units - self.previous_units


def copper(value):
    return math.ceil(value) if isinstance(value, (int, float)) and math.isfinite(value) and value > 0 else None


def day_values(record, key):
    values = record.get(key)
    if not isinstance(values, dict):
        return {}
    return {int(day): value for day, value in values.items()
            if (isinstance(day, int) or isinstance(day, bytes) and day.isdigit())
            and 0 <= int(day) < 15000 and isinstance(value, (int, float)) and math.isfinite(value)}


def records_from_auctionator(records):
    if isinstance(records, bytes):
        records = Cbor(records).read()
    if not isinstance(records, dict):
        return
    if records.get(b"serialized") is True:
        for index, chunk in records.items():
            if type(index) is int and isinstance(chunk, bytes):
                data = Cbor(chunk).read()
                if not isinstance(data, dict):
                    raise ValueError("An Auctionator price chunk is invalid.")
                yield from data.items()
    else:
        yield from records.items()


def load_auctionator(path):
    data = path.read_bytes()
    state = lua_database(data, b"AUCTIONATOR_SAVEDVARS", optional=True)
    scans = [state.get(key) for key in (b"TimeOfLastBrowseScan", b"TimeOfLastGetAllScan", b"TimeOfLastReplicateScan")]
    markets = {}
    for realm, records in lua_database(data).items():
        if not isinstance(realm, bytes) or realm.startswith(b"__"):
            continue
        items, variants = {}, {}
        for key, record in records_from_auctionator(records):
            base_item = type(key) is int or isinstance(key, bytes) and key.isdigit()
            if base_item:
                item = int(key)
            elif isinstance(key, bytes) and (gear := re.fullmatch(rb"(?:gr|g):(\d+):\d+", key)):
                item = int(gear[1])
            else:
                continue
            if isinstance(record, bytes):
                record = Cbor(record).read()
            if not isinstance(record, dict):
                continue
            highs, lows, units = (day_values(record, field) for field in (b"h", b"l", b"a"))
            daily = [(SCAN_EPOCH + timedelta(days=day), copper(lows.get(day, high))) for day, high in sorted(highs.items())]
            series = tuple((day, price) for day, price in daily if price)
            price = copper(record.get(b"m")) or (series[-1][1] if series else None)
            if not price:
                continue
            volume = units.get(max(highs)) if highs else None
            previous_units = units.get(sorted(highs)[-2]) if len(highs) > 1 else None
            name = record.get(b"name")
            name = name.decode("utf-8", "replace") if isinstance(name, bytes) else f"Item #{item}"
            quote = Quote(item, name, price, int(volume) if base_item and volume is not None else None)
            entry = History(quote, series[-2][1] if len(series) >= 2 else None,
                            int(previous_units) if base_item and previous_units is not None else None, series)
            if base_item:
                items[item] = entry
            elif item not in variants or price < variants[item].quote.price:
                variants[item] = entry
        items = variants | items
        if items:
            markets[realm.decode("utf-8", "replace")] = items
    return markets, max((stamp for stamp in scans if type(stamp) is int and stamp > 0), default=0)


DEFAULT_ADDONS_FOLDERS = (
    Path("E:/World of Warcraft/_forever_/Interface/AddOns"),
    Path("C:/Program Files (x86)/World of Warcraft/_forever_/Interface/AddOns"),
)


def auctionator_file(addons_folder, legacy_file):
    if legacy_file is not None and addons_folder is None:
        return legacy_file if legacy_file.is_file() else None
    if addons_folder is not None and not addons_folder.is_dir():
        raise OSError("The selected AddOns folder is unavailable. Choose it again in Money Maker.")

    roots = (addons_folder,) if addons_folder is not None else DEFAULT_ADDONS_FOLDERS
    latest, latest_stamp = None, -1
    for addons in roots:
        accounts = addons.parent.parent / "WTF" / "Account"
        for folder in accounts.glob("*/SavedVariables"):
            source = folder / "Auctionator.lua"
            try:
                stat = source.stat()
            except FileNotFoundError:
                pass
            else:
                if stat.st_size > 0 and stat.st_mtime_ns > latest_stamp:
                    latest, latest_stamp = source, stat.st_mtime_ns
    return latest


class MarketStore:
    def __init__(self, folder):
        self.folder = folder / "money-maker"
        self.folder.mkdir(parents=True, exist_ok=True)

    def write(self, name, data):
        path = None
        try:
            with NamedTemporaryFile(dir=self.folder, delete=False) as temporary:
                path = Path(temporary.name)
                temporary.write(data)
            path.replace(self.folder / name)
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    def preferences(self):
        try:
            values = json.loads((self.folder / "preferences.json").read_text(encoding="utf-8"))
            return values if isinstance(values, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_preferences(self, values):
        self.write("preferences.json", json.dumps(values).encode("utf-8"))

    def scan_name(self, scan):
        realm_key = sha256(scan.realm.encode("utf-8")).hexdigest()[:16]
        return f"{realm_key}-{scan.stamp:010d}.scan"

    def save_scan(self, scan):
        records = [astuple(quote) for quote in scan.quotes.values()]
        data = [scan.realm, scan.stamp, records, scan.origin]
        self.write(self.scan_name(scan), zlib.compress(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")))

    def scans(self):
        files = {}
        for path in self.folder.glob("*.scan"):
            files.setdefault(path.stem.split("-", 1)[0], []).append(path)
        markets = {}
        for paths in files.values():
            for path in sorted(paths):
                try:
                    realm, stamp, records, *metadata = json.loads(zlib.decompress(path.read_bytes()))
                    quotes = {row[0]: Quote(*row) for row in records}
                    origin = metadata[0] if metadata else "full"
                    markets.setdefault(realm, []).append(Scan(realm, stamp, quotes, origin))
                except (OSError, ValueError, TypeError, IndexError, zlib.error):
                    continue
        return markets


def archive_auctionator(store, markets, stamp, saved_at, history):
    """Retain one observation per saved scan, including identical consecutive scans."""
    changed = False
    dated_scan = 0 < stamp <= saved_at
    for realm, entries in markets.items():
        scans = history.setdefault(realm, [])
        latest = scans[-1] if scans else None
        when = stamp if dated_scan else int(saved_at)
        quotes = {item: entry.quote for item, entry in entries.items()}
        if latest and (when < latest.stamp or when == latest.stamp and latest.origin != "auctionator"):
            continue
        if latest and quotes == latest.quotes and (not dated_scan or when == latest.stamp or len(markets) > 1):
            continue
        scan = Scan(realm, when, quotes, "auctionator")
        store.save_scan(scan)
        if latest and latest.stamp == when:
            scans[-1] = scan
        else:
            scans.append(scan)
        changed = True
    return changed


def market_rows(saved, scans, *, prefer_saved=False):
    if not scans:
        return {item: MarketRow(entry.quote, entry.previous, entry.previous_units, entry.series)
                for item, entry in saved.items()}

    latest = scans[-1]
    rows = {}
    by_item = {}
    for scan in scans:
        for item, quote in scan.quotes.items():
            by_item.setdefault(item, []).append((scan.stamp, quote))
    for item in saved.keys() | by_item.keys():
        history = saved.get(item)
        observations = by_item.get(item, [])
        recent = observations[-1][1] if observations else history.quote
        series = (history.series if history else ()) + tuple((datetime.fromtimestamp(stamp), q.price)
                                                              for stamp, q in observations)
        if prefer_saved:
            quote = history.quote if history else replace(recent, price=None, units=None, listings=None)
            rows[item] = MarketRow(quote, history.previous if history else None,
                                   history.previous_units if history else None, series)
        else:
            missing_units = None if latest.origin == "auctionator" else 0
            quote = latest.quotes.get(item, replace(recent, price=None, units=missing_units, listings=missing_units))
            previous = scans[-2].quotes.get(item) if len(scans) > 1 else None
            fallback = history.previous if history and len(scans) == 1 else None
            rows[item] = MarketRow(quote, previous.price if previous else fallback,
                                   (previous.units if previous else missing_units) if len(scans) > 1 else None, series)
    return rows
