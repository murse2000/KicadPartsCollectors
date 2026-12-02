from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from kicad_parts_collectors.app import KicadPartsCollectorApp, dropped_zip_paths, ordered_property_names
from kicad_parts_collectors.collector import LibraryEntry


class AppTests(unittest.TestCase):
    def test_library_filter_matches_footprints_and_keeps_visible_selection(self) -> None:
        entry = LibraryEntry("Chip", "IC", "parts:SOIC", "", "", {}, True, "", False)
        other = LibraryEntry("Resistor", "10k", "parts:R0402", "", "", {}, True, "", True)
        table = Mock()
        table.get_children.return_value = ()
        table.selection.return_value = ("Chip",)
        table.exists.side_effect = lambda name: name == "Chip"
        app = SimpleNamespace(library_filter=Mock(), library_entries={"Chip": entry, "Resistor": other},
                              library_table=table, library_status=Mock(), _schedule_library_column_fit=Mock())
        app.library_filter.get.return_value = "soic"

        KicadPartsCollectorApp._filter_library_view(app)

        self.assertEqual(1, table.insert.call_count)
        self.assertEqual("Chip", table.insert.call_args.kwargs["iid"])
        table.selection_add.assert_called_once_with("Chip")
        app.library_status.set.assert_called_once_with("1/2개 / 문제 1개")

    def test_dropped_zip_paths_filters_zip_files(self) -> None:
        paths = dropped_zip_paths(("C:/parts/LIB_53261-0271.zip", "C:/parts/readme.txt"))

        self.assertEqual(["C:/parts/LIB_53261-0271.zip"], paths)

    def test_ordered_property_names_places_common_fields_first(self) -> None:
        properties = {
            "Manufacturer_Name": "Analog Devices",
            "Value": "ADM3055",
            "MPN": "ADM3055EBRIZ-RL",
            "Datasheet": "https://example.com/ds.pdf",
            "LCSC Part": "C658105",
            "LCSC": "C658105",
            "Footprint": "hrobotics:ADM3055",
        }

        self.assertEqual(
            ["Value", "Footprint", "Datasheet", "MPN", "LCSC", "LCSC Part", "Manufacturer_Name"],
            ordered_property_names(properties),
        )


if __name__ == "__main__":
    unittest.main()
