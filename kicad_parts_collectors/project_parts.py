from __future__ import annotations

import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .collector import CollectorError
from .preview import _run, find_kicad_cli


def scan_project(project: Path) -> list[tuple[str, str, str, str, str, str, str]]:
    project = Path(project)
    schematic = project.with_suffix(".kicad_sch") if project.suffix.lower() == ".kicad_pro" else project
    if schematic.suffix.lower() != ".kicad_sch" or not schematic.is_file():
        raise CollectorError(f"프로젝트의 회로도 파일을 찾을 수 없습니다: {schematic}")
    with tempfile.TemporaryDirectory(prefix="kicad-project-parts-") as temp:
        output = Path(temp) / "parts.xml"
        _run(find_kicad_cli(), "sch", "export", "netlist", "--format", "kicadxml", "--output", str(output), str(schematic))
        try:
            root = ET.parse(output).getroot()
        except (OSError, ET.ParseError) as exc:
            raise CollectorError(f"프로젝트 부품 목록을 읽을 수 없습니다: {exc}") from exc
    rows = []
    for comp in root.findall("./components/comp"):
        fields = {field.get("name", "").casefold().replace("_", " ").strip(): (field.text or "").strip()
                  for field in comp.findall("./fields/field")}
        def value(*names):
            return next((fields[name] for name in names if fields.get(name)), "")
        ref = comp.get("ref", "")
        part = (comp.findtext("value") or "").strip()
        footprint = (comp.findtext("footprint") or "").strip()
        lcsc = value("lcsc", "lcsc part", "lcsc part number", "lcsc number")
        manufacturer = value("manufacturer", "manufacturer name", "mfr")
        datasheet = (comp.findtext("datasheet") or "").strip() or value("datasheet", "data sheet")
        missing = ", ".join(name for name, item in (("LCSC", lcsc), ("제조사", manufacturer), ("데이터시트", datasheet)) if not item or item == "~")
        rows.append((ref, part, footprint, lcsc, manufacturer, datasheet, missing or "정상"))
    return rows
