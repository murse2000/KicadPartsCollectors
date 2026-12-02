from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
import threading
import tkinter as tk
from tkinter import ttk

from PIL import ImageTk

from .parts_search import PAGE_SIZE, part_specs, search_parts
from .part_photos import THUMB_SIZE, part_thumbnail
from .jlc_details import component_detail, datasheet_url, detail_specs
from .preview_server import open_viewer


def show_specs(parent, title, specs):
    dialog = tk.Toplevel(parent)
    dialog.title(f"부품 상세 스펙 · {title}")
    dialog.geometry("620x460")
    dialog.minsize(400, 300)
    dialog.transient(parent.winfo_toplevel())
    body = ttk.Frame(dialog, padding=6)
    body.pack(fill="both", expand=True)
    body.columnconfigure(0, weight=1)
    body.rowconfigure(0, weight=1)
    table = ttk.Treeview(body, columns=("name", "value"), show="headings")
    table.heading("name", text="항목")
    table.heading("value", text="값")
    table.column("name", width=160, minwidth=80, stretch=False)
    table.column("value", width=380, minwidth=160)
    table.grid(row=0, column=0, sticky="nsew")
    scroll = ttk.Scrollbar(body, command=table.yview)
    scroll.grid(row=0, column=1, sticky="ns")
    table.configure(yscrollcommand=scroll.set)
    value = tk.Text(body, height=4, wrap="word", state="disabled")
    value.grid(row=1, column=0, columnspan=2, sticky="ew", pady=4)
    for name, text in specs:
        table.insert("", "end", values=(name, text))

    def selected(_event):
        selection = table.selection()
        if selection:
            value.configure(state="normal")
            value.delete("1.0", "end")
            value.insert("1.0", table.item(selection[0], "values")[1])
            value.configure(state="disabled")

    table.bind("<<TreeviewSelect>>", selected)
    ttk.Button(body, text="닫기", command=dialog.destroy).grid(row=2, column=0, columnspan=2, sticky="e")
    return dialog


class PartsPanel(ttk.Frame):
    def __init__(self, parent, on_import):
        super().__init__(parent, padding=4)
        self.on_import = on_import
        self.query = tk.StringVar()
        self.status = tk.StringVar(value="JLCPCB 부품 검색")
        self.page, self.total = 1, 0
        self.last_query = ""
        self.rows = []
        self.photo_workers = ThreadPoolExecutor(max_workers=4)
        self.pending_photos = {}
        self.photo_cache = OrderedDict()
        self.photo_poll = None
        self.future = None
        self.external_busy = False
        self.detail_version = 0
        self.detail = None
        self.show_when_ready = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        row = ttk.Frame(self)
        row.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        row.columnconfigure(0, weight=1)
        self.entry = ttk.Entry(row, textvariable=self.query)
        self.entry.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.entry.bind("<Return>", lambda _: self.search(1))
        self.search_button = ttk.Button(row, text="검색", command=lambda: self.search(1))
        self.search_button.grid(row=0, column=1)
        columns = ("componentCode", "componentLibraryType", "componentModelEn", "componentBrandEn",
                   "componentSpecificationEn", "componentTypeEn", "stockCount")
        ttk.Style(self).configure("Photo.Treeview", rowheight=THUMB_SIZE + 4)
        self.table = ttk.Treeview(self, columns=columns, show="tree headings", selectmode="browse", style="Photo.Treeview")
        self.table.heading("#0", text="사진")
        self.table.column("#0", width=58, minwidth=58, stretch=False)
        for key, label, width in zip(columns, ("LCSC", "구분", "부품명", "제조사", "패키지", "카테고리", "재고"),
                                     (85, 68, 160, 120, 95, 130, 75)):
            self.table.heading(key, text=label)
            self.table.column(key, width=width, minwidth=60, stretch=False)
        self.table.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(self, command=self.table.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.table.xview)
        horizontal.grid(row=2, column=0, sticky="ew")
        self.table.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        self.table.bind("<<TreeviewSelect>>", self.selected)
        self.table.bind("<Double-1>", self.details)
        label = ttk.Label(self, textvariable=self.status, wraplength=350)
        label.grid(row=3, column=0, sticky="ew", pady=4)
        self.bind("<Configure>", lambda e: label.configure(wraplength=max(100, e.width-12)))
        actions = ttk.Frame(self)
        actions.grid(row=4, column=0, sticky="ew")
        actions.columnconfigure(1, weight=1)
        self.download = ttk.Button(actions, text="다운로드", command=self.import_part)
        self.download.grid(row=0, column=0)
        self.previous = ttk.Button(actions, text="이전", command=lambda: self.search(self.page-1))
        self.previous.grid(row=0, column=2)
        self.next = ttk.Button(actions, text="다음", command=lambda: self.search(self.page+1))
        self.next.grid(row=0, column=3)
        detail_row = ttk.Frame(self)
        detail_row.grid(row=5, column=0, columnspan=2, sticky="ew")
        detail_row.columnconfigure(0, weight=1)
        self.detail_status = tk.StringVar(value="")
        ttk.Label(detail_row, textvariable=self.detail_status, wraplength=240).grid(row=0, column=0, sticky="w")
        self.spec_button = ttk.Button(detail_row, text="상세 사양", command=self.show_detail, state="disabled")
        self.spec_button.grid(row=0, column=1)
        self.pdf_button = ttk.Button(detail_row, text="데이터시트", command=self.open_pdf, state="disabled")
        self.pdf_button.grid(row=0, column=2)
        self.controls()

    def set_busy(self, busy):
        self.external_busy = busy
        self.controls()

    def controls(self):
        busy = self.external_busy or self.future is not None
        for widget in (self.entry, self.search_button):
            widget.configure(state="disabled" if busy else "normal")
        for widget, enabled in ((self.previous, self.page > 1),
                                (self.next, self.page * PAGE_SIZE < self.total),
                                (self.download, bool(self.table.selection()))):
            widget.configure(state="normal" if enabled and not busy else "disabled")

    def search(self, page):
        if self.external_busy or self.future is not None:
            return
        query = self.query.get().strip() if page == 1 else self.last_query
        if not query:
            self.status.set("검색어를 입력하세요.")
            return
        self.status.set(f"검색 중: {query}")
        self.cancel_photos()
        self.clear_detail()
        self.rows = []
        self.table.delete(*self.table.get_children())
        self.future = Future()
        future = self.future
        self.controls()

        def work():
            try:
                future.set_result(search_parts(query, page))
            except Exception as exc:
                future.set_exception(exc)

        threading.Thread(target=work, daemon=True).start()
        self.after(100, self.finish, query, page)

    def finish(self, query, page):
        if not self.future.done():
            self.after(100, self.finish, query, page)
            return
        try:
            result = self.future.result()
            self.last_query, self.page, self.total = query, page, result["total"]
            self.rows = result["results"]
            for i, part in enumerate(self.rows):
                self.table.insert("", "end", iid=str(i), values=tuple(
                    "—" if part.get(key) is None else str(part[key]) for key in self.table["columns"]))
                group = part.get("componentLibraryType")
                self.table.set(str(i), "componentLibraryType", {"base": "Basic", "expand": "Extended"}.get(group, group or "—"))
                code = part["componentCode"]
                if code in self.photo_cache:
                    self.photo_cache.move_to_end(code)
                    self.table.item(str(i), image=self.photo_cache[code])
                else:
                    self.pending_photos[str(i)] = self.photo_workers.submit(part_thumbnail, part)
            self.update_photos()
            pages = max(1, (self.total + PAGE_SIZE - 1) // PAGE_SIZE)
            self.status.set(f"{query} · {self.total:,}개 · {page}/{pages} 페이지" if self.rows else f"검색 결과 없음: {query}")
        except Exception as exc:
            self.total = 0
            self.page = 1
            self.status.set(f"검색 실패: {exc}")
        finally:
            self.future = None
            self.controls()

    def update_photos(self):
        self.photo_poll = None
        for row, future in list(self.pending_photos.items()):
            if not future.done():
                continue
            del self.pending_photos[row]
            try:
                photo = future.result()
            except Exception:
                # 한 부품의 이미지 오류가 나머지 행의 갱신을 막지 않게 한다.
                photo = None
            if photo is None:
                self.table.item(row, text="–")
                continue
            code = self.rows[int(row)]["componentCode"]
            image = ImageTk.PhotoImage(photo, master=self.table)
            self.photo_cache[code] = image
            self.table.item(row, image=image)
            if len(self.photo_cache) > 128:
                self.photo_cache.popitem(last=False)
        if self.pending_photos:
            self.photo_poll = self.after(80, self.update_photos)

    def cancel_photos(self):
        if self.photo_poll is not None:
            self.after_cancel(self.photo_poll)
            self.photo_poll = None
        for future in self.pending_photos.values():
            future.cancel()
        self.pending_photos.clear()

    def destroy(self):
        self.cancel_photos()
        self.photo_workers.shutdown(wait=False, cancel_futures=True)
        super().destroy()

    def clear_detail(self):
        self.detail_version += 1
        self.detail = None
        self.show_when_ready = False
        self.detail_status.set("")
        self.spec_button.configure(state="disabled")
        self.pdf_button.configure(state="disabled")

    def selected(self, _event=None):
        self.controls()
        self.clear_detail()
        selection = self.table.selection()
        if selection:
            part = self.rows[int(selection[0])]
            self.detail_status.set("JLCPCB 재고·사양 조회 중…")
            self.after(220, self.fetch_detail, self.detail_version, part)

    def fetch_detail(self, version, part):
        if version != self.detail_version:
            return
        future = Future()

        def work():
            try:
                future.set_result(component_detail(part["componentCode"]))
            except Exception as exc:
                future.set_exception(exc)

        def finish():
            selection = self.table.selection()
            if version != self.detail_version or not selection or self.rows[int(selection[0])] is not part:
                return
            if not future.done():
                self.after(100, finish)
                return
            try:
                self.detail = future.result()
            except Exception:
                self.detail_status.set("공식 조회 실패 · 검색 사양만 표시")
            else:
                stock = self.detail.get("stockCount")
                self.table.set(selection[0], "stockCount", "—" if stock is None else stock)
                count = "미제공" if stock is None else f"{stock:,}개" if isinstance(stock, int) else str(stock)
                self.detail_status.set(f"JLCPCB 재고 {count} · {datetime.now():%H:%M}")
            self.spec_button.configure(state="normal")
            self.pdf_button.configure(state="normal" if self.current_pdf() else "disabled")
            if self.show_when_ready:
                self.show_detail()

        threading.Thread(target=work, daemon=True).start()
        self.after(100, finish)

    def current_pdf(self):
        selected = self.table.selection()
        return datasheet_url(self.detail or {}) or (datasheet_url(self.rows[int(selected[0])]) if selected else "")

    def open_pdf(self):
        url = self.current_pdf()
        if url:
            open_viewer(self, url, self.rows[int(self.table.selection()[0])]["componentCode"], datasheet=True)

    def show_detail(self):
        selection = self.table.selection()
        if selection:
            part = self.rows[int(selection[0])]
            rows = detail_specs(self.detail) if self.detail else part_specs(part)
            title = part.get("componentModelEn") or part["componentCode"]
            show_specs(self, title if self.detail else f"{title} (검색 결과)", rows)

    def details(self, event):
        row = self.table.identify_row(event.y)
        if row and not self.external_busy:
            if self.table.selection() == (row,) and str(self.spec_button["state"]) == "normal":
                self.show_detail()
            elif self.table.selection() == (row,):
                self.show_when_ready = True

    def import_part(self):
        selection = self.table.selection()
        if selection and not self.external_busy and self.future is None:
            self.on_import(self.rows[int(selection[0])]["componentCode"])
