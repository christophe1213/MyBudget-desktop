"""Champ de date moderne : saisie masquée (JJ/MM/AAAA) + calendrier déroulant, dans la charte de l'interface.

Le champ lit et écrit la même variable (`StringVar`, format JJ/MM/AAAA) que n'importe quel autre champ : les contrôleurs
n'y voient rien. Toute la logique (masque de saisie, validation, grille du mois) est dans `..date_input`, testée sans écran.

  - Saisie : les « / » s'insèrent tout seuls ; en sortant du champ (ou avec Entrée) la date est complétée
    (1/9/2026 -> 01/09/2026) ; une date invalide est remplacée par la dernière date valide.
  - Calendrier : bouton à droite du champ (ou flèche bas) ; flèches de mois, jour du jour entouré, jour choisi en vert,
    « Aujourd'hui » ; se ferme par un clic ailleurs, Échap ou un déplacement de la fenêtre.
  - `on_change` est appelé quand la valeur change vraiment (choix, Entrée, sortie du champ) ; `on_submit` après Entrée.
"""
from __future__ import annotations

import datetime as dt
import tkinter as tk
from typing import Callable, Optional

import customtkinter as ctk

from ..date_input import WEEKDAYS, DateFieldModel, mask_date_text, month_grid, month_title, shift_month
from ..formatting import format_date
from . import theme as t
from .icons import calendar_icon

_CELL_WIDTH, _CELL_HEIGHT = 34, 30
_IGNORED_KEYS = ("Return", "KP_Enter", "Escape", "Down", "Up", "Tab", "ISO_Left_Tab")


def date_entry(parent, variable, width: int = 140, *, height: int = t.CONTROL_HEIGHT, allow_empty: bool = False,
               on_change: Optional[Callable[[], None]] = None, on_submit: Optional[Callable[[], None]] = None):
    """Champ de date avec calendrier. Retourne le cadre à placer (pack / grid) ; `allow_empty` autorise un champ vide."""
    picker = _DatePicker(parent, variable, width, height, allow_empty, on_change, on_submit)
    picker.frame.date_picker = picker      # accès aux méthodes (open, close, pick) pour les tests et le diagnostic
    return picker.frame


class _DatePicker:
    def __init__(self, parent, variable, width: int, height: int, allow_empty: bool,
                 on_change: Optional[Callable[[], None]], on_submit: Optional[Callable[[], None]]):
        self._var = variable
        self._model = DateFieldModel(variable.get(), allow_empty)
        self._on_change, self._on_submit = on_change, on_submit
        self._popup: Optional[tk.Toplevel] = None
        self._view = self._model.month_to_show(variable.get())
        self._days: list = []
        self._title = None
        variable.trace_add("write", lambda *_: self._model.observe(variable.get()))

        self.frame = ctk.CTkFrame(parent, width=max(width, 130), height=height, corner_radius=t.RADIUS_SM,
                                  fg_color=t.WHITE, border_width=1, border_color=t.BORDER)
        self.frame.pack_propagate(False)
        self._button = ctk.CTkButton(self.frame, text="", image=calendar_icon(t.GREEN), width=32,
                                     height=height - 10, corner_radius=6, fg_color="transparent",
                                     hover_color=t.GREEN_LIGHT, command=self.toggle)
        self._button.pack(side="right", padx=(0, 4), pady=4)
        self._entry = ctk.CTkEntry(self.frame, textvariable=variable, height=height - 4, border_width=0,
                                   fg_color=t.WHITE, text_color=t.TEXT, font=t.font(13))
        self._entry.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=2)

        for sequence, handler in (("<KeyRelease>", self._on_key), ("<Return>", self._on_return),
                                  ("<KP_Enter>", self._on_return), ("<FocusIn>", self._on_focus_in),
                                  ("<FocusOut>", self._on_focus_out), ("<Down>", lambda _e: self.open()),
                                  ("<Escape>", lambda _e: self.close())):
            self._entry.bind(sequence, handler)
        self._root = self.frame.winfo_toplevel()
        self._root.bind("<Button-1>", self._on_root_click, add="+")
        self._root.bind("<Configure>", self._on_root_configure, add="+")
        self.frame.bind("<Destroy>", lambda _e: self.close())

    # ---- saisie au clavier ---------------------------------------------------------------------------
    def _on_key(self, event) -> None:
        if event.keysym in _IGNORED_KEYS:
            return
        raw = self._entry.get()
        text, position = mask_date_text(raw, self._entry.index("insert"))
        if text != raw:
            self._var.set(text)
            self._entry.icursor(position)

    def _on_return(self, _event) -> None:
        self._commit()
        self.close()
        if self._on_submit is not None:
            self._on_submit()

    def _on_focus_in(self, _event) -> None:
        self.frame.configure(border_color=t.FOCUS_RING)
        self._model.begin(self._var.get())

    def _on_focus_out(self, _event) -> None:
        self.frame.configure(border_color=t.BORDER)
        self._commit()

    def _commit(self, text: Optional[str] = None) -> None:
        """Valide la saisie (ou `text`) : met la valeur en forme et prévient le contrôleur si elle a changé."""
        result, changed = self._model.commit(self._var.get() if text is None else text)
        if result != self._var.get():
            self._var.set(result)
            self._entry.icursor("end")       # le texte a été complété : le curseur le suit
        if changed and self._on_change is not None:
            self._on_change()

    # ---- calendrier --------------------------------------------------------------------------------
    def toggle(self) -> None:
        self.close() if self._popup is not None else self.open()

    def open(self) -> None:
        if self._popup is not None:
            return
        self._model.begin(self._var.get())
        self._view = self._model.month_to_show(self._var.get())
        top = tk.Toplevel(self._root)
        top.withdraw()
        top.overrideredirect(True)                   # pas de barre de titre : une simple fenêtre flottante
        top.configure(bg=t.BORDER)                   # liseré d'1 pixel
        self._popup = top
        self._build_popup(top)
        self._render()
        top.update_idletasks()
        self._place(top)
        top.deiconify()
        top.lift()
        top.attributes("-topmost", True)
        self._entry.focus_set()                      # Échap fonctionne tant que le calendrier est ouvert

    def close(self) -> None:
        popup, self._popup = self._popup, None
        self._days, self._title = [], None
        if popup is not None:
            try:
                popup.destroy()
            except tk.TclError:
                pass                                 # la fenêtre est déjà détruite

    def pick(self, day: dt.date) -> None:
        self._commit(format_date(day))
        self.close()

    def clear(self) -> None:
        self._commit("")
        self.close()

    def _go_month(self, delta: int) -> None:
        self._view = shift_month(*self._view, delta)
        self._render()

    def _build_popup(self, top) -> None:
        body = ctk.CTkFrame(top, fg_color=t.WHITE, corner_radius=0)
        body.pack(padx=1, pady=1)

        header = ctk.CTkFrame(body, fg_color="transparent")
        header.pack(fill="x", padx=t.SPACE_MD, pady=(t.SPACE_MD, t.SPACE_XS))
        header.grid_columnconfigure(1, weight=1)
        for column, (symbol, delta) in ((0, ("‹", -1)), (2, ("›", 1))):
            ctk.CTkButton(header, text=symbol, width=30, height=30, corner_radius=t.RADIUS_SM, fg_color="transparent",
                          hover_color=t.HOVER, text_color=t.TEXT, font=t.font(18, "bold"),
                          command=lambda d=delta: self._go_month(d)).grid(row=0, column=column)
        self._title = ctk.CTkLabel(header, text="", font=t.font(14, "bold"), text_color=t.TEXT)
        self._title.grid(row=0, column=1)

        grid = ctk.CTkFrame(body, fg_color="transparent")
        grid.pack(padx=t.SPACE_MD)
        for column, name in enumerate(WEEKDAYS):
            ctk.CTkLabel(grid, text=name, width=_CELL_WIDTH, height=24, font=t.font(11, "bold"),
                         text_color=t.MUTED).grid(row=0, column=column, padx=1)
        for index in range(42):
            cell = ctk.CTkButton(grid, text="", width=_CELL_WIDTH, height=_CELL_HEIGHT, corner_radius=t.RADIUS_SM,
                                 border_width=0, fg_color="transparent", hover_color=t.HOVER, text_color=t.TEXT,
                                 font=t.font(12))
            cell.grid(row=1 + index // 7, column=index % 7, padx=1, pady=1)
            self._days.append(cell)

        footer = ctk.CTkFrame(body, fg_color="transparent")
        footer.pack(fill="x", padx=t.SPACE_MD, pady=(t.SPACE_XS, t.SPACE_MD))
        ctk.CTkButton(footer, text="Aujourd'hui", width=90, height=28, corner_radius=t.RADIUS_SM,
                      fg_color="transparent", hover_color=t.GREEN_LIGHT, text_color=t.GREEN, font=t.font(12, "bold"),
                      command=lambda: self.pick(self._model.today())).pack(side="left")
        if self._model.allow_empty:
            ctk.CTkButton(footer, text="Effacer", width=70, height=28, corner_radius=t.RADIUS_SM,
                          fg_color="transparent", hover_color=t.HOVER, text_color=t.MUTED, font=t.font(12),
                          command=self.clear).pack(side="right")

    def _render(self) -> None:
        """Remplit la grille du mois affiché (les 42 boutons sont créés une fois, puis seulement reconfigurés)."""
        year, month = self._view
        self._title.configure(text=month_title(year, month))
        selected = self._model.selected(self._var.get())
        today = self._model.today()
        days = [day for week in month_grid(year, month) for day in week]
        for button, day in zip(self._days, days):
            is_selected, is_today = day == selected, day == today
            if is_selected:
                colors = dict(fg_color=t.GREEN, hover_color=t.GREEN_HOVER, text_color=t.WHITE)
            else:
                colors = dict(fg_color="transparent", hover_color=t.HOVER,
                              text_color=t.TEXT if day.month == month else t.MUTED_LIGHT)
            button.configure(text=str(day.day), border_width=1 if is_today and not is_selected else 0,
                             border_color=t.GREEN, font=t.font(12, "bold" if is_selected or is_today else "normal"),
                             command=lambda d=day: self.pick(d), **colors)

    def _place(self, top) -> None:
        """Sous le champ, ou au-dessus s'il n'y a pas assez de place ; toujours dans l'écran."""
        width, height = top.winfo_reqwidth(), top.winfo_reqheight()
        x = self.frame.winfo_rootx()
        y = self.frame.winfo_rooty() + self.frame.winfo_height() + t.SPACE_XS
        if y + height > top.winfo_screenheight():
            y = max(0, self.frame.winfo_rooty() - height - t.SPACE_XS)
        x = max(0, min(x, top.winfo_screenwidth() - width - t.SPACE_SM))
        top.geometry(f"+{x}+{y}")

    # ---- fermeture automatique ---------------------------------------------------------------------
    def _on_root_click(self, event) -> None:
        """Un clic en dehors du champ ferme le calendrier (les clics dans le calendrier n'arrivent pas jusqu'ici)."""
        if self._popup is None:
            return
        widget, own = str(event.widget), str(self.frame)
        if widget != own and not widget.startswith(own + "."):
            self.close()

    def _on_root_configure(self, event) -> None:
        if self._popup is not None and event.widget is self._root:     # la fenêtre a bougé ou changé de taille
            self.close()
