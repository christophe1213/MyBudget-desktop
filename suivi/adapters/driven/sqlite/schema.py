"""Schéma de la base (identique à celui de la version web) et migrations versionnées (PRAGMA user_version).

V1 : comptes, portefeuilles, catégories, transactions, appareils de synchronisation.
V2 : réglages de l'application (clé -> valeur), par exemple le portefeuille ouvert.
V3 : journal de synchronisation (remplace le fichier journal_synchronisation.txt) : propre à la version desktop.
V4 : mémoire des libellés et montants saisis (autocomplétion) : propre à la version desktop ; la table
     `transaction` n'est pas touchée.
V5 : appareils de synchronisation reconnus (nom, dernière adresse IP, dernières synchronisations) : propre à la
     version desktop ; distincte de `sync_device` (liée à `app_user`, inutilisée sur le poste).
V6 : conversations avec l'assistant (`assistant_conversation`, `assistant_message`) : propre à la version desktop.
     Le jeton et les options de l'assistant sont des réglages ordinaires (`app_setting`, clés `assistant_*`).

Les valeurs par défaut `UUID` (identifiant aléatoire au format UUID v4) et `NOW` (date ISO 8601 UTC) sont des
expressions SQLite : elles servent aux lignes insérées sans identifiant ni date.
"""
from __future__ import annotations

import sqlite3

UUID = ("lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)), 2) || '-' || "
        "substr('89ab', 1 + (abs(random()) % 4), 1) || substr(hex(randomblob(2)), 2) || '-' || hex(randomblob(6)))")
NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"

SCHEMA_V1 = """
CREATE TABLE app_user (
  id            TEXT PRIMARY KEY NOT NULL DEFAULT ({UUID}),
  username      TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (length(trim(username)) > 0),
  email         TEXT COLLATE NOCASE UNIQUE CHECK (email IS NULL OR length(trim(email)) > 0),
  password_hash TEXT NOT NULL CHECK (length(password_hash) > 0),
  created_at    TEXT NOT NULL DEFAULT ({NOW})
);

-- user_id vide : portefeuille local, sans compte.
CREATE TABLE wallet (
  id              TEXT PRIMARY KEY NOT NULL DEFAULT ({UUID}),
  user_id         TEXT REFERENCES app_user (id) ON DELETE CASCADE,
  name            TEXT NOT NULL CHECK (length(trim(name)) > 0),
  initial_balance INTEGER NOT NULL DEFAULT 0
                  CHECK (typeof(initial_balance) = 'integer' AND initial_balance >= 0),
  created_at      TEXT NOT NULL DEFAULT ({NOW}),
  updated_at      TEXT NOT NULL DEFAULT ({NOW})
);
-- Un nom par propriétaire, sans tenir compte de la casse (les portefeuilles locaux comptent comme un seul propriétaire).
CREATE UNIQUE INDEX ux_wallet_owner_name ON wallet (COALESCE(user_id, ''), name COLLATE NOCASE);
CREATE INDEX ix_wallet_user ON wallet (user_id);

CREATE TABLE category (
  id              TEXT PRIMARY KEY NOT NULL DEFAULT ({UUID}),
  wallet_id       TEXT NOT NULL REFERENCES wallet (id) ON DELETE CASCADE,
  name            TEXT NOT NULL COLLATE NOCASE CHECK (length(trim(name)) > 0),
  daily_budget    INTEGER NOT NULL DEFAULT 0
                  CHECK (typeof(daily_budget) = 'integer' AND daily_budget >= 0),
  initial_balance INTEGER NOT NULL DEFAULT 0
                  CHECK (typeof(initial_balance) = 'integer' AND initial_balance >= 0),
  UNIQUE (wallet_id, name)
);

CREATE TABLE "transaction" (
  id          TEXT PRIMARY KEY NOT NULL DEFAULT ({UUID}),
  category_id TEXT NOT NULL REFERENCES category (id) ON DELETE RESTRICT,
  date        TEXT NOT NULL CHECK (date(date) IS date),
  kind        TEXT NOT NULL CHECK (kind IN ('expense', 'deposit')),
  label       TEXT NOT NULL DEFAULT '',
  amount      INTEGER NOT NULL CHECK (typeof(amount) = 'integer' AND amount > 0),
  created_at  TEXT NOT NULL DEFAULT ({NOW})
);
CREATE INDEX ix_transaction_category_date ON "transaction" (category_id, date);
CREATE INDEX ix_transaction_date ON "transaction" (date);

-- Supprimer une catégorie qui a des transactions est refusé (RESTRICT) ; supprimer un portefeuille
-- (ou le compte qui le possède) emporte tout : on vide d'abord ses transactions, puis la cascade
-- supprime ses catégories.
CREATE TRIGGER trg_wallet_delete_transactions BEFORE DELETE ON wallet
BEGIN
  DELETE FROM "transaction" WHERE category_id IN (SELECT id FROM category WHERE wallet_id = OLD.id);
END;

CREATE TABLE sync_device (
  id           TEXT PRIMARY KEY NOT NULL DEFAULT ({UUID}),
  user_id      TEXT NOT NULL REFERENCES app_user (id) ON DELETE CASCADE,
  name         TEXT NOT NULL CHECK (length(trim(name)) > 0),
  token_hash   TEXT NOT NULL UNIQUE CHECK (length(token_hash) > 0),
  last_sync_at TEXT,
  created_at   TEXT NOT NULL DEFAULT ({NOW}),
  UNIQUE (user_id, name)
);
CREATE INDEX ix_sync_device_user ON sync_device (user_id);
""".format(UUID=UUID, NOW=NOW)

SCHEMA_V2 = """
CREATE TABLE app_setting (
  key   TEXT PRIMARY KEY NOT NULL CHECK (length(key) > 0),
  value TEXT NOT NULL
);
"""

SCHEMA_V3 = """
CREATE TABLE sync_log (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  line       TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT ({NOW})
);
""".format(NOW=NOW)

SCHEMA_V4 = """
CREATE TABLE label_suggestion (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  kind         TEXT NOT NULL CHECK (kind IN ('expense', 'deposit')),
  label        TEXT NOT NULL COLLATE NOCASE CHECK (length(trim(label)) > 0),
  amount       INTEGER NOT NULL CHECK (typeof(amount) = 'integer' AND amount > 0),
  use_count    INTEGER NOT NULL DEFAULT 1 CHECK (use_count >= 1),
  created_at   TEXT NOT NULL DEFAULT ({NOW}),
  last_used_at TEXT NOT NULL DEFAULT ({NOW}),
  UNIQUE (kind, label, amount)     -- un libellé peut avoir plusieurs montants, mais chaque paire une seule fois
);
CREATE INDEX ix_label_suggestion_use ON label_suggestion (use_count DESC, last_used_at DESC);
""".format(NOW=NOW)

SCHEMA_V5 = """
CREATE TABLE known_device (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  device_key       TEXT NOT NULL UNIQUE CHECK (length(trim(device_key)) > 0),   -- identifiant stable annoncé par l'appareil
  name             TEXT NOT NULL CHECK (length(trim(name)) > 0),
  name_is_custom   INTEGER NOT NULL DEFAULT 0 CHECK (name_is_custom IN (0, 1)), -- 1 : nom choisi par l'utilisateur
  last_address     TEXT NOT NULL DEFAULT '',
  first_seen_at    TEXT NOT NULL,
  last_seen_at     TEXT NOT NULL,
  last_sent_at     TEXT,       -- dernier envoi PC -> appareil confirmé par l'appareil
  last_received_at TEXT        -- dernière réception appareil -> PC réussie
);
"""

SCHEMA_V6 = """
CREATE TABLE assistant_conversation (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  title      TEXT NOT NULL CHECK (length(trim(title)) > 0),
  created_at TEXT NOT NULL DEFAULT ({NOW}),
  updated_at TEXT NOT NULL DEFAULT ({NOW})
);
CREATE INDEX ix_assistant_conversation_updated ON assistant_conversation (updated_at DESC, id DESC);

CREATE TABLE assistant_message (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  conversation_id INTEGER NOT NULL REFERENCES assistant_conversation (id) ON DELETE CASCADE,
  kind            TEXT NOT NULL CHECK (kind IN ('user', 'assistant', 'tools')),
  text            TEXT NOT NULL,
  meta            TEXT NOT NULL DEFAULT '',
  created_at      TEXT NOT NULL DEFAULT ({NOW})
);
CREATE INDEX ix_assistant_message_conversation ON assistant_message (conversation_id, id);
""".format(NOW=NOW)

MIGRATIONS = (SCHEMA_V1, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4, SCHEMA_V5, SCHEMA_V6)


def migrate(connection: sqlite3.Connection) -> None:
    """Applique les migrations manquantes, chacune dans une transaction (tout ou rien)."""
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > len(MIGRATIONS):
        raise sqlite3.DatabaseError(f"base créée par une version plus récente de l'application (schéma {version})")
    for number in range(version, len(MIGRATIONS)):
        connection.executescript(f"BEGIN;\n{MIGRATIONS[number]}\nPRAGMA user_version = {number + 1};\nCOMMIT;")
