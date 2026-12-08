# Assistant budget (chatbot)

L'onglet **Assistant** permet de poser des questions en français sur son budget (« Comment économiser ce mois-ci ? »,
« Quels budgets sont dépassés ? »…). MyBudget n'appelle pas Gemini directement : il parle à **votre API**
(`api-budget-assitant`, FastAPI + Gemini), qui garde la clé Gemini côté serveur.

```
MyBudget → POST /chat (question + historique + digest, jeton) → API → Gemini → réponse → MyBudget
```

## Réglages (bouton « Réglages »)

- **Adresse de l'API** : `https://…`. Le `http://` n'est accepté que pour une API sur ce poste ou sur le réseau local
  (`localhost`, `127.x`, `10.x`, `192.168.x`, `172.16–31.x`) : des données financières ne doivent pas circuler en clair.
- **Jeton de cet appareil** : une valeur de `API_TOKENS` du serveur, collée **seule** (un « Bearer » collé par erreur est retiré).
- **Inclure les libellés des transactions** : décoché par défaut (un libellé peut contenir des informations personnelles).

Les réglages sont dans `assistant.json`, à côté des données (droits 600 quand le système le permet, écriture atomique).
**Le jeton y est en clair** : ne partagez ni ne versionnez ce fichier (il est dans `.gitignore`).

## Vérification de la connexion

Avant **chaque** question (et avec le bouton « Vérifier la connexion »), MyBudget teste la connexion plutôt que d'envoyer dans
le vide :

1. il tente de joindre l'adresse de l'API (connexion TCP, 3 s) ;
2. s'il n'y arrive pas et que l'API est distante, il teste Internet (connexion à des adresses IP publiques, sans DNS) pour dire
   **pourquoi** ; une API locale n'a pas besoin d'Internet : seul l'API est testée.

| Constat | Message | La question |
|---|---|---|
| API joignable | — | envoyée |
| pas d'Internet | « Pas de connexion Internet. Vérifiez votre réseau… » | **non envoyée** |
| Internet OK, API injoignable | « …l'assistant est injoignable : serveur arrêté ou en veille, ou adresse incorrecte » | non envoyée |
| 401 / 403 | jeton refusé : vérifier les réglages | — |
| 404 | adresse incorrecte | — |
| 422 | question ou données refusées (message de l'API) | — |
| 429 | « Réessayez dans N s » (`Retry-After`) | — |
| 503 | clé Gemini absente côté serveur | — |
| 502 / 504 / délai de 45 s | assistant indisponible ou trop lent | — |

Si Internet disparaît **pendant** l'appel, l'échec est classé de la même façon (hors ligne / injoignable / délai dépassé).
Les appels réseau se font dans un thread à part : la fenêtre reste utilisable. Les redirections ne sont **jamais** suivies
(elles pourraient emmener le jeton ailleurs).

## Ce qui est envoyé (le « digest »)

Construit à partir des portefeuilles de ce poste (tous, ou un seul via la liste « Tous les portefeuilles ») :

- soldes des portefeuilles ;
- budgets du mois : budget par jour de la catégorie × nombre de jours du mois, et dépenses du mois ;
- dépenses par mois et par catégorie (3 derniers mois) ;
- 30 dernières transactions (date, type, montant, catégorie, portefeuille ; **libellé seulement si la case est cochée**) ;
- frais de transfert du mois ;
- la question et les 10 derniers messages de la conversation.

Les transferts entre portefeuilles ne comptent ni comme dépense ni dans le consommé ; leurs frais sont comptés à part. Les
textes sont raccourcis aux longueurs acceptées par l'API (80 caractères, 120 pour un libellé). Rien d'autre n'est envoyé.
Le contrat de l'API est copié dans `tests/assistant_api_contract.py` : les tests vérifient que le digest est accepté.

## Architecture

| Couche | Fichiers |
|---|---|
| domaine (pur) | `domain/services/assistant_digest.py` (le digest), `domain/services/network.py` (adresse locale ?) |
| application | `use_cases/assistant.py`, ports `ChatWithAssistant`, `AssistantGateway`, `AssistantSettingsStore` |
| adaptateurs pilotés | `adapters/driven/http_assistant.py` (urllib + socket), `adapters/driven/assistant_settings.py` |
| adaptateurs pilotants | `controllers/assistant.py`, `ctk/assistant_view.py` (interface classique `--classic` : sans assistant) |
