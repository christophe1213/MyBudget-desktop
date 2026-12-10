"""Copie, pour les tests, du contrat de l'API de l'assistant (christophe1213/api-budget-assitant, app/schemas.py).

Sert à vérifier que ce que MyBudget envoie sera ACCEPTÉ par l'API (types, bornes, longueurs), sans la démarrer.
Si l'API change, mettre ce fichier à jour : les tests diront alors ce que le digest doit changer."""
import json
import math
import re
from datetime import date
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field, model_validator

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


# --- Outils (function calling) : voir app/schemas.py de l'API -----------------------------------------------------
MAX_OUTILS, MAX_APPELS_PAR_ETAPE, MAX_ETAPES_SCHEMA = 12, 4, 5
TAILLE_MAX_RESULTAT, TAILLE_MAX_ETAPES = 20_000, 120_000
NomOutil = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
NomParametre = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,29}$")]
Description = Annotated[str, BeforeValidator(_nettoyer), Field(min_length=1, max_length=300)]
IdentifiantAppel = Annotated[str, Field(max_length=100, pattern=r"^[A-Za-z0-9._:\-]+$")]
SignaturePensee = Annotated[str, Field(max_length=20_000, pattern=r"^[A-Za-z0-9+/=_\-]+$")]
Argument = Annotated[str, BeforeValidator(_nettoyer), Field(max_length=200)] | bool | int | float | None


def _assainir(valeur, profondeur: int = 0):
    if profondeur > 5:
        raise ValueError("trop profond")
    if valeur is None or isinstance(valeur, (bool, int)):
        return valeur
    if isinstance(valeur, float):
        return valeur if math.isfinite(valeur) else None
    if isinstance(valeur, str):
        return _nettoyer(valeur)[:300]
    if isinstance(valeur, list):
        if len(valeur) > 100:
            raise ValueError("liste trop longue")
        return [_assainir(v, profondeur + 1) for v in valeur]
    if isinstance(valeur, dict):
        if len(valeur) > 60:
            raise ValueError("objet trop grand")
        return {_nettoyer(str(cle))[:60]: _assainir(v, profondeur + 1) for cle, v in valeur.items()}
    raise ValueError("type non pris en charge")


def _assainir_resultat(valeur):
    if not isinstance(valeur, dict):
        raise ValueError("le contenu doit être un objet")
    propre = _assainir(valeur)
    if len(json.dumps(propre, ensure_ascii=False)) > TAILLE_MAX_RESULTAT:
        raise ValueError("résultat trop volumineux")
    return propre


class ParametreOutil(BaseModel):
    type: Literal["string", "integer", "number", "boolean"] = "string"
    description: Optional[Description] = None
    enum: Optional[list[Court]] = Field(default=None, max_length=30)

    @model_validator(mode="after")
    def _enum_texte(self):
        if self.enum and self.type != "string":
            raise ValueError("enum : string seulement")
        return self


class Outil(BaseModel):
    nom: NomOutil
    description: Description
    parametres: dict[NomParametre, ParametreOutil] = Field(default_factory=dict, max_length=8)
    obligatoires: list[NomParametre] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def _obligatoires_declares(self):
        if [n for n in self.obligatoires if n not in self.parametres]:
            raise ValueError("paramètre obligatoire non déclaré")
        return self


class AppelOutil(BaseModel):
    id: Optional[IdentifiantAppel] = None
    nom: NomOutil
    arguments: dict[NomParametre, Argument] = Field(default_factory=dict, max_length=8)
    signature: Optional[SignaturePensee] = None


class ResultatOutil(BaseModel):
    id: Optional[IdentifiantAppel] = None
    nom: NomOutil
    contenu: Annotated[dict[str, Any], BeforeValidator(_assainir_resultat)]


class EtapeOutils(BaseModel):
    appels: list[AppelOutil] = Field(min_length=1, max_length=MAX_APPELS_PAR_ETAPE)
    resultats: list[ResultatOutil] = Field(min_length=1, max_length=MAX_APPELS_PAR_ETAPE)

    @model_validator(mode="after")
    def _alignes(self):
        if [a.nom for a in self.appels] != [r.nom for r in self.resultats]:
            raise ValueError("appels et résultats doivent correspondre")
        return self


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    historique: list[Message] = Field(default_factory=list, max_length=10)
    contexte: ContexteFinancier
    format: Literal["texte", "markdown"] = "texte"
    outils: list[Outil] = Field(default_factory=list, max_length=MAX_OUTILS)
    etapes: list[EtapeOutils] = Field(default_factory=list, max_length=MAX_ETAPES_SCHEMA)

    @model_validator(mode="after")
    def _outils_coherents(self):
        noms = [o.nom for o in self.outils]
        if len(noms) != len(set(noms)):
            raise ValueError("deux outils portent le même nom")
        if self.etapes and not self.outils:
            raise ValueError("étapes sans outils")
        declares = {o.nom: o for o in self.outils}
        for etape in self.etapes:
            for appel in etape.appels:
                outil = declares.get(appel.nom)
                if outil is None:
                    raise ValueError(f"outil non déclaré « {appel.nom} »")
                if set(appel.arguments) - set(outil.parametres):
                    raise ValueError(f"arguments inconnus pour « {appel.nom} »")
        if len(json.dumps([e.model_dump(mode="json") for e in self.etapes], ensure_ascii=False)) > TAILLE_MAX_ETAPES:
            raise ValueError("étapes trop volumineuses")
        return self
