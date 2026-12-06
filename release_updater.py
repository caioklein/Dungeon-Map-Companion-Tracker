"""Check GitHub for a verified replacement for this standalone Windows app."""

import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
from time import monotonic, sleep
from tkinter import ttk
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


OWNER = "caioklein"
STAGE_PREFIX = ".companion-update-"
MIN_SIZE = 1024 * 1024
MAX_SIZE = 512 * 1024 * 1024


@dataclass(frozen=True)
class Channel:
    repository: str
    version: str
    asset: str


DUNGEON_MAP = Channel("Dungeon-Map-Companion-Tracker", "1.0.0", "Dungeon-Map-Companion-Tracker-windows-x64.exe")
CAMELAS = Channel("Camelas-WoW-Companion", "1.1.0", "Camelas-WoW-Companion-windows-x64.exe")


@dataclass(frozen=True)
class Release:
    tag: str
    url: str
    digest: str
    size: int


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r"v?[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}", value):
        raise ValueError("GitHub returned an invalid release version.")
    return tuple(map(int, value.removeprefix("v").split(".")))


def select_release(channel, data):
    if data.get("draft") or data.get("prerelease"):
        return None
    tag = data.get("tag_name")
    if version_tuple(tag) <= version_tuple(channel.version):
        return None
    matches = [item for item in data.get("assets", ()) if item.get("name") == channel.asset]
    if len(matches) != 1:
        raise ValueError("The new release is missing its Windows update file.")
    item = matches[0]
    expected = f"https://github.com/{OWNER}/{channel.repository}/releases/download/{tag}/{channel.asset}"
    size, digest = item.get("size"), item.get("digest")
    if (item.get("state") != "uploaded" or item.get("browser_download_url") != expected
            or type(size) is not int or not MIN_SIZE <= size <= MAX_SIZE
            or not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
        raise ValueError("GitHub could not verify the Windows update file.")
    return Release(tag, expected, digest[7:], size)


def request(url):
    return urlopen(Request(url, headers={"User-Agent": "WoW-Companion-Updater", "Accept": "application/vnd.github+json"}), timeout=15)


def latest_release(channel):
    with request(f"https://api.github.com/repos/{OWNER}/{channel.repository}/releases/latest") as response:
        data = json.loads(response.read(1024 * 1024))
    return select_release(channel, data)


def download_release(release, destination):
    digest = hashlib.sha256()
    size = 0
    with request(release.url) as response, destination.open("xb") as output:
        endpoint = urlsplit(response.geturl())
        if endpoint.scheme != "https" or endpoint.hostname not in {
            "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"
        }:
            raise ValueError("GitHub returned an unexpected download location.")
        for chunk in iter(lambda: response.read(256 * 1024), b""):
            size += len(chunk)
            if size > release.size:
                raise ValueError("The update download exceeds the published size.")
            digest.update(chunk)
            output.write(chunk)
    if size != release.size or digest.hexdigest() != release.digest:
        raise ValueError("The update download did not match GitHub's checksum.")


def clean_stage(stage):
    for name in ("payload.exe", "helper.exe", "previous.exe", "update.json"):
        try:
            (stage / name).unlink(missing_ok=True)
        except OSError:
            pass
    try:
        stage.rmdir()
    except OSError:
        pass


def stage_release(executable, release):
    stage = Path(tempfile.mkdtemp(dir=executable.parent, prefix=STAGE_PREFIX))
    try:
        download_release(release, stage / "payload.exe")
        shutil.copy2(executable, stage / "helper.exe")
        (stage / "update.json").write_text(json.dumps({
            "target": executable.name, "size": release.size, "digest": release.digest,
        }), encoding="utf-8")
        return stage
    except Exception:
        clean_stage(stage)
        raise


def launch(executable, *args, **kwargs):
    env = kwargs.pop("env", os.environ.copy())
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return subprocess.Popen([str(executable), *args], cwd=executable.parent, env=env, **kwargs)


def install_staged(stage):
    manifest = json.loads((stage / "update.json").read_text(encoding="utf-8"))
    name = manifest["target"]
    if Path(name).name != name or not name.lower().endswith(".exe"):
        raise ValueError("Invalid update destination.")
    target, payload, backup = stage.parent / name, stage / "payload.exe", stage / "previous.exe"
    with payload.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(256 * 1024), b""):
            digest.update(chunk)
    if payload.stat().st_size != manifest["size"] or digest.hexdigest() != manifest["digest"]:
        raise ValueError("The staged update failed verification.")
    with launch(payload, "--smoke-test") as check:
        try:
            if check.wait(timeout=45):
                raise ValueError("The updated app did not pass its launch check.")
        except subprocess.TimeoutExpired:
            check.kill()
            raise ValueError("The updated app did not finish its launch check.")
    shutil.copy2(target, backup)
    # The one-file launcher can retain a handle briefly after the window closes.
    deadline = monotonic() + 15
    while True:
        try:
            os.replace(payload, target)
            break
        except PermissionError:
            if monotonic() >= deadline:
                raise
            sleep(.25)
    try:
        env = os.environ.copy()
        env["WOW_COMPANION_FINISHED_UPDATE"] = stage.name
        launch(target, env=env)
    except OSError:
        os.replace(backup, target)
        launch(target)
        raise


def apply_update_request():
    if not getattr(sys, "frozen", False) or sys.argv[1:] != ["--apply-companion-update"]:
        return False
    executable = Path(sys.executable).resolve()
    stage = executable.parent
    if executable.name != "helper.exe" or not stage.name.startswith(STAGE_PREFIX):
        return False
    try:
        install_staged(stage)
    except (OSError, ValueError, KeyError, TypeError) as error:
        ctypes.windll.user32.MessageBoxW(None, f"Could not install the update.\n\n{error}", "Companion update", 0x10)
        if not (stage / "previous.exe").exists():
            clean_stage(stage)
    return True


class UpdatePanel:
    def __init__(self, parent, channel, close_app, *, smoke, busy=lambda: False):
        self.parent, self.channel, self.close_app, self.busy = parent, channel, close_app, busy
        self.results, self.stage = SimpleQueue(), None
        self.executable = Path(sys.executable).resolve()
        bar = ttk.Frame(parent, padding=(22, 0, 22, 8))
        bar.pack(side="bottom", fill="x")
        self.label = ttk.Label(bar, text=f"v{channel.version}")
        self.label.pack(side="left")
        self.button = ttk.Button(bar, text="Check for updates", command=self.check)
        self.button.pack(side="right")
        if smoke or not getattr(sys, "frozen", False):
            self.button.state(["disabled"])
        else:
            finished = os.environ.pop("WOW_COMPANION_FINISHED_UPDATE", "")
            if re.fullmatch(r"\.companion-update-[a-z0-9_]+", finished):
                stage = self.executable.parent / finished
                parent.after(1500, lambda: clean_stage(stage))
            parent.after(800, self.check, False)

    def check(self, manual=True):
        if self.button.instate(["disabled"]):
            return
        self.button.state(["disabled"])
        self.label.configure(text=f"v{self.channel.version}  ·  Checking for updates…")
        Thread(target=self.fetch, args=(manual,), daemon=True).start()
        self.parent.after(200, self.poll)

    def fetch(self, manual):
        try:
            release = latest_release(self.channel)
            if release is None:
                self.results.put(("You're up to date.", None))
                return
            self.results.put((f"Downloading {release.tag}…", None))
            stage = stage_release(self.executable, release)
            self.results.put(("Ready", stage))
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.results.put((f"Update check failed. {error}" if manual else "Couldn't check for updates.", None))

    def poll(self):
        try:
            message, stage = self.results.get_nowait()
        except Empty:
            self.parent.after(200, self.poll)
            return
        self.label.configure(text=f"v{self.channel.version}  ·  {message}")
        if stage:
            self.stage = stage
            self.install_when_idle()
        elif message.startswith("Downloading "):
            self.parent.after(200, self.poll)
        else:
            self.button.state(["!disabled"])

    def install_when_idle(self):
        if self.busy():
            self.label.configure(text="Update ready. The app will restart after Fishing Mode stops.")
            self.parent.after(500, self.install_when_idle)
            return
        try:
            launch(self.stage / "helper.exe", "--apply-companion-update")
        except OSError as error:
            self.label.configure(text=f"Couldn't install the update. {error}")
            clean_stage(self.stage)
            self.button.state(["!disabled"])
            return
        self.close_app()
