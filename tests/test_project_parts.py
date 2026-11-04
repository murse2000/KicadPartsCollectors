import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kicad_parts_collectors.collector import CollectorError
from kicad_parts_collectors.project_parts import scan_project


class ProjectPartsTests(unittest.TestCase):
    def test_project_extracts_fields_and_reports_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "board.kicad_sch").write_text("schematic")
            def export(cli, *args):
                Path(args[args.index("--output") + 1]).write_text(
                    '<export><components><comp ref="U1"><value>Part</value><footprint>lib:part</footprint>'
                    '<datasheet>https://example.com</datasheet><fields><field name="LCSC Part Number">C123</field>'
                    '<field name="Manufacturer_Name">Maker</field></fields></comp>'
                    '<comp ref="R1"><value>10k</value></comp></components></export>', encoding="utf-8")
            with patch("kicad_parts_collectors.project_parts.find_kicad_cli", return_value=Path("kicad-cli")), \
                 patch("kicad_parts_collectors.project_parts._run", side_effect=export):
                rows = scan_project(root / "board.kicad_pro")
            self.assertEqual(("U1", "Part", "lib:part", "C123", "Maker", "https://example.com", "정상"), rows[0])
            self.assertEqual("LCSC, 제조사, 데이터시트", rows[1][-1])

    def test_missing_schematic_is_reported(self):
        with self.assertRaisesRegex(CollectorError, "회로도"):
            scan_project(Path("missing.kicad_pro"))
