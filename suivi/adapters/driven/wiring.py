"""Lots d'adaptateurs pilotés prêts à brancher : c'est ICI (et dans main.py) qu'on choisit le stockage."""
from __future__ import annotations

import os
import uuid

from ...application.ports.outbound import DrivenPorts, SyncJournal
from ...domain.model.wallet import WalletRef
from ...domain.services.balances import BalanceCalculator
from .excel.importer import ExcelTransactionImporter
from .excel.ledger_files import ExcelLedgerFiles
from .excel.locations import FileLocationPolicy
from .excel.repository import ExcelLedgerRepository
from .assistant_settings import JsonFileAssistantSettings
from .env_endpoint import EnvAssistantEndpoint
from .excel.report_exporter import ExcelReportExporter
from .http_assistant import HttpAssistantGateway
from .memory_conversations import InMemoryConversationStore
from .memory_devices import InMemoryDeviceRegistry
from .memory_labels import InMemoryLabelSuggestions
from .sqlite.assistant_settings import SqliteAssistantSettings
from .sqlite.conversations import SqliteConversationStore
from .sqlite.journal import SqliteSyncJournal
from .sqlite.devices import SqliteDeviceRegistry
from .sqlite.labels import SqliteLabelSuggestions
from .sqlite.storage import SqliteDatabase, SqliteLedgerRepository, SqliteLocationPolicy, SqliteWalletRegistry
from .system import SystemClock, SystemFileOpener
from .text_registry import TextFileWalletRegistry

DEFAULT_WALLET_NAME = "Principal"
DATABASE_FILE = "repere.db"   # base unique : portefeuilles, catégories, transactions, réglages, journal


def excel_ports(data_dir: str) -> DrivenPorts:
    """Ancien stockage (option --excel) : un classeur par portefeuille, liste dans portefeuilles.txt."""
    locations = FileLocationPolicy(data_dir)
    return DrivenPorts(
        ledgers=ExcelLedgerRepository(locations, BalanceCalculator()),
        locations=locations,
        registry=TextFileWalletRegistry(data_dir, "portefeuilles.txt",
                                        WalletRef(DEFAULT_WALLET_NAME, "transactions.xlsx")),
        importer=ExcelTransactionImporter(), exporter=ExcelReportExporter(), files=ExcelLedgerFiles(),
        opener=SystemFileOpener(), clock=SystemClock(),
        labels=InMemoryLabelSuggestions(),      # sans base : les libellés et les appareils ne survivent pas à la session
        devices=InMemoryDeviceRegistry(),
        assistant_settings=JsonFileAssistantSettings(data_dir), assistant=HttpAssistantGateway(),
        assistant_endpoint=EnvAssistantEndpoint(), conversations=InMemoryConversationStore())


def sqlite_ports(data_dir: str) -> DrivenPorts:
    """Stockage par défaut : tous les portefeuilles dans une base SQLite (repere.db).
    Excel reste le format d'échange : export d'un portefeuille, import avec validation."""
    database = SqliteDatabase(os.path.join(data_dir, DATABASE_FILE))
    return DrivenPorts(
        ledgers=SqliteLedgerRepository(database), locations=SqliteLocationPolicy(),
        registry=SqliteWalletRegistry(database, WalletRef(DEFAULT_WALLET_NAME, str(uuid.uuid4()))),
        importer=ExcelTransactionImporter(), exporter=ExcelReportExporter(), files=ExcelLedgerFiles(),
        opener=SystemFileOpener(), clock=SystemClock(), labels=SqliteLabelSuggestions(database),
        devices=SqliteDeviceRegistry(database),
        assistant_settings=SqliteAssistantSettings(database, legacy=JsonFileAssistantSettings(data_dir)),
        assistant=HttpAssistantGateway(), assistant_endpoint=EnvAssistantEndpoint(),
        conversations=SqliteConversationStore(database))


def sqlite_journal(data_dir: str) -> SyncJournal:
    """Journal de synchronisation dans la même base (table sync_log)."""
    return SqliteSyncJournal(SqliteDatabase(os.path.join(data_dir, DATABASE_FILE)))
