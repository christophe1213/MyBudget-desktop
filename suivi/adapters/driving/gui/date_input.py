"""Logique du champ de date (sans aucune bibliothèque graphique : testable sans écran).

Le composant graphique (`ctk/date_picker.py`) ne fait que brancher ces fonctions sur des widgets :

  - `mask_date_text`  : met en forme la saisie au fil de la frappe (les « / » s'insèrent tout seuls) ;
  - `month_grid`      : les 6 semaines affichées par le calendrier (hauteur toujours identique) ;
  - `DateFieldModel`  : valide la saisie à la sortie du champ (date invalide -> dernière date valide) et dit si la
                        valeur a vraiment changé, pour ne prévenir le contrôleur que quand c'est utile.
"""
from __future__ import annotations

import calendar
import datetime as dt
from typing import Callable, Optional

from .formatting import format_date, format_month
from .parsing import InvalidInput, parse_date

WEEKDAYS = ("L", "M", "M", "J", "V", "S", "D")      # la semaine commence le lundi
MIN_YEAR, MAX_YEAR = 1900, 2200

_SEPARATORS = "/-. "
_LIMITS = (2, 2, 4)                                  # jour, mois, année : chiffres au plus dans chaque groupe


def parse_strict(text: str) -> Optional[dt.date]:
    """La date saisie, ou None si le texte n'en est pas une (année hors de 1900-2200 comprise)."""
    try:
        day = parse_date(text)
    except InvalidInput:
        return None
    return day if MIN_YEAR <= day.year <= MAX_YEAR else None


def mask_date_text(raw: str, cursor: Optional[int] = None) -> tuple[str, int]:
    """Met la saisie en forme JJ/MM/AAAA et retourne (texte, position du curseur).

    Sans séparateur, les « / » apparaissent après le jour puis le mois : 1234 -> 12/34. Avec des séparateurs saisis
    à la main (« / », « - », « . » ou espace), chaque groupe garde ses chiffres : 1/9/2026 reste 1/9/2026 (la date
    sera complétée à 01/09/2026 en sortant du champ). Tout ce qui n'est pas un chiffre est ignoré, au-delà de
    8 chiffres aussi. Le curseur reste après le même nombre de chiffres ; en fin de texte, il y reste.
    """
    groups: list[str] = []
    current = ""
    pending_separator = False
    for char in raw:
        if char.isdigit():
            if len(current) == _LIMITS[len(groups)]:      # groupe plein : le chiffre ouvre le suivant
                groups.append(current)
                current = ""
                if len(groups) == 3:
                    break                                 # au-delà de la date : ignoré
            current += char
            pending_separator = False
        elif char in _SEPARATORS and current and len(groups) < 2:
            groups.append(current)
            current = ""
            pending_separator = True
        # tout autre caractère (lettre, séparateur sans chiffre avant) est ignoré
    parts = groups + ([current] if current else [])
    text = "/".join(parts)
    if not current and pending_separator and 0 < len(groups) < 3:
        text += "/"
    if cursor is None or cursor >= len(raw):
        return text, len(text)
    digits_before = sum(1 for c in raw[:cursor] if c.isdigit())
    position, seen = 0, 0
    for position, char in enumerate(text):
        if seen == digits_before:
            break
        if char.isdigit():
            seen += 1
    else:
        position = len(text)
    return text, position


def month_grid(year: int, month: int) -> list[list[dt.date]]:
    """6 semaines de 7 jours (lundi en premier) couvrant le mois ; les jours des mois voisins complètent."""
    weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(year, month)
    while len(weeks) < 6:
        weeks.append([day + dt.timedelta(days=7) for day in weeks[-1]])
    return weeks


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def month_title(year: int, month: int) -> str:
    """Novembre 2026"""
    return f"{format_month(dt.date(year, month, 1)).capitalize()} {year}"


class DateFieldModel:
    """État d'un champ de date : dernière date valide et valeur déjà prise en compte.

    `allow_empty` : un champ vide est une valeur permise (ex. « à partir du : vide = tout l'historique »).
    """

    def __init__(self, text: str = "", allow_empty: bool = False,
                 today: Callable[[], dt.date] = dt.date.today):
        self.allow_empty = allow_empty
        self._today = today
        self.last_valid: Optional[dt.date] = parse_strict(text)
        self._baseline = self._normalized(text)

    # ---- lecture ------------------------------------------------------------------------------------
    def today(self) -> dt.date:
        return self._today()

    def observe(self, text: str) -> None:
        """À appeler à chaque changement de la variable : retient la dernière date valide."""
        day = parse_strict(text)
        if day is not None:
            self.last_valid = day

    def selected(self, text: str) -> Optional[dt.date]:
        """Le jour à surligner dans le calendrier : la saisie si elle est valide, sinon la dernière date valide."""
        return parse_strict(text) or self.last_valid

    def month_to_show(self, text: str) -> tuple[int, int]:
        day = self.selected(text) or self.today()
        return day.year, day.month

    # ---- validation ---------------------------------------------------------------------------------
    def begin(self, text: str) -> None:
        """Le champ devient actif (focus, calendrier ouvert) : ce qu'il contient alors est la valeur de départ."""
        self._baseline = self._normalized(text)

    def commit(self, text: str) -> tuple[str, bool]:
        """(texte à afficher, la valeur a-t-elle changé ?) : normalise JJ/MM/AAAA, ou revient à la dernière date valide."""
        result = self._normalized(text)
        changed = result != self._baseline
        self._baseline = result
        day = parse_strict(result)
        if day is not None:
            self.last_valid = day
        return result, changed

    def _normalized(self, text: str) -> str:
        if not text.strip() and self.allow_empty:
            return ""
        day = parse_strict(text)
        if day is not None:
            return format_date(day)
        return format_date(self.last_valid) if self.last_valid else ""
