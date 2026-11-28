from __future__ import annotations

import os

from ...domain.model.errors import DomainError
from ...domain.model.ledger import Ledger
from ...domain.model.transaction import Kind
from ...domain.model.wallet import WalletCatalog, WalletRef
from ...domain.services.balances import BalanceCalculator
from ..dto import CategoryInfo, LedgerFileContent, WalletImportPreview, WalletSummary
from ..errors import StorageError
from ..events import Event, EventEmitter
from ..naming import slug
from ..ports.inbound import ManageWallets
from ..ports.outbound import LedgerFiles, LedgerRepository, LocationPolicy, WalletRegistry
from ..session import LedgerSession


class WalletsUseCase(ManageWallets):
    """Créer, associer, renommer, retirer et ouvrir des portefeuilles (le stockage n'est jamais supprimé)."""

    def __init__(self, registry: WalletRegistry, ledgers: LedgerRepository, locations: LocationPolicy,
                 balances: BalanceCalculator, session: LedgerSession, events: EventEmitter,
                 files: LedgerFiles):
        self._registry = registry
        self._ledgers = ledgers
        self._locations = locations
        self._balances = balances
        self._session = session
        self._events = events
        self._files = files
        self._catalog: WalletCatalog | None = None   # chargé par start()

    # ---- consultation --------------------------------------------------------------------
    def names(self) -> list[str]:
        return self._catalog.names

    def active_name(self) -> str:
        return self._catalog.active

    def link_patterns(self) -> tuple:
        return tuple(self._locations.link_patterns)

    def summaries(self) -> list[WalletSummary]:
        result = []
        for ref in self._catalog.wallets:
            active = ref.name == self._catalog.active
            shown = self._locations.describe(ref.location)
            ledger = self._session.ledger if active else self._read(ref.location)
            if ledger is None:
                result.append(WalletSummary(ref.name, ref.location, active, None, None, shown))
            else:
                result.append(WalletSummary(ref.name, ref.location, active, len(ledger.transactions),
                                            self._balances.total(ledger), shown, ledger.initial_balance))
        return result

    def _read(self, location: str):
        if not self._ledgers.exists(location):
            return None
        try:
            return self._ledgers.load(location)
        except StorageError:
            return None

    # ---- actions ---------------------------------------------------------------------------
    def start(self) -> None:
        try:
            self._catalog = self._registry.load()
            self._registry.save(self._catalog)   # crée la liste au premier lancement
        except StorageError:
            if self._catalog is None:
                raise
        self._session.open(self._catalog.active_ref.location)

    def open(self, name: str) -> None:
        if name != self._catalog.active:
            self._switch(self._catalog.activated(name))

    def create(self, name: str, initial_balance: int = 0) -> WalletRef:
        name = name.strip()
        self._catalog.check_name(name)
        self._check_balance(initial_balance)
        location = self._locations.suggest_location(name, [w.location for w in self._catalog.wallets])
        self._ledgers.save(location, Ledger(initial_balance=initial_balance))
        ref = WalletRef(name, location)
        self._switch(self._catalog.with_wallet(ref, make_active=True))
        return ref

    def prepare_link(self, path: str) -> str:
        location = self._locations.location_from_path(path)
        taken = {self._locations.canonical(w.location) for w in self._catalog.wallets}
        if self._locations.canonical(location) in taken:
            raise DomainError("Ce fichier est déjà utilisé par un portefeuille.")
        try:
            self._ledgers.load(location)
        except StorageError as e:
            raise DomainError(f"Ce fichier n'est pas un fichier de transactions valide :\n{e}") from e
        return location

    def link(self, name: str, location: str) -> None:
        self._switch(self._catalog.with_wallet(WalletRef(name.strip(), location), make_active=True))

    def rename(self, old: str, new: str) -> None:
        self._catalog = self._catalog.renamed(old, new.strip())
        self._persist_and_notify()

    def update(self, name: str, new_name: str, initial_balance: int) -> None:
        new_name = new_name.strip()
        self._check_balance(initial_balance)
        ref = self._catalog.find(name)
        catalog = self._catalog.renamed(name, new_name) if new_name != name else self._catalog   # valide le nom d'abord
        if ref.name == self._catalog.active:
            self._session.apply(lambda ledger: ledger.set_initial_balance(initial_balance))
        else:
            if not self._ledgers.exists(ref.location):
                raise DomainError(f"Le stockage du portefeuille « {name} » est introuvable.")
            ledger = self._ledgers.load(ref.location)
            if ledger.initial_balance != initial_balance:
                ledger.set_initial_balance(initial_balance)
                self._ledgers.save(ref.location, ledger)
        self._catalog = catalog
        self._persist_and_notify()

    @staticmethod
    def _check_balance(amount: int) -> None:
        if amount < 0:
            raise DomainError("Le solde d'un portefeuille ne peut pas être négatif.")

    def remove(self, name: str) -> None:
        remaining = self._catalog.without(name)
        if name == self._catalog.active:
            self._switch(remaining)   # le premier portefeuille restant devient actif
        else:
            self._catalog = remaining
            self._persist_and_notify()

    def removal_deletes_data(self) -> bool:
        return bool(self._locations.deletes_data_on_remove)

    # ---- fichier d'échange (Excel) : import avec validation, export ---------------------------
    def import_patterns(self) -> tuple:
        return tuple(self._files.patterns)

    def preview_wallet_import(self, source: str) -> WalletImportPreview:
        content = self._read_file(source)
        ledger = content.ledger
        deposits = sum(t.amount for t in ledger.transactions if t.kind is Kind.DEPOSIT)
        expenses = sum(t.amount for t in ledger.transactions if t.kind is Kind.EXPENSE)
        categories = tuple(CategoryInfo(c, ledger.category_usage(c), ledger.daily_budget(c), ledger.opening_balance(c))
                           for c in ledger.categories)
        deduced = tuple(c for c in ledger.categories if c not in content.declared_categories)
        suggested = os.path.splitext(os.path.basename(source))[0]
        return WalletImportPreview(suggested, ledger.initial_balance, ledger.transactions, categories, deduced,
                                   content.issues, content.ignored_rows, deposits, expenses)

    def import_wallet(self, source: str, name: str) -> WalletRef:
        name = name.strip()
        self._catalog.check_name(name)   # avant de lire le fichier : échec rapide
        ledger = self._read_file(source).ledger
        location = self._locations.suggest_location(name, [w.location for w in self._catalog.wallets])
        ref = WalletRef(name, location)
        catalog = self._catalog.with_wallet(ref, make_active=True)
        self._ledgers.save(location, ledger)
        self._switch(catalog)
        return ref

    def _read_file(self, source: str) -> LedgerFileContent:
        content = self._files.inspect(source)
        if not content.ledger.transactions and not content.ledger.categories:
            raise DomainError("Ce fichier ne contient aucune transaction ni catégorie valide.")
        return content

    def export_file_name(self, name: str) -> str:
        return f"{slug(name)}{self._files.file_extension}"

    def export_wallet(self, name: str, destination: str) -> None:
        ref = self._catalog.find(name)
        if ref.name == self._catalog.active:
            ledger = self._session.ledger
        elif self._ledgers.exists(ref.location):
            ledger = self._ledgers.load(ref.location)
        else:
            raise DomainError(f"Le stockage du portefeuille « {name} » est introuvable.")
        self._files.write(destination, ledger)

    # ---- interne ---------------------------------------------------------------------------
    def _switch(self, catalog: WalletCatalog) -> None:
        """Change de portefeuille actif ; en cas d'échec de lecture, on garde l'état précédent."""
        previous = self._catalog
        self._catalog = catalog
        try:
            self._session.open(catalog.active_ref.location)
        except Exception:
            self._catalog = previous
            raise
        self._persist_and_notify()

    def _persist_and_notify(self) -> None:
        self._registry.save(self._catalog)
        self._events.emit(Event.CATALOG_CHANGED)
