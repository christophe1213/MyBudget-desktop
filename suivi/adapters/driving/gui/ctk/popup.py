"""Fenêtre flottante sans barre de titre, ouverte sous un champ : le calendrier des dates et la liste de l'autocomplétion.

Elle se place sous le champ (ou au-dessus s'il n'y a pas de place), reste dans l'écran, et se ferme toute seule quand on
clique ailleurs dans la fenêtre de l'application ou qu'on la déplace. Elle ne prend pas le focus : on continue de taper
dans le champ pendant qu'elle est ouverte.
"""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

import customtkinter as ctk

from . import theme as t


class FloatingPopup:
    """`anchor` : le champ sous lequel s'ouvre la fenêtre ; `inside` : ce qui compte comme « dans le champ »
    (un clic dedans ne la ferme pas ; par défaut, l'ancre elle-même)."""

    def __init__(self, anchor, inside=None):
        self._anchor = anchor
        self._inside = inside if inside is not None else anchor
        self._root = anchor.winfo_toplevel()
        self._top: Optional[tk.Toplevel] = None
        self._body = None
        self._root.bind("<Button-1>", self._on_root_click, add="+")
        self._root.bind("<Configure>", self._on_root_configure, add="+")

    @property
    def is_open(self) -> bool:
        return self._top is not None

    def show(self, build: Callable[[ctk.CTkFrame], None], width: Optional[int] = None) -> None:
        """Ouvre la fenêtre (ou la reconstruit si elle est déjà ouverte) : `build(corps)` y dessine le contenu.
        `width` : largeur imposée en pixels (par défaut, celle du contenu)."""
        first = self._top is None
        if first:
            self._top = tk.Toplevel(self._root)
            self._top.withdraw()
            self._top.overrideredirect(True)             # pas de barre de titre : une simple fenêtre flottante
            self._top.configure(bg=t.BORDER)             # liseré d'1 pixel
            self._body = ctk.CTkFrame(self._top, fg_color=t.WHITE, corner_radius=0)
            self._body.pack(padx=1, pady=1, fill="both", expand=True)
        else:
            for child in self._body.winfo_children():
                child.destroy()
        build(self._body)
        self._top.update_idletasks()
        self._place(width)
        if first:
            self._top.deiconify()
            self._top.lift()
            self._top.attributes("-topmost", True)

    def close(self) -> None:
        top, self._top, self._body = self._top, None, None
        if top is not None:
            try:
                top.destroy()
            except tk.TclError:
                pass                                     # déjà détruite avec la fenêtre principale

    def _place(self, width: Optional[int]) -> None:
        """Sous le champ, ou au-dessus s'il n'y a pas assez de place ; toujours dans l'écran."""
        top = self._top
        w = width if width is not None else top.winfo_reqwidth()
        h = top.winfo_reqheight()
        x = self._anchor.winfo_rootx()
        y = self._anchor.winfo_rooty() + self._anchor.winfo_height() + t.SPACE_XS
        if y + h > top.winfo_screenheight():
            y = max(0, self._anchor.winfo_rooty() - h - t.SPACE_XS)
        x = max(0, min(x, top.winfo_screenwidth() - w - t.SPACE_SM))
        top.geometry(f"{w}x{h}+{x}+{y}" if width is not None else f"+{x}+{y}")

    def _on_root_click(self, event) -> None:
        """Un clic en dehors du champ ferme la fenêtre (les clics dans la fenêtre elle-même n'arrivent pas jusqu'ici)."""
        if self._top is None:
            return
        widget, own = str(event.widget), str(self._inside)
        if widget != own and not widget.startswith(own + "."):
            self.close()

    def _on_root_configure(self, event) -> None:
        if self._top is not None and event.widget is self._root:     # la fenêtre a bougé ou changé de taille
            self.close()
