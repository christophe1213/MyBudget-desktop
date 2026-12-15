# MyBudget — architecture hexagonale (ports & adaptateurs)

```
pip install -r requirements.txt      # openpyxl + customtkinter + sqlmodel + qrcode + Pillow
python main.py                       # écran de connexion, puis l'application (données dans repere.db, SQLite)
python main.py --no-auth             # sans écran de connexion (développement)
python main.py --classic             # interface tkinter classique (sans connexion)
python main.py --excel               # ancien stockage : classeurs Excel + portefeuilles.txt + journal .txt ; combinable
python -m unittest discover -s tests -t .
python migrate_excel_to_sqlite.py    # copie les anciens fichiers (Excel, .txt) vers repere.db ; sans rien supprimer
pyinstaller --onefile --windowed --name MyBudget main.py
```
> **Nom** : l'application s'appelle MyBudget (anciennement « Repère »). Pour ne rien casser, les fichiers de données gardent
> leurs noms (`repere.db`, `comptes.db`, `session.json`) et le format d'échange avec l'application mobile s'appelle
> toujours « repere ».

Vos anciens fichiers (`transactions*.xlsx`, `portefeuilles.txt`, `journal_synchronisation.txt`) sont copiés dans
`repere.db` au premier démarrage (si la base n'existe pas encore) ; ils restent en place, intacts.

## Stockage : SQLite, avec Excel comme format d'échange

Une seule base `repere.db`, au schéma de la version web (`adapters/driven/sqlite/schema.py`, migrations versionnées par
`PRAGMA user_version`) : `wallet`, `category`, `transaction` (montants entiers, identifiants UUID), `app_setting`
(portefeuille ouvert), `sync_log` (journal de synchronisation, remplace le `.txt`), `label_suggestion` (mémoire des
libellés et montants, voir ci-dessous), `known_device` (appareils de synchronisation reconnus, voir
`docs/synchronisation.md`), et `app_user` / `sync_device` (créées par le schéma, pas encore utilisées : les
comptes restent dans `comptes.db`).

**Sauvegarde avant migration** : quand l'application ouvre une base qui contient déjà des données et doit la faire passer
à un schéma plus récent, elle en garde d'abord une copie, `repere.db.bak-v3` (= la base telle qu'elle était au schéma 3).
Une copie par version, jamais écrasée ; une base neuve n'est pas copiée. Une base migrée ne s'ouvre plus avec une version
plus ancienne de l'application : cette copie permet de revenir en arrière.

**Autocomplétion des libellés et des montants** (formulaires de dépense et de versement, saisie rapide) : à
l'enregistrement du brouillon, chaque (libellé, montant) saisi est mémorisé dans la table `label_suggestion` ; la table
`transaction` n'est pas touchée. Règle : libellé inconnu → enregistré ; même libellé avec un autre montant → enregistré ;
même libellé et même montant → rien (on compte seulement une utilisation de plus, ce qui le fait remonter dans la liste).
Le libellé se compare sans tenir compte de la casse ; dépenses et versements ont chacun leur mémoire. Les transferts et
les ajustements de solde (libellés automatiques) ne sont pas mémorisés, et un versement réparti sur plusieurs budgets
compte pour son montant total. Un clic dans le champ ouvre la liste, la frappe la filtre (sans tenir compte des accents) ;
choisir un libellé remplit aussi le montant. En mode `--excel`, la mémoire ne dure que le temps de la session.

**Saisie rapide** (récapitulatif) : date, libellé, montant, type (dépense ou versement) et **budget**. Un versement va en
entier au budget choisi (pour le répartir sur plusieurs budgets : « Ajouter une transaction oubliée ») ; la date et le budget
restent après chaque ajout pour enchaîner les saisies. **Détail par catégorie** : filtres catégorie, jour précis et période
**Du / Au** (bornes incluses, champ vide = pas de limite), cumulables ; « Tout afficher » remet tout à zéro. Le solde cumulé
d'une ligne est celui de la catégorie sur tout son historique : filtrer ne change que les lignes affichées.

**Assistant** (onglet « Assistant », interface customtkinter) : un chatbot qui répond aux questions sur le budget en s'appuyant
sur votre API FastAPI + Gemini. Hors connexion, un bandeau « Pas de connexion » (bouton « Actualiser », reconnexion automatique) remplace tout test
préalable (« pas d'Internet » ≠ « assistant injoignable »), les appels se font en arrière-plan, et seul un digest chiffré est envoyé (libellés des
transactions en option). Pour les anciennes données, l'assistant demande lui-même des **outils de lecture** (un mois, une
période) que MyBudget exécute en local : seul le petit résultat part, et « Données consultées » vous montre quoi. Adresse de l'API dans le fichier `.env` (`MYBUDGET_ASSISTANT_URL`, modèle : `.env.example`), jeton demandé au premier usage et conversations enregistrés dans la base. Détails : `docs/assistant.md`.

**Appareils de synchronisation** : chaque appareil se présente à la connexion (message `hello` : identifiant stable + nom) ;
le PC retient son nom, sa dernière adresse IP et la date de sa dernière synchronisation réussie (envoi confirmé par l'appareil,
réception fusionnée). À la connexion suivante, le champ « Synchroniser à partir du » est rempli tout seul avec cette date
(modifiable ; jamais écrasée si vous en avez saisi une). Détails, protocole et règles : `docs/synchronisation.md`.

- **Exporter vers Excel** (onglet Portefeuilles) : enregistre un portefeuille dans un classeur (Transactions, Catégories,
  Solde par date, Détail catégories, Paramètres).
- **Solde par date** : filtre sur une période (Du / Au, calendrier ; « Tout afficher » remet toute la période). Le solde de
  fin de journée reste celui du livre entier ; seuls les jours affichés changent, avec leurs totaux de dépôts et de dépenses.
- **Importer un Excel** : lit le classeur SANS rien créer, puis affiche une fenêtre de validation (onglets Transactions,
  Catégories, Problèmes). Chaque ligne invalide (date, type, montant non entier, catégorie manquante...) est listée avec son
  numéro et ne sera pas importée ; l'utilisateur valide, choisit le nom, et le portefeuille est créé.
- **Solde de départ par catégorie** : chaque catégorie peut avoir un solde de départ (colonne `category.initial_balance`,
  colonne `solde_depart` de la feuille Excel « Catégories », `initialBalance` en synchronisation). C'est une répartition du
  solde initial du portefeuille, pas un ajout : le solde du portefeuille reste `solde initial + dépôts - dépenses`. Il entre
  dans le solde et le reste de la catégorie, le budget proposé et le tableau de bord. L'onglet Catégories avertit (sans
  bloquer) si leur total dépasse le solde initial. À la réception d'une synchronisation, seule une catégorie NOUVELLE prend
  le solde reçu : une catégorie déjà présente n'est jamais écrasée.
- Réécrire un portefeuille ne recrée pas ses lignes : celles qui n'ont pas changé gardent leur identifiant.
- Supprimer un portefeuille supprime ses données (cascade) : l'interface le dit et conseille de l'exporter d'abord.

## L'idée

Le **cœur** (métier + cas d'usage) ne connaît ni l'interface ni le stockage. Il parle au monde extérieur
uniquement par des **ports** (interfaces). Les **adaptateurs** branchent une technologie sur un port.

```
   ADAPTATEURS PILOTANTS                     CŒUR                         ADAPTATEURS PILOTÉS
   (ce qui commande l'appli)                                              (ce que l'appli commande)

 tkinter ┐                      ┌──────────── application ───────────┐      ┌ Excel (openpyxl)
 customtkinter ─────────► PORTS ENTRANTS ─► cas d'usage ─► PORTS SORTANTS ─► ┤ SQLite
 ligne de commande, API…        │               │                    │      └ SQLModel… (futur)
                                │               ▼                    │
                                │            DOMAINE (Python pur)    │      fichier texte, horloge,
                                └────────────────────────────────────┘      ouverture de fichiers
```

**Règle unique : les dépendances ne vont que vers l'intérieur** (adaptateurs → application → domaine).
`tests/test_architecture.py` la vérifie automatiquement : un import interdit fait échouer les tests.

## Où est quoi

| Dossier | Rôle | Peut importer |
|---|---|---|
| `suivi/domain/` | Entités (`Ledger`, `Transaction`, `Period`, `WalletCatalog`) et calculs (soldes, rapport, budget, analyse). **Python pur** | rien d'autre que la bibliothèque standard |
| `suivi/application/ports/inbound.py` | **Ports entrants** : ce que l'application offre (`ManageTransactions`, `PlanBudgets`…) | domaine |
| `suivi/application/ports/outbound.py` | **Ports sortants** : ce dont elle a besoin (`LedgerRepository`, `WalletRegistry`, `Clock`…) | domaine |
| `suivi/application/use_cases/`, `session.py` | Cas d'usage : orchestrent le domaine à travers les ports | domaine, application |
| `suivi/adapters/driven/` | Adaptateurs pilotés : `sqlite/` (stockage par défaut), `excel/` (ancien stockage, import / export), `migration.py`, système | domaine, application, `openpyxl` |
| `suivi/adapters/driving/gui/` | Adaptateur pilotant : `contract/` (contrats des vues), `controllers/` (sans aucune bibliothèque graphique), `chart_painter.py` (graphique partagé), `ctk/` (**interface customtkinter**), `tk/` (interface tkinter classique) | domaine, application ; `customtkinter` dans `ctk/` seulement (le champ de date, son calendrier et ses icônes y sont dessinés sans autre bibliothèque que Pillow), `tkinter` dans `tk/` et `ctk/` |
| `suivi/bootstrap.py`, `main.py` | Racine de composition : seul endroit qui assemble les classes concrètes | tout |

Une transaction suit ce chemin : **vue** → **contrôleur** → **port entrant** → **cas d'usage** → **domaine**,
puis le cas d'usage enregistre via un **port sortant** → **adaptateur** (Excel/SQLite). Une modification est
faite sur une copie du livre, enregistrée, puis seulement adoptée : si Excel est ouvert, rien n'est modifié.

## Changer de technologie : que faut-il écrire ?

**Passer à SQLModel / SQLAlchemy / PostgreSQL** (stockage)
1. Créer `suivi/adapters/driven/sqlmodel/` avec des classes qui implémentent `LedgerRepository`,
   `LocationPolicy` et `WalletRegistry` (modèle : `adapters/driven/sqlite/storage.py`, 150 lignes).
2. Ajouter `sqlmodel_ports(...)` dans `adapters/driven/wiring.py` (un `DrivenPorts`).
3. Choisir ce lot dans `main.py`. Brancher le nouvel adaptateur sur `tests/test_storage_contract.py`
   (une sous-classe de 3 lignes) : s'il passe, il est interchangeable. **Rien d'autre ne change.**

**Interface customtkinter (déjà faite) et autres interfaces**
Les deux interfaces (`gui/ctk/` et `gui/tk/`) implémentent les mêmes contrats (`gui/contract/interfaces.py`) et
ne s'importent jamais l'une l'autre ; les contrôleurs servent aux deux. Pour une troisième (PySide, web...) :
une classe par vue + une `XxxUserInterface(UserInterface)`, puis le choix dans `main.py`.

**Charte de l'interface customtkinter** (tout est dans `gui/ctk/theme.py` : un seul fichier à modifier)
vert Excel `#217346` (navigation, boutons, en-têtes de tableaux, barres du graphique), fond blanc, surfaces
`#F6F9F7`, bleu (informations, moyenne), orange (avertissements, jours au-dessus du budget), rouge (suppression, erreurs).
Le même fichier porte les échelles de design : espacements (`SPACE_*`), rayons des coins (`RADIUS_*`), hauteur des
champs (`CONTROL_HEIGHT`) et couleur du focus. Composants communs dans `gui/ctk/widgets.py` : boutons (`primary`,
`secondary`, `danger`, `ghost`), champs avec bordure verte au focus, pastilles d'état (`pill`).

**Champ de date** (`gui/ctk/date_picker.py`, logique testée sans écran dans `gui/date_input.py`) : saisie masquée
(les « / » s'insèrent seuls), date complétée à la sortie du champ (`1/9/2026` → `01/09/2026`), date invalide remplacée par la
dernière date valide, calendrier déroulant (flèches de mois, « Aujourd'hui », « Effacer » si le champ peut rester vide).
Il lit et écrit une `StringVar` JJ/MM/AAAA, comme avant : les contrôleurs ne changent pas.

**Une nouvelle règle métier** → `domain/` (+ un test dans `tests/test_domain.py`).
**Une nouvelle fonction** → un port entrant + son cas d'usage + un contrôleur/vue ; le domaine n'est touché
que si la règle est nouvelle.
**Une autre interface** (ligne de commande, API web) → un nouvel adaptateur pilotant qui appelle les mêmes ports entrants.

## Tableau de bord

Page d'accueil (onglet « Tableau de bord »), deux cartes :
- **Répartition des budgets restants** : camembert du solde de chaque budget (catégorie = dépôts − dépenses), légende
  « nom / montant · pourcentage ». Un solde négatif ne peut pas être une part de camembert : les catégories en déficit
  sont signalées sous le graphique.
- **Entrées et sorties selon les dates** : courbes des dépôts et des dépenses de chaque jour (zéros compris), valeurs sur
  les points, jour de plus forte sortie détaillé par catégorie. **Filtre entre deux dates** (Du / Au + Appliquer) et
  raccourcis « 7 j », « 30 j », « Tout ». Par défaut : les 14 derniers jours de données ; la période choisie est conservée
  quand les données changent.

Où : calcul dans `domain/services/dashboard.py` (Python pur) → port `ViewDashboard` → `DashboardController`.
Les dessins (`gui/dashboard_painter.py`) sont partagés par les deux interfaces (tkinter et customtkinter) :
seule la palette change.

## Page « Transactions »

Onglet placé juste après le tableau de bord (interface customtkinter ; il **remplace l'ancien onglet « Saisie »**, que
l'interface classique tkinter garde). Cinq écrans : **liste** (cartes solde / entrées /
sorties du mois, filtres, historique, détail d'un versement), **choix** de l'opération, **dépense**, **versement**
(panier de budgets : suggestion = coût par jour × jours − reste), **transfert** (vers un autre portefeuille, avec frais,
éventuellement budget par budget) et **récapitulatif** (vérification du solde réel, ajustement).

« + Nouvelle transaction » ouvre directement le récapitulatif : une **saisie rapide** (date avec calendrier, libellé,
montant, dépense ou versement ; budget par défaut ; la date reste pour enchaîner plusieurs saisies du même jour) et le bouton **⇄ Transfert** ; « Retour » ramène à la liste.

Les **frais** d'un transfert sont une option (« Avec frais ») : le destinataire reçoit le montant complet et les
frais sortent du budget choisi. Un budget qui ne contient pas assez n'est jamais mis en négatif : le manque est
pris sur d'autres budgets du portefeuille d'origine, choisis automatiquement (un budget qui couvre tout le manque,
le plus riche d'abord ; sinon plusieurs), après confirmation. Exemple : retirer 14 000 Ar pour « Transport » avec
12 000 Ar dans ce budget = 12 000 Ar de « Transport » + 2 000 Ar d'un autre budget. La fenêtre de confirmation
permet de **changer le budget complémentaire** (parmi ceux qui couvrent tout le manque) ; refuser n'ajoute rien. Si
rien ne suffit, le transfert est refusé avec le manque exact (règle : `domain/services/transfer_cover.py`). La part
du solde initial qui n'est répartie dans aucun budget compte pour le « Budget par défaut ». Dans l'historique, un
transfert fractionné reste UNE ligne « Transfert » (détail par budget), ses frais une ligne « Frais de transfert »,
et côté destinataire un « Transfert reçu ».

Dans un transfert « par
budget », chaque ligne choisit un **budget source** (portefeuille ouvert) ET un **budget récepteur** (portefeuille
destinataire ; présélectionné : le budget du même nom, sinon « Budget par défaut »). Une opération déjà enregistrée se
supprime depuis la liste (« Supprimer la ligne sélectionnée »).

Chaque opération est d'abord ajoutée à un **brouillon** (en mémoire, un par portefeuille) ; « Valider et enregistrer »
l'écrit. Un transfert écrit les deux portefeuilles : si une écriture échoue, l'autre est remis comme avant. Le reste non
réparti d'un versement ou d'un transfert, et les ajustements, vont dans le budget « Budget par défaut » (créé à
l'enregistrement s'il n'existe pas).

## Onglet « Budget » : transfert depuis un autre portefeuille

Après « Calculer les suggestions », la section **Transférer depuis un autre portefeuille** permet de faire financer les
montants retenus par un autre portefeuille au lieu de créer des dépôts « de nulle part ». On choisit le portefeuille
source ; chaque budget du portefeuille ouvert a un **budget source** (par défaut le « Budget par défaut » du portefeuille
source), modifiable ligne par ligne avec « Changer le budget source… » avant de valider. Les budgets sélectionnés sont
transférés (tous si rien n'est sélectionné), pour le **montant retenu** de la ligne (ajustable comme avant). L'argent sort
du budget source (dépense « Transfert vers … ») et entre dans le budget (dépôt « Transfert depuis … »), les deux côtés
datés du premier jour de la période. Solde insuffisant, budget inconnu : refusé sans rien écrire ; si l'écriture du
portefeuille ouvert échoue, le portefeuille source est remis comme avant. Les suggestions sont à recalculer ensuite.

**Frais** : un champ « Frais (Ar) » (vide = sans frais) et le **budget du portefeuille source qui les paie** (son
budget par défaut présélectionné) ; le portefeuille ouvert reçoit le montant complet. Même règle de couverture que dans
la page « Transactions » : un budget source qui ne contient pas assez n'est jamais mis en négatif, le manque est pris
sur d'autres budgets de la source après confirmation (budget complémentaire modifiable). Ces deux interfaces
(customtkinter et tkinter) ont le champ de frais et la fenêtre de confirmation.

Où : calculs dans `domain/services/transaction_ops.py` (Python pur) → port `ManageTransactionsPage` →
`TransactionsPageUseCase` → `TransactionsPageController` → `ctk/transactions_page_view.py`.
Tests : `python -m unittest tests.test_transaction_ops tests.test_transactions_page_flow tests.test_transactions_page`.

## Authentification (SQLModel + SQLite)

Les **comptes** sont dans `comptes.db` (SQLModel) ; les **données financières** restent dans Excel : les deux
stockages sont indépendants (`AuthPorts` d'un côté, `DrivenPorts` de l'autre dans `bootstrap.py`).

| Couche | Contenu |
|---|---|
| Domaine | `Account` et règles d'identité : e-mail valide, mot de passe ≥ 8 caractères et pas trivial, clé de récupération tolérante à la saisie |
| Application | `AuthService` (port entrant `Authenticate`) : inscription, connexion, « Rester connecté·e » (30 jours), réinitialisation, déconnexion, verrouillage 5 min après 5 échecs |
| Ports sortants | `AccountRepository`, `PasswordHasher`, `RememberTokens`, `LocalSessionStore` |
| Adaptateurs | `sqlmodel_auth/store.py` (**seul fichier qui connaît SQLModel**), `security.py` (scrypt, bibliothèque standard), `local_session.py` (JSON) |
| Interface | `AuthController` + `ctk/auth_view.py` (écran en deux volets de la maquette) + carte utilisateur avec bouton de déconnexion |

Sécurité : mots de passe jamais conservés (empreinte scrypt avec sel aléatoire) ; jetons « Rester connecté » stockés
uniquement sous forme d'empreinte SHA-256 ; même message d'erreur pour un compte inconnu et un mauvais mot de passe ;
`session.json` lisible par le seul propriétaire (POSIX). « Mot de passe oublié » : clé de récupération remise une
seule fois à la création du compte (pas d'e-mail : l'application est locale), renouvelée à chaque réinitialisation.

**Changer l'ORM ou la base des comptes** (PostgreSQL, autre ORM) : réécrire `sqlmodel_auth/store.py` seulement.

## Les tests (300)

| Fichier | Ce qu'il prouve |
|---|---|
| `test_domain.py` | Les règles et les calculs, sans rien d'autre |
| `test_application_flows.py` | Les parcours complets (saisie, budget, analyse, portefeuilles, import, erreurs de stockage) avec des **adaptateurs en mémoire** (`fakes.py`) et des vues simulées : aucun fichier, aucune fenêtre |
| `test_storage_contract.py` | Le **même contrat** pour Excel et SQLite (+ fichiers anciens, fichier verrouillé, fichier invalide) |
| `test_architecture.py` | La règle de dépendance, le confinement de `tkinter`, `customtkinter`, `openpyxl`, `sqlite3`, le confinement de `sqlmodel` à `sqlmodel_auth/`, l'indépendance de `tk/` et `ctk/`, et des contrôleurs sans bibliothèque graphique |
| `test_tk_views_smoke.py` | Les **deux** interfaces (tkinter et customtkinter) respectent leurs contrats ; parcours complet pour chaque couple interface × stockage (bibliothèques simulées) |
| `test_chart_painter.py` | Le dessin du graphique (couleurs, jours au-dessus du budget, cas limites) |
| `test_dashboard.py` | Soldes par budget, flux par jour, filtre entre deux dates (valide et invalide), raccourcis, camembert et courbes |
| `test_migration.py` | Migration Excel + .txt → SQLite uniquement par les ports (catégories manquantes, relance sans doublon, journal) |
| `test_sqlite_schema.py` | Le schéma (contraintes, UUID, cascade), l'écriture différentielle, le journal en base |
| `test_label_suggestions.py` | Autocomplétion : filtrage (accents, casse), règle d'enregistrement, même contrat pour la mémoire de libellés en RAM et SQLite, migration V3 → V4 et sauvegarde de la base |
| `test_category_detail_filter.py` | Détail par catégorie : filtres catégorie / jour précis / période Du–Au cumulables, bornes incluses, période refusée, « Tout afficher » |
| `test_assistant_digest.py` | Assistant : contenu du digest, conventions de calcul, conformité au contrat de l'API (`assistant_api_contract.py`) |
| `test_assistant_use_case.py` | Assistant : réglages, adresse de l'environnement (https obligatoire hors local), question sans test préalable, conversations |
| `test_dotenv.py` | Lecture du fichier `.env` (guillemets, commentaires, priorité de l'environnement réel, modèle `.env.example`) |
| `test_assistant_storage.py` | Assistant : variable d'environnement, jeton en base (et reprise de `assistant.json`), conversations SQLite et mémoire, migration vers le schéma 6 |
| `test_assistant_tools.py` | Assistant : outils de lecture (mois, période, erreurs lisibles, confidentialité, taille, conformité à l'API) |
| `test_assistant_gateway.py` | Assistant : client HTTP contre un vrai serveur local, détection Internet / API, fichier de réglages |
| `test_assistant_controller.py` | Assistant : page de bout en bout (vue simulée, vraie application) et vraie vue customtkinter |
| `test_devices.py` | Appareils de synchronisation : règles du cas d'usage (nom, date proposée), même contrat pour la RAM et SQLite, protocole (`hello`, `request` avec date), migration V4 → V5 |
| `test_date_input.py` | Champ de date : masque de saisie, grille du calendrier, validation (sans écran) |
| `test_budget_transfer.py` | Onglet Budget : transfert depuis un autre portefeuille, budget source modifiable, refus, restauration, SQLite |
| `test_transfer_receiver.py` | Budget récepteur d'un transfert, suppression d'une opération enregistrée, navigation sans l'onglet Saisie |
| `test_category_openings.py` | Solde de départ par catégorie : domaine, soldes, budget, Excel, SQLite, synchronisation, écran Catégories |
| `test_wallet_edit.py` | Création d'un portefeuille avec son solde actuel, modification (nom + solde initial), boîte à plusieurs champs |
| `test_wallet_files.py` | Lecture tolérante d'un Excel (toutes les lignes invalides signalées), aller-retour export / import, parcours de validation |
| `test_auth_service.py` | Règles de compte et cas d'usage d'authentification (verrouillage, jeton, expiration, réinitialisation) |
| `test_auth_adapters.py` | scrypt, SQLModel + SQLite réel, jeton jamais stocké en clair, session locale |
| `test_auth_controller.py` | L'écran d'authentification (vues simulées) : salutation, erreurs en ligne, reprise de session |
