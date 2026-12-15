"""Page « Assistant » : conversations enregistrées, conversation en cours, réglages, écran du jeton, bandeau hors ligne.

Disposition : une colonne latérale (liste des conversations) et la zone principale (état de la connexion, bandeau
« Pas de connexion » avec le bouton « Actualiser » quand le réseau manque, conversation, exemples de questions, zone de
saisie). Le titre de la page est dessiné par la fenêtre principale.

Les appels réseau se font dans un thread à part (`run_in_background`) : la fenêtre reste fluide pendant que l'assistant
réfléchit, et les résultats reviennent dans le fil de l'interface (les widgets ne sont jamais touchés depuis un autre
fil).
"""
from __future__ import annotations

import queue
import threading
from typing import Callable, Optional, Sequence

import customtkinter as ctk

from . import theme as t
from ..contract.dto import (ASSISTANT_ALL_WALLETS, CONNECTION_CHECKING, CONNECTION_OFFLINE, CONNECTION_ONLINE,
                            MESSAGE_ASSISTANT, MESSAGE_ERROR, MESSAGE_INFO, MESSAGE_TOOLS, MESSAGE_USER,
                            ConversationEntry)
from ..contract.interfaces import AssistantListener, AssistantView
from .widgets import button, card, combo, entry, label, pill

POLL_MS = 100
SIDEBAR_WIDTH = 270
MIN_BUBBLE, MAX_BUBBLE = 260, 720
TITLE_MAX = 30                          # un titre de conversation plus long est raccourci dans la liste latérale
_PILLS = {CONNECTION_CHECKING: ("Vérification…", "neutral"), CONNECTION_ONLINE: ("En ligne", "success"),
          CONNECTION_OFFLINE: ("Hors ligne", "danger")}
_PILL_COLORS = {"neutral": (t.SURFACE, t.MUTED), "success": (t.GREEN_LIGHT, t.GREEN), "danger": (t.RED_LIGHT, t.RED)}


class CtkAssistantView(AssistantView):
    def __init__(self, parent):
        self._parent = parent
        self._listener: Optional[AssistantListener] = None
        self._question = ctk.StringVar()
        self._scope = ctk.StringVar(value=ASSISTANT_ALL_WALLETS)
        self._token = ctk.StringVar()
        self._token_input = ctk.StringVar()
        self._send_labels = ctk.BooleanVar(value=False)
        self._use_tools = ctk.BooleanVar(value=True)
        self._show_token = ctk.BooleanVar(value=False)
        self._quick: Sequence[str] = ()
        self._has_messages = False
        self._waiting = None            # la bulle « l'assistant réfléchit… » tant qu'une réponse est attendue
        self._busy = False
        self._online = True             # faux : bandeau « Pas de connexion », saisie désactivée
        self._settings_open = False
        self._bubbles: list = []        # les textes des bulles, pour les ajuster à la largeur de la fenêtre
        self._bubble_width = 560

        parent.grid_columnconfigure(1, weight=1)
        parent.grid_rowconfigure(0, weight=1)
        self._build_sidebar(parent)
        main = ctk.CTkFrame(parent, fg_color="transparent")
        main.grid(row=0, column=1, sticky="nsew", padx=(16, 0))
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(3, weight=1)           # la conversation prend toute la hauteur disponible
        self._build_header(main)
        self._build_offline_banner(main)
        self._build_settings(main)
        self._build_body(main)
        self._build_composer(main)

    # ---- construction --------------------------------------------------------------------------------------
    def _build_sidebar(self, parent) -> None:
        side = card(parent, t.SURFACE)
        side.grid(row=0, column=0, sticky="ns")
        side.configure(width=SIDEBAR_WIDTH)
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(2, weight=1)
        label(side, "Conversations", "heading").grid(row=0, column=0, sticky="w", padx=16, pady=(16, 8))
        button(side, "+  Nouvelle conversation", lambda: self._act("on_new_conversation"), "primary").grid(
            row=1, column=0, sticky="ew", padx=12, pady=(0, 10))
        self._list = ctk.CTkScrollableFrame(side, fg_color="transparent")
        self._list.grid(row=2, column=0, sticky="nsew", padx=(6, 2), pady=(0, 8))

    def _build_header(self, main) -> None:
        bar = ctk.CTkFrame(main, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        bar.grid_columnconfigure(0, weight=1)
        self._state = pill(bar, "Vérification…", "neutral")
        self._state.grid(row=0, column=0, sticky="w")
        button(bar, "Réglages", self._toggle_settings, "secondary", 100).grid(row=0, column=1)

    def _build_offline_banner(self, main) -> None:
        self._banner = ctk.CTkFrame(main, fg_color=t.AMBER_LIGHT, corner_radius=t.RADIUS_MD, border_width=1,
                                    border_color=t.AMBER)
        self._banner.grid_columnconfigure(0, weight=1)
        text = ctk.CTkFrame(self._banner, fg_color="transparent")
        text.grid(row=0, column=0, sticky="w", padx=16, pady=12)
        ctk.CTkLabel(text, text="Pas de connexion", font=t.font(14, "bold"), text_color=t.AMBER_DARK,
                     anchor="w").pack(anchor="w")
        self._banner_text = ctk.CTkLabel(text, text="", font=t.font(12), text_color=t.AMBER_DARK, anchor="w",
                                         justify="left", wraplength=520)
        self._banner_text.pack(anchor="w")
        self._refresh = button(self._banner, "Actualiser", lambda: self._act("on_refresh_connection"), "primary", 120)
        self._refresh.grid(row=0, column=1, padx=16)
        self._banner.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self._banner.grid_remove()                      # visible seulement hors ligne

    def _build_settings(self, main) -> None:
        panel = card(main, t.SURFACE)
        self._settings = panel
        grid = ctk.CTkFrame(panel, fg_color="transparent")
        grid.pack(fill="x", padx=16, pady=(14, 4))
        label(grid, "Adresse de l'assistant (définie par l'environnement, non modifiable ici)", "muted").grid(
            row=0, column=0, columnspan=2, sticky="w")
        self._url_text = ctk.CTkLabel(grid, text="", font=t.font(13), text_color=t.TEXT, anchor="w", justify="left",
                                      wraplength=640)
        self._url_text.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))
        label(grid, "Jeton de cet appareil", "muted").grid(row=2, column=0, sticky="w")
        self._token_entry = entry(grid, self._token, 320)
        self._token_entry.configure(show="•")
        self._token_entry.grid(row=3, column=0, sticky="w")
        checkbox = dict(fg_color=t.GREEN, hover_color=t.GREEN_HOVER, border_color=t.BORDER, border_width=2)
        ctk.CTkCheckBox(grid, text="Afficher", variable=self._show_token, command=self._apply_token_visibility,
                        font=t.font(12), text_color=t.MUTED, width=70, **checkbox).grid(row=3, column=1, padx=(10, 0))
        ctk.CTkCheckBox(panel, text="Inclure les libellés des transactions dans les questions",
                        variable=self._send_labels, font=t.font(13), text_color=t.TEXT, **checkbox).pack(
            anchor="w", padx=16, pady=(6, 2))
        ctk.CTkCheckBox(panel, text="Autoriser l'assistant à consulter l'historique (un mois, une période)",
                        variable=self._use_tools, font=t.font(13), text_color=t.TEXT, **checkbox).pack(
            anchor="w", padx=16, pady=(2, 2))
        label(panel, "Toujours envoyés pour répondre : soldes, budgets du mois, dépenses par catégorie sur 12 mois et "
                     "transactions récentes. Si la consultation est autorisée, l'assistant peut en plus demander un mois "
                     "ou une période précise (« mes dépenses de mai ») : seul ce résultat part, jamais toute la base, et "
                     "vous voyez « Données consultées ». Les libellés (ex. « Taxi-be ») ne partent que si la case "
                     "ci-dessus est cochée. Le jeton et les conversations sont enregistrés dans la base de données de "
                     "ce poste.", "muted", wraplength=760).pack(anchor="w", padx=16, pady=(0, 6))
        button(panel, "Enregistrer", lambda: self._act("on_save_settings"), "primary", 120).pack(
            anchor="w", padx=16, pady=(0, 14))
        panel.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        panel.grid_remove()                             # replié : grid() le fait réapparaître à la même place

    def _build_body(self, main) -> None:
        body = ctk.CTkFrame(main, fg_color="transparent")
        body.grid(row=3, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)

        # --- la conversation (et, dessous, les questions proposées)
        self._chat = ctk.CTkFrame(body, fg_color="transparent")
        self._chat.grid(row=0, column=0, sticky="nsew")
        self._chat.grid_columnconfigure(0, weight=1)
        self._chat.grid_rowconfigure(0, weight=1)
        self._conversation = ctk.CTkScrollableFrame(self._chat, fg_color=t.WHITE, border_width=1,
                                                    border_color=t.BORDER, corner_radius=t.RADIUS_LG)
        self._conversation.grid(row=0, column=0, sticky="nsew")
        self._conversation.bind("<Configure>", self._on_resize)
        self._chips = ctk.CTkFrame(self._chat, fg_color="transparent")
        self._chips.grid(row=1, column=0, sticky="ew", pady=(10, 0))

        # --- l'écran du jeton, à la place de la conversation tant qu'il n'y en a pas
        self._prompt = card(body)
        self._prompt.grid(row=0, column=0)
        inner = ctk.CTkFrame(self._prompt, fg_color="transparent")
        inner.pack(padx=40, pady=32)
        ctk.CTkLabel(inner, text="IA", width=56, height=56, corner_radius=28, fg_color=t.GREEN_LIGHT,
                     text_color=t.GREEN, font=t.font(18, "bold")).pack()
        ctk.CTkLabel(inner, text="Bienvenue dans l'assistant", font=t.font(22, "bold"), text_color=t.TEXT).pack(
            pady=(14, 4))
        label(inner, "Pour commencer, saisissez le jeton de cet appareil (une valeur de API_TOKENS de votre serveur). "
                     "Il est enregistré dans la base de données de MyBudget : vous ne le saisirez qu'une fois.",
              "muted", wraplength=440, anchor="center", justify="center").pack(pady=(0, 14))
        self._prompt_token = entry(inner, self._token_input, 380)
        self._prompt_token.configure(show="•", placeholder_text="Jeton de cet appareil")
        self._prompt_token.pack()
        self._prompt_token.bind("<Return>", lambda _e: self._act("on_save_token"))
        self._notice = ctk.CTkLabel(inner, text="", font=t.font(12), text_color=t.AMBER_DARK, fg_color=t.AMBER_LIGHT,
                                    corner_radius=t.RADIUS_SM, wraplength=420, justify="left", padx=12, pady=8)
        self._prompt_button = button(inner, "Enregistrer et commencer", lambda: self._act("on_save_token"), "primary",
                                     240)
        self._prompt_button.pack(pady=(16, 0))
        self._prompt.grid_remove()

    def _build_composer(self, main) -> None:
        box = card(main)
        self._composer = box
        box.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        box.grid_columnconfigure(1, weight=1)
        self._scope_combo = combo(box, self._scope, 190)
        self._scope_combo.grid(row=0, column=0, padx=(10, 6), pady=10)
        self._entry = ctk.CTkEntry(box, textvariable=self._question, height=t.CONTROL_HEIGHT, border_width=0,
                                   fg_color=t.WHITE, text_color=t.TEXT, font=t.font(14),
                                   placeholder_text="Posez votre question…")
        self._entry.grid(row=0, column=1, sticky="ew", padx=(4, 6), pady=10)
        self._entry.bind("<Return>", lambda _e: self._act("on_send"))
        self._send = ctk.CTkButton(box, text="↑", width=t.CONTROL_HEIGHT, height=t.CONTROL_HEIGHT,
                                   corner_radius=t.CONTROL_HEIGHT // 2, fg_color=t.GREEN, hover_color=t.GREEN_HOVER,
                                   text_color=t.WHITE, font=t.font(18, "bold"),
                                   command=lambda: self._act("on_send"))
        self._send.grid(row=0, column=2, padx=(0, 10), pady=10)
        label(main, "Les réponses viennent d'une IA à partir de vos données : elles peuvent comporter des erreurs et "
                    "ne remplacent pas l'avis d'un conseiller financier.", "muted", wraplength=820).grid(
            row=5, column=0, sticky="w", pady=(6, 0))

    # ---- AssistantView -------------------------------------------------------------------------------------
    def set_listener(self, listener: AssistantListener) -> None:
        self._listener = listener

    def _act(self, name: str, *args) -> None:
        if self._listener is not None:
            getattr(self._listener, name)(*args)

    # ---- réglages et jeton ---------------------------------------------------------------------------------
    def show_settings(self, url: str, token: str, send_labels: bool, use_tools: bool) -> None:
        self._url_text.configure(text=url)
        self._token.set(token)
        self._send_labels.set(send_labels)
        self._use_tools.set(use_tools)

    def get_settings(self) -> tuple[str, bool, bool]:
        return self._token.get(), bool(self._send_labels.get()), bool(self._use_tools.get())

    def show_token_prompt(self, visible: bool, notice: str = "") -> None:
        if visible:
            self._chat.grid_remove()
            self._composer.grid_remove()
            self._prompt.grid()
            self._token_input.set("")
            if notice:
                self._notice.configure(text=notice)
                self._notice.pack(pady=(12, 0), before=self._prompt_button)
            else:
                self._notice.pack_forget()
            self._prompt_token.focus_set()
        else:
            self._prompt.grid_remove()
            self._chat.grid()
            self._composer.grid()
            self._entry.focus_set()

    def get_token_input(self) -> str:
        return self._token_input.get()

    def _toggle_settings(self) -> None:
        self._settings_open = not self._settings_open
        if self._settings_open:
            self._settings.grid()
        else:
            self._settings.grid_remove()

    def _apply_token_visibility(self) -> None:
        self._token_entry.configure(show="" if self._show_token.get() else "•")

    # ---- connexion -----------------------------------------------------------------------------------------
    def show_connection(self, state: str, message: str = "") -> None:
        text, tone = _PILLS.get(state, _PILLS[CONNECTION_CHECKING])
        background, foreground = _PILL_COLORS[tone]
        self._state.configure(text=text, fg_color=background, text_color=foreground)
        if state == CONNECTION_OFFLINE:
            self._banner_text.configure(text=message)
            self._banner.grid()
            self._refresh.configure(state="normal", text="Actualiser")
        elif state == CONNECTION_CHECKING:
            if message:                                  # une vérification demandée à la main : le bandeau reste
                self._banner_text.configure(text=message)
            self._refresh.configure(state="disabled", text="Vérification…")
        else:
            self._banner.grid_remove()
        self._online = state != CONNECTION_OFFLINE
        self._update_composer()

    def call_later(self, delay_ms: int, callback: Callable[[], None]) -> None:
        self._parent.after(delay_ms, callback)

    # ---- conversations enregistrées --------------------------------------------------------------------------
    def show_conversations(self, entries: Sequence[ConversationEntry], active_id: Optional[int]) -> None:
        for child in self._list.winfo_children():
            child.destroy()
        if not entries:
            label(self._list, "Aucune conversation enregistrée.", "muted", wraplength=200).pack(
                anchor="w", padx=8, pady=8)
            return
        for item in entries:
            active = item.id == active_id
            row = ctk.CTkFrame(self._list, fg_color=t.GREEN_LIGHT if active else "transparent",
                               corner_radius=t.RADIUS_SM)
            row.pack(fill="x", pady=2)
            row.grid_columnconfigure(0, weight=1)
            title = item.title if len(item.title) <= TITLE_MAX else item.title[:TITLE_MAX - 1].rstrip() + "…"
            ctk.CTkButton(row, text=f"{title}\n{item.when}", anchor="w", height=46, corner_radius=t.RADIUS_SM,
                          fg_color="transparent", hover_color=t.GREEN_MID if active else t.HOVER,
                          text_color=t.GREEN if active else t.TEXT, font=t.font(12, "bold" if active else "normal"),
                          command=lambda i=item.id: self._act("on_open_conversation", i)).grid(
                row=0, column=0, sticky="ew")
            ctk.CTkButton(row, text="×", width=26, height=26, corner_radius=13, fg_color="transparent",
                          hover_color=t.RED_LIGHT, text_color=t.MUTED, font=t.font(15),
                          command=lambda i=item.id: self._act("on_delete_conversation", i)).grid(
                row=0, column=1, padx=(0, 6))

    # ---- périmètre, exemples, saisie ------------------------------------------------------------------------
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
            ctk.CTkButton(self._chips, text=text, height=34, corner_radius=17, fg_color=t.WHITE, border_width=1,
                          border_color=t.BORDER, hover_color=t.GREEN_LIGHT, text_color=t.TEXT, font=t.font(12),
                          command=lambda q=text: self._act("on_pick_question", q)).grid(
                row=index // 2, column=index % 2, sticky="w", padx=(0, 8), pady=3)

    def get_question(self) -> str:
        return self._question.get()

    def clear_question(self) -> None:
        self._question.set("")

    def set_question(self, text: str) -> None:
        self._question.set(text)

    # ---- la conversation -------------------------------------------------------------------------------------
    def add_message(self, kind: str, text: str, meta: str = "") -> None:
        if kind != MESSAGE_INFO:
            self._has_messages = True            # un simple message d'accueil ne remplace pas les exemples de questions
        self._remove_waiting()
        row = ctk.CTkFrame(self._conversation, fg_color="transparent")
        row.pack(fill="x", pady=5, padx=6)
        if kind == MESSAGE_USER:
            self._bubble(row, text, t.GREEN, t.WHITE, "e")
        elif kind == MESSAGE_ASSISTANT:
            self._assistant_bubble(row, text, meta)
        elif kind == MESSAGE_ERROR:
            self._bubble(row, text, t.RED_LIGHT, t.RED, "w", border=t.RED)
        elif kind == MESSAGE_TOOLS:
            self._bubble(row, text, t.SURFACE, t.MUTED, "w", size=12)
        else:                                    # accueil : un texte plus grand et discret, centré
            self._bubble(row, text, "transparent", t.MUTED, "n", size=15)
        if self._waiting is not None:
            self._waiting.pack_forget()
            self._waiting.pack(fill="x", pady=5, padx=6)
        self._scroll_to_end()

    def _bubble(self, parent, text: str, background: str, foreground: str, side: str, border: Optional[str] = None,
                size: int = 13):
        options = dict(border_width=1, border_color=border) if border else {}
        bubble = ctk.CTkLabel(parent, text=text, wraplength=self._bubble_width, justify="left", anchor="w",
                              font=t.font(size), text_color=foreground, fg_color=background, corner_radius=18,
                              padx=16, pady=10, **options)
        bubble.pack(anchor=side, padx=4)
        self._bubbles.append(bubble)
        return bubble

    def _assistant_bubble(self, parent, text: str, meta: str) -> None:
        line = ctk.CTkFrame(parent, fg_color="transparent")
        line.pack(anchor="w", fill="x")
        ctk.CTkLabel(line, text="IA", width=30, height=30, corner_radius=15, fg_color=t.GREEN_LIGHT,
                     text_color=t.GREEN, font=t.font(11, "bold")).pack(side="left", anchor="n", padx=(4, 8))
        column = ctk.CTkFrame(line, fg_color="transparent")
        column.pack(side="left", anchor="w")
        self._bubble(column, text, t.SURFACE, t.TEXT, "w", border=t.BORDER)
        footer = ctk.CTkFrame(column, fg_color="transparent")
        footer.pack(anchor="w", padx=8)
        if meta:
            ctk.CTkLabel(footer, text=meta, font=t.font(11), text_color=t.MUTED).pack(side="left")
        copy = ctk.CTkButton(footer, text="Copier", width=54, height=22, corner_radius=11, fg_color="transparent",
                             hover_color=t.GREEN_LIGHT, text_color=t.GREEN, font=t.font(11))
        copy.configure(command=lambda: self._copy(text, copy))
        copy.pack(side="left", padx=(6, 0))

    def _copy(self, text: str, copy_button) -> None:
        self._parent.clipboard_clear()
        self._parent.clipboard_append(text)
        copy_button.configure(text="Copié")
        self._parent.after(1500, lambda: copy_button.configure(text="Copier"))

    def _on_resize(self, event) -> None:
        """Les bulles suivent la largeur de la fenêtre (entre MIN_BUBBLE et MAX_BUBBLE)."""
        try:
            width = max(MIN_BUBBLE, min(MAX_BUBBLE, int(event.width * 0.72)))
        except (AttributeError, TypeError, ValueError):
            return
        if abs(width - self._bubble_width) < 24:
            return
        self._bubble_width = width
        for bubble in self._bubbles:
            try:
                bubble.configure(wraplength=width)
            except Exception:  # noqa: BLE001  (une bulle déjà détruite)
                pass

    def clear_conversation(self) -> None:
        for child in self._conversation.winfo_children():
            child.destroy()
        self._waiting = None
        self._bubbles = []
        self._has_messages = False
        self._render_chips(self._quick)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._update_composer()
        if busy and self._waiting is None:
            self._waiting = ctk.CTkFrame(self._conversation, fg_color="transparent")
            self._waiting.pack(fill="x", pady=5, padx=6)
            ctk.CTkLabel(self._waiting, text="L'assistant réfléchit…", font=t.font(13), text_color=t.MUTED,
                         fg_color=t.SURFACE, corner_radius=18, padx=16, pady=10).pack(anchor="w", padx=42)
            self._scroll_to_end()
        elif not busy:
            self._remove_waiting()
            if self._online:
                self._entry.focus_set()

    def _update_composer(self) -> None:
        """On peut écrire tant qu'on est en ligne et qu'aucune réponse n'est attendue."""
        state = "normal" if self._online and not self._busy else "disabled"
        self._send.configure(state=state)
        self._entry.configure(state=state, placeholder_text="Posez votre question…" if self._online
                              else "Pas de connexion : la saisie reviendra avec le réseau")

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
