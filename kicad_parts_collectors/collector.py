from __future__ import annotations

import shutil
import sys
import tempfile
import zipfile
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable


@dataclass(frozen=True)
class InstallItem:
    source: str
    destination: Path
    kind: str


@dataclass(frozen=True)
class LibraryEntry:
    symbol: str
    value: str
    footprint: str
    datasheet: str
    description: str
    properties: dict[str, str]
    footprint_ok: bool
    model: str
    model_ok: bool


@dataclass(frozen=True)
class RemovalResult:
    symbols: int
    footprints: int
    models: int


@dataclass(frozen=True)
class LcscUpdateResult:
    added: int
    filled: int


@dataclass(frozen=True)
class LcscUpdateProgress:
    current: int
    total: int
    symbol: str
    added: int
    filled: int


@dataclass(frozen=True)
class BatchInstallResult:
    zip_path: Path
    ok: bool
    message: str
    items: int


@dataclass(frozen=True)
class WatchFolders:
    incoming: Path
    processed: Path


@dataclass(frozen=True)
class _PropertyEntry:
    name: str
    value: str
    start: int
    end: int
    value_start: int
    value_end: int


class CollectorError(Exception):
    pass


DEFAULT_SYMBOL_LIBRARY_NAME = "KiCadPartsCollector.kicad_sym"
DEFAULT_FOOTPRINT_LIBRARY_NAME = "KiCadPartsCollector.pretty"


def _write_text_lf(path: Path, text: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as file:
        file.write(text)


COMMON_PROPERTY_ORDER = (
    "Reference",
    "Value",
    "Footprint",
    "Datasheet",
    "Description",
    "Manufacturer",
    "MPN",
    "LCSC",
    "Mouser Part Number",
    "Mouser URL",
    "Package",
    "Height",
    "Source",
    "Source URL",
)

_PROPERTY_ALIASES = {
    "Datasheet": ("DataSheet", "Data Sheet", "DATASHEET"),
    "Description": ("Description_1", "ki_description"),
    "Manufacturer": ("Manufacturer_Name", "MANUFACTURER", "MF"),
    "MPN": (
        "Mpn",
        "Manufacturer Part Number",
        "Manufacturer_Part_Number",
        "ManufacturerPartNumber",
        "Part Number",
        "PartNumber",
        "MP",
    ),
    "LCSC": ("LCSC Part",),
    "Mouser URL": ("Mouser Price/Stock",),
    "Height": ("MAXIMUM_PACKAGE_HEIGHT",),
    "Source URL": ("SnapEDA_Link", "Check_prices", "Purchase-URL"),
}


def build_install_plan(zip_path: Path, library_root: Path) -> list[InstallItem]:
    zip_path = Path(zip_path)
    library_root = Path(library_root)
    items: list[InstallItem] = []
    destinations: set[Path] = set()

    with zipfile.ZipFile(zip_path) as archive:
        package_name = _package_name_for(archive, zip_path)
        part_name = _part_name_for(archive, package_name)
        symbol_library = _symbol_library_for(library_root)
        footprint_library = _footprint_library_for(library_root)
        for info in archive.infolist():
            if info.is_dir():
                continue

            source = _safe_zip_path(info.filename)
            if _is_zip_metadata(source):
                continue
            destination, kind = _destination_for(source, library_root, package_name, part_name, symbol_library, footprint_library)
            if destination is None:
                continue

            if kind != "symbol" and destination in destinations:
                raise CollectorError(f"ZIP 내부 대상 경로가 중복됩니다: {destination}")
            if kind != "symbol" and destination.exists():
                raise CollectorError(f"이미 파일이 존재합니다: {destination}")
            if kind == "symbol":
                _ensure_new_symbols(archive.read(info.filename), destination)

            destinations.add(destination)
            items.append(InstallItem(info.filename, destination, kind))

    if not items:
        raise CollectorError("추가할 KiCad 파일을 찾지 못했습니다.")

    return items


def install_zip(zip_path: Path, library_root: Path, fill_lcsc: bool = False) -> list[InstallItem]:
    items = build_install_plan(zip_path, library_root)

    with zipfile.ZipFile(zip_path) as archive:
        footprint_library = _footprint_library_for(Path(library_root))
        part_name = _part_name_for(archive, _package_name_for(archive, Path(zip_path)))
        footprint_references = _footprint_references_for(archive, footprint_library, part_name)
        model_references = _model_references_for(archive, footprint_library, Path(library_root) / "3dmodels", part_name)
        for item in items:
            if item.kind == "symbol":
                _merge_symbol_file(archive.read(item.source), item.destination, footprint_references, fill_lcsc)
                continue

            if item.kind == "footprint":
                _write_footprint_file(archive.read(item.source), item.destination, item.destination.stem, model_references)
                continue

            item.destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item.source) as source_file:
                with item.destination.open("wb") as destination_file:
                    shutil.copyfileobj(source_file, destination_file)

    return items


def install_package_directory(package_directory: Path, library_root: Path) -> list[InstallItem]:
    package_directory = Path(package_directory)
    if not package_directory.exists() or not package_directory.is_dir():
        raise CollectorError("KiCad 파일이 들어있는 폴더를 선택하세요.")

    with tempfile.TemporaryDirectory(prefix="kicad-parts-collector-") as temp_dir:
        zip_path = Path(temp_dir) / f"{package_directory.name}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(package_directory.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(package_directory.parent).as_posix())

        return install_zip(zip_path, library_root)


def import_easyeda_component(lcsc_id: str, library_root: Path) -> list[InstallItem]:
    lcsc_id = lcsc_id.strip()
    if not lcsc_id or not lcsc_id.startswith("C"):
        raise CollectorError("EasyEDA 가져오기는 C로 시작하는 LCSC ID가 필요합니다. 예: C2040")

    try:
        from easyeda2kicad.easyeda.easyeda_api import EasyedaApi
        from easyeda2kicad.easyeda.easyeda_importer import (
            Easyeda3dModelImporter,
            EasyedaFootprintImporter,
            EasyedaSymbolImporter,
        )
        from easyeda2kicad.kicad.export_kicad_3d_model import Exporter3dModelKicad
        from easyeda2kicad.kicad.export_kicad_footprint import ExporterFootprintKicad
        from easyeda2kicad.kicad.export_kicad_symbol import ExporterSymbolKicad
    except ImportError as exc:
        raise CollectorError("EasyEDA 가져오기 모듈을 찾지 못했습니다. requirements를 다시 설치하세요.") from exc

    library_root = Path(library_root)
    symbol_library = _symbol_library_for(library_root)
    footprint_library = _footprint_library_for(library_root)
    model_directory = library_root / "3dmodels"

    api = EasyedaApi(use_cache=False)
    cad_data = api.get_cad_data_of_component(lcsc_id=lcsc_id)
    if not cad_data:
        raise CollectorError(f"EasyEDA에서 부품 데이터를 찾지 못했습니다: {lcsc_id}")

    easyeda_symbol = EasyedaSymbolImporter(easyeda_cp_cad_data=cad_data).get_symbol()
    easyeda_footprint = EasyedaFootprintImporter(easyeda_cp_cad_data=cad_data).get_footprint()
    symbol_name = easyeda_symbol.info.name
    easyeda_symbol.info.package = symbol_name
    easyeda_footprint.info.name = symbol_name
    if easyeda_footprint.model_3d:
        easyeda_footprint.model_3d.name = symbol_name
    footprint_path = footprint_library / f"{symbol_name}.kicad_mod"
    footprint_exists = footprint_path.exists()

    symbol_exporter = ExporterSymbolKicad(
        symbol=easyeda_symbol,
        lib_path=str(symbol_library),
        custom_fields={"LCSC": lcsc_id},
    )
    symbol_exporter.save_to_lib(
        lib_path=str(symbol_library),
        footprint_lib_name=footprint_library.stem,
        overwrite=False,
    )
    _normalize_symbol_library_file(symbol_library, {easyeda_symbol.info.name})

    model_items: list[InstallItem] = []
    model_exporter = Exporter3dModelKicad(
        model_3d=Easyeda3dModelImporter(
            easyeda_cp_cad_data=cad_data,
            download_raw_3d_model=True,
            api=api,
        ).output,
    )
    if model_exporter.output:
        model_exporter.output.name = symbol_name
    if model_exporter.output and model_exporter.export(output_dir=str(model_directory), overwrite=False):
        model_items.append(InstallItem(lcsc_id, model_directory / f"{symbol_name}.wrl", "3d_model"))
        if model_exporter.output_step:
            model_items.append(InstallItem(lcsc_id, model_directory / f"{symbol_name}.step", "3d_model"))

    if not footprint_exists:
        ExporterFootprintKicad(footprint=easyeda_footprint).export(
            footprint_full_path=str(footprint_path),
            model_3d_path=model_directory.as_posix(),
        )

    return [
        InstallItem(lcsc_id, symbol_library, "symbol"),
        InstallItem(lcsc_id, footprint_path, "footprint"),
        *model_items,
    ]


def import_easyeda_query(query: str, library_root: Path) -> list[InstallItem]:
    lcsc_id = resolve_easyeda_lcsc_id(query)
    return import_easyeda_component(lcsc_id, library_root)


def resolve_easyeda_lcsc_id(query: str) -> str:
    query = query.strip()
    if not query:
        raise CollectorError("가져올 마우저/제조사 부품번호 또는 LCSC ID를 입력하세요.")
    if re.fullmatch(r"C\d+", query, re.IGNORECASE):
        return query.upper()

    try:
        from easyeda2kicad.easyeda.easyeda_api import EasyedaApi
    except ImportError as exc:
        raise CollectorError("EasyEDA 검색 모듈을 찾지 못했습니다. requirements를 다시 설치하세요.") from exc

    api = EasyedaApi(use_cache=False)
    all_results: list[dict[str, Any]] = []
    for candidate in _part_number_candidates(query):
        search_result = api.search_jlcpcb_components(candidate, page_size=20)
        results = search_result.get("results") or []
        if results:
            match = _best_lcsc_match(candidate, results)
            if match:
                return match
            all_results.extend(results)

    fallback = _best_lcsc_match(query, all_results)
    if fallback:
        return fallback

    raise CollectorError(
        f"EasyEDA/JLCPCB에서 부품번호를 찾지 못했습니다: {query}\n"
        "마우저 자체 품번이면 제조사 부품번호(MPN) 또는 LCSC ID(C로 시작)를 입력해 보세요."
    )


def resolve_easyeda_lcsc_id_exact(query: str) -> str | None:
    query = query.strip()
    if not query:
        return None
    if re.fullmatch(r"C\d+", query, re.IGNORECASE):
        return query.upper()

    try:
        from easyeda2kicad.easyeda.easyeda_api import EasyedaApi
    except ImportError as exc:
        raise CollectorError("EasyEDA 검색 모듈을 찾지 못했습니다. requirements를 다시 설치하세요.") from exc

    api = EasyedaApi(use_cache=False)
    for candidate in _part_number_candidates(query):
        search_result = api.search_jlcpcb_components(candidate, page_size=20)
        match = _exact_lcsc_match(candidate, search_result.get("results") or [])
        if match:
            return match
    return None


def install_zip_directory(zip_directory: Path, library_root: Path, fill_lcsc: bool = False) -> list[BatchInstallResult]:
    zip_directory = Path(zip_directory)
    if not zip_directory.exists() or not zip_directory.is_dir():
        raise CollectorError("ZIP 파일이 들어있는 폴더를 선택하세요.")

    zip_paths = sorted(zip_directory.glob("*.zip"))
    if not zip_paths:
        raise CollectorError("선택한 폴더에서 ZIP 파일을 찾지 못했습니다.")

    results: list[BatchInstallResult] = []
    for zip_path in zip_paths:
        try:
            items = install_zip(zip_path, library_root, fill_lcsc)
            results.append(BatchInstallResult(zip_path, True, "추가 완료", len(items)))
        except Exception as exc:
            results.append(BatchInstallResult(zip_path, False, str(exc), 0))

    return results


def app_base_directory() -> Path:
    if getattr(sys, "frozen", False):
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "KiCadPartsCollector"

        return Path(sys.executable).parent

    return Path(__file__).resolve().parents[1]


def ensure_watch_folders(base_directory: Path | None = None) -> WatchFolders:
    base = Path(base_directory) if base_directory is not None else app_base_directory()
    incoming = base / "incoming_zips"
    processed = base / "processed_zips"
    incoming.mkdir(parents=True, exist_ok=True)
    processed.mkdir(parents=True, exist_ok=True)
    return WatchFolders(incoming, processed)


def process_watch_folder(library_root: Path, folders: WatchFolders) -> list[BatchInstallResult]:
    results: list[BatchInstallResult] = []
    for package_path in _watch_candidates(folders.incoming):
        if package_path.is_file() and package_path.suffix.lower() == ".zip" and not _is_stable_file(package_path):
            continue
        if package_path.is_dir() and not _is_stable_directory(package_path):
            continue

        try:
            if _is_easyeda_id_file(package_path):
                items = _import_easyeda_id_file(package_path, library_root)
            elif package_path.is_dir():
                items = install_package_directory(package_path, library_root)
            else:
                items = install_zip(package_path, library_root)
            results.append(BatchInstallResult(package_path, True, "자동 추가 완료", len(items)))
            _move_to_processed(package_path, folders.processed, False)
        except Exception as exc:
            results.append(BatchInstallResult(package_path, False, str(exc), 0))
            _move_to_processed(package_path, folders.processed, True)

    return results


def summarize_items(items: list[InstallItem]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    return counts


def scan_library(library_root: Path) -> list[LibraryEntry]:
    library_root = Path(library_root)
    symbol_library = _symbol_library_for(library_root)
    footprint_library = _footprint_library_for(library_root)
    nickname = footprint_library.stem
    entries: list[LibraryEntry] = []
    symbol_text = symbol_library.read_text(encoding="utf-8-sig")

    for block in _symbol_blocks(symbol_text):
        symbol_name = _symbol_name(block)
        if symbol_name is None:
            continue

        properties = _property_values(block)
        value = properties.get("Value") or symbol_name
        footprint = properties.get("Footprint") or ""
        datasheet = properties.get("Datasheet") or ""
        description = properties.get("Description") or ""
        footprint_path = _footprint_path_for_reference(footprint, footprint_library, nickname)
        footprint_ok = footprint_path is not None and footprint_path.exists()
        model = ""
        model_ok = False

        if footprint_ok and footprint_path is not None:
            footprint_text = footprint_path.read_text(encoding="utf-8-sig")
            model_values = _model_values(footprint_text)
            if model_values:
                model = model_values[0]
                model_ok = _model_exists(model, footprint_library)

        entries.append(LibraryEntry(symbol_name, value, footprint, datasheet, description, properties, footprint_ok, model, model_ok))

    return entries


def add_missing_lcsc_properties(library_root: Path) -> int:
    library_root = Path(library_root)
    symbol_library = _symbol_library_for(library_root)
    text = symbol_library.read_text(encoding="utf-8-sig")
    updated_text, count = _ensure_symbol_property(text, "LCSC", "")
    if count:
        _write_text_lf(symbol_library, updated_text)
    return count


def fill_missing_lcsc_properties(
    library_root: Path,
    progress_callback: Callable[[LcscUpdateProgress], None] | None = None,
) -> LcscUpdateResult:
    library_root = Path(library_root)
    symbol_library = _symbol_library_for(library_root)
    text = symbol_library.read_text(encoding="utf-8-sig")
    updated_text, result = _fill_lcsc_properties(text, progress_callback)
    if result.added or result.filled:
        _write_text_lf(symbol_library, updated_text)
    return result


def normalize_library_properties(library_root: Path) -> int:
    library_root = Path(library_root)
    symbol_library = _symbol_library_for(library_root)
    text = symbol_library.read_text(encoding="utf-8-sig")
    updated_text = text
    changed = 0

    for block in _symbol_blocks(text):
        updated_block = _normalize_symbol_block_properties(block)
        if updated_block == block:
            continue
        updated_text = updated_text.replace(block, updated_block, 1)
        changed += 1

    if changed:
        symbol_library.write_text(updated_text, encoding="utf-8", newline="\n")

    return changed


def update_library_entry(
    library_root: Path,
    symbol: str,
    properties: dict[str, str],
    model: str,
) -> LibraryEntry:
    library_root = Path(library_root)
    symbol_library = _symbol_library_for(library_root)
    footprint_library = _footprint_library_for(library_root)
    nickname = footprint_library.stem
    text = symbol_library.read_text(encoding="utf-8-sig")

    for block in _symbol_blocks(text):
        if _symbol_name(block) != symbol:
            continue

        updated_block = block
        for name, property_value in properties.items():
            updated_block = _upsert_property_value(updated_block, name, property_value)

        for name in set(_property_values(updated_block)) - set(properties):
            updated_block = _remove_property(updated_block, name)

        text = text.replace(block, updated_block, 1)
        _write_text_lf(symbol_library, text)

        footprint = properties.get("Footprint", "")
        footprint_path = _footprint_path_for_reference(footprint, footprint_library, nickname)
        if model and footprint_path is not None and footprint_path.exists():
            _write_footprint_model(footprint_path, model)

        return next(entry for entry in scan_library(library_root) if entry.symbol == symbol)

    raise CollectorError("수정할 심볼을 찾지 못했습니다.")


def remove_library_entries(library_root: Path, symbols: list[str]) -> RemovalResult:
    library_root = Path(library_root)
    symbol_library = _symbol_library_for(library_root)
    footprint_library = _footprint_library_for(library_root)
    nickname = footprint_library.stem
    targets = set(symbols)
    text = symbol_library.read_text(encoding="utf-8-sig")
    removed_symbols = 0
    removed_footprints = 0
    removed_models = 0

    for block in _symbol_blocks(text):
        symbol_name = _symbol_name(block)
        if symbol_name not in targets:
            continue

        footprint = _property_value(block, "Footprint") or ""
        candidate_names = _asset_candidate_names(block)
        footprint_path = _footprint_path_for_reference(footprint, footprint_library, nickname)
        if footprint_path is not None and _is_inside(footprint_path, library_root) and footprint_path.exists():
            removed_models += _remove_models_from_footprint(footprint_path, footprint_library, library_root)
            removed_footprints += _remove_file_once(footprint_path, library_root)

        for name in candidate_names:
            removed_footprints += _remove_file_once(footprint_library / f"{name}.kicad_mod", library_root)
            removed_models += _remove_matching_models(library_root / "3dmodels", name, library_root)

        text = text.replace(block, "", 1)
        removed_symbols += 1

    if removed_symbols == 0:
        raise CollectorError("삭제할 심볼을 찾지 못했습니다.")

    _write_text_lf(symbol_library, _clean_symbol_library_text(text))
    return RemovalResult(removed_symbols, removed_footprints, removed_models)


def _safe_zip_path(raw_name: str) -> PurePosixPath:
    normalized = PurePosixPath(raw_name.replace("\\", "/"))
    if normalized.is_absolute() or ".." in normalized.parts:
        raise CollectorError(f"안전하지 않은 ZIP 경로입니다: {raw_name}")
    return normalized


def _footprint_path_for_reference(reference: str, footprint_library: Path, nickname: str) -> Path | None:
    if not reference:
        return None

    if ":" in reference:
        reference_nickname, footprint_name = reference.split(":", 1)
        if reference_nickname != nickname:
            return None
    else:
        footprint_name = reference

    return footprint_library / f"{footprint_name}.kicad_mod"


def _model_exists(model_value: str, footprint_library: Path) -> bool:
    model_path = _model_path_for_value(model_value, footprint_library)
    return model_path is not None and model_path.exists()


def _model_path_for_value(model_value: str, footprint_library: Path) -> Path | None:
    if not model_value:
        return None

    model_path = Path(model_value.replace("\\", "/"))
    if model_path.is_absolute():
        return model_path

    return (footprint_library / model_path).resolve()


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _clean_symbol_library_text(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return "\n".join(lines).rstrip() + "\n"


def _asset_candidate_names(symbol_block: str) -> set[str]:
    names: set[str] = set()
    symbol_name = _symbol_name(symbol_block)
    value = _property_value(symbol_block, "Value")
    footprint = _property_value(symbol_block, "Footprint")

    for name in (symbol_name, value, footprint):
        if not name:
            continue
        names.add(name.split(":")[-1])

    return names


def _remove_models_from_footprint(footprint_path: Path, footprint_library: Path, library_root: Path) -> int:
    removed = 0
    footprint_text = footprint_path.read_text(encoding="utf-8-sig")
    for model in _model_values(footprint_text):
        model_path = _model_path_for_value(model, footprint_library)
        if model_path is not None:
            removed += _remove_file_once(model_path, library_root)
    return removed


def _remove_matching_models(model_directory: Path, name: str, library_root: Path) -> int:
    removed = 0
    for suffix in (".step", ".stp"):
        removed += _remove_file_once(model_directory / f"{name}{suffix}", library_root)
    return removed


def _remove_file_once(path: Path, library_root: Path) -> int:
    if not _is_inside(path, library_root) or not path.exists() or not path.is_file():
        return 0

    path.unlink()
    return 1


def _is_stable_file(path: Path) -> bool:
    try:
        first = path.stat().st_size
        second = path.stat().st_size
    except OSError:
        return False

    return first > 0 and first == second and zipfile.is_zipfile(path)


def _is_stable_directory(path: Path) -> bool:
    if not path.is_dir() or path.name.startswith(".") or path.name == "__MACOSX":
        return False

    first = _directory_signature(path)
    second = _directory_signature(path)
    return bool(first) and first == second


def _directory_signature(path: Path) -> tuple[tuple[str, int, int], ...]:
    signature: list[tuple[str, int, int]] = []
    try:
        paths = sorted(child for child in path.rglob("*") if child.is_file())
    except OSError:
        return ()

    for child in paths:
        try:
            stat = child.stat()
        except OSError:
            return ()
        signature.append((child.relative_to(path).as_posix(), stat.st_size, stat.st_mtime_ns))

    return tuple(signature)


def _move_to_processed(zip_path: Path, processed_directory: Path, failed: bool) -> Path:
    suffix = "_failed" if failed else ""
    destination = processed_directory / f"{zip_path.stem}{suffix}{zip_path.suffix}"
    if destination.exists():
        destination = processed_directory / f"{zip_path.stem}{suffix}_{_timestamp()}{zip_path.suffix}"

    return zip_path.rename(destination)


def _watch_candidates(incoming_directory: Path) -> list[Path]:
    candidates: list[Path] = []
    for path in sorted(incoming_directory.iterdir()):
        if path.name.startswith(".") or path.name == "__MACOSX":
            continue
        if path.is_file() and (path.suffix.lower() == ".zip" or _is_easyeda_id_file(path)):
            candidates.append(path)
        elif path.is_dir():
            candidates.append(path)

    return candidates


def _is_easyeda_id_file(path: Path) -> bool:
    return path.is_file() and (
        path.name.lower() in {"easyeda_ids.txt", "lcsc_ids.txt", "easyeda_parts.txt", "mouser_parts.txt"}
        or path.suffix.lower() in {".lcsc", ".parts"}
    )


def _import_easyeda_id_file(path: Path, library_root: Path) -> list[InstallItem]:
    queries: list[str] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        value = line.split("#", 1)[0].strip()
        if value:
            queries.append(value)

    if not queries:
        raise CollectorError("EasyEDA로 가져올 부품번호가 비어 있습니다.")

    items: list[InstallItem] = []
    for query in queries:
        items.extend(import_easyeda_query(query, library_root))

    return items


def _part_number_candidates(query: str) -> list[str]:
    raw = query.strip()
    candidates = [raw]
    for separator in (" ", "\t", "/", "\\"):
        if separator in raw:
            candidates.append(raw.rsplit(separator, 1)[-1].strip())

    if "-" in raw:
        parts = [part.strip() for part in raw.split("-") if part.strip()]
        for index in range(1, len(parts)):
            candidates.append("-".join(parts[index:]))
        candidates.append(parts[-1])

    unique: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        normalized = candidate.strip()
        key = normalized.upper()
        if normalized and key not in seen:
            unique.append(normalized)
            seen.add(key)

    return unique


def _best_lcsc_match(query: str, results: list[dict[str, Any]]) -> str | None:
    if not results:
        return None

    normalized_query = _normalize_part_number(query)
    for result in results:
        for field in ("lcsc", "model", "name"):
            if _normalize_part_number(str(result.get(field, ""))) == normalized_query:
                lcsc = str(result.get("lcsc", "")).strip()
                if lcsc:
                    return lcsc.upper()

    for result in results:
        model = _normalize_part_number(str(result.get("model", "")))
        name = _normalize_part_number(str(result.get("name", "")))
        if normalized_query and (normalized_query in model or normalized_query in name):
            lcsc = str(result.get("lcsc", "")).strip()
            if lcsc:
                return lcsc.upper()

    lcsc = str(results[0].get("lcsc", "")).strip()
    return lcsc.upper() if lcsc else None


def _exact_lcsc_match(query: str, results: list[dict[str, Any]]) -> str | None:
    normalized_query = _normalize_part_number(query)
    if not normalized_query:
        return None

    for result in results:
        for field in ("lcsc", "model", "name"):
            if _normalize_part_number(str(result.get(field, ""))) == normalized_query:
                lcsc = str(result.get("lcsc", "")).strip()
                if lcsc:
                    return lcsc.upper()
    return None


def _normalize_part_number(value: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "", value.upper())


def _timestamp() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _is_zip_metadata(source: PurePosixPath) -> bool:
    return source.parts[:1] == ("__MACOSX",) or any(part == ".DS_Store" or part.startswith("._") for part in source.parts)


def _decode_kicad_text(source_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "cp949", "euc-kr", "latin-1"):
        try:
            return source_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue

    raise CollectorError("KiCad 텍스트 파일 인코딩을 해석하지 못했습니다.")


def _destination_for(
    source: PurePosixPath,
    library_root: Path,
    package_name: str,
    part_name: str,
    symbol_library: Path,
    footprint_library: Path,
) -> tuple[Path | None, str]:
    suffix = source.suffix.lower()

    if suffix == ".kicad_sym":
        return symbol_library, "symbol"

    if suffix == ".kicad_mod":
        return footprint_library / f"{part_name}.kicad_mod", "footprint"

    if suffix in {".step", ".stp"}:
        return library_root / "3dmodels" / f"{part_name}{suffix}", "3d_model"

    return None, "ignored"


def _symbol_library_for(library_root: Path) -> Path:
    if library_root.suffix.lower() == ".kicad_sym":
        return library_root

    if not library_root.exists() or not library_root.is_dir():
        raise CollectorError("존재하는 라이브러리 폴더를 선택하세요.")

    candidates = _existing_paths([
        *library_root.glob("*.kicad_sym"),
        *((library_root / "symbols").glob("*.kicad_sym") if (library_root / "symbols").is_dir() else []),
    ])
    if len(candidates) == 1:
        return candidates[0]

    if not candidates:
        symbol_library = library_root / DEFAULT_SYMBOL_LIBRARY_NAME
        _write_text_lf(symbol_library, '(kicad_symbol_lib (version 20211014) (generator KiCadPartsCollector)\n)\n')
        return symbol_library

    raise CollectorError("심볼 라이브러리 파일이 여러 개입니다. 하나의 .kicad_sym 파일만 있는 폴더를 선택하세요.")


def _footprint_library_for(library_root: Path) -> Path:
    if library_root.suffix.lower() == ".pretty":
        return library_root

    if not library_root.exists() or not library_root.is_dir():
        raise CollectorError("존재하는 라이브러리 폴더를 선택하세요.")

    candidates = _existing_paths([
        *library_root.glob("*.pretty"),
        *((library_root / "footprints").glob("*.pretty") if (library_root / "footprints").is_dir() else []),
    ])
    if len(candidates) == 1:
        return candidates[0]

    if not candidates:
        footprint_library = library_root / DEFAULT_FOOTPRINT_LIBRARY_NAME
        footprint_library.mkdir(parents=True, exist_ok=True)
        return footprint_library

    raise CollectorError("풋프린트 라이브러리 폴더가 여러 개입니다. 하나의 .pretty 폴더만 있는 폴더를 선택하세요.")


def _existing_paths(paths: list[Path]) -> list[Path]:
    return [path for path in paths if path.exists()]


def _ensure_new_symbols(source_bytes: bytes, destination: Path) -> None:
    source_text = _decode_kicad_text(source_bytes)
    destination_text = destination.read_text(encoding="utf-8-sig")
    existing_names = set(_symbol_names(destination_text))

    for name in _symbol_names(source_text):
        if name in existing_names:
            raise CollectorError(f"이미 심볼이 존재합니다: {name}")


def _merge_symbol_file(source_bytes: bytes, destination: Path, footprint_references: dict[str, str], fill_lcsc: bool = False) -> None:
    source_text = _link_symbol_footprints(_decode_kicad_text(source_bytes), footprint_references)
    source_text, _result = _fill_lcsc_properties(source_text) if fill_lcsc else _add_lcsc_properties(source_text)
    source_text = _normalize_symbol_properties(source_text)
    destination_text = destination.read_text(encoding="utf-8-sig")
    symbol_blocks = _symbol_blocks(source_text)
    if not symbol_blocks:
        raise CollectorError("심볼 파일에서 추가할 symbol 블록을 찾지 못했습니다.")

    insert_at = _last_top_level_close(destination_text)
    merged = destination_text[:insert_at].rstrip() + "\n" + "\n".join(symbol_blocks) + "\n" + destination_text[insert_at:]
    _write_text_lf(destination, merged)


def _footprint_references_for(archive: zipfile.ZipFile, footprint_library: Path, part_name: str) -> dict[str, str]:
    nickname = footprint_library.stem
    references: dict[str, str] = {}
    reference = f"{nickname}:{part_name}"

    for info in archive.infolist():
        if info.is_dir():
            continue

        source = _safe_zip_path(info.filename)
        if _is_zip_metadata(source):
            continue
        if source.suffix.lower() == ".kicad_mod":
            references[source.stem] = reference
            references[part_name] = reference
        if source.suffix.lower() == ".kicad_sym":
            text = _decode_kicad_text(archive.read(info.filename))
            for name in _symbol_names(text):
                references[name] = reference

    return references


def _model_references_for(archive: zipfile.ZipFile, footprint_library: Path, model_directory: Path, part_name: str) -> dict[str, str]:
    references: dict[str, str] = {}

    for info in archive.infolist():
        if info.is_dir():
            continue

        source = _safe_zip_path(info.filename)
        if _is_zip_metadata(source):
            continue
        if source.suffix.lower() in {".step", ".stp"}:
            model_name = f"{part_name}{source.suffix.lower()}"
            references[source.name] = _model_path(model_directory / model_name)
            references[source.stem] = references[source.name]
            references[part_name] = references[source.name]

    return references


def _model_path(model_path: Path) -> str:
    return model_path.resolve().as_posix()


def _write_footprint_file(source_bytes: bytes, destination: Path, footprint_name: str, model_references: dict[str, str]) -> None:
    text = _decode_kicad_text(source_bytes)
    text = _rename_footprint(text, footprint_name)
    text = _link_footprint_models(text, model_references)
    destination.parent.mkdir(parents=True, exist_ok=True)
    _write_text_lf(destination, text)


def _rename_footprint(text: str, footprint_name: str) -> str:
    text = _replace_named_sexpr_head(text, "footprint", footprint_name)
    text = _replace_named_sexpr_head(text, "module", footprint_name)
    text = _replace_fp_text_value(text, footprint_name)
    return text


def _replace_named_sexpr_head(text: str, head: str, value: str) -> str:
    start = text.find(f"({head} ")
    if start < 0:
        return text

    value_start = start + len(f"({head} ")
    while value_start < len(text) and text[value_start].isspace():
        value_start += 1

    if value_start < len(text) and text[value_start] == '"':
        value_start += 1
        value_end = _quoted_value_end(text, value_start)
        return text[:value_start] + _escape_symbol_value(value) + text[value_end:]

    value_end = value_start
    while value_end < len(text) and not text[value_end].isspace() and text[value_end] != ")":
        value_end += 1

    return text[:value_start] + value + text[value_end:]


def _replace_fp_text_value(text: str, value: str) -> str:
    marker = "(fp_text value "
    start = text.find(marker)
    if start < 0:
        return text

    value_start = start + len(marker)
    while value_start < len(text) and text[value_start].isspace():
        value_start += 1

    if value_start < len(text) and text[value_start] == '"':
        value_start += 1
        value_end = _quoted_value_end(text, value_start)
        return text[:value_start] + _escape_symbol_value(value) + text[value_end:]

    value_end = value_start
    while value_end < len(text) and not text[value_end].isspace() and text[value_end] != ")":
        value_end += 1

    return text[:value_start] + value + text[value_end:]


def _link_footprint_models(text: str, model_references: dict[str, str]) -> str:
    model_values = _model_values(text)
    if not model_values or not model_references:
        return text

    linked_text = text
    for value in model_values:
        model_name = Path(value.replace("\\", "/")).name
        model_stem = Path(model_name).stem
        reference = model_references.get(model_name) or model_references.get(model_stem)

        if reference is None and len({item for key, item in model_references.items() if "." in key}) == 1:
            reference = next(item for key, item in model_references.items() if "." in key)

        if reference is None:
            raise CollectorError(f"footprint 3D 모델 경로를 자동 연결할 수 없습니다: {value}")

        linked_text = _replace_model_value(linked_text, value, reference)

    return linked_text


def _model_values(text: str) -> list[str]:
    values: list[str] = []
    index = 0

    while True:
        start = text.find("(model ", index)
        if start < 0:
            return values

        value_start = start + len("(model ")
        while value_start < len(text) and text[value_start].isspace():
            value_start += 1

        if value_start < len(text) and text[value_start] == '"':
            value_start += 1
            value_end = _quoted_value_end(text, value_start)
        else:
            value_end = value_start
            while value_end < len(text) and not text[value_end].isspace() and text[value_end] != ")":
                value_end += 1

        values.append(text[value_start:value_end])
        index = value_end


def _replace_model_value(text: str, old_value: str, new_value: str) -> str:
    quoted_new = f'"{_escape_symbol_value(new_value)}"'
    quoted_old = f'"{old_value}"'
    if quoted_old in text:
        return text.replace(quoted_old, quoted_new, 1)

    return text.replace(f"(model {old_value}", f"(model {quoted_new}", 1)


def _link_symbol_footprints(text: str, footprint_references: dict[str, str]) -> str:
    if not footprint_references:
        return text

    blocks = _symbol_blocks(text)
    if not blocks:
        return text

    linked_text = text
    for block in blocks:
        linked_block = _link_symbol_block_footprint(block, footprint_references)
        linked_text = linked_text.replace(block, linked_block, 1)

    return linked_text


def _link_symbol_block_footprint(block: str, footprint_references: dict[str, str]) -> str:
    footprint_value = _property_value(block, "Footprint")
    if footprint_value is None:
        return block

    footprint_name = footprint_value.split(":")[-1]
    reference = footprint_references.get(footprint_name)

    unique_references = set(footprint_references.values())
    if reference is None and len(unique_references) == 1:
        reference = next(iter(unique_references))

    if reference is None:
        raise CollectorError(f"심볼 Footprint 값을 자동 연결할 수 없습니다: {footprint_value}")

    return _replace_property_value(block, "Footprint", reference)


def _property_value(text: str, property_name: str) -> str | None:
    for entry in _property_entries(text):
        if entry.name == property_name:
            return entry.value
    return None


def _property_values(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for entry in _property_entries(text):
        values[entry.name] = entry.value
    return values


def _replace_property_value(text: str, property_name: str, value: str) -> str:
    for entry in _property_entries(text):
        if entry.name == property_name:
            return text[:entry.value_start] + _escape_symbol_value(value) + text[entry.value_end:]
    return text


def _upsert_property_value(text: str, property_name: str, value: str) -> str:
    if _property_value(text, property_name) is not None:
        return _replace_property_value(text, property_name, value)

    insert_at = text.rfind("\n  )")
    if insert_at < 0:
        insert_at = text.rfind(")")
    if insert_at < 0:
        raise CollectorError("심볼 속성을 추가할 위치를 찾지 못했습니다.")

    property_line = f'\n    (property "{property_name}" "{_escape_symbol_value(value)}" (at 0 0 0))'
    return text[:insert_at] + property_line + text[insert_at:]


def _ensure_symbol_property(text: str, property_name: str, value: str) -> tuple[str, int]:
    updated_text = text
    count = 0
    for block in _symbol_blocks(text):
        if _property_value(block, property_name) is not None:
            continue

        updated_block = _upsert_property_value(block, property_name, value)
        updated_text = updated_text.replace(block, updated_block, 1)
        count += 1

    return updated_text, count


def _add_lcsc_properties(text: str) -> tuple[str, LcscUpdateResult]:
    updated_text, count = _ensure_symbol_property(text, "LCSC", "")
    return updated_text, LcscUpdateResult(added=count, filled=0)


def _normalize_symbol_library_file(symbol_library: Path, symbols: set[str]) -> None:
    text = symbol_library.read_text(encoding="utf-8-sig")
    updated_text = _normalize_symbol_properties(text, symbols)
    if updated_text != text:
        symbol_library.write_text(updated_text, encoding="utf-8", newline="\n")


def _normalize_symbol_properties(text: str, symbols: set[str] | None = None) -> str:
    updated_text = text
    for block in _symbol_blocks(text):
        if symbols is not None and _symbol_name(block) not in symbols:
            continue
        updated_block = _normalize_symbol_block_properties(block)
        updated_text = updated_text.replace(block, updated_block, 1)
    return updated_text


def _normalize_symbol_block_properties(block: str) -> str:
    properties = _property_values(block)
    updated_block = block

    for name in ("Datasheet", "Description", "LCSC"):
        if name not in properties:
            updated_block = _upsert_property_value(updated_block, name, "")
            properties[name] = ""

    for canonical, aliases in _PROPERTY_ALIASES.items():
        if properties.get(canonical):
            continue
        alias_value = _first_property_value(properties, aliases)
        if alias_value:
            updated_block = _upsert_property_value(updated_block, canonical, alias_value)
            properties[canonical] = alias_value

    if not properties.get("Datasheet"):
        lcsc = properties.get("LCSC") or properties.get("LCSC Part") or ""
        if re.fullmatch(r"C\d+", lcsc.strip(), re.IGNORECASE):
            datasheet = f"https://www.lcsc.com/datasheet/{lcsc.strip().upper()}.pdf"
            updated_block = _upsert_property_value(updated_block, "Datasheet", datasheet)

    return updated_block


def _first_property_value(properties: dict[str, str], names: tuple[str, ...]) -> str:
    for name in names:
        value = properties.get(name, "").strip()
        if value and value.lower() != "none":
            return value
    return ""


def _fill_lcsc_properties(
    text: str,
    progress_callback: Callable[[LcscUpdateProgress], None] | None = None,
) -> tuple[str, LcscUpdateResult]:
    updated_text = text
    added = 0
    filled = 0
    pending_blocks = []
    for block in _symbol_blocks(text):
        lcsc = _property_value(block, "LCSC")
        if not lcsc:
            pending_blocks.append(block)

    total = len(pending_blocks)
    if progress_callback is not None:
        progress_callback(LcscUpdateProgress(0, total, "", 0, 0))

    for index, block in enumerate(pending_blocks, start=1):
        symbol_name = _symbol_name(block) or ""
        properties = _property_values(block)
        lcsc = properties.get("LCSC")

        updated_block = block if lcsc is not None else _upsert_property_value(block, "LCSC", "")
        if lcsc is None:
            added += 1

        matched_lcsc = _find_exact_lcsc_for_symbol(symbol_name, properties)
        if matched_lcsc:
            updated_block = _replace_property_value(updated_block, "LCSC", matched_lcsc)
            filled += 1

        updated_text = updated_text.replace(block, updated_block, 1)
        if progress_callback is not None:
            progress_callback(LcscUpdateProgress(index, total, symbol_name, added, filled))

    return updated_text, LcscUpdateResult(added=added, filled=filled)


def _find_exact_lcsc_for_symbol(symbol_name: str, properties: dict[str, str]) -> str | None:
    for candidate in _lcsc_lookup_candidates(symbol_name, properties):
        try:
            lcsc = resolve_easyeda_lcsc_id_exact(candidate)
        except Exception:
            continue
        if lcsc:
            return lcsc
    return None


def _lcsc_lookup_candidates(symbol_name: str, properties: dict[str, str]) -> list[str]:
    names = (
        "MPN",
        "Mpn",
        "Manufacturer Part Number",
        "Manufacturer_Part_Number",
        "ManufacturerPartNumber",
        "Part Number",
        "PartNumber",
        "Model",
        "Value",
    )
    values = [properties.get(name, "") for name in names]
    values.append(symbol_name)

    candidates: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        key = _normalize_part_number(normalized)
        if normalized and key and key not in seen:
            candidates.append(normalized)
            seen.add(key)
    return candidates


def _remove_property(text: str, property_name: str) -> str:
    for entry in _property_entries(text):
        if entry.name != property_name:
            continue

        line_start = text.rfind("\n", 0, entry.start)
        line_start = 0 if line_start < 0 else line_start
        end = entry.end
        if end < len(text) and text[end] == "\n":
            end += 1
        return text[:line_start] + text[end:]

    return text


def _property_entries(text: str) -> list[_PropertyEntry]:
    entries: list[_PropertyEntry] = []
    index = 0
    while True:
        start = text.find("(property", index)
        if start < 0:
            return entries

        end = _sexpr_end(text, start)
        quoted_values = _quoted_spans(text, start, end)
        if len(quoted_values) >= 2:
            name_start, name_end = quoted_values[0]
            value_start, value_end = quoted_values[1]
            entries.append(
                _PropertyEntry(
                    text[name_start:name_end],
                    text[value_start:value_end],
                    start,
                    end,
                    value_start,
                    value_end,
                )
            )
        index = end


def _sexpr_end(text: str, start: int) -> int:
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if char == '"' and not escaped:
                in_string = False
            escaped = char == "\\" and not escaped
            if char != "\\":
                escaped = False
            continue
        if char == '"':
            in_string = True
            escaped = False
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index + 1

    raise CollectorError("심볼 속성 범위를 해석하지 못했습니다.")


def _quoted_spans(text: str, start: int, end: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    index = start
    while index < end:
        if text[index] != '"':
            index += 1
            continue

        value_start = index + 1
        value_end = _quoted_value_end(text, value_start)
        spans.append((value_start, value_end))
        index = value_end + 1

    return spans


def _write_footprint_model(footprint_path: Path, model: str) -> None:
    text = footprint_path.read_text(encoding="utf-8-sig")
    model_values = _model_values(text)
    if model_values:
        text = _replace_model_value(text, model_values[0], model)
    else:
        insert_at = text.rfind(")")
        if insert_at < 0:
            raise CollectorError("풋프린트 3D 모델을 추가할 위치를 찾지 못했습니다.")
        model_block = (
            f'\n  (model "{_escape_symbol_value(model)}"\n'
            f'    (at (xyz 0 0 0))\n'
            f'    (scale (xyz 1 1 1))\n'
            f'    (rotate (xyz 0 0 0))\n'
            f'  )\n'
        )
        text = text[:insert_at] + model_block + text[insert_at:]

    _write_text_lf(footprint_path, text)


def _quoted_value_end(text: str, start: int) -> int:
    escaped = False
    index = start
    while index < len(text):
        char = text[index]
        if char == '"' and not escaped:
            return index
        escaped = char == "\\" and not escaped
        if char != "\\":
            escaped = False
        index += 1

    raise CollectorError("심볼 속성 값을 해석하지 못했습니다.")


def _escape_symbol_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _symbol_names(text: str) -> list[str]:
    names: list[str] = []
    for block in _symbol_blocks(text):
        name = _symbol_name(block)
        if name is not None:
            names.append(name)
    return names


def _symbol_name(block: str) -> str | None:
    marker = '(symbol "'
    start = block.find(marker)
    if start < 0:
        return None

    start += len(marker)
    end = _quoted_value_end(block, start)
    return block[start:end]


def _symbol_blocks(text: str) -> list[str]:
    blocks: list[str] = []
    depth = 0
    start: int | None = None
    in_string = False
    escaped = False

    for index, char in enumerate(text):
        if in_string:
            if char == '"' and not escaped:
                in_string = False
            escaped = char == "\\" and not escaped
            if char != "\\":
                escaped = False
            continue

        if char == '"':
            in_string = True
            escaped = False
            continue

        if char == "(":
            if depth == 1 and _starts_symbol(text, index):
                start = _line_start(text, index)
            depth += 1
            continue

        if char == ")":
            depth -= 1
            if depth == 1 and start is not None:
                blocks.append(text[start : index + 1].strip("\r\n"))
                start = None

    return blocks


def _starts_symbol(text: str, index: int) -> bool:
    return text[index : index + 8] == "(symbol "


def _line_start(text: str, index: int) -> int:
    line_start = text.rfind("\n", 0, index)
    return 0 if line_start < 0 else line_start + 1


def _last_top_level_close(text: str) -> int:
    depth = 0
    in_string = False
    escaped = False

    for index, char in enumerate(text):
        if in_string:
            if char == '"' and not escaped:
                in_string = False
            escaped = char == "\\" and not escaped
            if char != "\\":
                escaped = False
            continue

        if char == '"':
            in_string = True
            escaped = False
            continue

        if char == "(":
            depth += 1
            continue

        if char == ")":
            if depth == 1:
                return index
            depth -= 1

    raise CollectorError("심볼 라이브러리 파일 구조를 해석하지 못했습니다.")


def _package_name_for(archive: zipfile.ZipFile, zip_path: Path) -> str:
    for info in archive.infolist():
        if info.is_dir():
            continue

        source = _safe_zip_path(info.filename)
        if _is_zip_metadata(source):
            continue
        if source.suffix.lower() in {".kicad_sym", ".kicad_mod", ".step", ".stp"} and _has_package_root(source):
            return source.parts[0]

    return zip_path.stem


def _part_name_for(archive: zipfile.ZipFile, fallback: str) -> str:
    value_names: list[str] = []
    symbol_names: list[str] = []

    for info in archive.infolist():
        if info.is_dir():
            continue

        source = _safe_zip_path(info.filename)
        if _is_zip_metadata(source):
            continue
        if source.suffix.lower() != ".kicad_sym":
            continue

        text = _decode_kicad_text(archive.read(info.filename))
        for block in _symbol_blocks(text):
            value = _property_value(block, "Value")
            if value:
                value_names.append(value)
        symbol_names.extend(_symbol_names(text))

    unique_names = sorted(set(value_names or symbol_names))
    if len(unique_names) == 1:
        return unique_names[0]

    if len(unique_names) > 1:
        raise CollectorError("ZIP 안에 심볼이 여러 개라 공통 파일명을 자동 결정할 수 없습니다.")

    return fallback


def _has_package_root(source: PurePosixPath) -> bool:
    if len(source.parts) < 3:
        return False

    return source.parts[1].lower() in {"kicad", "3d"}


def _find_parent_with_suffix(source: PurePosixPath, suffix: str) -> str | None:
    for parent in reversed(source.parts[:-1]):
        if parent.lower().endswith(suffix):
            return parent
    return None
