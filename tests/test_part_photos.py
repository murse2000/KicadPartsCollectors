import io
import json
import unittest
from unittest.mock import patch

from PIL import Image

from kicad_parts_collectors.part_photos import part_thumbnail


class PartPhotoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = io.BytesIO()
        Image.new("RGB", (80, 40)).save(out, "JPEG")
        cls.jpeg = out.getvalue()

    @patch("kicad_parts_collectors.part_photos._read")
    def test_jlc_photo_needs_no_fallback(self, read):
        read.return_value = self.jpeg
        image = part_thumbnail({"minImageAccessIdUrl": "https://jlcpcb.com/part.jpg", "componentCode": "C1"})
        self.assertEqual(image.size, (32, 16))
        self.assertEqual(read.call_count, 1)

    @patch("kicad_parts_collectors.part_photos._read")
    def test_broken_jlc_photo_uses_lcsc_product_photo(self, read):
        url = "https://assets.lcsc.com/photo.jpg"
        read.side_effect = [b"not an image", json.dumps({"result": {
            "productCode": "C1", "productImages": [url]}}).encode(), self.jpeg]
        self.assertIsNotNone(part_thumbnail({"componentCode": "C1", "minImage": "https://jlcpcb.com/1.jpg"}))
        self.assertEqual(read.call_args_list[-1].args[0], url)

    @patch("kicad_parts_collectors.part_photos._read")
    def test_wrong_or_missing_lcsc_image_is_not_used(self, read):
        for info in ({"productCode": "C2", "productImages": ["https://assets.lcsc.com/other.jpg"]},
                     {"productCode": "C1", "productImages": []}):
            read.reset_mock()
            read.return_value = json.dumps({"result": info}).encode()
            self.assertIsNone(part_thumbnail({"componentCode": "C1"}))
            self.assertEqual(read.call_count, 1)
