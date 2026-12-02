import json
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import URLError

from kicad_parts_collectors.parts_search import PAGE_SIZE, _search_group, search_parts


class PartsSearchTests(unittest.TestCase):
    @patch("kicad_parts_collectors.parts_search.urllib.request.urlopen")
    def test_keyword_page_and_zero_stock(self, urlopen):
        data = {"code": 200, "data": {"componentPageInfo": {
            "total": 21, "list": [{"componentCode": "C1", "stockCount": 0}]}}}
        response = MagicMock()
        response.read.return_value = json.dumps(data).encode()
        urlopen.return_value.__enter__.return_value = response
        result = _search_group("MOSFET", 2, "expand")
        self.assertEqual(result["results"][0]["stockCount"], 0)
        body = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(body, {"keyword": "MOSFET", "currentPage": 2, "pageSize": 20, "componentLibraryType": "expand"})

    @patch("kicad_parts_collectors.parts_search._search_group")
    def test_basic_first_across_pages_without_missing_or_duplicate_parts(self, search):
        for basic_count, extended_count in ((4, 39), (25, 40), (40, 0), (0, 23), (0, 0)):
            groups = {"base": list(range(basic_count)),
                      "expand": list(range(basic_count, basic_count + extended_count))}

            def fetch(keyword, page, group):
                results = groups[group][(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
                return {"results": results, "total": len(groups[group]) if results else 0}

            search.side_effect = fetch
            expected = groups["base"] + groups["expand"]
            for i in range(len(expected) // PAGE_SIZE + 2):
                self.assertEqual(search_parts("100nF", i + 1), {
                    "results": expected[i * PAGE_SIZE:(i + 1) * PAGE_SIZE], "total": len(expected)})

    @patch("kicad_parts_collectors.parts_search.urllib.request.urlopen")
    def test_empty_search_accepts_null_list(self, urlopen):
        urlopen.return_value.__enter__.return_value.read.return_value = (
            b'{"code":200,"data":{"componentPageInfo":{"total":0,"list":null}}}')
        self.assertEqual(search_parts("no-match"), {"results": [], "total": 0})

    @patch("kicad_parts_collectors.parts_search.urllib.request.urlopen")
    def test_network_failure_is_not_empty_result(self, urlopen):
        urlopen.side_effect = URLError("offline")
        with self.assertRaises(URLError):
            search_parts("MOSFET")

    @patch("kicad_parts_collectors.parts_search.urllib.request.urlopen")
    def test_server_error_is_not_empty_result(self, urlopen):
        urlopen.return_value.__enter__.return_value.read.return_value = b'{"success":false}'
        with self.assertRaises(ValueError):
            search_parts("MOSFET")
