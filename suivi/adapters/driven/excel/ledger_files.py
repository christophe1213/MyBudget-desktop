"""Fichier d'échange d'un portefeuille au format Excel : export (même classeur que l'application) et lecture
tolérante pour l'import avec validation."""
from __future__ import annotations

import os
from typing import Optional

from ....application.dto import LedgerFileContent
from ....application.errors import StorageError
from ....application.ports.outbound import LedgerFiles
from ....domain.model.ledger import Ledger
from ....domain.services.balances import BalanceCalculator
from .inspector import inspect_workbook
from .locations import FileLocationPolicy
from .repository import ExcelLedgerRepository


class ExcelLedgerFiles(LedgerFiles):
    patterns = ("*.xlsx",)
    file_extension = ".xlsx"

    def __init__(self, balances: Optional[BalanceCalculator] = None):
        self._balances = balances or BalanceCalculator()

    def inspect(self, source: str) -> LedgerFileContent:
        if not os.path.isfile(source):
            raise StorageError(f"Fichier introuvable : {source}")
        return inspect_workbook(source)

    def write(self, destination: str, ledger: Ledger) -> None:
        path = os.path.abspath(destination)
        if not path.lower().endswith(self.file_extension):
            path += self.file_extension
        # même écriture que les classeurs de l'application (fichier temporaire puis remplacement : rien n'est
        # corrompu si le classeur est ouvert dans Excel)
        repository = ExcelLedgerRepository(FileLocationPolicy(os.path.dirname(path)), self._balances)
        repository.save(path, ledger)
