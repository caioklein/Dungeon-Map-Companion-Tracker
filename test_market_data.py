from pathlib import Path
from queue import Empty
from tempfile import TemporaryDirectory
from time import time
import unittest

from market_data import MarketStore, load_auctionator, market_rows
from market_monitor import MarketMonitor


# One realm split across two CBOR shards. A cheaper gear variant must not
# replace Iron Ore's base-item price when both records are present.
VARIANT = bytes.fromhex("a1 6a 67 72 3a 32 37 37 32 3a 31 30 a1 61 6d 08")
BASE = bytes.fromhex("a1 19 0a d4 a1 61 6d 18")


def literal(data):
    return b'"' + b"".join(f"\\{byte:03}".encode() for byte in data) + b'"'


def write_scan(path, stamp, price):
    state = f'AUCTIONATOR_SAVEDVARS = {{ ["TimeOfLastBrowseScan"] = {stamp} }}\n'.encode()
    path.write_bytes(state + b'AUCTIONATOR_PRICE_DATABASE = { ["Test Realm"] = { ["serialized"] = true, '
                     b'[1] = ' + literal(VARIANT) + b', [2] = ' + literal(BASE + bytes([price])) + b' } }\n')


class MarketHistoryTests(unittest.TestCase):
    def test_legacy_prices_and_daily_quantity(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "Auctionator.lua"
            source.write_bytes(b'AUCTIONATOR_PRICE_DATABASE = { ["Test Realm"] = { ["2772"] = '
                               b'{ ["m"] = 150, ["h"] = { [1800] = 120, [1801] = 155 }, '
                               b'["l"] = { [1801] = 145 }, ["a"] = { [1800] = 7, [1801] = 5 } } } }')
            markets, stamp = load_auctionator(source)
            ore = markets["Test Realm"][2772]
            self.assertEqual(stamp, 0)
            self.assertEqual((ore.quote.price, ore.quote.units, ore.previous_units), (150, 5, 7))
            self.assertEqual([price for _, price in ore.series], [120, 145])

    def test_archives_after_refresh_and_keeps_history_across_restart(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            addons = root / "Interface" / "AddOns"
            addons.mkdir(parents=True)
            saved = root / "WTF" / "Account" / "Test Account" / "SavedVariables"
            saved.mkdir(parents=True)
            source = saved / "Auctionator.lua"
            store = MarketStore(root / "data")
            monitor = MarketMonitor(store, addons_folder=addons)

            def await_event(kind):
                try:
                    for _ in range(30):
                        event, payload = monitor.events.get(timeout=4)
                        if event == kind:
                            return payload
                except Empty:
                    pass
                self.fail(f"No {kind} event from the monitor")

            stamp = int(time()) - 60
            try:
                await_event("scans")
                for index in range(10):
                    write_scan(source, stamp + index, 80 + index // 2)
                    if index == 0:
                        await_event("saved")  # Automatic detection of the new file.
                    else:
                        monitor.refresh()
                        self.assertEqual(await_event("refreshed"), "")
                monitor.refresh()
                self.assertEqual(await_event("refreshed"), "")
            finally:
                monitor.stop.set()
                monitor.thread.join(timeout=4)

            source.unlink()
            restarted = MarketStore(root / "data").scans()["Test Realm"]
            self.assertEqual([scan.stamp for scan in restarted], list(range(stamp, stamp + 10)))
            rows = market_rows({}, restarted)
            self.assertEqual(rows[2772].quote.price, 84)
            self.assertEqual([price for _, price in rows[2772].series], [80, 80, 81, 81, 82, 82, 83, 83, 84, 84])


if __name__ == "__main__":
    unittest.main()
