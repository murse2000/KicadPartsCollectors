from __future__ import annotations

import ctypes
import tempfile
import threading
import tkinter as tk
import sys
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageDraw

from .autostart import AutostartError, is_autostart_enabled, set_autostart_enabled
from .collector import (
    CollectorError,
    build_install_plan,
    COMMON_PROPERTY_ORDER,
    ensure_watch_folders,
    fill_missing_lcsc_properties,
    LcscUpdateProgress,
    import_easyeda_query,
    install_zip,
    install_zip_directory,
    normalize_library_properties,
    process_watch_folder,
    remove_library_entries,
    scan_library,
    summarize_items,
    update_library_entry,
    WatchFolders,
)
from .settings import AppSettings, load_settings, save_settings
from .updater import UpdateError, download_progress_text, download_release_asset, fetch_latest_release, install_downloaded_update, is_newer_version
from .version import APP_VERSION

try:
    import ttkbootstrap as tb
except ImportError:
    tb = None

try:
    from tkinterdnd2 import COPY, DND_FILES, TkinterDnD
except ImportError:
    COPY = None
    DND_FILES = None
    TkinterDnD = None

try:
    import pystray
except ImportError:
    pystray = None


ERROR_ALREADY_EXISTS = 183
INSTANCE_MUTEX_NAME = "Local\\KiCadPartsCollector"
APP_USER_MODEL_ID = "murse2000.KiCadPartsCollector"
INSTANCE_MUTEX_HANDLE = None
INSTANCE_LOCK_FILE = None


AVAILABLE_THEMES = ("flatly", "cosmo", "litera", "minty", "pulse", "darkly", "superhero", "cyborg", "solar")
THEME_PALETTES = {
    "flatly": {
        "page_bg": "#f3f5f5",
        "card_bg": "#ffffff",
        "soft_bg": "#e8f4f2",
        "heading_bg": "#e8edec",
        "text": "#182527",
        "muted": "#647572",
        "field": "#364845",
        "primary": "#087e78",
        "primary_active": "#06645f",
        "secondary": "#e9eeed",
        "secondary_active": "#dce8e5",
        "selection": "#cbe9e4",
        "entry_bg": "#ffffff",
    },
    "cosmo": {
        "page_bg": "#f5f7fb",
        "card_bg": "#ffffff",
        "soft_bg": "#edf4ff",
        "heading_bg": "#e8edf7",
        "text": "#1f2937",
        "muted": "#64748b",
        "field": "#263244",
        "primary": "#2780e3",
        "primary_active": "#1f6fc8",
        "secondary": "#edf2f7",
        "secondary_active": "#dde7f0",
        "selection": "#d7e9ff",
        "entry_bg": "#ffffff",
    },
    "litera": {
        "page_bg": "#f7f5f2",
        "card_bg": "#ffffff",
        "soft_bg": "#fff1f0",
        "heading_bg": "#f1ebe5",
        "text": "#2f2a26",
        "muted": "#756b63",
        "field": "#423833",
        "primary": "#d9534f",
        "primary_active": "#c64541",
        "secondary": "#eee8e2",
        "secondary_active": "#e4dbd2",
        "selection": "#ffd9d7",
        "entry_bg": "#ffffff",
    },
    "minty": {
        "page_bg": "#f1faf7",
        "card_bg": "#ffffff",
        "soft_bg": "#e4f8f1",
        "heading_bg": "#dff3ec",
        "text": "#14332b",
        "muted": "#527067",
        "field": "#1f4a40",
        "primary": "#20c997",
        "primary_active": "#16a67d",
        "secondary": "#e6f3ef",
        "secondary_active": "#d5e9e3",
        "selection": "#c6f2e4",
        "entry_bg": "#ffffff",
    },
    "pulse": {
        "page_bg": "#f8f5fb",
        "card_bg": "#ffffff",
        "soft_bg": "#f2e9fb",
        "heading_bg": "#eadff5",
        "text": "#2f243a",
        "muted": "#736280",
        "field": "#4a365b",
        "primary": "#593196",
        "primary_active": "#4b2a80",
        "secondary": "#efe7f6",
        "secondary_active": "#e2d6ee",
        "selection": "#dfccf4",
        "entry_bg": "#ffffff",
    },
    "darkly": {
        "page_bg": "#111827",
        "card_bg": "#1f2937",
        "soft_bg": "#263447",
        "heading_bg": "#303b4d",
        "text": "#f8fafc",
        "muted": "#b7c3d3",
        "field": "#dbeafe",
        "primary": "#38bdf8",
        "primary_active": "#0ea5e9",
        "secondary": "#334155",
        "secondary_active": "#475569",
        "selection": "#0f766e",
        "entry_bg": "#111827",
    },
    "superhero": {
        "page_bg": "#18202b",
        "card_bg": "#243242",
        "soft_bg": "#20384d",
        "heading_bg": "#31475e",
        "text": "#f3f7fb",
        "muted": "#b8c5d1",
        "field": "#e4eef8",
        "primary": "#df691a",
        "primary_active": "#c75c16",
        "secondary": "#3a4e63",
        "secondary_active": "#4a6178",
        "selection": "#4f6f8f",
        "entry_bg": "#17212c",
    },
    "cyborg": {
        "page_bg": "#060b10",
        "card_bg": "#111820",
        "soft_bg": "#10212a",
        "heading_bg": "#182733",
        "text": "#f7fbff",
        "muted": "#9fb4c8",
        "field": "#dffaff",
        "primary": "#2a9fd6",
        "primary_active": "#2088ba",
        "secondary": "#202f3a",
        "secondary_active": "#2d4050",
        "selection": "#155e75",
        "entry_bg": "#050a0f",
    },
    "solar": {
        "page_bg": "#1f2326",
        "card_bg": "#2b3035",
        "soft_bg": "#383733",
        "heading_bg": "#3a4247",
        "text": "#f6f0df",
        "muted": "#c6bfae",
        "field": "#fff4ce",
        "primary": "#b58900",
        "primary_active": "#9c7600",
        "secondary": "#3b4348",
        "secondary_active": "#4b545a",
        "selection": "#6b5a22",
        "entry_bg": "#202529",
    },
}


def dropped_zip_paths(paths) -> list[str]:
    return [str(path) for path in paths if Path(path).suffix.lower() == ".zip"]


def ordered_property_names(properties: dict[str, str]) -> list[str]:
    ordered_names = [name for name in COMMON_PROPERTY_ORDER if name in properties]
    ordered_names.extend(sorted(name for name in properties if name not in ordered_names))
    return ordered_names


def _resource_path(relative_path: str) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / relative_path

    return Path(__file__).resolve().parent.parent / relative_path


def _tray_image() -> Image.Image:
    icon_path = _resource_path("assets/app_icon.png")
    if icon_path.exists():
        return Image.open(icon_path).convert("RGBA")

    image = Image.new("RGBA", (64, 64), "#1f3349")
    draw = ImageDraw.Draw(image)
    colors = ["#ef4444", "#f59e0b", "#22c55e", "#3b82f6"]
    for index, color in enumerate(colors):
        x = 12 + (index % 2) * 24
        y = 12 + (index // 2) * 24
        draw.rounded_rectangle((x, y, x + 16, y + 16), radius=4, fill=color)
    return image


def _safe_autostart_enabled() -> bool:
    try:
        return is_autostart_enabled()
    except AutostartError:
        return False


def _acquire_single_instance() -> bool:
    global INSTANCE_MUTEX_HANDLE, INSTANCE_LOCK_FILE
    if sys.platform != "win32":
        import fcntl

        preferred_lock_dir = Path.home() / "Library" / "Application Support" / "KiCadPartsCollector"
        fallback_lock_dir = Path(tempfile.gettempdir()) / "KiCadPartsCollector"
        lock_dir = preferred_lock_dir if sys.platform == "darwin" else fallback_lock_dir
        try:
            lock_dir.mkdir(parents=True, exist_ok=True)
            lock_file = (lock_dir / "app.lock").open("w")
        except OSError:
            fallback_lock_dir.mkdir(parents=True, exist_ok=True)
            lock_file = (fallback_lock_dir / "app.lock").open("w")

        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock_file.close()
            return False

        INSTANCE_LOCK_FILE = lock_file
        return True

    handle = ctypes.windll.kernel32.CreateMutexW(None, True, INSTANCE_MUTEX_NAME)
    if not handle:
        return True

    if ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        ctypes.windll.kernel32.CloseHandle(handle)
        return False

    INSTANCE_MUTEX_HANDLE = handle
    return True


def _release_single_instance() -> None:
    global INSTANCE_MUTEX_HANDLE, INSTANCE_LOCK_FILE
    if sys.platform != "win32":
        if INSTANCE_LOCK_FILE is not None:
            import fcntl

            fcntl.flock(INSTANCE_LOCK_FILE, fcntl.LOCK_UN)
            INSTANCE_LOCK_FILE.close()
            INSTANCE_LOCK_FILE = None
        return

    if INSTANCE_MUTEX_HANDLE is None:
        return

    ctypes.windll.kernel32.ReleaseMutex(INSTANCE_MUTEX_HANDLE)
    ctypes.windll.kernel32.CloseHandle(INSTANCE_MUTEX_HANDLE)
    INSTANCE_MUTEX_HANDLE = None


def _show_already_running_message() -> None:
    root = tk.Tk()
    root.withdraw()
    messagebox.showinfo("KiCad Parts Collector", "이미 실행 중입니다.")
    root.destroy()


def _set_windows_app_user_model_id() -> None:
    if sys.platform != "win32":
        return

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except (AttributeError, OSError):
        pass


class KicadPartsCollectorApp(tb.Window if tb else tk.Tk):
    def __init__(self) -> None:
        app_settings = load_settings()
        initial_theme = app_settings.theme if app_settings.theme in AVAILABLE_THEMES else "flatly"
        if tb:
            super().__init__(themename=initial_theme)
        else:
            super().__init__()
        self.title(f"KiCad Parts Collector {APP_VERSION}")
        self.geometry("940x580")
        self.minsize(800, 500)

        self.app_settings = app_settings
        self.zip_path = tk.StringVar()
        self.library_root = tk.StringVar(value=self.app_settings.library_root)
        self.easyeda_query = tk.StringVar()
        self.theme_name = tk.StringVar(value=initial_theme)
        self.status = tk.StringVar(value="ZIP 파일과 사내 라이브러리 위치를 선택하세요.")
        self.symbol_count = tk.StringVar(value="0")
        self.footprint_count = tk.StringVar(value="0")
        self.model_count = tk.StringVar(value="0")
        self.library_status = tk.StringVar(value="라이브러리 상태: -")
        self.library_filter = tk.StringVar()
        self.selected_symbol = tk.StringVar(value="선택된 파츠 없음")
        self.detail_model = tk.StringVar()
        self.property_name = tk.StringVar()
        self.property_value = tk.StringVar()
        self.library_entries = {}
        self.current_properties = {}
        self.batch_directory = tk.StringVar()
        self.watch_status = tk.StringVar(value="감시 중지")
        self.autostart_enabled = tk.BooleanVar(value=_safe_autostart_enabled())
        self.watch_enabled = False
        self.watch_folders = self._load_watch_folders()
        self.tray_icon = None
        self.tray_hidden = False
        self.quitting = False
        self.update_busy = False
        self.library_resize_job = None
        self.lcsc_progress_window = None

        self._set_window_icon()
        self.dnd_enabled = self._enable_drag_and_drop()
        self._configure_style()
        self._build_menu()
        self._build_ui()
        self._apply_theme(initial_theme, save=False)
        self._register_drop_targets()
        self.protocol("WM_DELETE_WINDOW", self._hide_to_tray)
        self.bind("<Unmap>", self._on_unmap)
        self._start_tray_icon()
        self.after(100, self._refresh_library_view)

    def _enable_drag_and_drop(self) -> bool:
        if TkinterDnD is None:
            return False

        try:
            TkinterDnD._require(self)
        except RuntimeError:
            return False

        return True

    def _load_watch_folders(self) -> WatchFolders:
        default_folders = ensure_watch_folders()
        incoming = Path(self.app_settings.incoming_folder) if self.app_settings.incoming_folder else default_folders.incoming
        processed = Path(self.app_settings.processed_folder) if self.app_settings.processed_folder else default_folders.processed
        incoming.mkdir(parents=True, exist_ok=True)
        processed.mkdir(parents=True, exist_ok=True)
        return WatchFolders(incoming, processed)

    def _set_window_icon(self) -> None:
        icon_path = _resource_path("assets/app_icon.ico")
        png_path = _resource_path("assets/app_icon.png")

        if icon_path.exists():
            try:
                self.iconbitmap(default=str(icon_path))
            except tk.TclError:
                pass

        if png_path.exists():
            try:
                self.window_icon_image = tk.PhotoImage(file=str(png_path))
                self.iconphoto(True, self.window_icon_image)
            except tk.TclError:
                pass

    def _configure_style(self) -> None:
        style = ttk.Style(self)
        if not tb:
            style.theme_use("clam")
        palette = THEME_PALETTES.get(self.theme_name.get(), THEME_PALETTES["flatly"])
        page_bg = palette["page_bg"]
        card_bg = palette["card_bg"]
        soft_bg = palette["soft_bg"]
        heading_bg = palette["heading_bg"]
        text = palette["text"]
        muted = palette["muted"]
        field = palette["field"]
        primary = palette["primary"]
        primary_active = palette["primary_active"]
        secondary = palette["secondary"]
        secondary_active = palette["secondary_active"]
        selection = palette["selection"]
        entry_bg = palette["entry_bg"]

        default_font = ("Apple SD Gothic Neo", 9) if sys.platform == "darwin" else ("Malgun Gothic", 9)
        title_font = ("Apple SD Gothic Neo", 14, "bold") if sys.platform == "darwin" else ("Malgun Gothic", 14, "bold")
        bold_font = ("Apple SD Gothic Neo", 9, "bold") if sys.platform == "darwin" else ("Malgun Gothic", 9, "bold")
        count_font = bold_font
        small_bold_font = ("Apple SD Gothic Neo", 9, "bold") if sys.platform == "darwin" else ("Malgun Gothic", 9, "bold")
        small_font = ("Apple SD Gothic Neo", 9) if sys.platform == "darwin" else ("Malgun Gothic", 9)
        drop_title_font = ("Apple SD Gothic Neo", 12, "bold") if sys.platform == "darwin" else ("Malgun Gothic", 12, "bold")

        self.configure(bg=page_bg)
        style.configure(".", font=default_font, background=page_bg, foreground=text)
        style.configure("TFrame", background=page_bg)
        style.configure("TLabel", background=page_bg, foreground=text)
        style.configure("TButton", padding=(9, 5), width=0)
        style.configure("TEntry", padding=(6, 4))
        style.configure("TNotebook", background=card_bg, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(12, 6), background=heading_bg, foreground=muted)
        style.map("TNotebook.Tab", background=[("selected", card_bg), ("active", secondary_active)],
                  foreground=[("selected", text)])
        style.configure("Title.TLabel", font=title_font, background=page_bg, foreground=text)
        style.configure("Muted.TLabel", background=page_bg, foreground=muted)
        style.configure("Card.TFrame", background=card_bg, relief=tk.FLAT)
        style.configure("Toolbar.TFrame", background=page_bg, relief=tk.FLAT)
        style.configure("Status.TFrame", background=heading_bg, relief=tk.FLAT, borderwidth=1)
        style.configure("Drop.TFrame", background=soft_bg, relief=tk.FLAT)
        style.configure("CardTitle.TLabel", font=bold_font, background=card_bg, foreground=muted)
        style.configure("Section.TLabel", font=bold_font, background=card_bg, foreground=text)
        style.configure("Count.TLabel", font=count_font, background=card_bg, foreground=text)
        style.configure("Field.TLabel", font=bold_font, background=card_bg, foreground=field)
        style.configure("Toolbar.TLabel", font=small_bold_font, background=page_bg, foreground=muted)
        style.configure("Status.TLabel", font=small_font, background=heading_bg, foreground=muted)
        style.configure("StatusCell.TLabel", font=small_font, background=heading_bg, foreground=text, padding=(8, 3))
        style.configure("DropTitle.TLabel", font=drop_title_font, background=soft_bg, foreground=primary)
        style.configure("DropText.TLabel", background=soft_bg, foreground=muted)
        style.configure("TEntry", fieldbackground=entry_bg, foreground=text, bordercolor=heading_bg, lightcolor=heading_bg, darkcolor=heading_bg)
        style.configure("Primary.TButton", font=bold_font, foreground="#ffffff", background=primary)
        style.map("Primary.TButton", background=[("active", primary_active), ("disabled", "#64748b")])
        style.configure("Secondary.TButton", foreground=text, background=secondary)
        style.map("Secondary.TButton", background=[("active", secondary_active), ("disabled", secondary)])
        style.configure("Tool.TButton", font=bold_font, foreground=field, background=secondary, padding=(8, 4), relief=tk.FLAT)
        style.map("Tool.TButton", background=[("active", secondary_active), ("disabled", secondary)])
        style.configure("Treeview", rowheight=25, fieldbackground=card_bg, background=card_bg, foreground=text, borderwidth=0)
        style.configure("Treeview.Heading", font=bold_font, background=heading_bg, foreground=field, padding=(6, 5), relief=tk.FLAT)
        style.map("Treeview", background=[("selected", selection)], foreground=[("selected", text)])
        if hasattr(self, "library_table"):
            self.library_table.tag_configure("alternate", background=page_bg)

    def _build_menu(self) -> None:
        menu_bar = tk.Menu(self)

        file_menu = tk.Menu(menu_bar, tearoff=0)
        file_menu.add_command(label="ZIP 파일 선택", command=self._choose_zip)
        file_menu.add_command(label="미리보기", command=self._preview)
        file_menu.add_command(label="라이브러리에 추가", command=self._install)
        file_menu.add_separator()
        file_menu.add_command(label="폴더 일괄 추가", command=self._choose_and_install_directory)
        file_menu.add_separator()
        file_menu.add_command(label="종료", command=self._quit_app)
        menu_bar.add_cascade(label="파일", menu=file_menu)

        library_menu = tk.Menu(menu_bar, tearoff=0)
        library_menu.add_command(label="라이브러리 위치 선택", command=self._choose_library_root)
        library_menu.add_command(label="라이브러리 상태 새로고침", command=self._refresh_library_view)
        library_menu.add_command(label="기존 속성 정리", command=self._normalize_library_properties)
        library_menu.add_command(label="누락 LCSC 자동 채우기", command=self._fill_missing_lcsc_properties)
        library_menu.add_command(label="프로젝트 부품 목록 점검", command=self._inspect_project_parts)
        library_menu.add_command(label="선택 항목 삭제", command=self._delete_selected_library_entries)
        menu_bar.add_cascade(label="라이브러리", menu=library_menu)

        self.watch_menu = tk.Menu(menu_bar, tearoff=0)
        self.watch_menu.add_command(label="감시 시작", command=self._toggle_watch)
        self.watch_menu.add_separator()
        self.watch_menu.add_command(label="수신폴더 설정", command=self._choose_incoming_folder)
        self.watch_menu.add_command(label="백업폴더 설정", command=self._choose_processed_folder)
        menu_bar.add_cascade(label="감시", menu=self.watch_menu)

        settings_menu = tk.Menu(menu_bar, tearoff=0)
        theme_menu = tk.Menu(settings_menu, tearoff=0)
        for theme in AVAILABLE_THEMES:
            theme_menu.add_radiobutton(
                label=theme,
                value=theme,
                variable=self.theme_name,
                command=self._change_theme,
            )
        settings_menu.add_cascade(label="스킨", menu=theme_menu)
        settings_menu.add_separator()
        settings_menu.add_checkbutton(
            label="로그인 시 자동 실행" if sys.platform == "darwin" else "윈도우 시작 시 자동 실행",
            variable=self.autostart_enabled,
            command=self._toggle_autostart_from_menu,
            onvalue=True,
            offvalue=False,
        )
        menu_bar.add_cascade(label="설정", menu=settings_menu)

        help_menu = tk.Menu(menu_bar, tearoff=0)
        help_menu.add_command(label="업데이트 확인", command=self._check_for_update)
        help_menu.add_command(label="버전 정보", command=self._show_version_info)
        menu_bar.add_cascade(label="도움말", menu=help_menu)

        self.config(menu=menu_bar)

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=(10, 8, 10, 0))
        self.root_frame = root
        root.pack(fill=tk.BOTH, expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        form = ttk.Frame(root, style="Toolbar.TFrame", padding=(0, 0, 0, 5))
        form.grid(row=0, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="ZIP", style="Toolbar.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.zip_entry = ttk.Entry(form, textvariable=self.zip_path, width=1)
        self.zip_entry.grid(row=0, column=1, sticky="ew", padx=(0, 4), pady=2)
        self.zip_button = ttk.Button(form, text="찾기", style="Secondary.TButton", command=self._choose_zip)
        self.zip_button.grid(row=0, column=2, padx=(0, 4))

        ttk.Label(form, text="라이브러리", style="Toolbar.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 6))
        self.library_entry = ttk.Entry(form, textvariable=self.library_root, width=1)
        self.library_entry.grid(row=1, column=1, sticky="ew", padx=(0, 4), pady=2)
        self.library_button = ttk.Button(form, text="찾기", style="Secondary.TButton", command=self._choose_library_root)
        self.library_button.grid(row=1, column=2, padx=(0, 4))

        actions = ttk.Frame(form, style="Toolbar.TFrame")
        actions.grid(row=0, column=3, rowspan=2, sticky="nsew")
        self.preview_button = ttk.Button(actions, text="미리보기", style="Tool.TButton", command=self._preview)
        self.preview_button.pack(fill=tk.X, pady=2)
        self.install_button = ttk.Button(actions, text="라이브러리 추가", style="Primary.TButton", command=self._install)
        self.install_button.pack(fill=tk.X, pady=2)

        ttk.Label(form, text="LCSC/Mouser", style="Toolbar.TLabel").grid(row=2, column=0, sticky="w", padx=(0, 6))
        self.easyeda_entry = ttk.Entry(form, textvariable=self.easyeda_query)
        self.easyeda_entry.grid(row=2, column=1, columnspan=2, sticky="ew", padx=(0, 4), pady=2)
        self.easyeda_button = ttk.Button(form, text="EasyEDA 가져오기", style="Tool.TButton", command=self._import_easyeda)
        self.easyeda_button.grid(row=2, column=3, sticky="ew", pady=2)

        content = ttk.PanedWindow(root, orient=tk.HORIZONTAL)
        content.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.after(150, lambda: content.sashpos(0, int(content.winfo_width() * 0.44)))

        library_card = ttk.Frame(content, style="Card.TFrame", padding=(8, 8, 8, 6))
        library_card.rowconfigure(1, weight=1)
        library_card.columnconfigure(0, weight=1)
        content.add(library_card, weight=4)

        library_header = ttk.Frame(library_card, style="Card.TFrame")
        library_header.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        library_header.columnconfigure(0, weight=1)
        ttk.Label(library_header, text="라이브러리", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(library_header, textvariable=self.library_status, style="CardTitle.TLabel").grid(row=1, column=0, sticky="w", pady=(2, 4))
        self.refresh_button = ttk.Button(library_header, text="새로고침", style="Tool.TButton", command=self._refresh_library_view)
        self.refresh_button.grid(row=0, column=1, rowspan=2, padx=(0, 4))
        self.delete_button = ttk.Button(library_header, text="선택 삭제", style="Tool.TButton", command=self._delete_selected_library_entries)
        self.delete_button.grid(row=0, column=2, rowspan=2)

        search_row = ttk.Frame(library_card, style="Card.TFrame")
        search_row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 7))
        search_row.columnconfigure(1, weight=1)
        ttk.Label(search_row, text="검색", style="CardTitle.TLabel").grid(row=0, column=0, padx=(0, 7))
        ttk.Entry(search_row, textvariable=self.library_filter).grid(row=0, column=1, sticky="ew")
        self.library_filter.trace_add("write", self._filter_library_view)

        library_columns = ("symbol", "value", "footprint", "fp_ok", "model_ok")
        self.library_table = ttk.Treeview(library_card, columns=library_columns, show="headings")
        self.library_table.heading("symbol", text="심볼")
        self.library_table.heading("value", text="Value")
        self.library_table.heading("footprint", text="Footprint")
        self.library_table.heading("fp_ok", text="FP")
        self.library_table.heading("model_ok", text="3D")
        self.library_table.column("symbol", width=90, minwidth=40, anchor=tk.W)
        self.library_table.column("value", width=90, minwidth=40, anchor=tk.W)
        self.library_table.column("footprint", width=130, minwidth=50, anchor=tk.W)
        self.library_table.column("fp_ok", width=42, minwidth=42, anchor=tk.CENTER, stretch=False)
        self.library_table.column("model_ok", width=42, minwidth=42, anchor=tk.CENTER, stretch=False)
        library_card.rowconfigure(1, weight=0)
        library_card.rowconfigure(2, weight=1)
        self.library_table.grid(row=2, column=0, sticky="nsew")
        self.library_table.tag_configure("alternate", background=THEME_PALETTES.get(self.theme_name.get(), THEME_PALETTES["flatly"])["page_bg"])
        self.library_table.bind("<Configure>", self._schedule_library_column_fit)
        self.library_table.bind("<<TreeviewSelect>>", self._show_selected_library_entry)
        self.library_table.bind("<Double-1>", self._show_library_part_specs)
        library_scroll = ttk.Scrollbar(library_card, orient=tk.VERTICAL, command=self.library_table.yview)
        library_scroll.grid(row=2, column=1, sticky="ns")
        self.library_table.configure(yscrollcommand=library_scroll.set)

        preview_card = ttk.Frame(content, style="Card.TFrame", padding=(8, 8, 8, 6))
        preview_card.rowconfigure(0, weight=1)
        preview_card.columnconfigure(0, weight=1)
        content.add(preview_card, weight=3)
        work_tabs = ttk.Notebook(preview_card)
        work_tabs.grid(row=0, column=0, sticky="nsew")
        self.work_tabs = work_tabs
        detail_tab = ttk.Frame(work_tabs, style="Card.TFrame", padding=4)
        detail_tab.columnconfigure(0, weight=1)
        detail_tab.rowconfigure(1, weight=1)
        work_tabs.add(detail_tab, text="파트 상세")

        detail_header = ttk.Frame(detail_tab, style="Card.TFrame")
        detail_header.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        detail_header.columnconfigure(0, weight=1)
        ttk.Button(detail_header, text="파트 미리보기", command=self._preview_selected_part).grid(row=0, column=1, sticky="e")

        detail_body = ttk.Frame(detail_tab, style="Card.TFrame")
        detail_body.grid(row=1, column=0, sticky="nsew")
        detail_body.rowconfigure(2, weight=1)
        detail_body.columnconfigure(1, weight=1)
        symbol_row = ttk.Frame(detail_header, style="Card.TFrame")
        symbol_row.grid(row=0, column=0, sticky="ew")
        symbol_row.columnconfigure(0, weight=1)
        self.symbol_value_label = ttk.Label(symbol_row, textvariable=self.selected_symbol, style="Count.TLabel", cursor="hand2", wraplength=200)
        self.symbol_value_label.grid(row=0, column=0, sticky="w")
        self.symbol_value_label.bind("<Button-1>", self._copy_selected_symbol)
        ttk.Label(detail_body, text="3D 모델", style="CardTitle.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(0, 6))
        self.model_entry = ttk.Entry(detail_body, textvariable=self.detail_model, width=1)
        self.model_entry.grid(row=1, column=1, sticky="ew", pady=(0, 4))

        property_columns = ("name", "value")
        self.property_table = ttk.Treeview(detail_body, columns=property_columns, show="headings", height=10)
        self.property_table.heading("name", text="속성")
        self.property_table.heading("value", text="값")
        self.property_table.column("name", width=105, minwidth=70, anchor=tk.W, stretch=False)
        self.property_table.column("value", width=190, minwidth=70, anchor=tk.W)
        self.property_table.grid(row=2, column=0, columnspan=2, sticky="nsew")
        self.property_table.bind("<<TreeviewSelect>>", self._select_property)
        property_scroll = ttk.Scrollbar(detail_body, orient=tk.VERTICAL, command=self.property_table.yview)
        property_scroll.grid(row=2, column=2, sticky="ns")
        self.property_table.configure(yscrollcommand=property_scroll.set)

        property_editor = ttk.Frame(detail_body, style="Card.TFrame")
        property_editor.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        property_editor.columnconfigure(1, weight=1)
        ttk.Label(property_editor, text="속성", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=(0, 6))
        ttk.Entry(property_editor, textvariable=self.property_name, width=8).grid(row=0, column=1, sticky="ew", padx=(0, 4), pady=(0, 4))
        ttk.Button(property_editor, text="추가/수정", style="Secondary.TButton", command=self._upsert_property).grid(row=0, column=2, padx=(0, 6), pady=(0, 6))
        ttk.Button(property_editor, text="삭제", style="Secondary.TButton", command=self._delete_property).grid(row=0, column=3, padx=(0, 6), pady=(0, 6))
        self.save_detail_button = ttk.Button(property_editor, text="저장", style="Primary.TButton", command=self._save_selected_library_entry)
        self.save_detail_button.grid(row=0, column=4, pady=(0, 6))
        ttk.Label(property_editor, text="값", style="CardTitle.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 6))
        ttk.Entry(property_editor, textvariable=self.property_value, width=1).grid(row=1, column=1, columnspan=4, sticky="ew")

        preview_tab = ttk.Frame(work_tabs, style="Card.TFrame", padding=4)
        preview_tab.rowconfigure(1, weight=1)
        preview_tab.columnconfigure(0, weight=1)
        work_tabs.add(preview_tab, text="ZIP 추가")

        summary = ttk.Frame(preview_tab, style="Card.TFrame")
        summary.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        for column in range(3):
            summary.columnconfigure(column, weight=1)
        self._build_summary_card(summary, 0, "심볼", self.symbol_count)
        self._build_summary_card(summary, 1, "풋프린트", self.footprint_count)
        self._build_summary_card(summary, 2, "3D 모델", self.model_count)

        columns = ("kind", "source", "destination")
        self.items_table = ttk.Treeview(preview_tab, columns=columns, show="headings", height=5)
        self.items_table.heading("kind", text="종류")
        self.items_table.heading("source", text="ZIP 내부 경로")
        self.items_table.heading("destination", text="추가될 위치")
        self.items_table.column("kind", width=78, anchor=tk.CENTER, stretch=False)
        self.items_table.column("source", width=140, minwidth=50, anchor=tk.W)
        self.items_table.column("destination", width=160, minwidth=50, anchor=tk.W)
        self.items_table.grid(row=1, column=0, sticky="nsew")
        self.drop_target = self.items_table

        y_scroll = ttk.Scrollbar(preview_tab, orient=tk.VERTICAL, command=self.items_table.yview)
        y_scroll.grid(row=1, column=1, sticky="ns")
        self.items_table.configure(yscrollcommand=y_scroll.set)

        batch_tab = ttk.Frame(work_tabs, style="Card.TFrame", padding=4)
        batch_tab.rowconfigure(0, weight=1)
        batch_tab.columnconfigure(0, weight=1)
        work_tabs.add(batch_tab, text="일괄 결과")

        batch_columns = ("zip", "status", "message")
        self.batch_table = ttk.Treeview(batch_tab, columns=batch_columns, show="headings", height=5)
        self.batch_table.heading("zip", text="ZIP")
        self.batch_table.heading("status", text="상태")
        self.batch_table.heading("message", text="메시지")
        self.batch_table.column("zip", width=140, minwidth=60, anchor=tk.W)
        self.batch_table.column("status", width=70, anchor=tk.CENTER, stretch=False)
        self.batch_table.column("message", width=180, minwidth=60, anchor=tk.W)
        self.batch_table.grid(row=0, column=0, sticky="nsew")
        batch_scroll = ttk.Scrollbar(batch_tab, orient=tk.VERTICAL, command=self.batch_table.yview)
        batch_scroll.grid(row=0, column=1, sticky="ns")
        self.batch_table.configure(yscrollcommand=batch_scroll.set)

        from .tk_parts import PartsPanel
        self.parts_panel = PartsPanel(work_tabs, self._import_search_part)
        work_tabs.add(self.parts_panel, text="부품찾기")

        status_bar = ttk.Frame(root, style="Status.TFrame")
        status_bar.grid(row=2, column=0, sticky="ew", pady=(3, 0))
        status_bar.columnconfigure(0, weight=3)
        status_bar.columnconfigure(1, weight=1)
        ttk.Label(status_bar, textvariable=self.status, style="StatusCell.TLabel", anchor=tk.W).grid(row=0, column=0, sticky="ew")
        ttk.Label(status_bar, textvariable=self.watch_status, style="StatusCell.TLabel", anchor=tk.W).grid(row=0, column=1, sticky="ew")

    def _build_summary_card(self, parent: ttk.Frame, column: int, title: str, value: tk.StringVar) -> None:
        card = ttk.Frame(parent, style="Card.TFrame", padding=(2, 1))
        card.grid(row=0, column=column, sticky="ew", padx=(0 if column == 0 else 6, 0 if column == 2 else 6))
        ttk.Label(card, text=title, style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Label(card, textvariable=value, style="Count.TLabel").pack(side=tk.RIGHT)

    def _choose_zip(self) -> None:
        path = filedialog.askopenfilename(
            title="KiCad 파일이 들어있는 ZIP 선택",
            filetypes=[("ZIP 파일", "*.zip"), ("모든 파일", "*.*")],
        )
        if path:
            self.zip_path.set(path)

    def _register_drop_targets(self) -> None:
        if not self.dnd_enabled or DND_FILES is None:
            return

        for widget in (self.root_frame, self.zip_entry, self.drop_target):
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<Drop>>", self._drop_zip)

    def _drop_zip(self, event) -> str:
        paths = [Path(path) for path in self.tk.splitlist(event.data)]
        zip_paths = dropped_zip_paths(paths)

        if len(zip_paths) != 1:
            messagebox.showerror("확인 필요", "ZIP 파일 하나만 끌어서 놓아주세요.")
            return COPY

        self.zip_path.set(zip_paths[0])
        if self.library_root.get():
            self._preview()
        else:
            self.status.set("ZIP 파일을 받았습니다. 라이브러리 위치를 선택하세요.")

        return COPY

    def _choose_library_root(self) -> None:
        path = filedialog.askdirectory(title="사내 KiCad 라이브러리 위치 선택")
        if path:
            self.library_root.set(path)
            self._save_current_settings()
            self._refresh_library_view()

    def _choose_incoming_folder(self) -> None:
        if self.watch_enabled:
            messagebox.showerror("확인 필요", "감시 중에는 수신폴더를 변경할 수 없습니다.")
            return

        path = filedialog.askdirectory(title="수신폴더 선택", initialdir=str(self.watch_folders.incoming))
        if path:
            incoming = Path(path)
            incoming.mkdir(parents=True, exist_ok=True)
            self.watch_folders = WatchFolders(incoming, self.watch_folders.processed)
            self._save_current_settings()
            self.watch_status.set("수신폴더 설정 완료")

    def _choose_processed_folder(self) -> None:
        if self.watch_enabled:
            messagebox.showerror("확인 필요", "감시 중에는 백업폴더를 변경할 수 없습니다.")
            return

        path = filedialog.askdirectory(title="백업폴더 선택", initialdir=str(self.watch_folders.processed))
        if path:
            processed = Path(path)
            processed.mkdir(parents=True, exist_ok=True)
            self.watch_folders = WatchFolders(self.watch_folders.incoming, processed)
            self._save_current_settings()
            self.watch_status.set("백업폴더 설정 완료")

    def _preview(self) -> None:
        self._run_job(self._preview_job)

    def _install(self) -> None:
        if not messagebox.askyesno("추가 확인", "선택한 ZIP 파일의 KiCad 자산을 라이브러리에 추가할까요?"):
            return
        self._run_job(self._install_job)

    def _import_easyeda(self) -> None:
        query = self.easyeda_query.get().strip()
        if not query:
            messagebox.showerror("확인 필요", "LCSC 번호, Mouser 번호 또는 제조사 부품번호를 입력하세요.")
            return

        library_root = Path(self.library_root.get())
        if not library_root.exists() or not library_root.is_dir():
            messagebox.showerror("확인 필요", "존재하는 라이브러리 폴더를 선택하세요.")
            return

        if not messagebox.askyesno("EasyEDA 가져오기", f"{query} 부품을 EasyEDA/JLCPCB에서 가져올까요?"):
            return

        self._save_current_settings()
        self.status.set(f"EasyEDA 검색 중: {query}")
        self._set_busy(True)
        thread = threading.Thread(target=self._easyeda_import_job, args=(query, library_root), daemon=True)
        thread.start()

    def _choose_and_install_directory(self) -> None:
        try:
            library_root = Path(self.library_root.get())
            if not library_root.exists() or not library_root.is_dir():
                raise CollectorError("존재하는 라이브러리 폴더를 선택하세요.")
            self._save_current_settings()
        except CollectorError as exc:
            messagebox.showerror("확인 필요", str(exc))
            return

        path = filedialog.askdirectory(title="ZIP 파일이 들어있는 폴더 선택")
        if not path:
            return

        if not messagebox.askyesno("일괄 추가 확인", "선택한 폴더의 ZIP 파일들을 순서대로 라이브러리에 추가할까요?"):
            return

        self.batch_directory.set(path)
        self.status.set("일괄 추가 처리 중입니다.")
        self._set_busy(True)
        thread = threading.Thread(target=self._batch_install_job, args=(Path(path), library_root), daemon=True)
        thread.start()

    def _toggle_watch(self) -> None:
        if self.watch_enabled:
            self.watch_enabled = False
            self._set_watch_menu_label()
            self.watch_status.set("감시 중지")
            return

        if not self.library_root.get().strip():
            messagebox.showerror("확인 필요", "감시를 시작하려면 먼저 라이브러리 폴더를 선택하세요.")
            return

        library_root = Path(self.library_root.get())
        if not library_root.exists() or not library_root.is_dir():
            messagebox.showerror("확인 필요", "감시를 시작하려면 먼저 라이브러리 폴더를 선택하세요.")
            return

        self._save_current_settings()
        self.watch_enabled = True
        self._set_watch_menu_label()
        self.watch_status.set("감시 중")
        self._poll_watch_folder()

    def _set_watch_menu_label(self) -> None:
        if hasattr(self, "watch_menu"):
            label = "감시 중지" if self.watch_enabled else "감시 시작"
            self.watch_menu.entryconfigure(0, label=label)

    def _toggle_watch_from_tray(self) -> None:
        self.after(0, self._toggle_watch)

    def _toggle_autostart_from_tray(self) -> None:
        def toggle() -> None:
            try:
                enabled = not is_autostart_enabled()
                set_autostart_enabled(enabled)
                self.autostart_enabled.set(enabled)
            except AutostartError as exc:
                messagebox.showerror("자동 실행 설정 실패", str(exc))
        self.after(0, toggle)

    def _toggle_autostart_from_menu(self) -> None:
        try:
            set_autostart_enabled(self.autostart_enabled.get())
        except AutostartError as exc:
            self.autostart_enabled.set(_safe_autostart_enabled())
            messagebox.showerror("자동 실행 설정 실패", str(exc))

    def _show_version_info(self) -> None:
        messagebox.showinfo("버전 정보", f"KiCad Parts Collector\n현재 버전: {APP_VERSION}")

    def _check_for_update(self) -> None:
        if self.update_busy:
            return
        self.update_busy = True
        self.status.set("업데이트 확인 중입니다.")
        thread = threading.Thread(target=self._check_for_update_job, daemon=True)
        thread.start()

    def _check_for_update_job(self) -> None:
        try:
            release = fetch_latest_release()
        except UpdateError as exc:
            self.after(0, self._update_failed, exc)
            return

        self.after(0, self._handle_update_release, release)

    def _handle_update_release(self, release) -> None:
        if not is_newer_version(release.version, APP_VERSION):
            self.update_busy = False
            self.status.set("최신 버전입니다.")
            messagebox.showinfo("업데이트 확인", f"현재 최신 버전입니다.\n현재 버전: {APP_VERSION}")
            return

        notes = release.body.strip()
        if len(notes) > 400:
            notes = notes[:400] + "..."
        message = f"새 버전이 있습니다.\n\n현재 버전: {APP_VERSION}\n최신 버전: {release.version}"
        if notes:
            message += f"\n\n{notes}"
        message += "\n\n다운로드하고 설치할까요?"
        if not messagebox.askyesno("업데이트 확인", message):
            self.update_busy = False
            self.status.set("업데이트 취소")
            return

        self.status.set("업데이트 다운로드 중입니다.")
        thread = threading.Thread(target=self._download_update_job, args=(release,), daemon=True)
        thread.start()

    def _download_update_job(self, release) -> None:
        try:
            downloaded_exe = download_release_asset(
                release.asset, lambda received, total: self.after(0, self.status.set, download_progress_text(received, total))
            )
        except UpdateError as exc:
            self.after(0, self._update_failed, exc)
            return

        self.after(0, self._install_update, downloaded_exe)

    def _update_failed(self, error: UpdateError) -> None:
        self.update_busy = False
        self.status.set("업데이트 실패")
        messagebox.showerror("업데이트 실패", str(error))

    def _install_update(self, downloaded_exe: Path) -> None:
        self.status.set("업데이트 다운로드 및 검증 완료")
        if not getattr(sys, "frozen", False):
            self.update_busy = False
            self.status.set("업데이트 다운로드 완료")
            messagebox.showinfo("업데이트 다운로드 완료", f"개발 실행 중에는 자동 교체를 건너뜁니다.\n다운로드 위치: {downloaded_exe}")
            return

        install_message = "업데이트 설치 파일을 열고 앱을 종료할까요?" if sys.platform == "darwin" else "업데이트 설치를 위해 앱을 종료하고 다시 시작할까요?"
        if not messagebox.askyesno("업데이트 설치", install_message):
            self.update_busy = False
            self.status.set("업데이트 설치 대기")
            return

        try:
            self.status.set("업데이트 설치 준비 중…")
            self.update_idletasks()
            install_downloaded_update(downloaded_exe, Path(sys.executable))
        except UpdateError as exc:
            self._update_failed(exc)
            return

        self._quit_app()

    def _poll_watch_folder(self) -> None:
        if not self.watch_enabled:
            return

        library_root = Path(self.library_root.get())
        if library_root.exists() and library_root.is_dir():
            results = process_watch_folder(library_root, self.watch_folders)
            if results:
                self._show_batch_results(results)
                self._notify("KiCad Parts Collector", f"자동 추가 완료: {len(results)}개 ZIP 처리")
                self.watch_enabled = True
                self._set_watch_menu_label()
                self.watch_status.set("감시 중")

        self.after(2000, self._poll_watch_folder)

    def _run_job(self, job) -> None:
        try:
            zip_path, library_root = self._validated_paths()
        except CollectorError as exc:
            messagebox.showerror("확인 필요", str(exc))
            return

        self.status.set("처리 중입니다.")
        self._set_busy(True)
        thread = threading.Thread(target=job, args=(zip_path, library_root), daemon=True)
        thread.start()

    def _preview_job(self, zip_path: Path, library_root: Path) -> None:
        try:
            items = build_install_plan(zip_path, library_root)
            self.after(0, self._show_items, "미리보기 완료", items)
        except CollectorError as exc:
            self.after(0, self._show_error, exc)

    def _install_job(self, zip_path: Path, library_root: Path) -> None:
        try:
            items = install_zip(zip_path, library_root, fill_lcsc=True)
            self.after(0, self._show_items, "추가 완료", items)
        except CollectorError as exc:
            self.after(0, self._show_error, exc)

    def _batch_install_job(self, zip_directory: Path, library_root: Path) -> None:
        try:
            results = install_zip_directory(zip_directory, library_root, fill_lcsc=True)
            self.after(0, self._show_batch_results, results)
        except CollectorError as exc:
            self.after(0, self._show_error, exc)

    def _easyeda_import_job(self, query: str, library_root: Path) -> None:
        try:
            items = import_easyeda_query(query, library_root)
            self.after(0, self._show_items, f"EasyEDA 가져오기 완료: {query}", items)
        except CollectorError as exc:
            self.after(0, self._show_error, exc)

    def _validated_paths(self) -> tuple[Path, Path]:
        zip_path = Path(self.zip_path.get())
        library_root = Path(self.library_root.get())

        if not zip_path.is_file():
            raise CollectorError("ZIP 파일을 선택하세요.")
        if zip_path.suffix.lower() != ".zip":
            raise CollectorError("ZIP 파일만 처리할 수 있습니다.")
        if not library_root.exists() or not library_root.is_dir():
            raise CollectorError("존재하는 라이브러리 폴더를 선택하세요.")

        self._save_current_settings()
        return zip_path, library_root

    def _show_items(self, title: str, items) -> None:
        self.work_tabs.select(1)
        counts = summarize_items(items)
        self.symbol_count.set(str(counts.get("symbol", 0)))
        self.footprint_count.set(str(counts.get("footprint", 0)))
        self.model_count.set(str(counts.get("3d_model", 0)))

        self.items_table.delete(*self.items_table.get_children())
        for item in items:
            self.items_table.insert("", tk.END, values=(self._kind_label(item.kind), item.source, item.destination))

        self.status.set(title)
        if title == "추가 완료":
            self._notify("KiCad Parts Collector", "라이브러리 추가가 완료되었습니다.")
        self._set_busy(False)
        self._refresh_library_view()

    def _show_error(self, error: Exception) -> None:
        self.status.set("처리 실패")
        self._set_busy(False)
        messagebox.showerror("처리 실패", str(error))

    def _show_batch_results(self, results) -> None:
        self.work_tabs.select(2)
        self.batch_table.delete(*self.batch_table.get_children())
        ok_count = 0
        for result in results:
            status = "OK" if result.ok else "실패"
            if result.ok:
                ok_count += 1
            self.batch_table.insert("", tk.END, values=(result.zip_path.name, status, result.message))

        self.status.set(f"일괄 추가 완료: 성공 {ok_count}개 / 실패 {len(results) - ok_count}개")
        if ok_count:
            self._notify("KiCad Parts Collector", f"라이브러리 추가 완료: 성공 {ok_count}개 / 실패 {len(results) - ok_count}개")
        self._set_busy(False)
        self._refresh_library_view()

    def _refresh_library_view(self) -> None:
        library_root = Path(self.library_root.get())
        if not library_root.exists() or not library_root.is_dir():
            return

        try:
            entries = scan_library(library_root)
        except CollectorError as exc:
            self.library_status.set(f"라이브러리 상태: {exc}")
            self.library_table.delete(*self.library_table.get_children())
            self.library_entries = {}
            self._clear_entry_detail()
            return

        self.library_entries = {entry.symbol: entry for entry in entries}
        self._filter_library_view()

    def _filter_library_view(self, *_args) -> None:
        query = self.library_filter.get().strip().casefold()
        entries = list(self.library_entries.values())
        visible = [entry for entry in entries if not query or any(
            query in value.casefold() for value in (entry.symbol, entry.value, entry.footprint))]
        selected = self.library_table.selection()
        self.library_table.delete(*self.library_table.get_children())
        for index, entry in enumerate(visible):
            fp_status = "OK" if entry.footprint_ok else "누락"
            model_status = "OK" if entry.model_ok else "누락"
            self.library_table.insert(
                "",
                tk.END,
                iid=entry.symbol,
                values=(entry.symbol, entry.value, entry.footprint, fp_status, model_status),
                tags=("alternate",) if index % 2 else (),
            )
        for symbol in selected:
            if self.library_table.exists(symbol):
                self.library_table.selection_add(symbol)
        broken = sum(not entry.footprint_ok or not entry.model_ok for entry in entries)
        count = f"{len(visible)}/{len(entries)}개" if query else f"{len(entries)}개"
        self.library_status.set(f"{count} / 문제 {broken}개")
        self._schedule_library_column_fit()

    def _schedule_library_column_fit(self, _event=None) -> None:
        if self.library_resize_job is not None:
            self.after_cancel(self.library_resize_job)
        self.library_resize_job = self.after_idle(self._fit_library_columns)

    def _fit_library_columns(self) -> None:
        self.library_resize_job = None
        width = self.library_table.winfo_width()
        if width <= 1:
            self.library_resize_job = self.after(50, self._fit_library_columns)
            return

        status_width = 42
        available = max(width - (status_width * 2) - 8, 130)
        symbol_width = max(40, available * 3 // 10)
        value_width = max(40, available * 3 // 10)
        footprint_width = max(50, available - symbol_width - value_width)

        self.library_table.column("symbol", width=symbol_width, anchor=tk.W, stretch=False)
        self.library_table.column("value", width=value_width, anchor=tk.W, stretch=False)
        self.library_table.column("footprint", width=footprint_width, anchor=tk.W, stretch=False)
        self.library_table.column("fp_ok", width=status_width, anchor=tk.CENTER, stretch=False)
        self.library_table.column("model_ok", width=status_width, anchor=tk.CENTER, stretch=False)

    def _preview_selected_part(self) -> None:
        entry = self.library_entries.get(self.selected_symbol.get())
        if entry is None:
            messagebox.showinfo("파트 미리보기", "라이브러리에서 파트를 선택해 주세요.", parent=self)
            return
        from .preview_server import open_preview
        open_preview(Path(self.library_root.get()), entry, self)

    def _import_search_part(self, code):
        self.easyeda_query.set(code)
        self._import_easyeda()

    def _show_library_part_specs(self, event):
        if self.library_table.identify_column(event.x) != "#1":
            return
        row = self.library_table.identify_row(event.y)
        entry = self.library_entries.get(row)
        if entry is not None:
            from .parts_search import library_specs
            from .tk_parts import show_specs
            show_specs(self, entry.symbol, library_specs(entry))

    def _show_selected_library_entry(self, _event=None) -> None:
        selected = self.library_table.selection()
        if not selected:
            self._clear_entry_detail()
            return

        symbol = self.library_table.item(selected[0], "values")[0]
        entry = self.library_entries.get(symbol)
        if entry is None:
            self._clear_entry_detail()
            return

        self.selected_symbol.set(entry.symbol)
        self.work_tabs.select(0)
        self.detail_model.set(entry.model)
        self.current_properties = dict(entry.properties)
        self._fill_property_table()

    def _clear_entry_detail(self) -> None:
        self.selected_symbol.set("선택된 파츠 없음")
        self.detail_model.set("")
        self.property_name.set("")
        self.property_value.set("")
        self.current_properties = {}
        if hasattr(self, "property_table"):
            self.property_table.delete(*self.property_table.get_children())

    def _copy_selected_symbol(self, _event=None) -> None:
        symbol = self.selected_symbol.get()
        if symbol == "선택된 파츠 없음":
            return

        self.clipboard_clear()
        self.clipboard_append(symbol)
        self.status.set(f"심볼명 복사 완료: {symbol}")

    def _fill_property_table(self) -> None:
        self.property_table.delete(*self.property_table.get_children())
        for name in ordered_property_names(self.current_properties):
            self.property_table.insert("", tk.END, iid=name, values=(name, self.current_properties[name]))

    def _select_property(self, _event=None) -> None:
        selected = self.property_table.selection()
        if not selected:
            return

        name = selected[0]
        self.property_name.set(name)
        self.property_value.set(self.current_properties.get(name, ""))

    def _upsert_property(self) -> None:
        name = self.property_name.get().strip()
        if not name:
            messagebox.showerror("확인 필요", "속성 이름을 입력하세요.")
            return

        self.current_properties[name] = self.property_value.get()
        self._fill_property_table()

    def _delete_property(self) -> None:
        name = self.property_name.get().strip()
        if not name:
            messagebox.showerror("확인 필요", "삭제할 속성을 선택하세요.")
            return
        if name not in self.current_properties:
            return
        if not messagebox.askyesno("속성 삭제", f"{name} 속성을 삭제할까요?"):
            return

        del self.current_properties[name]
        self.property_name.set("")
        self.property_value.set("")
        self._fill_property_table()

    def _save_selected_library_entry(self) -> None:
        symbol = self.selected_symbol.get()
        if symbol == "선택된 파츠 없음":
            messagebox.showerror("확인 필요", "수정할 파츠를 선택하세요.")
            return
        if "Value" not in self.current_properties:
            messagebox.showerror("확인 필요", "Value 속성은 필요합니다.")
            return

        try:
            entry = update_library_entry(
                Path(self.library_root.get()),
                symbol,
                dict(self.current_properties),
                self.detail_model.get().strip(),
            )
        except CollectorError as exc:
            messagebox.showerror("저장 실패", str(exc))
            return

        self.status.set(f"저장 완료: {entry.symbol}")
        self._refresh_library_view()
        if self.library_table.exists(entry.symbol):
            self.library_table.selection_set(entry.symbol)
            self.library_table.focus(entry.symbol)
            self._show_selected_library_entry()

    def _delete_selected_library_entries(self) -> None:
        selected = list(self.library_table.selection())
        if not selected:
            messagebox.showerror("확인 필요", "삭제할 라이브러리 항목을 선택하세요.")
            return

        symbols = [self.library_table.item(item_id, "values")[0] for item_id in selected]
        if not messagebox.askyesno("삭제 확인", f"선택한 {len(symbols)}개 심볼과 연결된 라이브러리 내부 파일을 삭제할까요?"):
            return

        try:
            result = remove_library_entries(Path(self.library_root.get()), symbols)
        except CollectorError as exc:
            messagebox.showerror("삭제 실패", str(exc))
            return

        self.status.set(f"삭제 완료: 심볼 {result.symbols}개, 풋프린트 {result.footprints}개, 3D 모델 {result.models}개")
        self._refresh_library_view()
        self._clear_entry_detail()

    def _normalize_library_properties(self) -> None:
        library_root = Path(self.library_root.get())
        if not library_root.exists() or not library_root.is_dir():
            messagebox.showerror("확인 필요", "먼저 라이브러리 폴더를 선택하세요.")
            return

        if not messagebox.askyesno(
            "기존 속성 정리",
            "기존 등록 심볼의 공통 속성을 보강할까요?\n원본 속성은 삭제하지 않습니다.",
        ):
            return

        try:
            changed = normalize_library_properties(library_root)
        except CollectorError as exc:
            messagebox.showerror("정리 실패", str(exc))
            return

        self.status.set(f"기존 속성 정리 완료: 변경된 심볼 {changed}개")
        messagebox.showinfo("완료", f"공통 속성이 보강된 심볼: {changed}개")
        self._refresh_library_view()

    def _inspect_project_parts(self) -> None:
        from .project_parts_ui import show_tk
        show_tk(self)

    def _fill_missing_lcsc_properties(self) -> None:
        library_root = Path(self.library_root.get())
        if not library_root.exists() or not library_root.is_dir():
            messagebox.showerror("확인 필요", "먼저 라이브러리 폴더를 선택하세요.")
            return

        if not messagebox.askyesno(
            "LCSC 자동 채우기",
            "LCSC가 비어 있는 심볼을 EasyEDA/JLCPCB에서 정확 매칭으로 검색해 채울까요?\n"
            "찾지 못한 심볼은 빈 LCSC 속성으로 남습니다.",
        ):
            return

        self.status.set("LCSC 자동 채우기 진행 중입니다.")
        self._set_busy(True)
        self._open_lcsc_progress_window()
        thread = threading.Thread(target=self._fill_missing_lcsc_properties_job, args=(library_root,), daemon=True)
        thread.start()

    def _fill_missing_lcsc_properties_job(self, library_root: Path) -> None:
        try:
            result = fill_missing_lcsc_properties(
                library_root,
                lambda progress: self.after(0, self._update_lcsc_progress_window, progress),
            )
        except Exception as exc:
            self.after(0, self._finish_lcsc_progress_with_error, exc)
            return

        self.after(0, self._finish_lcsc_progress, result)

    def _open_lcsc_progress_window(self) -> None:
        if self.lcsc_progress_window is not None and self.lcsc_progress_window.winfo_exists():
            self.lcsc_progress_window.destroy()

        window = tk.Toplevel(self)
        window.title("LCSC 자동 채우기")
        window.resizable(False, False)
        window.transient(self)
        window.protocol("WM_DELETE_WINDOW", lambda: None)

        frame = ttk.Frame(window, padding=16)
        frame.grid(row=0, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)

        self.lcsc_progress_title = tk.StringVar(value="EasyEDA/JLCPCB에서 정확 매칭 검색 중입니다.")
        self.lcsc_progress_count = tk.StringVar(value="준비 중")
        self.lcsc_progress_symbol = tk.StringVar(value="")
        self.lcsc_progress_result = tk.StringVar(value="값 입력 0개 / 빈 속성 추가 0개")

        ttk.Label(frame, textvariable=self.lcsc_progress_title, style="Field.TLabel").grid(row=0, column=0, sticky="w")
        self.lcsc_progress_bar = ttk.Progressbar(frame, mode="determinate", maximum=1, length=420)
        self.lcsc_progress_bar.grid(row=1, column=0, sticky="ew", pady=(12, 6))
        ttk.Label(frame, textvariable=self.lcsc_progress_count, style="Muted.TLabel").grid(row=2, column=0, sticky="w")
        ttk.Label(frame, textvariable=self.lcsc_progress_symbol, style="Muted.TLabel").grid(row=3, column=0, sticky="w", pady=(4, 0))
        ttk.Label(frame, textvariable=self.lcsc_progress_result, style="Muted.TLabel").grid(row=4, column=0, sticky="w", pady=(4, 0))

        window.update_idletasks()
        x = self.winfo_rootx() + max((self.winfo_width() - window.winfo_width()) // 2, 0)
        y = self.winfo_rooty() + max((self.winfo_height() - window.winfo_height()) // 2, 0)
        window.geometry(f"+{x}+{y}")
        self.lcsc_progress_window = window

    def _update_lcsc_progress_window(self, progress: LcscUpdateProgress) -> None:
        if self.lcsc_progress_window is None or not self.lcsc_progress_window.winfo_exists():
            return

        total = max(progress.total, 1)
        self.lcsc_progress_bar.configure(maximum=total)
        self.lcsc_progress_bar["value"] = progress.current
        self.lcsc_progress_count.set(f"{progress.current} / {progress.total}")
        self.lcsc_progress_symbol.set(f"현재 심볼: {progress.symbol}" if progress.symbol else "검색 대상 확인 중")
        self.lcsc_progress_result.set(f"값 입력 {progress.filled}개 / 빈 속성 추가 {progress.added}개")
        self.status.set(f"LCSC 자동 채우기 진행 중: {progress.current}/{progress.total}")

    def _finish_lcsc_progress(self, result) -> None:
        self._close_lcsc_progress_window()
        self._set_busy(False)
        self.status.set(f"LCSC 자동 채우기 완료: 값 입력 {result.filled}개 / 빈 속성 추가 {result.added}개")
        messagebox.showinfo("완료", f"LCSC 값을 채운 심볼: {result.filled}개\n빈 LCSC 속성을 추가한 심볼: {result.added}개")
        self._refresh_library_view()

    def _finish_lcsc_progress_with_error(self, error: Exception) -> None:
        self._close_lcsc_progress_window()
        self._set_busy(False)
        self.status.set("LCSC 자동 채우기 실패")
        messagebox.showerror("처리 실패", str(error))

    def _close_lcsc_progress_window(self) -> None:
        if self.lcsc_progress_window is not None and self.lcsc_progress_window.winfo_exists():
            self.lcsc_progress_window.destroy()
        self.lcsc_progress_window = None

    def _change_theme(self, _event=None) -> None:
        theme = self.theme_name.get()
        if theme not in AVAILABLE_THEMES:
            return

        self._apply_theme(theme, save=True)

    def _apply_theme(self, theme: str, save: bool) -> None:
        if tb:
            self.style.theme_use(theme)
        self.theme_name.set(theme)
        self._configure_style()
        if save:
            self._save_current_settings()
        self.update_idletasks()

    def _save_current_settings(self) -> None:
        save_settings(
            AppSettings(
                library_root=self.library_root.get().strip(),
                theme=self.theme_name.get(),
                incoming_folder=str(self.watch_folders.incoming),
                processed_folder=str(self.watch_folders.processed),
            )
        )

    def _set_busy(self, busy: bool) -> None:
        self.parts_panel.set_busy(busy)
        state = tk.DISABLED if busy else tk.NORMAL
        self.zip_button.configure(state=state)
        self.zip_entry.configure(state=state)
        self.library_entry.configure(state=state)
        self.library_button.configure(state=state)
        self.easyeda_entry.configure(state=state)
        self.easyeda_button.configure(state=state)
        self.preview_button.configure(state=state)
        self.install_button.configure(state=state)
        self.refresh_button.configure(state=state)
        self.delete_button.configure(state=state)
        self.save_detail_button.configure(state=state)
        self.model_entry.configure(state=state)

    def _on_unmap(self, _event) -> None:
        if self.state() == "iconic" and not self.quitting:
            self.after(0, self._hide_to_tray)

    def _hide_to_tray(self) -> None:
        if pystray is None:
            self.iconify()
            return

        if self.tray_hidden:
            return

        self.tray_hidden = True
        self.withdraw()
        self._notify("KiCad Parts Collector", "시스템 트레이에서 계속 실행 중입니다.")

    def _show_window(self) -> None:
        self.tray_hidden = False
        self.deiconify()
        self.state("normal")
        self.lift()
        self.focus_force()

    def _quit_app(self) -> None:
        self.quitting = True
        self.watch_enabled = False
        if self.tray_icon is not None:
            self.tray_icon.stop()
        _release_single_instance()
        self.destroy()

    def _start_tray_icon(self) -> None:
        if pystray is None:
            return

        image = _tray_image()
        menu = pystray.Menu(
            pystray.MenuItem("열기", lambda _icon, _item: self.after(0, self._show_window), default=True),
            pystray.MenuItem(
                "감시 시작/중지",
                lambda _icon, _item: self._toggle_watch_from_tray(),
                checked=lambda _item: self.watch_enabled,
            ),
            pystray.MenuItem(
                "시작 시 자동 실행",
                lambda _icon, _item: self._toggle_autostart_from_tray(),
                checked=lambda _item: _safe_autostart_enabled(),
            ),
            pystray.MenuItem("종료", lambda _icon, _item: self.after(0, self._quit_app)),
        )
        self.tray_icon = pystray.Icon("KiCadPartsCollector", image, "KiCad Parts Collector", menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def _notify(self, title: str, message: str) -> None:
        if self.tray_icon is None:
            return

        try:
            self.tray_icon.notify(message, title)
        except Exception:
            pass

    def _kind_label(self, kind: str) -> str:
        labels = {
            "symbol": "심볼",
            "footprint": "풋프린트",
            "3d_model": "3D 모델",
        }
        return labels.get(kind, kind)


def main() -> None:
    _set_windows_app_user_model_id()
    if not _acquire_single_instance():
        _show_already_running_message()
        return

    try:
        app = KicadPartsCollectorApp()
        app.mainloop()
    finally:
        _release_single_instance()
