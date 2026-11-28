"""Lecture TOLÉRANTE d'un classeur avant import : tout ce qui est valide est repris, le reste est signalé.

Contrairement à `ExcelLedgerRepository.load` (qui s'arrête à la première ligne invalide, car il relit les fichiers
de l'application elle-même), on lit ici un fichier qui vient de l'extérieur : l'utilisateur doit voir TOUS les
problèmes, ligne par ligne, avant de décider d'importer. Rien n'est arrondi en silence : un montant décimal est
signalé et sa ligne n'est pas reprise (la base n'accepte que des entiers).
"""
from __future__ import annotations

import os
from typing import Optional

from openpyxl import load_workbook

from ....application.dto import FileIssue, LedgerFileContent
from ....application.errors import StorageError
from ....domain.model.ledger import Ledger
from ....domain.model.transaction import Transaction
from .codec import COLUMNS, normalize_header, parse_date_cell, parse_kind

_BLANK = (None, "")


def _whole(value) -> Optional[int]:
    """Nombre entier lu dans une cellule (nombre ou texte « 3 200 »), ou None s'il n'est pas entier."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.replace("\u202f", "").replace("\xa0", "").replace(" ", "").replace(",", ".")
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    return int(number) if number.is_integer() else None


def inspect_workbook(path: str) -> LedgerFileContent:
    name = os.path.basename(path)
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except PermissionError as e:
        raise StorageError(f"Impossible de lire {name} : fermez-le dans Excel puis réessayez.", locked=True) from e
    except Exception as e:  # noqa: BLE001
        raise StorageError(f"Impossible de lire {name} : {e}") from e
    try:
        issues: list[FileIssue] = []
        declared, budgets, openings = _categories(workbook, issues)
        initial = _initial_balance(workbook, issues)
        sheet = workbook["Transactions"] if "Transactions" in workbook.sheetnames else workbook.worksheets[0]
        transactions, ignored = _transactions(sheet, name, issues)

        known = {c.casefold(): c for c in declared}
        categories = list(declared)
        resolved = []
        for t in transactions:   # « Bazar » dans les transactions = « bazar » déclaré : une seule catégorie
            canonical = known.get(t.category.casefold())
            if canonical is None:
                canonical = known[t.category.casefold()] = t.category
                categories.append(canonical)
            resolved.append(Transaction(t.date, canonical, t.kind, t.label, t.amount))
        ledger = Ledger(resolved, initial, categories, budgets, openings)
        return LedgerFileContent(ledger, tuple(declared), tuple(issues), ignored)
    except StorageError:
        raise
    except Exception as e:  # noqa: BLE001
        raise StorageError(f"{name} est invalide : {e}") from e
    finally:
        workbook.close()


def _transactions(sheet, file_name: str, issues: list[FileIssue]) -> tuple[list[Transaction], int]:
    rows = sheet.iter_rows(values_only=True)
    try:
        header = next(rows, None)
        if header is None:
            raise StorageError(f"{file_name} : la feuille des transactions est vide.")
        index = {normalize_header(h): i for i, h in enumerate(header)}
        missing = [c for c in COLUMNS if c not in index]
        if missing:
            raise StorageError(f"{file_name} : colonnes manquantes : {', '.join(missing)} "
                               f"(attendues : {', '.join(COLUMNS)}).")
        result, ignored = [], 0
        for line, row in enumerate(rows, start=2):
            raw = [row[index[c]] if index[c] < len(row) else None for c in COLUMNS]
            if all(cell in _BLANK for cell in raw):
                continue
            raw_date, raw_category, raw_kind, raw_label, raw_amount = raw
            problems = []
            date = parse_date_cell(raw_date)
            if date is None:
                problems.append("date manquante" if raw_date in _BLANK else f"date illisible ({raw_date!r})")
            category = str(raw_category or "").strip()
            if not category:
                problems.append("catégorie manquante")
            kind = parse_kind(raw_kind)
            if kind is None:
                problems.append("type inconnu (attendu : dépense ou dépôt)")
            amount = _whole(raw_amount)
            if raw_amount in _BLANK:
                problems.append("montant manquant")
            elif amount is None:
                problems.append(f"montant non entier ou illisible ({raw_amount!r})")
            elif amount <= 0:
                problems.append("montant nul ou négatif")
            if problems:
                issues.append(FileIssue("Transactions", line, "; ".join(problems) + " : ligne ignorée"))
                ignored += 1
                continue
            result.append(Transaction(date, category, kind, str(raw_label or "").strip(), amount))
        return result, ignored
    finally:
        rows.close()


def _categories(workbook, issues: list[FileIssue]) -> tuple[list[str], dict[str, int], dict[str, int]]:
    if "Catégories" not in workbook.sheetnames:
        return [], {}, {}
    rows = workbook["Catégories"].iter_rows(values_only=True)
    try:
        header = next(rows, None) or ()
        columns = {normalize_header(h): i for i, h in enumerate(header)}
        if "categorie" not in columns:
            issues.append(FileIssue("Catégories", 1, "colonne « categorie » absente : feuille ignorée"))
            return [], {}, {}
        names: list[str] = []
        budgets: dict[str, int] = {}
        openings: dict[str, int] = {}
        for line, row in enumerate(rows, start=2):
            i = columns["categorie"]
            name = str(row[i] or "").strip() if len(row) > i else ""
            if not name:
                continue
            if name.casefold() in {n.casefold() for n in names}:
                issues.append(FileIssue("Catégories", line, f"catégorie « {name} » en double : ligne ignorée"))
                continue
            names.append(name)
            for column, label, target in (("budget_jour", "budget par jour", budgets),
                                          ("solde_depart", "solde de départ", openings)):
                j = columns.get(column)
                raw = row[j] if j is not None and len(row) > j else None
                if raw in _BLANK:
                    continue
                value = _whole(raw)
                if value is None or value < 0:
                    issues.append(FileIssue("Catégories", line, f"{label} invalide ({raw!r}) : ramené à 0"))
                elif value > 0:
                    target[name] = value
        return names, budgets, openings
    finally:
        rows.close()


def _initial_balance(workbook, issues: list[FileIssue]) -> int:
    if "Paramètres" not in workbook.sheetnames:
        return 0
    rows = workbook["Paramètres"].iter_rows(min_row=2, values_only=True)
    try:
        for line, row in enumerate(rows, start=2):
            if row and row[0] == "solde_initial" and row[1] not in _BLANK:
                value = _whole(row[1])
                if value is None or value < 0:
                    issues.append(FileIssue("Paramètres", line, f"solde initial refusé ({row[1]!r}) : "
                                                               "un nombre entier positif ou nul est attendu, ramené à 0"))
                    return 0
                return value
        return 0
    finally:
        rows.close()
