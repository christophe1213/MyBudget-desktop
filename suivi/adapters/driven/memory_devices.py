"""Mémoire des appareils en RAM (stockage Excel, option --excel) : valable le temps de la session.

Même contrat que l'adaptateur SQLite (`DeviceRegistry`)."""
from __future__ import annotations

from typing import Optional

from ...application.dto import KnownDevice
from ...application.ports.outbound import DeviceRegistry


class InMemoryDeviceRegistry(DeviceRegistry):
    def __init__(self):
        self._devices: dict[str, KnownDevice] = {}
        self._order: dict[str, int] = {}          # ordre d'arrivée : départage deux visites à la même seconde

    def all(self) -> list[KnownDevice]:
        return sorted(self._devices.values(), key=lambda d: (d.last_seen, self._order[d.key]), reverse=True)

    def find(self, key: str) -> Optional[KnownDevice]:
        return self._devices.get(key)

    def save(self, device: KnownDevice) -> None:
        self._order.setdefault(device.key, len(self._order) + 1)
        self._devices[device.key] = device

    def forget(self, key: str) -> None:
        self._devices.pop(key, None)
