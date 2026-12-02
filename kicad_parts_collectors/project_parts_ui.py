from concurrent.futures import Future
from pathlib import Path
from threading import Thread
from .project_parts import scan_project

COLUMNS = ("참조", "값", "풋프린트", "LCSC", "제조사", "데이터시트", "누락 항목")


def _summary(rows):
    missing = sum(row[-1] != "정상" for row in rows)
    return f"부품 {len(rows)}개 / 누락 {missing}개"


def _start(path):
    future = Future()
    def work():
        try:
            future.set_result(scan_project(Path(path)))
        except Exception as exc:
            future.set_exception(exc)
    Thread(target=work, daemon=True).start()
    return future


def show_tk(parent):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    path = filedialog.askopenfilename(parent=parent, title="KiCad 프로젝트 선택", filetypes=[("KiCad", "*.kicad_pro *.kicad_sch")])
    if not path:
        return
    dialog = tk.Toplevel(parent)
    dialog.title("프로젝트 부품 목록 점검")
    dialog.geometry("1000x520")
    status = tk.StringVar(value="프로젝트를 읽는 중...")
    ttk.Label(dialog, textvariable=status).pack(fill="x", padx=6, pady=6)
    frame = ttk.Frame(dialog)
    frame.pack(fill="both", expand=True)
    table = ttk.Treeview(frame, columns=COLUMNS, show="headings")
    for column, width in zip(COLUMNS, (80, 140, 180, 100, 140, 240, 160)):
        table.heading(column, text=column)
        table.column(column, width=width, minwidth=60)
    ybar = ttk.Scrollbar(frame, command=table.yview)
    xbar = ttk.Scrollbar(frame, orient="horizontal", command=table.xview)
    table.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
    ybar.pack(side="right", fill="y")
    xbar.pack(side="bottom", fill="x")
    table.pack(fill="both", expand=True)
    future = _start(path)
    def poll():
        if not future.done():
            dialog.after(100, poll)
            return
        try:
            rows = future.result()
            for row in rows:
                table.insert("", "end", values=row)
            status.set(_summary(rows))
        except Exception as exc:
            status.set("점검 실패")
            messagebox.showerror("프로젝트 점검 실패", str(exc), parent=dialog)
    dialog.after(100, poll)


def show_qt(parent):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog, QFileDialog, QHeaderView, QLabel, QMessageBox, QTableWidget, QTableWidgetItem, QVBoxLayout
    path, _ = QFileDialog.getOpenFileName(parent, "KiCad 프로젝트 선택", "", "KiCad (*.kicad_pro *.kicad_sch)")
    if not path:
        return
    dialog = QDialog(parent)
    dialog.setWindowTitle("프로젝트 부품 목록 점검")
    dialog.resize(1000, 520)
    layout = QVBoxLayout(dialog)
    status = QLabel("프로젝트를 읽는 중...")
    layout.addWidget(status)
    table = QTableWidget(0, len(COLUMNS))
    table.setHorizontalHeaderLabels(COLUMNS)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    layout.addWidget(table)
    future = _start(path)
    timer = QTimer(dialog)
    def poll():
        if not future.done():
            return
        timer.stop()
        try:
            rows = future.result()
            table.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    table.setItem(i, j, QTableWidgetItem(value))
            status.setText(_summary(rows))
        except Exception as exc:
            status.setText("점검 실패")
            QMessageBox.critical(dialog, "프로젝트 점검 실패", str(exc))
    timer.timeout.connect(poll)
    timer.start(100)
    dialog.exec()
