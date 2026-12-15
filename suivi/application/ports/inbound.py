"""PORTS ENTRANTS : ce que l'application offre aux adaptateurs « pilotants » (interface graphique...).

Un adaptateur d'interface (tkinter, customtkinter, ligne de commande, API web...) ne parle à
l'application qu'à travers ces interfaces. Les cas d'usage (use_cases/) les implémentent.
"""
from __future__ import annotations

import datetime as dt
from abc import ABC, abstractmethod
from typing import Callable, Iterable, Mapping, Optional, Sequence

from ...domain.model.period import Period
from ...domain.model.transaction import Kind, Transaction
from ...domain.model.wallet import WalletRef
from ...domain.services.balances import CategoryBalance, DayBalance
from ...domain.services.budget import BudgetLine
from ...domain.services.dashboard import BudgetShares, FlowSeries
from ...domain.services.reports import Report
from ...domain.services.spending import SpendingAnalysis, SpendingStats
from ...domain.services.transaction_ops import BalanceCheck, BasketLine, Operation, TransferLine
from ..dto import (AssistantAnswer, AssistantRequest, AssistantSettings, CategoryInfo, ChatTurn, Connectivity,
                   ConversationSummary, ImportPreview, KnownDevice, LabelSuggestion, PageSummary, PendingLine,
                   Registration, StoredMessage, SyncExport, SyncPreview, SyncReport, UserInfo, WalletImportPreview,
                   WalletSummary)


class EventSource(ABC):
    @abstractmethod
    def subscribe(self, callback: Callable) -> None:
        """`callback(event)` est appelé après chaque changement (voir application.events.Event)."""


class ManageTransactions(ABC):
    @abstractmethod
    def categories(self) -> list[str]: ...

    @abstractmethod
    def transactions_on(self, day: dt.date) -> list[tuple[int, Transaction]]: ...

    @abstractmethod
    def balance_at(self, day: dt.date) -> int: ...

    @abstractmethod
    def add(self, day: dt.date, category: str, kind: Kind, label: str, amount: int) -> None: ...

    @abstractmethod
    def delete(self, ids: list[int]) -> None: ...


class TransferBudgets(ABC):
    """Onglet « Budget » : un autre portefeuille finance (transfert) les dépôts du budget calculé."""

    @abstractmethod
    def sources(self) -> list[str]:
        """Les autres portefeuilles (sources possibles du transfert)."""

    @abstractmethod
    def default_source_budget(self) -> str:
        """Budget du portefeuille source utilisé par défaut (son budget par défaut)."""

    @abstractmethod
    def source_budgets(self, wallet: str) -> list[str]:
        """Budgets du portefeuille source parmi lesquels choisir (le budget par défaut en premier)."""

    @abstractmethod
    def transfer(self, day: dt.date, wallet: str, lines: list[tuple[str, str, int]], fee: int = 0,
                 fee_budget: Optional[str] = None, confirm_cover: bool = False,
                 cover_choices: Optional[Mapping[int, str]] = None) -> int:
        """Transfère depuis `wallet` ; chaque ligne = (budget du portefeuille ouvert, budget source, montant).
        Les frais (`fee`) sortent de `fee_budget` du portefeuille source (son budget par défaut si absent) ; le
        portefeuille ouvert reçoit le montant complet. Un budget source qui ne contient pas assez n'est jamais mis en
        négatif : `CoverNeeded` est levée avec le détail tant que `confirm_cover` est faux, puis le manque est pris
        sur d'autres budgets (`cover_choices` : position de la demande -> budget choisi à la place du choix
        automatique). Écrit les deux portefeuilles (le source est remis comme avant si l'écriture échoue) ;
        retourne le total transféré (frais non compris)."""


class ManageTransactionsPage(ABC):
    """Page « Transactions » : historique, brouillon (dépense, versement, transfert) et vérification du solde."""

    # ---- lecture -------------------------------------------------------------------------------------------
    @abstractmethod
    def summary(self) -> PageSummary: ...

    @abstractmethod
    def categories(self) -> list[str]: ...

    @abstractmethod
    def default_budget(self) -> str:
        """Nom du budget qui reçoit ce qui n'est pas réparti (créé à l'enregistrement s'il n'existe pas)."""

    @abstractmethod
    def destinations(self) -> list[str]:
        """Les autres portefeuilles (destinataires possibles d'un transfert)."""

    @abstractmethod
    def history(self, kind: Optional[Kind] = None, category: Optional[str] = None,
                start: Optional[dt.date] = None, end: Optional[dt.date] = None,
                text: str = "") -> list[Operation]: ...

    # ---- panier de versement / de transfert ----------------------------------------------------------------
    @abstractmethod
    def basket_line(self, category: str, days: int, to_pay: Optional[int] = None) -> BasketLine: ...

    @abstractmethod
    def critical_basket(self, days: int) -> list[BasketLine]: ...

    @abstractmethod
    def destination_budgets(self, wallet: str) -> list[str]:
        """Budgets du portefeuille destinataire (le budget par défaut en premier) : les budgets récepteurs possibles."""

    @abstractmethod
    def transfer_line(self, wallet: str, category: str, amount: Optional[int] = None,
                      target: Optional[str] = None) -> TransferLine:
        """Ligne de transfert : sort de `category`, entre dans le budget `target` du portefeuille destinataire
        (absent : le budget du même nom s'il existe, sinon le budget par défaut)."""

    @abstractmethod
    def remove_saved(self, ids: list[int]) -> None:
        """Supprime des transactions déjà enregistrées (les identifiants viennent de `history`)."""

    # ---- brouillon -----------------------------------------------------------------------------------------
    @abstractmethod
    def pending(self) -> list[PendingLine]: ...

    @abstractmethod
    def add_expense(self, day: dt.date, category: str, label: str, amount: int) -> None: ...

    @abstractmethod
    def add_deposit(self, day: dt.date, label: str, total: int, lines: list[BasketLine]) -> int:
        """Ajoute le versement au brouillon ; retourne la part non répartie (versée au budget par défaut)."""

    @abstractmethod
    def add_transfer(self, day: dt.date, amount: int, fee: int, wallet: str, lines: list[TransferLine],
                     fee_category: Optional[str] = None, confirm_cover: bool = False,
                     cover_choices: Optional[Mapping[int, str]] = None) -> int:
        """Ajoute le transfert (les deux côtés) au brouillon ; retourne la part non détaillée.

        Un budget qui ne contient pas assez n'est jamais mis en négatif : le manque est pris sur d'autres budgets,
        choisis automatiquement. Tant que `confirm_cover` est faux, `CoverNeeded` est levée avec le détail et rien
        n'est ajouté ; rappeler avec `confirm_cover=True` pour accepter (`cover_choices` : position de la demande ->
        budget complémentaire choisi à la place du choix automatique)."""

    @abstractmethod
    def change_pending_amount(self, index: int, amount: int) -> None: ...

    @abstractmethod
    def remove_pending(self, indexes: list[int]) -> None:
        """Retire les lignes données ET le reste de leur opération (un transfert ne se coupe pas en deux)."""

    # ---- vérification et enregistrement --------------------------------------------------------------------
    @abstractmethod
    def check_balance(self, real: Optional[int]) -> BalanceCheck: ...

    @abstractmethod
    def add_adjustment(self, real: Optional[int]) -> None: ...

    @abstractmethod
    def commit(self) -> int:
        """Enregistre tout le brouillon dans les portefeuilles ; retourne le nombre de lignes enregistrées."""


class ManageLedger(ABC):
    @abstractmethod
    def initial_balance(self) -> int: ...

    @abstractmethod
    def set_initial_balance(self, amount: int) -> None: ...

    @abstractmethod
    def import_patterns(self) -> tuple: ...

    @abstractmethod
    def preview_import(self, source: str) -> ImportPreview: ...

    @abstractmethod
    def import_transactions(self, preview: ImportPreview) -> None: ...

    @abstractmethod
    def open_storage_file(self) -> None: ...


class ManageCategories(ABC):
    @abstractmethod
    def list_categories(self) -> list[CategoryInfo]: ...

    @abstractmethod
    def add(self, name: str, opening_balance: int = 0) -> None: ...

    @abstractmethod
    def rename(self, old: str, new: str) -> None: ...

    @abstractmethod
    def update(self, name: str, new_name: str, daily_budget: int, opening_balance: int) -> None:
        """Modifie une catégorie : nom, budget par jour et solde de départ (une seule validation, tout ou rien)."""

    @abstractmethod
    def openings_excess(self) -> int:
        """De combien les soldes de départ des catégories dépassent le solde initial du portefeuille (0 si non)."""

    @abstractmethod
    def remove(self, name: str) -> None: ...

    @abstractmethod
    def daily_budget(self, category: str) -> int: ...

    @abstractmethod
    def set_daily_budget(self, category: str, amount: int) -> None: ...

    @abstractmethod
    def has_daily_budgets(self) -> bool: ...


class QueryBalances(ABC):
    @abstractmethod
    def categories(self) -> list[str]: ...

    @abstractmethod
    def transaction_dates(self) -> list[dt.date]: ...

    @abstractmethod
    def balance_by_date(self) -> list[DayBalance]: ...

    @abstractmethod
    def category_balances(self) -> list[CategoryBalance]: ...


class BuildReports(ABC):
    @abstractmethod
    def default_period(self) -> Period: ...

    @abstractmethod
    def build(self, period: Period) -> Report: ...

    @abstractmethod
    def suggested_file_name(self, report: Report) -> str: ...

    @abstractmethod
    def export(self, report: Report, destination: str) -> None: ...

    @abstractmethod
    def open_exported(self, destination: str) -> None: ...


class PlanBudgets(ABC):
    @abstractmethod
    def default_period(self) -> Period: ...

    @abstractmethod
    def propose(self, period: Period) -> list[BudgetLine]: ...

    @abstractmethod
    def deposit_label(self, period: Period) -> str: ...

    @abstractmethod
    def categories_with_deposit(self, categories: Iterable[str], label: str) -> list[str]: ...

    @abstractmethod
    def create_deposits(self, period: Period, lines: list[tuple[str, int]]) -> int: ...


class AnalyzeSpending(ABC):
    @abstractmethod
    def categories(self) -> list[str]: ...

    @abstractmethod
    def default_period(self) -> Period: ...

    @abstractmethod
    def analyze(self, category: str, period: Period) -> SpendingAnalysis: ...

    @abstractmethod
    def diagnose(self, stats: SpendingStats) -> str: ...

    @abstractmethod
    def daily_budget(self, category: str) -> int: ...


class ManageWallets(ABC):
    @abstractmethod
    def start(self) -> None:
        """Ouvre le portefeuille actif au démarrage."""

    @abstractmethod
    def names(self) -> list[str]: ...

    @abstractmethod
    def active_name(self) -> str: ...

    @abstractmethod
    def summaries(self) -> list[WalletSummary]: ...

    @abstractmethod
    def link_patterns(self) -> tuple: ...

    @abstractmethod
    def open(self, name: str) -> None: ...

    @abstractmethod
    def create(self, name: str, initial_balance: int = 0) -> WalletRef: ...

    @abstractmethod
    def update(self, name: str, new_name: str, initial_balance: int) -> None:
        """Modifie un portefeuille : son nom et son solde initial (une seule validation, tout ou rien)."""

    @abstractmethod
    def prepare_link(self, path: str) -> str:
        """Vérifie qu'un fichier existant peut devenir un portefeuille ; retourne son emplacement."""

    @abstractmethod
    def link(self, name: str, location: str) -> None: ...

    @abstractmethod
    def rename(self, old: str, new: str) -> None: ...

    @abstractmethod
    def remove(self, name: str) -> None: ...

    @abstractmethod
    def removal_deletes_data(self) -> bool:
        """True si retirer un portefeuille supprime aussi ses données (base de données)."""

    @abstractmethod
    def import_patterns(self) -> tuple:
        """Types de fichiers qu'on peut importer en nouveau portefeuille (ex. ('*.xlsx',))."""

    @abstractmethod
    def preview_wallet_import(self, source: str) -> WalletImportPreview:
        """Lit un fichier et montre ce qui serait créé, SANS rien modifier (DomainError / StorageError si inutilisable)."""

    @abstractmethod
    def import_wallet(self, source: str, name: str) -> WalletRef:
        """Crée un portefeuille `name` à partir du fichier (lignes valides seulement) et l'ouvre."""

    @abstractmethod
    def export_file_name(self, name: str) -> str:
        """Nom de fichier proposé pour exporter le portefeuille `name`."""

    @abstractmethod
    def export_wallet(self, name: str, destination: str) -> None:
        """Enregistre les données du portefeuille `name` dans un fichier Excel."""


class Authenticate(ABC):
    @abstractmethod
    def has_accounts(self) -> bool: ...

    @abstractmethod
    def last_known_name(self) -> Optional[str]:
        """Nom de la dernière personne connectée sur ce poste (pour la saluer)."""

    @abstractmethod
    def last_known_email(self) -> Optional[str]: ...

    @abstractmethod
    def resume(self) -> Optional[UserInfo]:
        """Reconnecte automatiquement si « Rester connecté » était coché et que le jeton est valide."""

    @abstractmethod
    def login(self, email: str, password: str, remember: bool) -> UserInfo: ...

    @abstractmethod
    def register(self, name: str, email: str, password: str, confirmation: str) -> Registration: ...

    @abstractmethod
    def reset_password(self, email: str, recovery_key: str, new_password: str) -> str:
        """Change le mot de passe ; retourne la NOUVELLE clé de récupération (l'ancienne est invalidée)."""

    @abstractmethod
    def logout(self) -> None: ...

    @abstractmethod
    def current_user(self) -> Optional[UserInfo]: ...


class ViewDashboard(ABC):
    @abstractmethod
    def budget_shares(self) -> BudgetShares:
        """Solde restant de chaque budget (catégorie) : positifs pour le camembert, déficits à part."""

    @abstractmethod
    def data_period(self) -> Optional[Period]:
        """Première et dernière date des transactions, ou None s'il n'y en a pas."""

    @abstractmethod
    def default_period(self) -> Period: ...

    @abstractmethod
    def flows(self, period: Period) -> FlowSeries:
        """Entrées (dépôts) et sorties (dépenses) de chaque jour de la période."""


class SynchronizeData(ABC):
    """Échanger les données avec un autre appareil et tenir le journal de ces échanges."""

    @abstractmethod
    def export_payload(self, start: Optional[dt.date]) -> SyncExport:
        """Données de tous les portefeuilles lisibles, à partir de `start` (None = tout l'historique)."""

    @abstractmethod
    def preview_receive(self, payload) -> SyncPreview:
        """Ce que `receive` ferait de ces données, SANS rien modifier (DomainError si elles sont invalides)."""

    @abstractmethod
    def receive(self, payload) -> SyncReport:
        """Valide des données reçues (DomainError si invalides) puis fusionne leurs nouvelles transactions
        dans les portefeuilles du même nom. Rien n'est supprimé ni écrasé."""

    @abstractmethod
    def record(self, kind: str, message: str) -> str:
        """Ajoute une ligne au journal de synchronisation ; retourne la ligne écrite (jamais d'exception)."""

    @abstractmethod
    def recent_entries(self, count: int = 50) -> list[str]: ...

    @abstractmethod
    def journal_location(self) -> str: ...


class ManageLabelSuggestions(ABC):
    """Libellés et montants déjà saisis, proposés à l'autocomplétion des formulaires."""

    @abstractmethod
    def suggestions(self, limit: int = 300) -> list[LabelSuggestion]:
        """Les paires libellé + montant les plus utilisées, les plus fréquentes d'abord."""

    @abstractmethod
    def remember(self, kind: Kind, label: str, amount: int) -> bool:
        """Mémorise une saisie. True si elle a été enregistrée : libellé nouveau, ou même libellé avec un autre montant.
        False si la paire (libellé, montant) était déjà connue (ou vide : libellé sans texte, montant nul)."""


class ManageDevices(ABC):
    """Appareils de synchronisation : les reconnaître d'une fois sur l'autre, retenir quand ils ont été synchronisés
    pour proposer la date de départ de la synchronisation suivante."""

    @abstractmethod
    def known(self) -> list[KnownDevice]:
        """Tous les appareils connus, le plus récemment vu en premier."""

    @abstractmethod
    def find(self, key: str) -> Optional[KnownDevice]: ...

    @abstractmethod
    def identify(self, key: str, name: str, address: str) -> KnownDevice:
        """Un appareil se présente (identifiant stable `key`, nom annoncé `name`, adresse IP) : il est créé s'il est
        nouveau, sinon sa dernière adresse et sa dernière visite sont mises à jour. Un nom choisi par l'utilisateur
        n'est jamais remplacé par celui que l'appareil annonce. Retourne l'appareil à jour."""

    @abstractmethod
    def rename(self, key: str, name: str) -> None:
        """DomainError si le nom est vide."""

    @abstractmethod
    def forget(self, key: str) -> None:
        """Oublie l'appareil et sa date de dernière synchronisation."""

    @abstractmethod
    def record_sent(self, key: str) -> None:
        """L'appareil a confirmé la réception des données du PC (sans effet si l'appareil est inconnu)."""

    @abstractmethod
    def record_received(self, key: str) -> None:
        """Les données de l'appareil ont été reçues et fusionnées (sans effet si l'appareil est inconnu)."""

    @abstractmethod
    def suggested_start(self, keys: Sequence[str]) -> Optional[dt.date]:
        """Date de départ à proposer pour synchroniser ces appareils : celle de leur plus ancienne synchronisation (un
        appareil qui n'a jamais été synchronisé, ou inconnu, impose tout l'historique : None)."""


class ChatWithAssistant(ABC):
    """L'assistant budget : questions en langage naturel sur les portefeuilles, via l'API de l'assistant."""

    @property
    @abstractmethod
    def url_variable(self) -> str:
        """Nom de la variable d'environnement qui porte l'adresse de l'API."""

    @abstractmethod
    def settings(self) -> AssistantSettings:
        """Adresse (variable d'environnement, vide si absente), jeton et options (base de données)."""

    @abstractmethod
    def save_settings(self, token: str, send_labels: bool, use_tools: bool = True) -> None:
        """Enregistre le jeton et les options. DomainError si le jeton contient des espaces. L'adresse n'est pas un
        réglage : elle vient de l'environnement."""

    @abstractmethod
    def prepare(self, question: str, history: Sequence[ChatTurn], wallet: Optional[str]) -> AssistantRequest:
        """Valide la question et construit le digest des portefeuilles (`wallet` : un seul, ou None = tous). Rapide, à
        faire dans le thread de l'interface. DomainError si la question est vide ou trop longue ; AssistantError
        (not_configured) si le jeton manque, (config) si l'adresse manque ou n'est pas acceptable (http:// hors
        réseau local)."""

    @abstractmethod
    def send(self, request: AssistantRequest) -> AssistantAnswer:
        """Interroge l'assistant. Bloquant : à faire hors du thread de l'interface. Lève AssistantError (hors ligne,
        injoignable, jeton refusé, quota, délai dépassé…)."""

    @abstractmethod
    def config_problem(self) -> str:
        """Ce qui empêche d'interroger l'assistant côté déploiement (adresse absente ou refusée), en une phrase ; une
        chaîne vide si l'adresse est utilisable."""

    @abstractmethod
    def connectivity(self) -> Connectivity:
        """L'assistant est-il joignable ? Bloquant (au plus quelques secondes) : à faire hors du thread de l'interface.
        Ne lève jamais d'exception."""

    # ---- conversations enregistrées ---------------------------------------------------------------------
    @abstractmethod
    def conversations(self) -> list[ConversationSummary]:
        """Les conversations enregistrées, la plus récente d'abord. Lève StorageError."""

    @abstractmethod
    def open_conversation(self, conversation_id: int) -> list[StoredMessage]:
        """Les messages d'une conversation enregistrée, dans l'ordre. Lève StorageError."""

    @abstractmethod
    def record_exchange(self, conversation_id: Optional[int], question: str, answer: AssistantAnswer) -> int:
        """Enregistre une question et sa réponse (et les données consultées) ; crée la conversation si
        `conversation_id` est None. Retourne son identifiant. Lève StorageError."""

    @abstractmethod
    def delete_conversation(self, conversation_id: int) -> None: ...
