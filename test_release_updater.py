from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from release_updater import CAMELAS, DUNGEON_MAP, Release, download_release, install_staged, select_release


def github_release(channel, tag):
    return {"tag_name": tag, "assets": [{
        "name": channel.asset,
        "browser_download_url": f"https://github.com/caioklein/{channel.repository}/releases/download/{tag}/{channel.asset}",
        "state": "uploaded",
        "size": 110_000_000,
        "digest": "sha256:" + "a" * 64,
    }]}


class ReleaseTests(unittest.TestCase):
    def test_each_app_selects_only_its_newer_stable_asset(self):
        for channel in (CAMELAS, DUNGEON_MAP):
            with self.subTest(channel=channel.repository):
                self.assertIsNone(select_release(channel, github_release(channel, "v" + channel.version)))
                release = github_release(channel, "v1.12.0")
                self.assertEqual(select_release(channel, release).tag, "v1.12.0")
                release["prerelease"] = True
                self.assertIsNone(select_release(channel, release))
        with self.assertRaisesRegex(ValueError, "missing"):
            select_release(CAMELAS, github_release(DUNGEON_MAP, "v1.12.0"))

    def test_download_checks_redirect_size_and_digest(self):
        class Response(BytesIO):
            def geturl(self):
                return "https://release-assets.githubusercontent.com/update.exe"

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            data = b"MZ example update"
            verified = sha256(data).hexdigest()
            with patch("release_updater.request", return_value=Response(data)):
                download_release(Release("v1.12.0", "https://github.com/", verified, len(data)), folder / "valid.exe")
            self.assertEqual((folder / "valid.exe").read_bytes(), data)
            with patch("release_updater.request", return_value=Response(data)):
                with self.assertRaisesRegex(ValueError, "checksum"):
                    download_release(Release("v1.12.0", "https://github.com/", "a" * 64, len(data)), folder / "invalid.exe")

    def test_replaces_executable_only_after_smoke_check_and_keeps_prices(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            stage = folder / ".companion-update-example"
            stage.mkdir()
            target = folder / "Companion App.exe"
            target.write_bytes(b"previous app")
            data_folder = folder / "data"
            data_folder.mkdir()
            scan = data_folder / "prices.scan"
            scan.write_bytes(b"price history")
            payload = stage / "payload.exe"
            payload.write_bytes(b"updated app")
            (stage / "update.json").write_text(json.dumps({
                "target": target.name, "size": payload.stat().st_size, "digest": sha256(payload.read_bytes()).hexdigest(),
            }), encoding="utf-8")
            check = Mock()
            check.__enter__ = Mock(return_value=check)
            check.__exit__ = Mock(return_value=False)
            check.wait.return_value = 1
            with patch("release_updater.launch", return_value=check):
                with self.assertRaisesRegex(ValueError, "launch check"):
                    install_staged(stage)
            self.assertEqual(target.read_bytes(), b"previous app")
            check.wait.return_value = 0
            with patch("release_updater.launch", return_value=check):
                install_staged(stage)
            self.assertEqual(target.read_bytes(), b"updated app")
            self.assertEqual((stage / "previous.exe").read_bytes(), b"previous app")
            self.assertEqual(scan.read_bytes(), b"price history")
