# Assistant budget (chatbot)

L'onglet **Assistant** permet de poser des questions en français sur son budget (« Comment économiser ce mois-ci ? »,
« Quels budgets sont dépassés ? »…). MyBudget n'appelle pas Gemini directement : il parle à **votre API**
(`api-budget-assitant`, FastAPI + Gemini), qui garde la clé Gemini côté serveur.

```
MyBudget → POST /chat (question + historique + digest, jeton) → API → Gemini → réponse → MyBudget
```

## Adresse de l'API : le fichier `.env`

L'adresse dépend du déploiement, pas de l'utilisateur : elle n'est **pas saisie** dans l'application. Copiez `.env.example` en
**`.env`** (dans le dossier de `main.py`, ou à côté de `MyBudget.exe` une fois compilé), puis renseignez :

```
MYBUDGET_ASSISTANT_URL=https://mon-assistant.example.com
```

MyBudget lit ce fichier au démarrage (relancez-le après une modification). Une vraie variable d'environnement du même nom
reste **prioritaire** sur le fichier. Le `.env` n'est pas versionné (`.gitignore`) ; `.env.example`, lui, l'est.

Le `http://` n'est accepté que pour une API sur ce poste ou sur le réseau local (`localhost`, `127.x`, `10.x`, `192.168.x`,
`172.16–31.x`) : des données financières ne doivent pas circuler en clair. Si la variable est absente ou refusée, la page
l'indique (bandeau « Pas de connexion » et message précisant le fichier `.env` et le nom de la variable).

## Jeton et réglages

Avant la **première conversation**, un écran d'accueil demande le **jeton de cet appareil** (une valeur de `API_TOKENS` du
serveur, collée **seule** ; un « Bearer » collé par erreur est retiré). Il est **enregistré dans la base de données**
(`repere.db`, table `app_setting`) : on ne le saisit qu'une fois. Un ancien `assistant.json` est repris automatiquement (copie
dans la base, le fichier reste intact). **Le jeton est en clair dans `repere.db`** : ne partagez ni ne versionnez ce fichier.

Le bouton « Réglages » permet ensuite de changer le jeton et deux options :

- **Inclure les libellés des transactions** : décoché par défaut (un libellé peut contenir des informations personnelles).
- **Autoriser l'assistant à consulter l'historique** : coché par défaut (voir « Consulter l'historique » ci-dessous).

En stockage Excel (`--excel`), il n'y a pas de base : le jeton reste dans `assistant.json` et les conversations ne durent
que le temps de la session.

## Conversations enregistrées

Chaque échange (question, réponse, données consultées) est enregistré dans la base (tables `assistant_conversation` et
`assistant_message`, schéma 6) ; une copie `repere.db.bak-v5` est faite avant la migration. La colonne de gauche liste les
conversations (la plus récente d'abord) : un clic la rouvre et la suite s'y ajoute, « × » la supprime, « Nouvelle conversation »
en commence une autre. Les messages d'erreur ne sont pas enregistrés. Si l'écriture échoue, la réponse reste affichée.

## Connexion : plus de test avant chaque question

Aucun test n'est fait avant l'envoi d'une question. La connexion est suivie ainsi :

- au démarrage, MyBudget regarde **une fois** si l'API est joignable (connexion TCP, 3 s ; si elle ne l'est pas et que l'API est
  distante, un test d'Internet par adresses IP publiques, sans DNS, dit **pourquoi**) ;
- hors ligne (ou si un envoi échoue faute de réseau), la page affiche un bandeau **« Pas de connexion »**, désactive la saisie
  (la question en cours est remise dans le champ) et **revérifie toutes les 5 secondes** : dès que le réseau revient, la
  connexion se rétablit toute seule ;
- le bouton **« Actualiser »** du bandeau force une vérification immédiate ;
- en ligne, plus rien n'est sondé.

Un indicateur « En ligne / Hors ligne » est affiché en haut de la page.

| Constat | Message |
|---|---|
| pas d'Internet | « Pas de connexion Internet. Vérifiez votre réseau… » (bandeau, reconnexion automatique) |
| Internet OK, API injoignable | « …l'assistant est injoignable : serveur arrêté ou en veille, ou adresse incorrecte » (bandeau) |
| 401 / 403 | jeton refusé : vérifier les réglages |
| 404 | adresse incorrecte |
| 422 | question ou données refusées (message de l'API) |
| 429 | « Réessayez dans N s » (`Retry-After`) |
| 503 | clé Gemini absente côté serveur |
| 502 / 504 / délai de 45 s | assistant indisponible ou trop lent |

Si Internet disparaît **pendant** l'appel, l'échec est classé de la même façon (hors ligne / injoignable / délai dépassé) et
mène au bandeau « Pas de connexion ».
Les appels réseau se font dans un thread à part : la fenêtre reste utilisable. Les redirections ne sont **jamais** suivies
(elles pourraient emmener le jeton ailleurs).

## Ce qui est envoyé (le « digest »)

Construit à partir des portefeuilles de ce poste (tous, ou un seul via la liste « Tous les portefeuilles ») :

- soldes des portefeuilles ;
- budgets du mois : budget par jour de la catégorie × nombre de jours du mois, et dépenses du mois ;
- dépenses par mois et par catégorie (12 derniers mois : ce sont de petits agrégats, de taille quasi constante) ;
- 30 dernières transactions (date, type, montant, catégorie, portefeuille ; **libellé seulement si la case est cochée**) ;
- frais de transfert du mois ;
- la question et les 10 derniers messages de la conversation.

Les transferts entre portefeuilles ne comptent ni comme dépense ni dans le consommé ; leurs frais sont comptés à part. Les
textes sont raccourcis aux longueurs acceptées par l'API (80 caractères, 120 pour un libellé). Rien d'autre n'est envoyé.
Le contrat de l'API est copié dans `tests/assistant_api_contract.py` : les tests vérifient que le digest est accepté.

## Consulter l'historique : les outils

Le digest ne contient que l'essentiel : y mettre toute la base deviendrait lent et volumineux. Quand une question porte sur du
détail (« analyse mes dépenses de mai », « mes plus grosses dépenses de janvier à avril »), **l'assistant demande lui-même un
outil de lecture**, MyBudget l'exécute **en local sur vos données** et ne renvoie que le petit résultat demandé :

```
MyBudget ── question + digest + outils ──▶ API ──▶ Gemini
MyBudget ◀─ appels_outils: resume_mensuel(mois=2026-05) ──  (Gemini demande un outil)
MyBudget exécute l'outil sur le cliché des portefeuilles (aucune lecture de la base à ce moment)
MyBudget ── la même requête + etapes (appels + résultats) ──▶ API ──▶ Gemini ──▶ réponse
```

| Outil | Ce qu'il renvoie |
|---|---|
| `periode_disponible()` | première et dernière date, nombre de transactions, portefeuilles |
| `resume_mensuel(mois)` | totaux du mois, dépenses par catégorie avec le budget du mois, 3 plus grosses dépenses, frais de transfert |
| `transactions(debut, fin, [categorie], [limite])` | les opérations d'une période (50 au plus, les plus récentes d'abord) avec les totaux sur toute la période |

- **Lecture seule**, sur le périmètre choisi (« Tous les portefeuilles » ou un seul). Mêmes conventions que le digest
  (transferts hors dépenses, frais à part). Les libellés ne sortent que si la case est cochée.
- **Jamais d'exception** : une demande impossible (mois inconnu, date invalide, catégorie inexistante) renvoie
  `{"erreur": "…"}` que l'assistant explique, avec la liste des catégories qui existent.
- **Taille bornée** : un résultat reste sous 18 000 caractères (l'API en accepte 20 000) ; les lignes en trop sont retirées
  et le résultat est marqué `tronque`.
- **Boucle bornée** : 4 appels par tour, 5 tours au plus (l'API en impose aussi : `MAX_TOOL_STEPS`, 3 par défaut).
- **Transparence** : une ligne « Données consultées : résumé de 2026-05 » apparaît avant la réponse.
- **Désactivable** : décochez la case dans les réglages ; MyBudget n'envoie alors ni `outils` ni `etapes` (comportement d'avant).
- Une API plus ancienne, sans outils, ignore ces champs et répond normalement.
- Chaque tour est un appel à Gemini : une question avec outils coûte 2 à 4 appels (quota côté API).

## Architecture

| Couche | Fichiers |
|---|---|
| domaine (pur) | `domain/services/assistant_digest.py` (le digest), `domain/services/assistant_tools.py` (les outils), `domain/services/network.py` (adresse locale ?) |
| application | `use_cases/assistant.py`, ports `ChatWithAssistant`, `AssistantGateway`, `AssistantSettingsStore`, `AssistantEndpoint`, `ConversationStore` |
| adaptateurs pilotés | `adapters/driven/http_assistant.py` (urllib + socket), `adapters/driven/env_endpoint.py` (variable d'environnement), `adapters/driven/dotenv.py` (lecture du `.env`), `adapters/driven/sqlite/assistant_settings.py` et `sqlite/conversations.py` (base), `adapters/driven/assistant_settings.py` (JSON, mode `--excel`), `adapters/driven/memory_conversations.py` |
| adaptateurs pilotants | `controllers/assistant.py`, `ctk/assistant_view.py` (interface classique `--classic` : sans assistant) |
