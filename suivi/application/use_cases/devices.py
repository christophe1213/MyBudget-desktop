"""Mémoire des appareils de synchronisation : reconnaître un appareil d'une fois sur l'autre et proposer, pour la
synchronisation suivante, la date à partir de laquelle échanger les données."""
from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Optional, Sequence

from ...domain.model.errors import DomainError
from ..dto import KnownDevice
from ..ports.inbound import ManageDevices
from ..ports.outbound import Clock, DeviceRegistry

MAX_NAME_LENGTH = 60
# Jours de marge retirés à la date proposée. 0 : on repart exactement du jour de la dernière synchronisation (les
# opérations de ce jour-là sont renvoyées, la fusion n'en crée jamais en double). Une opération saisie après coup avec
# une date plus ancienne que la dernière synchronisation n'est pas reprise : augmentez cette valeur pour l'attraper.
SUGGESTION_MARGIN_DAYS = 0


def clean_name(text: str) -> str:
    """Nom lisible : sans caractères de contrôle, espaces simples, 60 caractères au plus."""
    printable = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(printable.split())[:MAX_NAME_LENGTH].strip()


class DeviceMemoryUseCase(ManageDevices):
    def __init__(self, registry: DeviceRegistry, clock: Clock):
        self._registry = registry
        self._clock = clock

    def known(self) -> list[KnownDevice]:
        return self._registry.all()

    def find(self, key: str) -> Optional[KnownDevice]:
        return self._registry.find(key)

    def identify(self, key: str, name: str, address: str) -> KnownDevice:
        now = self._clock.now()
        announced = clean_name(name)
        current = self._registry.find(key)
        if current is None:
            device = KnownDevice(key, announced or f"Appareil {address}", address, now, now)
        else:
            keep_name = current.renamed or not announced     # le nom choisi par l'utilisateur prime
            device = dataclasses.replace(current, name=current.name if keep_name else announced,
                                         address=address, last_seen=now)
        self._registry.save(device)
        return device

    def rename(self, key: str, name: str) -> None:
        name = clean_name(name)
        if not name:
            raise DomainError("Le nom de l'appareil ne peut pas être vide.")
        current = self._registry.find(key)
        if current is not None:
            self._registry.save(dataclasses.replace(current, name=name, renamed=True))

    def forget(self, key: str) -> None:
        self._registry.forget(key)

    def record_sent(self, key: str) -> None:
        self._mark(key, sent=True)

    def record_received(self, key: str) -> None:
        self._mark(key, sent=False)

    def _mark(self, key: str, sent: bool) -> None:
        current = self._registry.find(key)
        if current is None:
            return
        now = self._clock.now()
        marks = {"last_sent": now} if sent else {"last_received": now}
        self._registry.save(dataclasses.replace(current, last_seen=now, **marks))

    def suggested_start(self, keys: Sequence[str]) -> Optional[dt.date]:
        oldest: list[dt.datetime] = []
        for key in keys:
            device = self._registry.find(key)
            marks = [m for m in (device.last_sent, device.last_received) if m] if device else []
            if not marks:
                return None                     # appareil jamais synchronisé : il lui faut tout l'historique
            oldest.append(min(marks))           # une direction en retard (jamais reçu ?) n'est pas oubliée
        if not oldest:
            return None
        return min(oldest).date() - dt.timedelta(days=SUGGESTION_MARGIN_DAYS)
