"""Champ de saisie à autocomplétion : une liste de propositions s'ouvre sous le champ.

  - Elle s'ouvre au clic dans le champ (toutes les propositions, les plus utilisées d'abord), se filtre à chaque frappe, et
    se referme s'il n'y a plus de proposition, au clic ailleurs, avec Échap ou Tab.
  - Flèches haut / bas pour parcourir, Entrée pour choisir (ou, si rien n'est surligné, valider le champ), clic pour choisir.
  - Choisir une proposition remplit le champ (`on_pick` permet de remplir aussi un autre champ, par exemple le montant).

Ce qu'il faut proposer est décidé par `provider` (texte tapé -> propositions) : voir `..suggestions`.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

import customtkinter as ctk

from ..suggestions import Choice
from . import theme as t
from .popup import FloatingPopup
from .widgets import entry

_ROW_HEIGHT = 32
_IGNORED_KEYS = ("Return", "KP_Enter", "Escape", "Down", "Up", "Tab", "ISO_Left_Tab", "Shift_L", "Shift_R",
                 "Control_L", "Control_R", "Alt_L", "Alt_R", "Left", "Right", "Home", "End", "Caps_Lock")


def autocomplete_entry(parent, variable, width: int, provider: Callable[[str], Sequence[Choice]],
                       on_pick: Optional[Callable[[Choice], None]] = None,
                       on_submit: Optional[Callable[[], None]] = None) -> ctk.CTkEntry:
    """Un champ texte ordinaire (même aspect que `entry`) avec des propositions. `on_submit` : appelé par Entrée quand
    aucune proposition n'est surlignée."""
    widget = entry(parent, variable, width)
    widget.autocomplete = _Autocomplete(widget, variable, provider, on_pick, on_submit)   # accès pour les tests
    return widget


class _Autocomplete:
    def __init__(self, widget, variable, provider, on_pick, on_submit):
        self._widget, self._var = widget, variable
        self._provider, self._on_pick, self._on_submit = provider, on_pick, on_submit
        self._popup = FloatingPopup(widget)
        self._choices: list[Choice] = []
        self._rows: list = []
        self._active = -1
        for sequence, handler in (("<Button-1>", lambda _e: widget.after_idle(lambda: self.show(""))),
                                  ("<KeyRelease>", self._on_key), ("<Return>", self._on_return),
                                  ("<KP_Enter>", self._on_return), ("<Down>", lambda _e: self._move(1)),
                                  ("<Up>", lambda _e: self._move(-1)), ("<Escape>", lambda _e: self.close()),
                                  ("<Tab>", lambda _e: self.close()), ("<Destroy>", lambda _e: self.close())):
            widget.bind(sequence, handler)

    # ---- ouverture et filtrage ---------------------------------------------------------------------
    def show(self, typed: Optional[str] = None) -> None:
        """Ouvre (ou met à jour) la liste ; la ferme s'il n'y a rien à proposer. Par défaut elle suit le texte du champ ;
        le clic passe "" pour parcourir toutes les propositions, même si le champ contient déjà une valeur."""
        self._choices = list(self._provider(self._var.get() if typed is None else typed))
        if not self._choices:
            self.close()
            return
        self._active = -1
        self._popup.show(self._build, width=max(self._widget.winfo_width(), 220))

    def close(self) -> None:
        self._popup.close()
        self._rows, self._active = [], -1

    def _build(self, body) -> None:
        self._rows = []
        for index, choice in enumerate(self._choices):
            row = ctk.CTkFrame(body, fg_color="transparent", height=_ROW_HEIGHT, corner_radius=t.RADIUS_SM)
            row.pack(fill="x", padx=t.SPACE_XS, pady=(t.SPACE_XS if index == 0 else 0,
                                                      t.SPACE_XS if index == len(self._choices) - 1 else 0))
            row.pack_propagate(False)
            name = ctk.CTkLabel(row, text=choice.value, anchor="w", font=t.font(13), text_color=t.TEXT)
            name.pack(side="left", padx=(t.SPACE_MD, 0))
            parts = [row, name]
            if choice.detail:
                detail = ctk.CTkLabel(row, text=choice.detail, anchor="e", font=t.font(12), text_color=t.MUTED)
                detail.pack(side="right", padx=(0, t.SPACE_MD))
                parts.append(detail)
            for part in parts:
                part.bind("<Enter>", lambda _e, i=index: self._highlight(i))
                part.bind("<Button-1>", lambda _e, i=index: self.pick(i))
            self._rows.append(row)

    def _highlight(self, index: int) -> None:
        self._active = index
        for position, row in enumerate(self._rows):
            row.configure(fg_color=t.HOVER if position == index else "transparent")

    # ---- clavier ------------------------------------------------------------------------------------
    def _on_key(self, event) -> None:
        if event.keysym not in _IGNORED_KEYS:
            self.show()                          # on a tapé ou effacé quelque chose : la liste suit

    def _move(self, step: int):
        if not self._popup.is_open:
            self.show()
            return "break"
        self._highlight((self._active + step) % len(self._choices) if self._active >= 0
                        else (0 if step > 0 else len(self._choices) - 1))
        return "break"

    def _on_return(self, _event):
        if self._popup.is_open and self._active >= 0:
            self.pick(self._active)
            return "break"                       # Entrée a servi à choisir : elle ne valide pas en plus le formulaire
        self.close()
        if self._on_submit is not None:
            self._on_submit()
        return None

    def pick(self, index: int) -> None:
        choice = self._choices[index]
        self.close()
        self._var.set(choice.value)
        self._widget.icursor("end")
        if self._on_pick is not None:
            self._on_pick(choice)
