from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Callable, Optional, Sequence, TypeVar

from .....application.dto import (KnownDevice, SyncExport, SyncPreview, SyncReport, SyncWalletPreview,
                                  WalletSyncStatus)
from .....application.errors import StorageError
from .....application.ports.inbound import EventSource, ManageDevices, SynchronizeData
from ... import sync_protocol as protocol
from ..contract.dto import DeviceRow, Row
from ..contract.interfaces import Dialogs, SyncListener, SyncView
from ..formatting import format_ar, format_date
from ..parsing import InvalidInput, parse_date
from .base import Controller

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_ROWS = 2000   # lignes affichées dans la fenêtre de confirmation (le reste est quand même traité)
T = TypeVar("T")


@dataclass
class _Peer:
    """Un appareil connecté en ce moment. `key` : son identifiant (annoncé dans « hello », à défaut « ip:adresse »)."""
    key: str
    name: str
    address: str
    named: bool          # le nom est connu (annoncé par l'appareil ou déjà retenu) ; sinon on n'affiche que l'adresse


class SyncController(Controller, SyncListener):
    """Onglet « Synchronisation » : envoyer / récupérer des données et tenir le journal.

    RIEN ne part et RIEN n'est modifié sans confirmation : avant chaque envoi (voulu ou demandé par un appareil)
    et avant chaque réception, la liste exacte des données est affichée et l'utilisateur confirme ou annule.
    Chaque opération terminée est suivie d'une boîte de message.

    Les appareils sont reconnus d'une fois sur l'autre (identifiant annoncé dans « hello », à défaut adresse IP) : on
    retient quand chacun a été synchronisé pour PROPOSER, à sa prochaine connexion, la date de départ de l'échange. La
    date proposée remplit le champ tant que l'utilisateur ne l'a pas modifiée lui-même. Une synchronisation n'est
    retenue qu'une fois RÉUSSIE : envoi confirmé par l'appareil (« ack »), réception fusionnée sans échec.
    La mémoire des appareils est facultative : si elle est inaccessible, la synchronisation continue sans elle.
    """

    def __init__(self, events: EventSource, dialogs: Dialogs, view: SyncView, sync: SynchronizeData,
                 devices: ManageDevices):
        super().__init__(events, dialogs)
        self._view = view
        self._sync = sync
        self._devices = devices
        self._peers: dict[int, _Peer] = {}       # numéro de connexion -> appareil
        self._awaiting_ack: set[int] = set()     # connexions à qui l'on vient d'envoyer des données
        self._suggested = ""                     # dernière date que nous avons mise dans le champ
        view.set_listener(self)

    def refresh(self) -> None:
        self._view.show_journal(self._sync.recent_entries(), self._sync.journal_location())
        self._refresh_devices()

    # le journal ne dépend pas du portefeuille ouvert : on ne le recharge pas à chaque changement de données
    def on_wallet_changed(self) -> None: ...

    def on_data_changed(self) -> None: ...

    def on_imported(self) -> None: ...

    # ---- actions de l'utilisateur ----------------------------------------------------------------------
    def on_send(self) -> None:
        if not self._has_device():
            return
        with self.guard("Envoi"):
            start = self._start_date()
            export = self._sync.export_payload(start)
            heading = f"Envoyer {export.transactions} transaction(s) ({self._period(start)}) aux appareils connectés ?"
            if not self._confirm_send(export, heading):
                self._log("ENVOI", "Envoi annulé par l'utilisateur : rien n'a été envoyé.")
                return
            reached = self._view.send(protocol.data_message(export.payload))
            if reached == 0:
                self._dialogs.warning("Envoi", "Aucun appareil n'a reçu les données (connexion perdue ?).")
                return
            text = self._describe(export, start, f"{reached} appareil(s)")
            self._awaiting_ack |= set(self._peers)       # l'envoi n'est « réussi » que quand l'appareil confirme
            self._log("ENVOI", text)
            self._dialogs.info("Envoi terminé", f"Données envoyées à {reached} appareil(s).\n\n{text}")

    def on_fetch(self) -> None:
        if not self._has_device():
            return
        with self.guard("Demande"):
            start = self._start_date()
            reached = self._view.send(protocol.request_message(start))
            self._log("DEMANDE", f"Demande des données envoyée à {reached} appareil(s) ({self._period(start)}).")
            self._dialogs.info("Demande envoyée", f"Demande envoyée à {reached} appareil(s) ({self._period(start)}).\n\n"
                                                  "Les données reçues seront affichées pour confirmation avant d'être "
                                                  "ajoutées.")

    # ---- événements du réseau (déjà dans le thread de l'interface) -------------------------------------------
    def on_device_connected(self, client: int, address: str) -> None:
        key = f"{protocol.RESERVED_PREFIX}{address}"       # en attendant le « hello » : l'adresse IP
        known = self._try(lambda: self._devices.find(key))
        self._peers[client] = _Peer(key, known.name if known else "", address, named=known is not None)
        self._log("CONNEXION", f"Appareil connecté : {self._who(client, address)}")
        self._refresh_devices()

    def on_device_disconnected(self, client: int, address: str) -> None:
        self._log("CONNEXION", f"Appareil déconnecté : {self._who(client, address)}")
        self._peers.pop(client, None)
        self._awaiting_ack.discard(client)
        self._refresh_devices()

    def on_server_stopped(self) -> None:
        self._peers.clear()           # les numéros de connexion recommencent à 1 au prochain démarrage du serveur
        self._awaiting_ack.clear()
        self._refresh_devices()

    def _on_hello(self, client: int, address: str, body: dict) -> None:
        try:
            key, announced = protocol.device_info(body)
        except protocol.MessageError as error:
            self._log("ERREUR", f"{address} : {error}")      # l'appareil reste utilisable, identifié par son adresse
            return
        device = self._try(lambda: self._devices.identify(key, announced, address))
        name = device.name if device else (announced.strip() or f"Appareil {address}")
        self._peers[client] = _Peer(key, name, address, named=True)
        self._log("CONNEXION", f"Appareil identifié : {name} ({address})")
        self._refresh_devices()

    def on_message(self, client: int, address: str, text: str) -> None:
        try:
            kind, body = protocol.parse(text)
        except protocol.MessageError as error:
            self._fail(client, address, str(error), notify=False)
            return
        who = self._who(client, address)
        if kind == "hello":
            self._on_hello(client, address, body)
        elif kind == "data":
            self._receive(client, address, body.get("payload"))
        elif kind == "request":
            self._answer_request(client, address, body)
        elif kind == "error":   # réponse de l'appareil à un envoi : refus ou échec de son côté
            self._awaiting_ack.discard(client)
            self._log("ERREUR", f"{who} : {body.get('message', '')}")
            self._dialogs.warning("Réponse de l'appareil", f"{who} : {body.get('message', 'erreur')}")
        else:                   # « ack » : l'appareil confirme avoir reçu les données qu'on lui a envoyées
            self._log("RECEPTION", f"{who} : {body.get('message', '')}")
            if client in self._awaiting_ack:
                self._awaiting_ack.discard(client)
                self._remember_sync(client, sent=True)

    # ---- réception : aperçu -> confirmation -> fusion -> message --------------------------------------------
    def _receive(self, client: int, address: str, payload) -> None:
        who = self._who(client, address)
        try:
            preview = self._sync.preview_receive(payload)
            if preview.has_changes and not self._confirm_receive(who, preview):
                self._log("RECEPTION", f"{who} : réception refusée par l'utilisateur, rien n'a été modifié.")
                self._view.send(protocol.error_message("Réception refusée par l'utilisateur."), client)
                return
            report = self._sync.receive(payload)
        except Exception as error:  # noqa: BLE001  (donnée invalide ou stockage en échec : l'appareil est prévenu)
            self._fail(client, address, str(error))
            return
        summary = self._summarize(report)
        self._log("RECEPTION", f"{who} : {summary}")
        self._view.send(protocol.ack_message(summary), client)
        if not any(r.status is WalletSyncStatus.FAILED for r in report.results):
            self._remember_sync(client, sent=False)
        self._dialogs.info("Réception terminée", f"Données reçues de {who}.\n\n" + summary.replace(" ; ", "\n"))

    def _confirm_receive(self, address: str, preview: SyncPreview) -> bool:
        total = sum(len(w.transactions) for w in preview.wallets)
        notes = [self._receive_note(w) for w in preview.wallets]
        notes += [f"Attention : {w}" for w in preview.warnings]
        rows, hidden = self._rows(preview.wallets)
        if hidden:
            notes.append(f"{hidden} transaction(s) de plus ne sont pas affichées (elles seront ajoutées).")
        return self._view.confirm_transfer("Confirmer la réception", f"Ajouter {total} transaction(s) reçue(s) de "
                                           f"{address} à vos portefeuilles ?", notes, rows, "Ajouter")

    @staticmethod
    def _receive_note(wallet: SyncWalletPreview) -> str:
        if wallet.status is WalletSyncStatus.UNKNOWN_WALLET:
            return f"« {wallet.name} » : portefeuille inconnu sur ce PC, il sera ignoré."
        if wallet.status is WalletSyncStatus.FAILED:
            return f"« {wallet.name} » : lecture impossible ({wallet.detail}), il sera ignoré."
        text = f"« {wallet.name} » : {len(wallet.transactions)} nouvelle(s), {wallet.already_present} déjà présente(s)"
        return text + (f" ; catégories créées : {', '.join(wallet.new_categories)}" if wallet.new_categories else "")

    # ---- envoi : aperçu -> confirmation -> envoi -> message -------------------------------------------------
    def _answer_request(self, client: int, address: str, body: dict) -> None:
        who = self._who(client, address)
        try:
            raw = body.get("start")
            if raw in (None, ""):
                start = self._start_date()
            elif isinstance(raw, str) and _ISO_DATE.match(raw):
                start = dt.date.fromisoformat(raw)
            else:
                raise InvalidInput("Date de début invalide (format AAAA-MM-JJ attendu).")
            export = self._sync.export_payload(start)
            heading = (f"{who} demande vos données : envoyer {export.transactions} transaction(s) "
                       f"({self._period(start)}) ?")
            if not self._confirm_send(export, heading):
                self._log("ENVOI", f"{who} : envoi refusé par l'utilisateur, rien n'a été envoyé.")
                self._view.send(protocol.error_message("Envoi refusé par l'utilisateur."), client)
                return
        except Exception as error:  # noqa: BLE001
            self._fail(client, address, str(error))
            return
        self._view.send(protocol.data_message(export.payload), client)
        self._awaiting_ack.add(client)
        text = self._describe(export, start, f"{who} (à sa demande)")
        self._log("ENVOI", text)
        self._dialogs.info("Envoi terminé", f"Données envoyées à {who}.\n\n{text}")

    def _confirm_send(self, export: SyncExport, heading: str) -> bool:
        notes = []
        for wallet in export.details:
            if wallet.opening_balances:
                balances = ", ".join(f"{name} {format_ar(amount)}" for name, amount in wallet.opening_balances)
                notes.append(f"« {wallet.name} » : opérations antérieures résumées dans les soldes de départ : {balances}.")
        if export.skipped:
            notes.append(f"Portefeuilles illisibles, non envoyés : {', '.join(export.skipped)}.")
        rows, hidden = self._rows(export.details)
        if hidden:
            notes.append(f"{hidden} transaction(s) de plus ne sont pas affichées (elles seront envoyées).")
        return self._view.confirm_transfer("Confirmer l'envoi", heading, notes, rows, "Envoyer")

    # ---- interne ---------------------------------------------------------------------------------------
    @staticmethod
    def _rows(wallets: Sequence[SyncWalletPreview]) -> tuple[list[Row], int]:
        """Les lignes du tableau de confirmation (au plus MAX_ROWS) et le nombre de lignes non affichées."""
        rows, total = [], 0
        for wallet in wallets:
            for t in wallet.transactions:
                total += 1
                if len(rows) < MAX_ROWS:
                    rows.append(Row(str(len(rows)), (wallet.name, format_date(t.date), t.category, t.label,
                                                     format_ar(t.signed_amount))))
        return rows, total - len(rows)

    def _fail(self, client: int, address: str, message: str, notify: bool = True) -> None:
        who = self._who(client, address)
        self._log("ERREUR", f"{who} : {message}")
        self._view.send(protocol.error_message(message), client)
        if notify:
            self._dialogs.warning("Synchronisation impossible", f"{who} : {message}")

    def _has_device(self) -> bool:
        if self._view.device_count() > 0:
            return True
        self._dialogs.info("Synchronisation", "Aucun appareil connecté.\nDémarrez le serveur, puis flashez le QR code "
                                              "avec l'appareil (même réseau Wi-Fi).")
        return False

    def _start_date(self):
        text = self._view.start_date_text().strip()
        return parse_date(text) if text else None

    def _log(self, kind: str, message: str) -> None:
        self._view.show_message(self._sync.record(kind, message))

    @staticmethod
    def _period(start) -> str:
        return f"depuis le {format_date(start)}" if start else "tout l'historique"

    def _describe(self, export: SyncExport, start, target: str) -> str:
        text = (f"{export.wallets} portefeuille(s), {export.transactions} transaction(s), "
                f"{self._period(start)} -> {target}")
        return text + (f" (non lus : {', '.join(export.skipped)})" if export.skipped else "")

    @staticmethod
    def _summarize(report: SyncReport) -> str:
        parts = []
        for r in report.results:
            if r.status is WalletSyncStatus.MERGED:
                parts.append(f"{r.name} : {r.added} ajoutée(s), {r.already_present} déjà présente(s)")
            elif r.status is WalletSyncStatus.FAILED:
                parts.append(f"{r.name} : échec ({r.detail})")
            else:
                parts.append(f"{r.name} : {r.status.value}")
        return " ; ".join(parts) + ("".join(f" ATTENTION : {w}" for w in report.warnings))

    # ---- appareils connus : noms, dates de synchronisation, date proposée -------------------------------------
    def on_rename_device(self) -> None:
        key = self._view.selected_device()
        if key is None:
            self._dialogs.info("Appareils connus", "Sélectionnez d'abord un appareil dans la liste.")
            return
        with self.guard("Renommer l'appareil"):
            device = self._devices.find(key)
            if device is None:
                return
            name = self._dialogs.ask_text("Renommer l'appareil", "Nom de l'appareil :", device.name)
            if name is None:
                return
            self._devices.rename(key, name)
            for peer in self._peers.values():
                if peer.key == key:
                    peer.name, peer.named = self._devices.find(key).name, True
            self._refresh_devices()

    def on_forget_device(self) -> None:
        key = self._view.selected_device()
        if key is None:
            self._dialogs.info("Appareils connus", "Sélectionnez d'abord un appareil dans la liste.")
            return
        with self.guard("Oublier l'appareil"):
            device = self._devices.find(key)
            if device is None:
                return
            if not self._dialogs.confirm("Oublier l'appareil",
                                         f"Oublier « {device.name} » ?\n\nSa date de dernière synchronisation sera "
                                         "perdue : la prochaine synchronisation repartira de tout l'historique."):
                return
            self._devices.forget(key)
            self._log("APPAREIL", f"{device.name} : appareil oublié.")
            self._refresh_devices()

    def _try(self, action: Callable[[], T], default: Optional[T] = None) -> Optional[T]:
        """La mémoire des appareils est un confort : si elle est inaccessible, la synchronisation continue sans elle."""
        try:
            return action()
        except StorageError:
            return default

    def _who(self, client: int, address: str) -> str:
        """« Samsung de Thierry (192.168.1.12) », ou l'adresse seule d'un appareil qui ne s'est pas présenté."""
        peer = self._peers.get(client)
        return f"{peer.name} ({address})" if peer is not None and peer.named else address

    def _remember_sync(self, client: int, sent: bool) -> None:
        """Une synchronisation vient de réussir avec cet appareil : on retient la date pour la prochaine fois."""
        peer = self._peers.get(client)
        if peer is None:
            return

        def remember() -> None:
            if self._devices.find(peer.key) is None:      # appareil sans « hello » : retenu à sa première synchronisation
                self._devices.identify(peer.key, "", peer.address)
            (self._devices.record_sent if sent else self._devices.record_received)(peer.key)

        self._try(remember)
        self._log("APPAREIL", f"{self._who(client, peer.address)} : {'envoi' if sent else 'réception'} réussi(e), "
                              "date de synchronisation enregistrée.")
        self._refresh_devices()

    def _refresh_devices(self) -> None:
        known = self._try(self._devices.known, []) or []
        by_key = {d.key: d for d in known}
        online = {peer.key for peer in self._peers.values()}
        lines = [f"{self._who(c, p.address)} : {self._last_sync_text(by_key.get(p.key))}" for c, p in self._peers.items()]
        self._view.show_devices(lines, [self._row(d, d.key in online) for d in known])
        self._propose_start()

    def _propose_start(self) -> None:
        """Met dans le champ la date de départ conseillée pour les appareils connectés, sauf si l'utilisateur en a
        saisi une autre : sa saisie n'est jamais écrasée."""
        if not self._peers:
            return
        keys = [peer.key for peer in self._peers.values()]
        start = self._try(lambda: self._devices.suggested_start(keys))
        text = format_date(start) if start else ""
        if self._view.start_date_text().strip() == self._suggested:
            self._view.set_start_date_text(text)
        self._suggested = text

    @staticmethod
    def _stamp(moment: Optional[dt.datetime]) -> str:
        return f"{moment:%d/%m/%Y %H:%M}" if moment else ""

    def _last_sync_text(self, device: Optional[KnownDevice]) -> str:
        if device is None or not (device.last_sent or device.last_received):
            return "jamais synchronisé (tout l'historique)"
        parts = []
        if device.last_sent:
            parts.append(f"envoi le {format_date(device.last_sent.date())}")
        if device.last_received:
            parts.append(f"réception le {format_date(device.last_received.date())}")
        return "dernière synchronisation : " + ", ".join(parts)

    def _row(self, device: KnownDevice, connected: bool) -> DeviceRow:
        return DeviceRow(device.key, device.name, device.address, self._stamp(device.last_seen),
                         self._stamp(device.last_sent), self._stamp(device.last_received), connected)
