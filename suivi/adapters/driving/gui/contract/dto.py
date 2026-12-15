"""Objets échangés entre contrôleurs et vues (aucune dépendance à une bibliothèque graphique)."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

ALL = "Toutes"  # valeur « pas de filtre » des listes déroulantes


class Tab(Enum):
    DASHBOARD = 0
    ENTRY = 1
    TRANSACTIONS = 10   # déclaré ici pour s'afficher juste après « Saisie » (l'ordre = l'ordre de déclaration)
    BALANCES = 2
    CATEGORY_DETAILS = 3
    CATEGORIES = 4
    REPORT = 5
    BUDGET = 6
    ANALYSIS = 7
    WALLETS = 8
    SYNC = 9
    ASSISTANT = 11     # déclaré en dernier : s'affiche après « Synchronisation »


@dataclass(frozen=True)
class Row:
    """Une ligne de tableau, déjà mise en forme (texte). `emphasis` = ligne de total."""
    id: str
    values: tuple
    emphasis: bool = False


@dataclass(frozen=True)
class FieldSpec:
    """Un champ d'une boîte de saisie à plusieurs champs."""
    label: str
    initial: str = ""
    kind: str = "text"     # "text" (obligatoire) ou "amount" (entier ≥ 0, vide = 0)


@dataclass(frozen=True)
class TableSection:
    """Un tableau à afficher dans une fenêtre de validation (un onglet par section)."""
    title: str
    headers: tuple[str, ...]
    rows: tuple[Row, ...]
    widths: tuple[int, ...] = ()           # largeur de chaque colonne (défaut : 120)
    right_aligned: tuple[int, ...] = ()    # numéros des colonnes alignées à droite (montants)


@dataclass(frozen=True)
class TransactionForm:
    date: str
    category: str
    kind: str
    label: str
    amount: str


@dataclass(frozen=True)
class ChartData:
    """Dépenses journalières à tracer : barres + ligne de moyenne + bande d'écart-type + budget retenu."""
    labels: list          # une étiquette de date par jour (ex. '05/09')
    values: list          # dépense de chaque jour
    mean: float
    std: float
    retained: int | None  # budget retenu par l'utilisateur (ligne en pointillés)
    mean_text: str
    retained_text: str | None


class AuthMode(Enum):
    LOGIN = "login"
    REGISTER = "register"
    RESET = "reset"          # mot de passe oublié : réinitialisation par clé de récupération


@dataclass(frozen=True)
class AuthForm:
    """Tout ce que l'utilisateur a saisi sur l'écran d'authentification (texte brut)."""
    name: str = ""
    email: str = ""
    password: str = ""
    confirmation: str = ""
    recovery_key: str = ""
    remember: bool = False


@dataclass(frozen=True)
class PieSlice:
    label: str
    value: float          # taille de la part (seules les proportions comptent)
    amount_text: str      # ex. « 30 000 Ar »
    percent_text: str     # ex. « 33,3 % »


@dataclass(frozen=True)
class PieData:
    slices: tuple[PieSlice, ...]
    note: str             # phrase affichée sous le graphique


@dataclass(frozen=True)
class FlowChartData:
    labels: list[str]            # un libellé de date par jour (ex. « 14 oct. »)
    deposits: list[int]          # entrées de chaque jour
    expenses: list[int]          # sorties de chaque jour
    deposits_text: str           # légende : « Entrées · 0 Ar »
    expenses_text: str           # légende : « Sorties · 60 000 Ar »
    note: str                    # phrase affichée sous le graphique


# ---- page « Transactions » : ce que la vue lit dans ses formulaires (texte brut) ------------------------------
KIND_FILTERS = ("Tous", "Dépenses", "Versements")      # valeurs de la liste « Type » de l'historique


@dataclass(frozen=True)
class PageFilter:
    kind: str = KIND_FILTERS[0]
    category: str = ALL
    start: str = ""
    end: str = ""
    text: str = ""


@dataclass(frozen=True)
class ExpenseForm:
    date: str
    amount: str
    category: str
    label: str


@dataclass(frozen=True)
class CoverItem:
    """Un manque à compléter, dans la fenêtre de confirmation d'un transfert."""
    message: str                      # le constat (et, sans choix possible, d'où vient le complément)
    options: tuple[str, ...] = ()     # budgets qui couvrent tout le manque ; vide = pas de choix possible
    selected: str = ""                # budget complémentaire proposé (parmi `options`)


QUICK_EXPENSE, QUICK_DEPOSIT = "Dépense", "Versement"
QUICK_KINDS = (QUICK_EXPENSE, QUICK_DEPOSIT)


@dataclass(frozen=True)
class DeviceRow:
    """Une ligne de la liste « Appareils connus » (les dates sont déjà mises en forme ; vide = jamais)."""
    key: str
    name: str
    address: str
    last_seen: str
    last_sent: str
    last_received: str
    connected: bool


@dataclass(frozen=True)
class LabelEntry:
    """Un libellé déjà saisi et un de ses montants (autocomplétion des champs libellé et montant)."""
    deposit: bool       # True : libellé d'un versement ; False : libellé d'une dépense
    label: str
    amount: int


@dataclass(frozen=True)
class QuickEntryForm:
    """Saisie rapide du récapitulatif : une dépense ou un versement entier, à une date et dans un budget."""
    label: str
    amount: str
    kind: str           # QUICK_EXPENSE ou QUICK_DEPOSIT
    date: str = ""      # JJ/MM/AAAA ; vide = date du jour
    budget: str = ""    # catégorie de budget ; vide = budget par défaut


@dataclass(frozen=True)
class DepositForm:
    date: str
    total: str          # montant versé
    label: str
    budget: str         # budget à ajouter au panier
    days: str
    amount: str         # montant à verser à ce budget (vide = suggestion)


@dataclass(frozen=True)
class TransferForm:
    date: str
    amount: str
    target: str         # portefeuille destinataire
    fee: str
    fee_budget: str
    by_budget: bool
    source_budget: str
    line_amount: str    # montant de la ligne à ajouter au panier (vide = tout le reste du budget)
    target_budget: str = ""   # budget RÉCEPTEUR de la ligne, dans le portefeuille destinataire (vide = automatique)
    with_fee: bool = True     # option « Avec frais » : sinon `fee` et `fee_budget` sont ignorés


# ---- assistant ------------------------------------------------------------------------------------------------
ASSISTANT_ALL_WALLETS = "Tous les portefeuilles"
MESSAGE_USER, MESSAGE_ASSISTANT, MESSAGE_ERROR, MESSAGE_INFO = "user", "assistant", "error", "info"
MESSAGE_TOOLS = "tools"      # « Données consultées : résumé de 2026-05 » : ce que l'assistant est allé chercher
# État de la connexion à l'assistant : « checking » (pas encore su), « online », « offline » (bandeau « Pas de connexion »)
CONNECTION_CHECKING, CONNECTION_ONLINE, CONNECTION_OFFLINE = "checking", "online", "offline"


@dataclass(frozen=True)
class ConversationEntry:
    """Une ligne de la liste des conversations enregistrées (le texte est prêt à afficher)."""
    id: int
    title: str
    when: str
