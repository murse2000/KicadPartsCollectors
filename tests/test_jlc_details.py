import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kicad_parts_collectors.jlc_details import component_detail, datasheet_url


class ComponentDetailTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        keys = root / "assets" / "jlc_api_key"
        keys.mkdir(parents=True)
        (keys / "app_id.txt").write_text("example", encoding="utf-8")
        (keys / "SecretKey.csv").write_text("AccessKey,example\nSecretKey,test\n", encoding="utf-8")
        self.enterContext(patch("kicad_parts_collectors.jlc_details.app_base_directory", return_value=root))

    @patch("urllib.request.urlopen")
    def test_exact_match_and_non_forwarded_auth(self, send):
        send.return_value = io.BytesIO(b'{"success":true,"code":200,"data":[{"componentCode":"C2"},{"componentCode":"C1","stockCount":0}]}')
        self.assertEqual(component_detail("C1")["stockCount"], 0)
        request = send.call_args.args[0]
        self.assertIn("Authorization", request.unredirected_hdrs)
        self.assertNotIn("Authorization", request.headers)

    @patch("urllib.request.urlopen")
    def test_unknown_part_is_not_zero_stock(self, send):
        send.return_value = io.BytesIO(b'{"success":true,"code":200,"data":[]}')
        with self.assertRaisesRegex(ValueError, "C1"):
            component_detail("C1")

    def test_datasheet_requires_https(self):
        self.assertEqual(datasheet_url({"datasheetUrl": "file:///secret"}), "")
