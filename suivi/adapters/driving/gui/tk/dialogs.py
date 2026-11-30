"""Boîtes de dialogue tkinter (implémentation de `Dialogs`)."""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Optional, Sequence

from ..contract.dto import CoverItem, FieldSpec, TableSection
from ..contract.interfaces import Dialogs
from ..parsing import field_problem

_ALL = ("Tous les fichiers", "*.*")


class TkDialogs(Dialogs):
    def __init__(self, root):
        self._root = root

    def info(self, title: str, message: str) -> None:
        messagebox.showinfo(title, message, parent=self._root)

    def warning(self, title: str, message: str) -> None:
        messagebox.showwarning(title, message, parent=self._root)

    def error(self, title: str, message: str) -> None:
        messagebox.showerror(title, message, parent=self._root)

    def confirm(self, title: str, message: str) -> bool:
        return bool(messagebox.askyesno(title, message, parent=self._root))

    def ask_text(self, title: str, prompt: str, initial: str = "") -> Optional[str]:
        return simpledialog.askstring(title, prompt, initialvalue=initial, parent=self._root)

    def ask_int(self, title: str, prompt: str, initial: int = 0, minimum: int = 0) -> Optional[int]:
        return simpledialog.askinteger(title, prompt, initialvalue=initial, minvalue=minimum,
                                       parent=self._root)

    def ask_choice(self, title: str, prompt: str, choices: Sequence[str], initial: str = "") -> Optional[str]:
        window = tk.Toplevel(self._root)
        window.title(title)
        window.resizable(False, False)
        window.transient(self._root)
        result = {"value": None}
        ttk.Label(window, text=prompt, wraplength=360, justify="left").pack(anchor="w", padx=14, pady=(12, 6))
        variable = tk.StringVar(value=initial if initial in choices else (choices[0] if choices else ""))
        box = ttk.Combobox(window, textvariable=variable, values=list(choices), state="readonly", width=42)
        box.pack(anchor="w", padx=14)
        buttons = ttk.Frame(window)
        buttons.pack(fill="x", padx=14, pady=12)

        def accept():
            result["value"] = variable.get()
            window.destroy()

        ttk.Button(buttons, text="OK", command=accept).pack(side="right")
        ttk.Button(buttons, text="Annuler", command=window.destroy).pack(side="right", padx=(0, 8))
        window.bind("<Return>", lambda _event: accept())
        window.bind("<Escape>", lambda _event: window.destroy())
        window.wait_visibility()
        window.grab_set()
        self._root.wait_window(window)
        return result["value"]

    def ask_covers(self, title: str, heading: str, items: Sequence[CoverItem]) -> Optional[list[str]]:
        window = tk.Toplevel(self._root)
        window.title(title)
        window.resizable(False, False)
        window.transient(self._root)
        result = {"value": None}
        ttk.Label(window, text=heading, font=("Arial", 11, "bold")).pack(anchor="w", padx=14, pady=(12, 2))
        variables = []
        for item in items:
            ttk.Label(window, text=item.message, wraplength=420, justify="left").pack(anchor="w", padx=14, pady=(8, 2))
            variable = tk.StringVar(value=item.selected)
            variables.append(variable)
            if item.options:
                ttk.Label(window, text="Compléter avec :").pack(anchor="w", padx=14)
                ttk.Combobox(window, textvariable=variable, values=list(item.options), state="readonly",
                             width=42).pack(anchor="w", padx=14)
        buttons = ttk.Frame(window)
        buttons.pack(fill="x", padx=14, pady=12)

        def accept():
            result["value"] = [variable.get() for variable in variables]
            window.destroy()

        ttk.Button(buttons, text="Compléter", command=accept).pack(side="right")
        ttk.Button(buttons, text="Annuler", command=window.destroy).pack(side="right", padx=(0, 8))
        window.bind("<Escape>", lambda _event: window.destroy())
        window.wait_visibility()
        window.grab_set()
        self._root.wait_window(window)
        return result["value"]

    def ask_values(self, title: str, heading: str, fields: Sequence[FieldSpec]) -> Optional[list[str]]:
        window = tk.Toplevel(self._root)
        window.title(title)
        window.resizable(False, False)
        window.transient(self._root)
        result = {"value": None}
        ttk.Label(window, text=heading, font=("Arial", 11, "bold")).pack(anchor="w", padx=14, pady=(12, 2))
        variables, entries = [], []
        for spec in fields:
            ttk.Label(window, text=spec.label).pack(anchor="w", padx=14, pady=(8, 2))
            variable = tk.StringVar(value=spec.initial)
            box = ttk.Entry(window, textvariable=variable, width=40)
            box.pack(anchor="w", padx=14)
            variables.append(variable)
            entries.append(box)
        error = ttk.Label(window, text="", foreground="#B91C1C")
        error.pack(anchor="w", padx=14, pady=(4, 0))
        buttons = ttk.Frame(window)
        buttons.pack(fill="x", padx=14, pady=10)

        def accept():
            for spec, variable in zip(fields, variables):
                problem = field_problem(spec.kind, variable.get())
                if problem:
                    error.config(text=f"{spec.label} : {problem}")
                    return
            result["value"] = [variable.get() for variable in variables]
            window.destroy()

        ttk.Button(buttons, text="OK", command=accept).pack(side="right")
        ttk.Button(buttons, text="Annuler", command=window.destroy).pack(side="right", padx=(0, 8))
        window.bind("<Return>", lambda _event: accept())
        window.bind("<Escape>", lambda _event: window.destroy())
        entries[0].focus_set()
        entries[0].select_range(0, "end")
        window.wait_visibility()
        window.grab_set()
        self._root.wait_window(window)
        return result["value"]

    def confirm_sections(self, title: str, heading: str, notes: Sequence[str], sections: Sequence[TableSection],
                         confirm_label: str) -> bool:
        window = tk.Toplevel(self._root)
        window.title(title)
        window.geometry("860x580")
        window.minsize(640, 440)
        window.transient(self._root)
        result = {"value": False}

        def close(value: bool) -> None:
            result["value"] = value
            window.destroy()

        ttk.Label(window, text=heading, font=("Arial", 11, "bold"), wraplength=800).pack(
            anchor="w", padx=14, pady=(12, 4))
        for note in notes:
            ttk.Label(window, text=note, wraplength=800, justify="left",
                      foreground="#B45309" if note.startswith("Attention") else "#555").pack(anchor="w", padx=14)
        buttons = ttk.Frame(window)
        buttons.pack(side="bottom", fill="x", padx=14, pady=10)
        ttk.Button(buttons, text=confirm_label, command=lambda: close(True)).pack(side="right")
        ttk.Button(buttons, text="Annuler", command=lambda: close(False)).pack(side="right", padx=(0, 8))
        book = ttk.Notebook(window)
        book.pack(fill="both", expand=True, padx=14, pady=(10, 0))
        for section in sections:
            page = ttk.Frame(book)
            ids = [f"c{i}" for i in range(len(section.headers))]
            tree = ttk.Treeview(page, columns=ids, show="headings", height=12)
            for i, header in enumerate(section.headers):
                tree.heading(ids[i], text=header, anchor="e" if i in section.right_aligned else "w")
                tree.column(ids[i], width=section.widths[i] if i < len(section.widths) else 120,
                            anchor="e" if i in section.right_aligned else "w")
            for row in section.rows:
                tree.insert("", "end", iid=row.id, values=row.values)
            bar = ttk.Scrollbar(page, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=bar.set)
            tree.pack(side="left", fill="both", expand=True)
            bar.pack(side="right", fill="y")
            book.add(page, text=section.title)
        window.bind("<Escape>", lambda _event: close(False))
        window.protocol("WM_DELETE_WINDOW", lambda: close(False))
        window.wait_visibility()
        window.grab_set()
        self._root.wait_window(window)
        return result["value"]

    def ask_open_file(self, title: str, patterns: Sequence[str] = ()) -> Optional[str]:
        types = ([("Fichiers pris en charge", " ".join(patterns))] if patterns else []) + [_ALL]
        return filedialog.askopenfilename(title=title, filetypes=types, parent=self._root) or None

    def ask_save_file(self, title: str, initial_dir: str, initial_name: str) -> Optional[str]:
        extension = os.path.splitext(initial_name)[1]
        types = ([(f"Fichier {extension}", f"*{extension}")] if extension else []) + [_ALL]
        return filedialog.asksaveasfilename(
            title=title, initialdir=initial_dir, initialfile=initial_name,
            defaultextension=extension, filetypes=types, parent=self._root) or None
