"""Copie, pour les tests, du contrat de l'API de l'assistant (christophe1213/api-budget-assitant, app/schemas.py).

Sert à vérifier que ce que MyBudget envoie sera ACCEPTÉ par l'API (types, bornes, longueurs), sans la démarrer.
Si l'API change, mettre ce fichier à jour : les tests diront alors ce que le digest doit changer."""
import re
from datetime import date
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field

_CONTROLE = re.compile(r"[\x00-\x1f\x7f]")
_BALISES = re.compile(r"[<>]")


def _nettoyer(valeur):
    if not isinstance(valeur, str):
        return valeur
    return " ".join(_BALISES.sub("", _CONTROLE.sub(" ", valeur)).split())


Court = Annotated[str, BeforeValidator(_nettoyer), Field(max_length=80)]
Libelle = Annotated[str, BeforeValidator(_nettoyer), Field(max_length=120)]


class Portefeuille(BaseModel):
    nom: Court
    type: Optional[Court] = None
    solde: int


class Budget(BaseModel):
    portefeuille: Optional[Court] = None
    categorie: Court
    periode: Court = "mensuelle"
    montant_defini: int = Field(ge=0)
    montant_consomme: int = Field(ge=0)


class DepenseCategorie(BaseModel):
    mois: Annotated[str, Field(pattern=r"^\d{4}-\d{2}$")]
    categorie: Court
    montant: int = Field(ge=0)


class Transaction(BaseModel):
    date: date
    type: Court
    montant: int = Field(ge=0)
    categorie: Optional[Court] = None
    portefeuille: Optional[Court] = None
    libelle: Optional[Libelle] = None


class ContexteFinancier(BaseModel):
    date_du_jour: date
    devise: Court = "Ar"
    portefeuille_selectionne: Optional[Court] = None
    periode_analysee: Optional[Court] = None
    portefeuilles: list[Portefeuille] = Field(default_factory=list, max_length=20)
    budgets: list[Budget] = Field(default_factory=list, max_length=60)
    depenses_par_categorie: list[DepenseCategorie] = Field(default_factory=list, max_length=200)
    transactions_recentes: list[Transaction] = Field(default_factory=list, max_length=30)
    frais_transfert_total: int = Field(default=0, ge=0)


class Message(BaseModel):
    role: Literal["user", "assistant"]
    contenu: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    historique: list[Message] = Field(default_factory=list, max_length=10)
    contexte: ContexteFinancier
    format: Literal["texte", "markdown"] = "texte"
