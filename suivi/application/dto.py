"""Objets de transfert entre l'application et les adaptateurs (données simples, sans logique)."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from ..domain.model.ledger import Ledger
from ..domain.model.transaction import Kind, Transaction


@dataclass(frozen=True)
class CategoryInfo:
    name: str
    usage: int           # nombre de transactions de la catégorie
    daily_budget: int    # 0 = pas de budget par jour
    opening_balance: int = 0   # solde de départ de la catégorie


@dataclass(frozen=True)
class WalletSummary:
    name: str
    location: str
    active: bool
    transaction_count: Optional[int]   # None : stockage introuvable ou illisible
    balance: Optional[int]
    display: str = ""                  # emplacement tel qu'on l'affiche (vide : on affiche `location`)
    initial_balance: Optional[int] = None   # None : stockage introuvable ou illisible


@dataclass(frozen=True)
class ImportPreview:
    transactions: tuple[Transaction, ...]
    new_categories: tuple[str, ...]


@dataclass(frozen=True)
class FileIssue:
    """Un problème trouvé dans un fichier d'échange (la ligne concernée n'est pas reprise)."""
    where: str              # feuille : « Transactions », « Catégories », « Paramètres »
    line: Optional[int]     # numéro de ligne dans la feuille (None : problème général)
    message: str


@dataclass(frozen=True)
class LedgerFileContent:
    """Ce qu'on a pu lire dans un fichier d'échange : le livre (lignes valides seulement) et les problèmes."""
    ledger: Ledger
    declared_categories: tuple[str, ...]   # catégories déclarées dans le fichier (les autres sont déduites)
    issues: tuple[FileIssue, ...] = ()
    ignored_rows: int = 0


@dataclass(frozen=True)
class WalletImportPreview:
    """Ce qui sera créé si l'utilisateur valide l'import d'un fichier en nouveau portefeuille."""
    suggested_name: str
    initial_balance: int
    transactions: tuple[Transaction, ...]
    categories: tuple[CategoryInfo, ...]
    deduced_categories: tuple[str, ...]    # catégories absentes de la feuille « Catégories », déduites des transactions
    issues: tuple[FileIssue, ...]
    ignored_rows: int
    deposits: int
    expenses: int

    @property
    def balance(self) -> int:
        return self.initial_balance + self.deposits - self.expenses


@dataclass(frozen=True)
class UserInfo:
    """Ce que l'interface a le droit de savoir d'un utilisateur connecté (jamais de mot de passe ni d'empreinte)."""
    id: int
    email: str
    name: str


@dataclass(frozen=True)
class Registration:
    user: UserInfo
    recovery_key: str   # affichée UNE seule fois à la création du compte


@dataclass(frozen=True)
class LocalSession:
    """Ce que le poste mémorise entre deux lancements."""
    token: Optional[str] = None        # jeton « Rester connecté » (secret)
    last_email: Optional[str] = None   # pour préremplir et saluer (non secret)
    last_name: Optional[str] = None


class WalletSyncStatus(Enum):
    MERGED = "fusionné"
    UNCHANGED = "déjà à jour"
    UNKNOWN_WALLET = "portefeuille inconnu ici (ignoré)"
    FAILED = "échec"


@dataclass(frozen=True)
class SyncWalletPreview:
    """Ce qu'une synchronisation fera à UN portefeuille, pour que l'utilisateur confirme avant d'agir."""
    name: str
    transactions: tuple[Transaction, ...] = ()           # à envoyer, ou nouvelles à ajouter
    already_present: int = 0                             # réception : reçues mais déjà connues
    new_categories: tuple[str, ...] = ()                 # réception : catégories qui seront créées
    opening_balances: tuple[tuple[str, int], ...] = ()   # envoi : soldes de départ reportés (catégorie, montant)
    status: Optional[WalletSyncStatus] = None            # réception : inconnu ici / échec ; None = normal
    detail: str = ""


@dataclass(frozen=True)
class SyncPreview:
    """Aperçu d'une réception : rien n'a encore été modifié."""
    wallets: tuple[SyncWalletPreview, ...]
    warnings: tuple[str, ...] = ()

    @property
    def has_changes(self) -> bool:
        return any(w.transactions or w.new_categories for w in self.wallets)


@dataclass(frozen=True)
class SyncExport:
    """Données prêtes à être envoyées à un appareil (format « repere »)."""
    payload: dict
    wallets: int
    transactions: int
    skipped: tuple[str, ...] = ()      # portefeuilles illisibles, non exportés
    details: tuple[SyncWalletPreview, ...] = ()   # la liste exacte de ce qui sera envoyé, par portefeuille


@dataclass(frozen=True)
class WalletSyncResult:
    name: str
    status: WalletSyncStatus
    added: int = 0                     # transactions ajoutées
    already_present: int = 0           # transactions reçues mais déjà connues
    detail: str = ""                   # explication en cas d'échec


@dataclass(frozen=True)
class SyncReport:
    """Résultat de la réception de données : une ligne par portefeuille reçu."""
    results: tuple[WalletSyncResult, ...]
    warnings: tuple[str, ...] = ()     # données non reprises (voir repere_import)


@dataclass(frozen=True)
class PendingLine:
    """Une ligne du brouillon de la page « Transactions » (pas encore enregistrée dans un portefeuille)."""
    group: int                 # les lignes créées par une même opération (ex. les deux côtés d'un transfert) se suivent
    wallet: str                # « » = portefeuille actif ; sinon le nom du portefeuille qui recevra la ligne
    transaction: Transaction


@dataclass(frozen=True)
class PageSummary:
    """Cartes du haut de la page « Transactions »."""
    wallet: str
    balance: int
    entries: int               # entrées du mois en cours
    exits: int                 # sorties du mois en cours
    month: dt.date             # un jour du mois concerné


@dataclass(frozen=True)
class LabelSuggestion:
    """Un libellé déjà saisi avec un de ses montants (proposé à l'autocomplétion) ; `uses` = nombre de saisies."""
    kind: Kind
    label: str
    amount: int
    uses: int = 1


@dataclass(frozen=True)
class KnownDevice:
    """Un appareil déjà connecté à la synchronisation. `key` l'identifie de façon stable (l'identifiant que l'appareil
    annonce ; à défaut, son adresse IP : « ip:192.168.1.12 »). `renamed` : le nom a été choisi par l'utilisateur."""
    key: str
    name: str
    address: str                                 # dernière adresse IP vue
    first_seen: dt.datetime
    last_seen: dt.datetime
    last_sent: Optional[dt.datetime] = None      # dernier envoi PC -> appareil confirmé par l'appareil
    last_received: Optional[dt.datetime] = None  # dernière réception appareil -> PC réussie
    renamed: bool = False


class Connectivity(Enum):
    """Résultat d'un test de connexion à l'assistant."""
    ONLINE = "online"                        # l'assistant répond au niveau réseau
    NO_INTERNET = "no_internet"              # pas de connexion Internet
    API_UNREACHABLE = "api_unreachable"      # Internet fonctionne, mais pas l'adresse de l'assistant


@dataclass(frozen=True)
class AssistantSettings:
    url: str = ""                 # adresse de l'API de l'assistant (https://… ; http:// seulement en local)
    token: str = ""               # jeton de cet appareil (secret : conservé en local, jamais affiché en clair)
    send_labels: bool = False     # envoyer aussi les libellés des transactions ? (données personnelles : non par défaut)
    use_tools: bool = True        # l'assistant peut-il consulter l'historique (mois, transactions) par des outils ?


@dataclass(frozen=True)
class AssistantHealth:
    model: str
    gemini_configured: bool       # la clé Gemini est renseignée côté serveur
    tokens_configured: bool       # au moins un jeton d'appareil est configuré côté serveur


@dataclass(frozen=True)
class ChatTurn:
    role: str                     # "user" ou "assistant"
    text: str


@dataclass(frozen=True)
class ToolCall:
    """Un outil demandé par l'assistant. `id` et `signature` sont opaques : ils sont renvoyés tels quels à l'API."""
    name: str
    arguments: dict
    id: Optional[str] = None
    signature: Optional[str] = None


@dataclass(frozen=True)
class AssistantRequest:
    """Une question prête à partir : le digest est déjà construit, il ne reste que l'envoi (qui peut durer).
    `snapshot` : les livres de comptes tels qu'ils étaient à la question ; les outils demandés par l'assistant
    s'exécutent dessus, hors du fil de l'interface (jamais sur les données qui continuent d'évoluer)."""
    url: str
    token: str
    payload: dict
    snapshot: tuple = ()                 # ((nom du portefeuille, Ledger), ...)
    scope: Optional[str] = None          # un seul portefeuille, ou None pour tous
    send_labels: bool = False
    use_tools: bool = False


@dataclass(frozen=True)
class AssistantAnswer:
    text: str
    suggestions: tuple = ()
    model: str = ""
    cached: bool = False
    calls: tuple = ()           # ToolCall : l'assistant demande des outils (alors `text` est vide)
    consulted: tuple = ()       # ce qui a été consulté pour obtenir cette réponse, en clair (« résumé de 2026-05 »)


@dataclass(frozen=True)
class ConnectionReport:
    connectivity: Connectivity
    message: str                  # phrase prête à afficher
    health: Optional[AssistantHealth] = None
