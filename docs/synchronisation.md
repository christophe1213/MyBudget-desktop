# Synchronisation entre appareils

L'onglet **Synchronisation** démarre un petit serveur local (`suivi/adapters/driving/sync_server.py`) et affiche un QR code
contenant son adresse et un **jeton d'appairage**. Un appareil du même réseau Wi-Fi qui flashe le QR code se connecte par
WebSocket (`ws://adresse:port/ws?token=…`) et peut envoyer ses données au PC, ou recevoir celles du PC.

Le serveur écoute sur toutes les interfaces réseau (`0.0.0.0`) tant qu'il est démarré, et le trafic n'est **pas chiffré** :
à n'utiliser que sur un réseau de confiance. Le jeton change à chaque démarrage du serveur ; sans lui, le WebSocket refuse
la connexion (403). Au plus 8 appareils à la fois.

Adresses HTTP : `/ws` (WebSocket), `/health` (état), `/qr.png` (QR code, nécessite `qrcode[pil]`), `/` (page de test).

## Messages (un message = un texte JSON)

| Sens | Message | Rôle |
|---|---|---|
| appareil → PC | `{"type":"hello","deviceId":"…","name":"…"}` | l'appareil se présente (une fois, dès la connexion) |
| appareil → PC | `{"type":"data","payload":{…format « repere »…}}` | envoie ses données au PC |
| appareil → PC | `{"type":"request","start":"AAAA-MM-JJ"}` | demande les données du PC (date facultative) |
| PC → appareil | `{"type":"data","payload":{…}}` | envoie les données du PC |
| PC → appareil | `{"type":"request","start":"AAAA-MM-JJ"}` | demande à l'appareil d'envoyer ses données (date facultative) |
| les deux sens | `{"type":"ack","message":"…"}` / `{"type":"error","message":"…"}` | réponse à un `data` : reçu / refusé |

Rien n'est envoyé ni modifié sans confirmation : avant chaque envoi et avant chaque réception, la liste exacte des données
est affichée et l'utilisateur confirme ou annule. À la réception, les données sont **fusionnées** (nouvelles transactions et
catégories seulement ; rien n'est supprimé, modifié ni dupliqué) dans les portefeuilles du même nom.

### `hello` : reconnaître l'appareil

- `deviceId` : identifiant propre à l'appareil, **stable d'une connexion à l'autre** (UUID généré une fois et conservé).
  De 8 à 100 caractères : lettres, chiffres et `. _ : -`. Le préfixe `ip:` est réservé.
- `name` : nom à afficher (facultatif, 60 caractères au plus).
- Ce n'est **pas un secret** : n'importe qui possédant le jeton peut annoncer n'importe quel identifiant. Il sert à
  reconnaître un appareil, pas à l'authentifier ; l'accès reste protégé par le jeton d'appairage.
- Un appareil qui n'envoie pas de `hello` fonctionne comme avant : le PC l'identifie alors par son adresse IP
  (`ip:192.168.1.12`, nom « Appareil 192.168.1.12 »). Comme une adresse IP peut changer, il est reconnu moins bien.
- Un `hello` invalide est ignoré (noté au journal) : la connexion reste ouverte.

### `request` : la date de départ

`start` limite l'échange aux opérations datées de ce jour ou après. Un appareil qui ne lit pas `start` envoie tout son
historique : la fusion n'ajoute jamais deux fois la même transaction, c'est seulement plus long.

### `ack` : confirmer une réception

Un appareil qui reçoit des données du PC doit répondre **`ack`** (ou `error` s'il les refuse). Le PC ne retient « envoi réussi »
qu'à ce moment-là : sans `ack`, la date de dernière synchronisation n'avance pas.

## Appareils connus et date proposée

Le PC retient, dans la base (`repere.db`, table `known_device`, schéma 5), chaque appareil : identifiant, nom, dernière adresse IP,
dernière visite, dernier **envoi** (confirmé par `ack`) et dernière **réception** (fusionnée sans échec). Ils sont listés dans
« Appareils connus » ; on peut les **renommer** (le nom choisi n'est jamais remplacé par celui que l'appareil annonce) ou les
**oublier**.

À la connexion d'un appareil, le champ « Synchroniser à partir du » est rempli avec **la date de sa plus ancienne
synchronisation** (la plus ancienne des deux directions, pour ne rien oublier de ce qui n'a pas été reçu). Règles :

- appareil jamais synchronisé (ou plusieurs appareils dont l'un est nouveau) : champ vide = tout l'historique ;
- plusieurs appareils connectés : la date la plus ancienne ;
- la date saisie par l'utilisateur n'est **jamais écrasée** : on ne remplit le champ que s'il contient encore la dernière
  date proposée (ou rien) ;
- la date proposée est celle du jour de la dernière synchronisation (les opérations de ce jour sont renvoyées, sans doublon).
  Une opération saisie après coup avec une date plus ancienne ne serait pas reprise : `SUGGESTION_MARGIN_DAYS`
  (`application/use_cases/devices.py`) permet d'ajouter des jours de marge.

En mode `--excel`, la mémoire des appareils ne dure que le temps de la session.

## Journal

Chaque événement est noté dans la table `sync_log` (connexions, identifications, envois, réceptions, refus, erreurs,
dates enregistrées) et affiché dans l'onglet.

Dépendances : `pip install qrcode[pil]` (le QR code est facultatif, le reste de l'application fonctionne sans).
