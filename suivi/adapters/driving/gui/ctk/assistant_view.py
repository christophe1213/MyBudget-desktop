"""Page « Assistant » : conversation avec l'assistant budget, exemples de questions, réglages et état de la connexion.

Les appels réseau se font dans un thread à part (`run_in_background`) : la fenêtre reste fluide pendant que l'assistant
réfléchit, et les résultats reviennent dans le fil de l'interface (les widgets ne sont jamais touchés depuis un autre
fil)."""
from __future__ import annotations

import queue
import threading
from typing import Callable, Optional, Sequence

import customtkinter as ctk

from . import theme as t
from ..contract.dto import (ASSISTANT_ALL_WALLETS, MESSAGE_ASSISTANT, MESSAGE_ERROR, MESSAGE_INFO, MESSAGE_TOOLS,
                            MESSAGE_USER, STATUS_ERROR, STATUS_NEUTRAL, STATUS_OK, STATUS_WARNING)
from ..contract.interfaces import AssistantListener, AssistantView
from .widgets import button, combo, entry, label

POLL_MS = 100
BUBBLE_WIDTH = 560
_STATUS_COLORS = {STATUS_NEUTRAL: (t.SURFACE, t.MUTED), STATUS_OK: (t.GREEN_LIGHT, t.GREEN),
                  STATUS_WARNING: (t.AMBER_LIGHT, t.AMBER_DARK), STATUS_ERROR: (t.RED_LIGHT, t.RED)}
_BUBBLES = {   # nature -> (fond, texte, côté)
    MESSAGE_USER: (t.GREEN, t.WHITE, "e"), MESSAGE_ASSISTANT: (t.GREEN_LIGHT, t.TEXT, "w"),
    MESSAGE_ERROR: (t.RED_LIGHT, t.RED, "w"), MESSAGE_INFO: ("transparent", t.MUTED, "w"),
    MESSAGE_TOOLS: (t.SURFACE, t.MUTED, "w")}


class CtkAssistantView(AssistantView):
    def __init__(self, parent):
        self._parent = parent
        self._listener: Optional[AssistantListener] = None
        self._question = ctk.StringVar()
        self._scope = ctk.StringVar(value=ASSISTANT_ALL_WALLETS)
        self._url = ctk.StringVar()
        self._token = ctk.StringVar()
        self._send_labels = ctk.BooleanVar(value=False)
        self._use_tools = ctk.BooleanVar(value=True)
        self._show_token = ctk.BooleanVar(value=False)
        self._quick: Sequence[str] = ()
        self._has_messages = False
        self._waiting = None            # la bulle « l'assistant réfléchit… » tant qu'une réponse est attendue

        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(2, weight=1)           # la conversation prend toute la hauteur disponible

        # --- barre d'état : connexion, test, réglages, nouvelle conversation ---
        bar = ctk.CTkFrame(parent, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        # les boutons d'abord : un long message d'état ne doit jamais les écraser
        button(bar, "Nouvelle conversation", lambda: self._act("on_new_conversation"), "ghost", 170).pack(side="right")
        button(bar, "Réglages", self._toggle_settings, "ghost", 90).pack(side="right", padx=(0, 4))
        button(bar, "Vérifier la connexion", lambda: self._act("on_check_connection"), "secondary", 175).pack(
            side="right", padx=(0, 6))
        self._status = ctk.CTkLabel(bar, text="", anchor="w", justify="left", wraplength=420, font=t.font(12),
                                    corner_radius=8, padx=12, pady=6)
        self._status.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.show_status("", STATUS_NEUTRAL)

        # --- réglages (repliés tant que l'assistant est configuré) ---
        self._settings = ctk.CTkFrame(parent, fg_color=t.SURFACE, corner_radius=t.RADIUS_MD)
        grid = ctk.CTkFrame(self._settings, fg_color="transparent")
        grid.pack(fill="x", padx=16, pady=(14, 4))
        label(grid, "Adresse de l'assistant (https://…)", "muted").grid(row=0, column=0, sticky="w")
        entry(grid, self._url, 380).grid(row=1, column=0, sticky="w", padx=(0, 16))
        label(grid, "Jeton de cet appareil", "muted").grid(row=0, column=1, sticky="w")
        self._token_entry = entry(grid, self._token, 260)
        self._token_entry.configure(show="•")
        self._token_entry.grid(row=1, column=1, sticky="w")
        checkbox = dict(fg_color=t.GREEN, hover_color=t.GREEN_HOVER, border_color=t.BORDER, border_width=2)
        ctk.CTkCheckBox(grid, text="Afficher", variable=self._show_token, command=self._apply_token_visibility,
                        font=t.font(12), text_color=t.MUTED, width=70, **checkbox).grid(row=1, column=2, padx=(10, 0))
        ctk.CTkCheckBox(self._settings, text="Inclure les libellés des transactions dans les questions",
                        variable=self._send_labels, font=t.font(13), text_color=t.TEXT, **checkbox).pack(
            anchor="w", padx=16, pady=(6, 2))
        ctk.CTkCheckBox(self._settings, text="Autoriser l'assistant à consulter l'historique (un mois, une période)",
                        variable=self._use_tools, font=t.font(13), text_color=t.TEXT, **checkbox).pack(
            anchor="w", padx=16, pady=(2, 2))
        label(self._settings, "Toujours envoyés pour répondre : soldes, budgets du mois, dépenses par catégorie sur 12 mois "
                              "et transactions récentes. Si la consultation est autorisée, l'assistant peut en plus "
                              "demander un mois ou une période précise (« mes dépenses de mai ») : seul ce résultat "
                              "part, jamais toute la base, et vous voyez « Données consultées ». Les libellés "
                              "(ex. « Taxi-be ») ne partent que si la case ci-dessus est cochée. Le jeton reste sur "
                              "ce poste.", "muted", wraplength=760).pack(anchor="w", padx=16, pady=(0, 6))
        button(self._settings, "Enregistrer", lambda: self._act("on_save_settings"), "primary", 120).pack(
            anchor="w", padx=16, pady=(0, 14))
        self._settings.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self._settings.grid_remove()                    # replié : grid() le fait réapparaître à la même place

        # --- conversation ---
        self._conversation = ctk.CTkScrollableFrame(parent, fg_color=t.WHITE, border_width=1, border_color=t.BORDER,
                                                    corner_radius=t.RADIUS_MD)
        self._conversation.grid(row=2, column=0, sticky="nsew")

        self._chips = ctk.CTkFrame(parent, fg_color="transparent")
        self._chips.grid(row=3, column=0, sticky="ew", pady=(8, 0))

        # --- saisie ---
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        self._scope_combo = combo(row, self._scope, 190)
        self._scope_combo.pack(side="left", padx=(0, 8))
        self._entry = entry(row, self._question, 300)
        self._entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._entry.bind("<Return>", lambda _e: self._act("on_send"))
        self._send = button(row, "Envoyer", lambda: self._act("on_send"), "primary", 110)
        self._send.pack(side="left")
        label(parent, "Les réponses viennent d'une IA à partir de vos données : elles peuvent comporter des erreurs et "
                      "ne remplacent pas l'avis d'un conseiller financier.", "muted", wraplength=820).grid(
            row=5, column=0, sticky="w", pady=(6, 0))

    # ---- AssistantView -------------------------------------------------------------------------------------
    def set_listener(self, listener: AssistantListener) -> None:
        self._listener = listener

    def _act(self, name: str, *args) -> None:
        if self._listener is not None:
            getattr(self._listener, name)(*args)

    def show_settings(self, url: str, token: str, send_labels: bool, use_tools: bool) -> None:
        self._url.set(url)
        self._token.set(token)
        self._send_labels.set(send_labels)
        self._use_tools.set(use_tools)
        if not url or not token:
            self._open_settings(True)         # pas encore configuré : on montre où le faire

    def get_settings(self) -> tuple[str, str, bool, bool]:
        return self._url.get(), self._token.get(), bool(self._send_labels.get()), bool(self._use_tools.get())

    def _toggle_settings(self) -> None:
        self._open_settings(not self._settings.winfo_ismapped())

    def _open_settings(self, opened: bool) -> None:
        if opened:
            self._settings.grid()
        else:
            self._settings.grid_remove()

    def _apply_token_visibility(self) -> None:
        self._token_entry.configure(show="" if self._show_token.get() else "•")

    def show_scopes(self, names: Sequence[str]) -> None:
        values = list(names) or [ASSISTANT_ALL_WALLETS]
        self._scope_combo.configure(values=values)
        if self._scope.get() not in values:
            self._scope.set(values[0])

    def get_scope(self) -> str:
        return self._scope.get()

    def show_quick_questions(self, questions: Sequence[str]) -> None:
        self._quick = tuple(questions)
        if not self._has_messages:
            self._render_chips(self._quick)

    def show_suggestions(self, items: Sequence[str]) -> None:
        self._render_chips(tuple(items) if items else (() if self._has_messages else self._quick))

    def _render_chips(self, texts: Sequence[str]) -> None:
        for child in self._chips.winfo_children():
            child.destroy()
        for index, text in enumerate(texts):
            ctk.CTkButton(self._chips, text=text, height=30, corner_radius=15, fg_color=t.GREEN_LIGHT,
                          hover_color=t.HOVER, text_color=t.GREEN, font=t.font(12),
                          command=lambda q=text: self._act("on_pick_question", q)).grid(
                row=index // 2, column=index % 2, sticky="w", padx=(0, 8), pady=2)

    def get_question(self) -> str:
        return self._question.get()

    def clear_question(self) -> None:
        self._question.set("")

    def add_message(self, kind: str, text: str, meta: str = "") -> None:
        if kind != MESSAGE_INFO:
            self._has_messages = True            # un simple message d'accueil ne remplace pas les exemples de questions
        self._remove_waiting()
        background, foreground, side = _BUBBLES.get(kind, _BUBBLES[MESSAGE_INFO])
        row = ctk.CTkFrame(self._conversation, fg_color="transparent")
        row.pack(fill="x", pady=4)
        ctk.CTkLabel(row, text=text, wraplength=BUBBLE_WIDTH, justify="left", anchor="w", font=t.font(13),
                     text_color=foreground, fg_color=background, corner_radius=14, padx=14, pady=9).pack(
            anchor=side, padx=10)
        if meta:
            ctk.CTkLabel(row, text=meta, font=t.font(11), text_color=t.MUTED).pack(anchor=side, padx=14)
        if self._waiting is not None:
            self._waiting.pack_forget()
            self._waiting.pack(fill="x", pady=4)
        self._scroll_to_end()

    def clear_conversation(self) -> None:
        for child in self._conversation.winfo_children():
            child.destroy()
        self._waiting = None
        self._has_messages = False
        self._render_chips(self._quick)

    def set_busy(self, busy: bool) -> None:
        self._send.configure(state="disabled" if busy else "normal")
        self._entry.configure(state="disabled" if busy else "normal")
        if busy and self._waiting is None:
            self._waiting = ctk.CTkFrame(self._conversation, fg_color="transparent")
            self._waiting.pack(fill="x", pady=4)
            ctk.CTkLabel(self._waiting, text="L'assistant réfléchit…", font=t.font(13), text_color=t.MUTED,
                         fg_color=t.SURFACE, corner_radius=14, padx=14, pady=9).pack(anchor="w", padx=10)
            self._scroll_to_end()
        elif not busy:
            self._remove_waiting()
            self._entry.focus_set()

    def _remove_waiting(self) -> None:
        waiting, self._waiting = self._waiting, None
        if waiting is not None:
            waiting.destroy()

    def _scroll_to_end(self) -> None:
        def scroll() -> None:
            try:
                self._conversation._parent_canvas.yview_moveto(1.0)    # customtkinter n'offre pas d'API publique
            except (AttributeError, ValueError):
                pass
        self._conversation.after(60, scroll)

    def show_status(self, text: str, level: str) -> None:
        background, foreground = _STATUS_COLORS.get(level, _STATUS_COLORS[STATUS_NEUTRAL])
        self._status.configure(text=text, fg_color=background, text_color=foreground)

    # ---- appels réseau hors du fil de l'interface ---------------------------------------------------------
    def run_in_background(self, work: Callable[[], object], on_done: Callable[[object], None],
                          on_error: Callable[[Exception], None]) -> None:
        results: queue.Queue = queue.Queue()

        def target() -> None:
            try:
                results.put((True, work()))
            except Exception as error:  # noqa: BLE001  (renvoyée au fil de l'interface, qui l'explique)
                results.put((False, error))

        threading.Thread(target=target, daemon=True).start()

        def poll() -> None:
            try:
                success, value = results.get_nowait()
            except queue.Empty:
                self._parent.after(POLL_MS, poll)
                return
            (on_done if success else on_error)(value)

        self._parent.after(POLL_MS, poll)
