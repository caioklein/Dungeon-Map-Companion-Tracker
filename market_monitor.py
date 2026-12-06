"""Watch Auctionator's saved prices and archive each observed scan on disk."""

from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic

from market_data import archive_auctionator, auctionator_file, load_auctionator


class MarketMonitor:
    def __init__(self, store, addons_folder=None, legacy_file=None):
        self.store = store
        self.events = SimpleQueue()
        self.requests = SimpleQueue()
        self.stop = Event()
        self.thread = Thread(target=self.run, args=(addons_folder, legacy_file), name="Auctionator scan monitor", daemon=True)
        self.thread.start()

    def set_addons_folder(self, folder):
        self.requests.put(("folder", folder))

    def refresh(self):
        self.requests.put(("refresh", None))

    def run(self, addons_folder, legacy_file):
        history = self.store.scans()

        def publish_history():
            self.events.put(("scans", {realm: list(scans) for realm, scans in history.items()}))

        publish_history()
        source, last_signature, next_poll = None, None, 0
        while not self.stop.is_set():
            now = monotonic()
            manual = False
            try:
                request, folder = self.requests.get_nowait()
                manual = request == "refresh"
                if request == "folder":
                    addons_folder, legacy_file = folder, None
                    source, last_signature, next_poll = None, None, 0
                    self.events.put(("saved", (({}, 0), 0)))
            except Empty:
                pass

            if manual or now >= next_poll:
                error = ""
                next_poll = now + 2
                try:
                    path = auctionator_file(addons_folder, legacy_file)
                    if path != source:
                        source, last_signature = path, None
                    if source is not None:
                        stat = source.stat()
                        signature = (stat.st_size, stat.st_mtime_ns)
                        if manual or signature != last_signature:
                            markets, scan_at = load_auctionator(source)
                            current = source.stat()
                            if (current.st_size, current.st_mtime_ns) != signature:
                                raise OSError("WoW is still saving the file. The app will retry.")
                            if archive_auctionator(self.store, markets, scan_at, stat.st_mtime, history):
                                publish_history()
                            self.events.put(("saved", ((markets, scan_at), stat.st_mtime)))
                            last_signature = signature
                except (OSError, ValueError, TypeError, RecursionError) as failure:
                    error = f"Could not archive Auctionator data. {failure}"
                    next_poll = now + 5

                if manual:
                    if not error and source is None:
                        error = "Run an Auctionator scan and reload WoW to write it to disk, or choose the WoW AddOns folder."
                    self.events.put(("refreshed", error))
                elif error:
                    self.events.put(("error", error))
            self.stop.wait(.20)
