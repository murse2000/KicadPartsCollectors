from __future__ import annotations

import hashlib
import io
import os
import subprocess
import tempfile
import unittest
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from kicad_parts_collectors.updater import (
    ReleaseAsset, UpdateError, _release_asset, _verify_digest, download_progress_text, download_release_asset,
    fetch_latest_release, install_downloaded_update, is_newer_version,
)


class Response(io.BytesIO):
    def getheader(self, name):
        return None


class UpdaterTests(unittest.TestCase):
    def test_windows_stages_update_and_passes_path_literally(self):
        with tempfile.TemporaryDirectory() as temp_dir, \
             patch("kicad_parts_collectors.updater.sys.platform", "win32"), \
             patch.dict(os.environ, {"SystemRoot": temp_dir}), \
             patch("kicad_parts_collectors.updater.subprocess.CREATE_NO_WINDOW", 0, create=True), \
             patch("kicad_parts_collectors.updater.subprocess.Popen") as launch:
            source = Path(temp_dir) / "new.exe"
            source.write_bytes(b"new")
            target = Path(temp_dir) / "%PATH% 한글.exe"
            target.write_bytes(b"old")
            install_downloaded_update(source, target)
            env = launch.call_args.kwargs["env"]
            self.assertEqual(env["KPC_UPDATE_EXE"], str(target))
            self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            self.assertEqual(Path(env["KPC_UPDATE_FILE"]).parent, target.parent)
            self.assertEqual(Path(env["KPC_UPDATE_FILE"]).read_bytes(), b"new")
            self.assertEqual(target.read_bytes(), b"old")

    @patch("kicad_parts_collectors.updater.time.sleep")
    @patch("kicad_parts_collectors.updater.urllib.request.urlopen")
    def test_truncated_download_retries_and_reports_progress(self, urlopen, sleep):
        content = b"complete"
        asset = ReleaseAsset("app.exe", "https://example.com/app.exe",
                             "sha256:" + hashlib.sha256(content).hexdigest(), len(content))
        urlopen.side_effect = [Response(b"short"), Response(content)]
        progress = []
        with tempfile.TemporaryDirectory() as d, patch("kicad_parts_collectors.updater.tempfile.tempdir", d):
            result = download_release_asset(asset, lambda received, total: progress.append((received, total)))
            self.assertEqual(result.read_bytes(), content)
            self.assertEqual(list(result.parent.iterdir()), [result])
        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual(progress, [(0, len(content)), (0, len(content)), (len(content), len(content))])
        self.assertIn("50%", download_progress_text(1, 2))
        self.assertIn("1.0 MB", download_progress_text(1048576, 0))

    @patch("kicad_parts_collectors.updater.time.sleep")
    @patch("kicad_parts_collectors.updater.urllib.request.urlopen")
    def test_exhausted_retries_leave_no_partial_file(self, urlopen, sleep):
        urlopen.side_effect = IncompleteRead(b"short", 10)
        asset = ReleaseAsset("app.exe", "https://example.com/app.exe", "")
        with tempfile.TemporaryDirectory() as d, patch("kicad_parts_collectors.updater.tempfile.tempdir", d):
            with self.assertRaises(UpdateError):
                download_release_asset(asset)
            self.assertEqual(list(Path(d).iterdir()), [])
        self.assertEqual(urlopen.call_count, 3)

    @patch("kicad_parts_collectors.updater.time.sleep")
    @patch("kicad_parts_collectors.updater.urllib.request.urlopen")
    def test_permanent_http_error_is_not_retried(self, urlopen, sleep):
        urlopen.side_effect = HTTPError("https://example.com/app.exe", 404, "Not Found", {}, None)
        with self.assertRaises(UpdateError):
            fetch_latest_release()
        urlopen.assert_called_once()
        sleep.assert_not_called()

    @patch("kicad_parts_collectors.updater.subprocess.run")
    def test_macos_reports_open_failure(self, run):
        run.side_effect = subprocess.CalledProcessError(1, ["open"])
        with patch("kicad_parts_collectors.updater.sys.platform", "darwin"), self.assertRaises(UpdateError):
            install_downloaded_update(Path("update.zip"), Path("app"))

    def test_version_compare_uses_numeric_parts(self) -> None:
        self.assertTrue(is_newer_version("v1.2.0", "1.1.9"))
        self.assertTrue(is_newer_version("1.0.10", "1.0.2"))
        self.assertFalse(is_newer_version("1.0.0", "1.0.0"))

    def test_release_asset_prefers_named_windows_exe(self) -> None:
        asset = _release_asset(
            [
                {"name": "Other.exe", "browser_download_url": "https://example.com/other.exe"},
                {"name": "KiCadPartsCollector.exe", "browser_download_url": "https://example.com/app.exe", "digest": "sha256:abc"},
            ],
            platform="win32",
        )

        self.assertIsNotNone(asset)
        self.assertEqual("KiCadPartsCollector.exe", asset.name)
        self.assertEqual("https://example.com/app.exe", asset.url)

    def test_release_asset_prefers_named_macos_dmg(self) -> None:
        asset = _release_asset(
            [
                {"name": "KiCadPartsCollector.exe", "browser_download_url": "https://example.com/app.exe"},
                {"name": "KiCadPartsCollector.app.zip", "browser_download_url": "https://example.com/app.zip"},
                {"name": "KiCadPartsCollector.dmg", "browser_download_url": "https://example.com/app.dmg"},
            ],
            platform="darwin",
        )

        self.assertIsNotNone(asset)
        self.assertEqual("KiCadPartsCollector.dmg", asset.name)
        self.assertEqual("https://example.com/app.dmg", asset.url)

    def test_verify_digest_rejects_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "download.exe"
            path.write_bytes(b"content")
            digest = "sha256:" + hashlib.sha256(b"other").hexdigest()

            with self.assertRaises(UpdateError):
                _verify_digest(path, digest)


if __name__ == "__main__":
    unittest.main()
