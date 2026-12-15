"""Contrats des vues de l'adaptateur graphique (« vue passive »).

Chaque vue expose :
  - des méthodes d'AFFICHAGE appelées par le contrôleur (`show_...`, `set_...`),
  - des méthodes de LECTURE de ce que l'utilisateur a saisi (`get_...`),
  - un `Listener` : l'interface que la vue appelle quand l'utilisateur agit.

Le contrôleur n'importe jamais tkinter ni customtkinter : pour changer de bibliothèque graphique,
il suffit d'écrire une nouvelle implémentation de ces interfaces (voir views/tk/ et UserInterface).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, Optional, Sequence

from .dto import (AuthForm, AuthMode, ChartData, ConversationEntry, CoverItem, DepositForm, ExpenseForm, FieldSpec, FlowChartData,
                  DeviceRow, LabelEntry,
                  PageFilter, PieData, QuickEntryForm, Row, Tab, TableSection, TransactionForm, TransferForm)


# ---------------------------------------------------------------- services transverses
class Dialogs(ABC):
    @abstractmethod
    def info(self, title: str, message: str) -> None: ...

    @abstractmethod
    def warning(self, title: str, message: str) -> None: ...

    @abstractmethod
    def error(self, title: str, message: str) -> None: ...

    @abstractmethod
    def confirm(self, title: str, message: str) -> bool: ...

    @abstractmethod
    def ask_text(self, title: str, prompt: str, initial: str = "") -> Optional[str]: ...

    @abstractmethod
    def ask_int(self, title: str, prompt: str, initial: int = 0, minimum: int = 0) -> Optional[int]: ...

    @abstractmethod
    def ask_choice(self, title: str, prompt: str, choices: Sequence[str], initial: str = "") -> Optional[str]:
        """Choisir une valeur dans une liste ; retourne None si annulé."""

    @abstractmethod
    def ask_values( title: str, heading: str, fields: Sequence[FieldSpec]) -> Optional[list[str]]:
        """Boîte de saisie à plusieurs champs (nom + solde, ...). Les champs sont validés dans la boîte
        (obligatoire pour « text », entier pour « amount ») ; retourne les textes saisis, ou None si annulé."""

    @abstractmethod
    def ask_covers(self, title: str, heading: str, items: Sequence[CoverItem]) -> Optional[list[str]]:
        """Fenêtre modale de confirmation d'un transfert dont un budget est trop juste : un bloc par manque, avec une
        liste pour changer le budget complémentaire quand `options` n'est pas vide. Retourne, pour chaque bloc, le
        budget retenu (« » sans choix possible), ou None si l'utilisateur annule."""

    @abstractmethod
    def ask_open_file(self, title: str, patterns: Sequence[str] = ()) -> Optional[str]:
        """Choix d'un fichier existant ; `patterns` = types proposés en priorité (ex. ('*.xlsx',))."""

    @abstractmethod
    def ask_save_file(self, title: str, initial_dir: str, initial_name: str) -> Optional[str]: ...

    @abstractmethod
    def confirm_sections(self, title: str, heading: str, notes: Sequence[str], sections: Sequence[TableSection],
                         confirm_label: str) -> bool:
        """Fenêtre modale de VALIDATION : un titre, des remarques, un onglet par tableau (transactions, catégories,
        problèmes...) et les boutons Annuler / `confirm_label`. Retourne True seulement si l'utilisateur confirme."""


class Navigator(ABC):
    @abstractmethod
    def show_tab(self, tab: Tab) -> None: ...

    @abstractmethod
    def has_tab(self, tab: Tab) -> bool:
        """Cette interface a-t-elle cet onglet ? (l'interface classique n'a pas la page « Transactions »)."""


# ---------------------------------------------------------------- en-tête
class HeaderListener(ABC):
    @abstractmethod
    def on_wallet_selected(self, name: str) -> None: ...

    @abstractmethod
    def on_apply_initial_balance(self) -> None: ...

    @abstractmethod
    def on_import(self) -> None: ...

    @abstractmethod
    def on_open_storage(self) -> None: ...


class HeaderView(ABC):
    @abstractmethod
    def set_listener(self, listener: HeaderListener) -> None: ...

    @abstractmethod
    def show_wallets(self, names: Sequence[str], active: str) -> None: ...

    @abstractmethod
    def show_initial_balance(self, text: str) -> None: ...

    @abstractmethod
    def get_initial_balance_text(self) -> str: ...

    @abstractmethod
    def set_window_title(self, text: str) -> None: ...


# ---------------------------------------------------------------- saisie
class TransactionsListener(ABC):
    @abstractmethod
    def on_add(self) -> None: ...

    @abstractmethod
    def on_delete(self) -> None: ...

    @abstractmethod
    def on_date_changed(self) -> None: ...


class TransactionsView(ABC):
    @abstractmethod
    def set_listener(self, listener: TransactionsListener) -> None: ...

    @abstractmethod
    def set_categories(self, categories: Sequence[str]) -> None: ...

    @abstractmethod
    def get_category(self) -> str: ...

    @abstractmethod
    def set_category(self, name: str) -> None: ...

    @abstractmethod
    def get_form(self) -> TransactionForm: ...

    @abstractmethod
    def get_date_text(self) -> str: ...

    @abstractmethod
    def clear_entry(self) -> None:
        """Vide libellé et montant et redonne le focus au libellé."""

    @abstractmethod
    def show_day(self, title: str, rows: Sequence[Row]) -> None: ...

    @abstractmethod
    def get_selected_ids(self) -> list[str]: ...


# ---------------------------------------------------------------- page « Transactions »
class TransactionsPageListener(ABC):
    """Actions de l'utilisateur sur la page (la navigation entre écrans reste dans la vue)."""

    @abstractmethod
    def on_wallet_selected(self, name: str) -> None: ...

    @abstractmethod
    def on_filter_changed(self) -> None: ...

    @abstractmethod
    def on_operation_selected(self) -> None: ...

    @abstractmethod
    def on_remove_operation(self) -> None:
        """Supprimer l'opération enregistrée sélectionnée dans l'historique."""

    @abstractmethod
    def on_add_expense(self) -> None: ...

    @abstractmethod
    def on_deposit_changed(self) -> None: ...

    @abstractmethod
    def on_add_basket_line(self) -> None: ...

    @abstractmethod
    def on_add_critical_budgets(self) -> None: ...

    @abstractmethod
    def on_remove_basket_line(self) -> None: ...

    @abstractmethod
    def on_add_deposit(self) -> None: ...

    @abstractmethod
    def on_transfer_changed(self) -> None: ...

    @abstractmethod
    def on_transfer_route_changed(self) -> None:
        """Le portefeuille destinataire ou le budget source a changé : la liste des budgets récepteurs aussi."""

    @abstractmethod
    def on_add_transfer_line(self) -> None: ...

    @abstractmethod
    def on_remove_transfer_line(self) -> None: ...

    @abstractmethod
    def on_add_transfer(self) -> None: ...

    @abstractmethod
    def on_add_quick(self) -> None:
        """Saisie rapide du récapitulatif : une dépense ou un versement simple, daté d'aujourd'hui."""

    @abstractmethod
    def on_edit_pending(self) -> None: ...

    @abstractmethod
    def on_remove_pending(self) -> None: ...

    @abstractmethod
    def on_real_balance_changed(self) -> None: ...

    @abstractmethod
    def on_adjust(self) -> None: ...

    @abstractmethod
    def on_save_draft(self) -> None: ...

    @abstractmethod
    def on_validate(self) -> None: ...

    @abstractmethod
    def on_validate_anyway(self) -> None: ...


class TransactionsPageView(ABC):
    SCREENS = ("list", "choice", "expense", "deposit", "transfer", "review")

    @abstractmethod
    def set_listener(self, listener: TransactionsPageListener) -> None: ...

    @abstractmethod
    def show_screen(self, name: str) -> None: ...

    # ---- barre du portefeuille et cartes
    @abstractmethod
    def show_wallets(self, names: Sequence[str], active: str) -> None: ...

    @abstractmethod
    def show_summary(self, wallet: str, balance_text: str, entries_caption: str, entries_text: str,
                     exits_caption: str, exits_text: str) -> None: ...

    @abstractmethod
    def set_budgets(self, names: Sequence[str]) -> None:
        """Budgets proposés par les formulaires (dépense, versement, transfert)."""

    @abstractmethod
    def set_filter_budgets(self, names: Sequence[str]) -> None: ...

    @abstractmethod
    def set_destinations(self, names: Sequence[str]) -> None: ...

    @abstractmethod
    def set_fee_budgets(self, names: Sequence[str], default: str) -> None: ...

    @abstractmethod
    def set_receiver_budgets(self, names: Sequence[str], preferred: str) -> None:
        """Budgets du portefeuille destinataire parmi lesquels choisir le budget récepteur ; `preferred` est
        présélectionné (s'il y figure)."""

    # ---- écran « liste »
    @abstractmethod
    def get_filters(self) -> PageFilter: ...

    @abstractmethod
    def show_history(self, rows: Sequence[Row]) -> None: ...

    @abstractmethod
    def get_selected_operation(self) -> Optional[str]: ...

    @abstractmethod
    def show_operation_detail(self, title: str, rows: Sequence[Row]) -> None: ...

    @abstractmethod
    def show_draft_banner(self, count: int) -> None: ...

    # ---- formulaires
    @abstractmethod
    def get_expense_form(self) -> ExpenseForm: ...

    @abstractmethod
    def clear_expense_form(self) -> None: ...

    @abstractmethod
    def get_deposit_form(self) -> DepositForm: ...

    @abstractmethod
    def clear_deposit_form(self) -> None: ...

    @abstractmethod
    def show_deposit_basket(self, rows: Sequence[Row], notice: str) -> None: ...

    @abstractmethod
    def get_deposit_basket_selection(self) -> list[str]: ...

    @abstractmethod
    def get_transfer_form(self) -> TransferForm: ...

    @abstractmethod
    def clear_transfer_form(self) -> None: ...

    @abstractmethod
    def show_transfer_basket(self, rows: Sequence[Row], notice: str, visible: bool) -> None: ...

    @abstractmethod
    def get_transfer_basket_selection(self) -> list[str]: ...

    # ---- écran « récapitulatif »
    @abstractmethod
    def show_pending(self, title: str, rows: Sequence[Row]) -> None: ...

    @abstractmethod
    def get_pending_selection(self) -> list[str]: ...

    @abstractmethod
    def set_quick_budgets(self, names: Sequence[str], default: str) -> None:
        """Budgets proposés par la saisie rapide (le budget par défaut en premier). Le budget déjà choisi est conservé
        s'il existe encore ; sinon on revient au budget par défaut."""

    @abstractmethod
    def show_label_suggestions(self, entries: Sequence[LabelEntry]) -> None:
        """Libellés et montants déjà saisis, les plus fréquents d'abord : la vue les propose à la saisie."""

    @abstractmethod
    def get_quick_form(self) -> QuickEntryForm: ...

    @abstractmethod
    def clear_quick_form(self) -> None:
        """Vide le libellé et le montant (pour enchaîner les saisies) et remet le curseur sur le libellé."""

    @abstractmethod
    def get_real_balance_text(self) -> str: ...

    @abstractmethod
    def clear_real_balance(self) -> None: ...

    @abstractmethod
    def show_check(self, computed_text: str, message: str, tone: str) -> None:
        """`tone` : « none » (rien saisi), « ok » (le solde concorde) ou « bad » (écart)."""


# ---------------------------------------------------------------- soldes
class BalanceListener(ABC):
    @abstractmethod
    def on_filter_changed(self) -> None:
        """La période (Du / Au) a changé."""

    @abstractmethod
    def on_filter_reset(self) -> None:
        """« Tout afficher » : retour à toute la période du portefeuille."""


class BalanceView(ABC):
    @abstractmethod
    def set_listener(self, listener: BalanceListener) -> None: ...

    @abstractmethod
    def get_period(self) -> tuple[str, str]:
        """(Du, Au) tels que saisis, au format JJ/MM/AAAA."""

    @abstractmethod
    def set_period(self, start: str, end: str) -> None: ...

    @abstractmethod
    def show_rows(self, rows: Sequence[Row]) -> None: ...

    @abstractmethod
    def show_totals(self, text: str) -> None: ...


class CategoryDetailListener(ABC):
    @abstractmethod
    def on_filter_changed(self) -> None: ...

    @abstractmethod
    def on_filter_reset(self) -> None:
        """Tout afficher : plus de filtre de catégorie, de date ni de période."""


class CategoryDetailView(ABC):
    @abstractmethod
    def set_listener(self, listener: CategoryDetailListener) -> None: ...

    @abstractmethod
    def set_filter_options(self, categories: Sequence[str], dates: Sequence[str]) -> None: ...

    @abstractmethod
    def get_filters(self) -> tuple[str, str]: ...

    @abstractmethod
    def set_filters(self, category: str, date: str) -> None: ...

    @abstractmethod
    def get_period(self) -> tuple[str, str]:
        """Les dates « Du » et « Au » saisies (JJ/MM/AAAA) ; un champ vide = pas de limite de ce côté."""

    @abstractmethod
    def set_period(self, start: str, end: str) -> None: ...

    @abstractmethod
    def show_rows(self, rows: Sequence[Row]) -> None: ...

    @abstractmethod
    def show_totals(self, text: str) -> None: ...


# ---------------------------------------------------------------- catégories
class CategoryManagerListener(ABC):
    @abstractmethod
    def on_add(self) -> None: ...

    @abstractmethod
    def on_edit(self) -> None:
        """Modifier la catégorie sélectionnée : nom, budget par jour et solde de départ."""

    @abstractmethod
    def on_delete(self) -> None: ...


class CategoryManagerView(ABC):
    @abstractmethod
    def set_listener(self, listener: CategoryManagerListener) -> None: ...

    @abstractmethod
    def get_new_name(self) -> str: ...

    @abstractmethod
    def get_new_balance_text(self) -> str:
        """Solde actuel saisi pour la nouvelle catégorie (texte, vide = 0)."""

    @abstractmethod
    def clear_new_name(self) -> None:
        """Vide le nom ET le solde de la saisie d'une nouvelle catégorie."""

    @abstractmethod
    def show_categories(self, rows: Sequence[Row]) -> None: ...

    @abstractmethod
    def get_selected_id(self) -> Optional[str]: ...


# ---------------------------------------------------------------- rapport
class ReportListener(ABC):
    @abstractmethod
    def on_generate(self) -> None: ...

    @abstractmethod
    def on_export(self) -> None: ...


class ReportView(ABC):
    @abstractmethod
    def set_listener(self, listener: ReportListener) -> None: ...

    @abstractmethod
    def get_period(self) -> tuple[str, str]: ...

    @abstractmethod
    def set_period(self, start: str, end: str) -> None: ...

    @abstractmethod
    def show_report(self, summary_text: str, rows: Sequence[Row]) -> None: ...

    @abstractmethod
    def reset(self, message: str) -> None: ...


# ---------------------------------------------------------------- budget
class BudgetListener(ABC):
    @abstractmethod
    def on_calculate(self) -> None: ...

    @abstractmethod
    def on_adjust_retained(self, interactive: bool = True) -> None: ...

    @abstractmethod
    def on_change_daily(self) -> None: ...

    @abstractmethod
    def on_validate(self) -> None: ...

    @abstractmethod
    def on_transfer_source_changed(self) -> None:
        """Un autre portefeuille source a été choisi pour le transfert."""

    @abstractmethod
    def on_change_source_budget(self) -> None:
        """Changer le budget source des lignes sélectionnées du transfert."""

    @abstractmethod
    def on_transfer(self) -> None:
        """Transférer les budgets sélectionnés (tous si rien n'est sélectionné)."""


class BudgetView(ABC):
    @abstractmethod
    def set_listener(self, listener: BudgetListener) -> None: ...

    @abstractmethod
    def get_period(self) -> tuple[str, str]: ...

    @abstractmethod
    def set_period(self, start: str, end: str) -> None: ...

    @abstractmethod
    def show_proposal(self, summary_text: str, rows: Sequence[Row],
                      selected_id: Optional[str] = None) -> None: ...

    @abstractmethod
    def clear_proposal(self, message: str) -> None: ...

    @abstractmethod
    def get_selected_id(self) -> Optional[str]: ...

    # ---- transfert depuis un autre portefeuille
    @abstractmethod
    def set_transfer_sources(self, names: Sequence[str], selected: str) -> None:
        """Portefeuilles sources possibles ; `selected` (s'il y figure) est présélectionné."""

    @abstractmethod
    def get_transfer_source(self) -> str: ...

    @abstractmethod
    def show_transfer(self, rows: Sequence[Row], notice: str) -> None:
        """Lignes du transfert (budget, montant, budget source) et un texte d'aide ou d'état."""

    @abstractmethod
    def get_transfer_selection(self) -> list[str]: ...

    @abstractmethod
    def set_transfer_fee_budgets(self, names: Sequence[str], selected: str) -> None:
        """Budgets du portefeuille source qui peuvent payer les frais ; la sélection actuelle est gardée si elle y
        figure encore, sinon `selected` est présélectionné."""

    @abstractmethod
    def get_transfer_fee(self) -> tuple[str, str]:
        """(montant des frais saisi, budget du portefeuille source qui les paie) ; montant vide = sans frais."""

    @abstractmethod
    def clear_transfer_fee(self) -> None: ...


# ---------------------------------------------------------------- analyse du budget
class AnalysisListener(ABC):
    @abstractmethod
    def on_analyze(self) -> None: ...

    @abstractmethod
    def on_use_suggestion(self, key: str) -> None: ...

    @abstractmethod
    def on_save_budget(self) -> None: ...

    @abstractmethod
    def on_category_changed(self) -> None: ...

    @abstractmethod
    def on_budget_edited(self) -> None: ...


class AnalysisView(ABC):
    @abstractmethod
    def set_listener(self, listener: AnalysisListener) -> None: ...

    @abstractmethod
    def set_categories(self, categories: Sequence[str]) -> None: ...

    @abstractmethod
    def get_category(self) -> str: ...

    @abstractmethod
    def set_category(self, name: str) -> None: ...

    @abstractmethod
    def get_period(self) -> tuple[str, str]: ...

    @abstractmethod
    def set_period(self, start: str, end: str) -> None: ...

    @abstractmethod
    def show_stats(self, rows: Sequence[Row]) -> None: ...

    @abstractmethod
    def show_suggestions(self, texts: dict) -> None:
        """texts : clé ('serre', 'equilibre', 'confortable') -> montant formaté (ou '—')."""

    @abstractmethod
    def show_diagnostic(self, text: str) -> None: ...

    @abstractmethod
    def get_budget_text(self) -> str: ...

    @abstractmethod
    def set_budget_text(self, text: str) -> None: ...

    @abstractmethod
    def show_current_budget(self, text: str) -> None: ...

    @abstractmethod
    def draw_chart(self, data: Optional[ChartData]) -> None:
        """None = effacer le graphique."""


# ---------------------------------------------------------------- portefeuilles
class WalletsListener(ABC):
    @abstractmethod
    def on_open(self, interactive: bool = True) -> None: ...

    @abstractmethod
    def on_new(self) -> None: ...

    @abstractmethod
    def on_link_file(self) -> None: ...

    @abstractmethod
    def on_edit(self) -> None:
        """Modifier le portefeuille sélectionné : son nom et son solde initial."""

    @abstractmethod
    def on_remove(self) -> None: ...

    @abstractmethod
    def on_import_file(self) -> None:
        """Créer un portefeuille à partir d'un fichier Excel, après validation de son contenu."""

    @abstractmethod
    def on_export(self) -> None:
        """Enregistrer les données du portefeuille sélectionné dans un fichier Excel."""


class WalletsView(ABC):
    @abstractmethod
    def set_listener(self, listener: WalletsListener) -> None: ...

    @abstractmethod
    def show_wallets(self, rows: Sequence[Row], total_text: str) -> None: ...

    @abstractmethod
    def get_selected_id(self) -> Optional[str]: ...

    @abstractmethod
    def show_options(self, link_available: bool, remove_label: str) -> None:
        """Adapte les boutons au stockage : « Ajouter un fichier existant » n'a pas de sens avec une base de
        données ; « Retirer de la liste » devient « Supprimer » quand retirer supprime les données."""


# ---------------------------------------------------------------- fabrique abstraite
# ---------------------------------------------------------------- authentification
class AuthListener(ABC):
    @abstractmethod
    def on_submit(self) -> None:
        """Valider le formulaire affiché (connexion, création de compte ou réinitialisation)."""

    @abstractmethod
    def on_switch_mode(self, mode: AuthMode) -> None: ...

    @abstractmethod
    def on_privacy(self) -> None: ...

    @abstractmethod
    def on_help(self) -> None: ...


class AuthView(ABC):
    @abstractmethod
    def set_listener(self, listener: AuthListener) -> None: ...

    @abstractmethod
    def show_mode(self, mode: AuthMode, greeting: str, email: str = "") -> None:
        """Affiche le formulaire du mode demandé (et efface les erreurs et les mots de passe saisis)."""

    @abstractmethod
    def get_form(self) -> AuthForm: ...

    @abstractmethod
    def show_error(self, message: str) -> None: ...

    @abstractmethod
    def clear_secrets(self) -> None: ...


class AccountListener(ABC):
    @abstractmethod
    def on_logout(self) -> None: ...


class AccountView(ABC):
    @abstractmethod
    def set_listener(self, listener: AccountListener) -> None: ...

    @abstractmethod
    def show_user(self, name: str, email: str) -> None: ...


class Screens(ABC):
    """Bascule entre l'écran d'authentification et l'application."""

    @abstractmethod
    def show_login(self) -> None: ...

    @abstractmethod
    def show_app(self) -> None: ...


# ---------------------------------------------------------------- tableau de bord
class DashboardListener(ABC):
    @abstractmethod
    def on_apply_filter(self) -> None:
        """Appliquer la période saisie au graphique des entrées et sorties."""

    @abstractmethod
    def on_preset(self, days: Optional[int]) -> None:
        """Raccourci de période : les `days` derniers jours de données, ou toute la période si None."""


class DashboardView(ABC):
    @abstractmethod
    def set_listener(self, listener: DashboardListener) -> None: ...

    @abstractmethod
    def get_period(self) -> tuple[str, str]: ...

    @abstractmethod
    def set_period(self, start: str, end: str) -> None: ...

    @abstractmethod
    def show_budget_shares(self, data: Optional[PieData]) -> None: ...

    @abstractmethod
    def show_flows(self, data: Optional[FlowChartData]) -> None: ...


# ---------------------------------------------------------------- synchronisation
class SyncListener(ABC):
    @abstractmethod
    def on_send(self) -> None:
        """Envoyer les données du PC aux appareils connectés, à partir de la date saisie."""

    @abstractmethod
    def on_fetch(self) -> None:
        """Demander aux appareils connectés d'envoyer leurs données."""

    @abstractmethod
    def on_server_stopped(self) -> None:
        """Le serveur s'est arrêté (ou va démarrer) : les numéros d'appareils connectés ne valent plus rien."""

    @abstractmethod
    def on_rename_device(self) -> None:
        """Renommer l'appareil sélectionné dans la liste des appareils connus."""

    @abstractmethod
    def on_forget_device(self) -> None:
        """Oublier l'appareil sélectionné (et sa date de dernière synchronisation)."""

    @abstractmethod
    def on_device_connected(self, client: int, address: str) -> None: ...

    @abstractmethod
    def on_device_disconnected(self, client: int, address: str) -> None: ...

    @abstractmethod
    def on_message(self, client: int, address: str, text: str) -> None:
        """Un appareil a envoyé ce message (texte JSON, voir adapters/driving/sync_protocol.py)."""


class SyncView(ABC):
    """Onglet de synchronisation. La vue possède le serveur réseau et transmet ses événements au contrôleur,
    DANS le thread de l'interface (le contrôleur n'a donc jamais à se soucier des threads)."""

    @abstractmethod
    def set_listener(self, listener: SyncListener) -> None: ...

    @abstractmethod
    def start_date_text(self) -> str:
        """Date de début saisie (JJ/MM/AAAA) ; vide = tout l'historique."""

    @abstractmethod
    def set_start_date_text(self, text: str) -> None:
        """Propose une date de début (JJ/MM/AAAA ; vide = tout l'historique) : l'utilisateur peut la modifier."""

    @abstractmethod
    def show_devices(self, connected: Sequence[str], known: Sequence[DeviceRow]) -> None:
        """Les appareils connectés en ce moment (une ligne de texte chacun) et la liste des appareils connus."""

    @abstractmethod
    def selected_device(self) -> Optional[str]:
        """La clé de l'appareil sélectionné dans la liste des appareils connus (None si aucun)."""

    @abstractmethod
    def device_count(self) -> int: ...

    @abstractmethod
    def send(self, text: str, client: Optional[int] = None) -> int:
        """Envoie un message à un appareil (tous si `client` est None) ; retourne le nombre d'appareils atteints."""

    @abstractmethod
    def confirm_transfer(self, title: str, heading: str, notes: Sequence[str], rows: Sequence[Row],
                         confirm_label: str) -> bool:
        """Fenêtre modale : liste des données (colonnes : portefeuille, date, catégorie, libellé, montant) et
        boutons Annuler / `confirm_label`. Retourne True seulement si l'utilisateur confirme."""

    @abstractmethod
    def show_message(self, line: str) -> None:
        """Ajoute une ligne à la zone de journal affichée."""

    @abstractmethod
    def show_journal(self, lines: Sequence[str], location: str) -> None: ...


# ---------------------------------------------------------------- assistant budget
class AssistantListener(ABC):
    @abstractmethod
    def on_send(self) -> None:
        """Envoyer la question saisie dans le champ."""

    @abstractmethod
    def on_pick_question(self, text: str) -> None:
        """Poser une question proposée (exemple ou suggestion de l'assistant)."""

    @abstractmethod
    def on_new_conversation(self) -> None: ...

    @abstractmethod
    def on_open_conversation(self, conversation_id: int) -> None:
        """Rouvrir une conversation enregistrée (elle reprend où elle s'était arrêtée)."""

    @abstractmethod
    def on_delete_conversation(self, conversation_id: int) -> None: ...

    @abstractmethod
    def on_save_token(self) -> None:
        """Enregistrer le jeton saisi dans l'écran d'accueil (avant la première conversation)."""

    @abstractmethod
    def on_save_settings(self) -> None:
        """Enregistrer le jeton et les options du panneau « Réglages »."""

    @abstractmethod
    def on_refresh_connection(self) -> None:
        """Bouton « Actualiser » du bandeau « Pas de connexion »."""


class AssistantView(ABC):
    """Page « Assistant » : liste des conversations, une conversation, des exemples de questions, les réglages
    (jeton, options), l'écran de saisie du jeton et le bandeau « Pas de connexion »."""

    @abstractmethod
    def set_listener(self, listener: AssistantListener) -> None: ...

    @abstractmethod
    def show_settings(self, url: str, token: str, send_labels: bool, use_tools: bool) -> None:
        """Remplit le panneau des réglages. `url` (adresse de l'API, venue de l'environnement) n'est qu'affichée."""

    @abstractmethod
    def get_settings(self) -> tuple[str, bool, bool]:
        """(jeton, envoyer les libellés ?, autoriser la consultation de l'historique ?) tels que saisis."""

    @abstractmethod
    def show_token_prompt(self, visible: bool, notice: str = "") -> None:
        """Écran de saisie du jeton, à la place de la conversation tant qu'aucun jeton n'est enregistré.
        `notice` : un avertissement à y afficher (par exemple : adresse de l'API non définie)."""

    @abstractmethod
    def get_token_input(self) -> str:
        """Le jeton tel que saisi dans l'écran d'accueil."""

    @abstractmethod
    def show_connection(self, state: str, message: str = "") -> None:
        """État de la connexion (state : CONNECTION_CHECKING / ONLINE / OFFLINE). Hors ligne : un bandeau « Pas de
        connexion » avec le bouton « Actualiser » et la saisie de questions désactivée."""

    @abstractmethod
    def call_later(self, delay_ms: int, callback: Callable[[], None]) -> None:
        """Appelle `callback` dans le fil de l'interface après `delay_ms` (reconnexion automatique)."""

    @abstractmethod
    def show_conversations(self, entries: Sequence[ConversationEntry], active_id: Optional[int]) -> None:
        """La liste des conversations enregistrées ; `active_id` : celle qui est ouverte (None : une nouvelle)."""

    @abstractmethod
    def show_scopes(self, names: Sequence[str]) -> None:
        """Choix du périmètre de la question : « Tous les portefeuilles » puis chaque portefeuille. Le choix en cours
        est conservé s'il existe encore."""

    @abstractmethod
    def get_scope(self) -> str: ...

    @abstractmethod
    def show_quick_questions(self, questions: Sequence[str]) -> None: ...

    @abstractmethod
    def show_suggestions(self, items: Sequence[str]) -> None:
        """Questions de suivi proposées par l'assistant (vide : on les efface)."""

    @abstractmethod
    def get_question(self) -> str: ...

    @abstractmethod
    def clear_question(self) -> None: ...

    @abstractmethod
    def set_question(self, text: str) -> None:
        """Remet une question dans le champ (par exemple quand elle n'a pas pu partir faute de connexion)."""

    @abstractmethod
    def add_message(self, kind: str, text: str, meta: str = "") -> None:
        """Ajoute une bulle à la conversation (kind : MESSAGE_USER / ASSISTANT / ERROR / INFO / TOOLS)."""

    @abstractmethod
    def clear_conversation(self) -> None: ...

    @abstractmethod
    def set_busy(self, busy: bool) -> None:
        """Une réponse est attendue : on le montre et on empêche d'envoyer une autre question en même temps."""

    @abstractmethod
    def run_in_background(self, work: Callable[[], object], on_done: Callable[[object], None],
                          on_error: Callable[[Exception], None]) -> None:
        """Exécute `work` (un appel réseau, parfois long) sans bloquer l'interface, puis appelle `on_done(résultat)` ou
        `on_error(exception)` dans le fil de l'interface."""



class UserInterface(ABC):
    """Regroupe toutes les vues d'une bibliothèque graphique (fabrique abstraite).

    Une implémentation par bibliothèque : TkUserInterface (tkinter), un jour CtkUserInterface
    (customtkinter). `bootstrap.py` ne dépend que de cette interface.
    """
    header: HeaderView
    dashboard: DashboardView
    transactions: Optional[TransactionsView]   # onglet « Saisie » : absent de l'interface principale (page Transactions)
    balances: BalanceView
    category_details: CategoryDetailView
    categories: CategoryManagerView
    report: ReportView
    budget: BudgetView
    analysis: AnalysisView
    wallets: WalletsView
    dialogs: Dialogs
    navigator: Navigator
    # facultatifs : une interface sans authentification les laisse à None (l'application démarre directement)
    auth: Optional[AuthView] = None
    account: Optional[AccountView] = None
    screens: Optional[Screens] = None
    sync: Optional[SyncView] = None   # facultatif : sans lui (ou sans journal), l'onglet reste autonome
    transactions_page: Optional[TransactionsPageView] = None   # facultatif : page « Transactions » (customtkinter)
    assistant: Optional[AssistantView] = None   # facultatif : page « Assistant » (customtkinter)

    @abstractmethod
    def run(self) -> None:
        """Affiche la fenêtre et démarre la boucle d'événements."""
