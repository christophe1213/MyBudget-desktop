"""Charte graphique : vert Excel + fond blanc, avec quelques couleurs d'accompagnement.

Principale  : vert Excel (boutons, navigation, en-têtes de tableaux, graphique).
Neutres     : blanc, gris très clair (surfaces), gris-vert (bordures), texte presque noir.
Accompagnement : bleu (information, moyenne), ambre (avertissement, dépassement), rouge (suppression, erreur).
"""
from __future__ import annotations

from functools import lru_cache

import customtkinter as ctk

# --- principale -----------------------------------------------------------------------------
GREEN = "#217346"          # vert de l'icône Excel
GREEN_HOVER = "#1A5C38"
GREEN_LIGHT = "#E6F2EA"    # fond teinté (résumés, lignes de total)
GREEN_MID = "#C5E0CF"      # ligne sélectionnée
SIDEBAR_HOVER = "#2C8556"
SIDEBAR_MUTED = "#BFE0CC"

# --- neutres ----------------------------------------------------------------------------------
WHITE = "#FFFFFF"
SURFACE = "#F6F9F7"        # lignes alternées, zones secondaires
BORDER = "#DCE6E0"
TEXT = "#1E2A24"
MUTED = "#6B7B72"

# --- accompagnement ---------------------------------------------------------------------------
BLUE, BLUE_LIGHT = "#2B7DE9", "#E8F1FD"
AMBER, AMBER_LIGHT = "#F28C28", "#FFF1E0"
AMBER_DARK = "#B45309"     # texte sur fond ambre clair (lisible)
RED, RED_LIGHT = "#D64545", "#FDECEC"

MUTED_LIGHT = "#A9B7AF"    # texte atténué sur fond blanc (jours d'un autre mois dans le calendrier)
HOVER = "#EEF4F0"          # survol d'un élément neutre (bouton discret, jour du calendrier)
FOCUS_RING = GREEN         # bordure d'un champ qui a le focus

# --- échelles : espacements, rayons des coins (un seul endroit pour harmoniser toute l'interface) -------------
SPACE_XS, SPACE_SM, SPACE_MD, SPACE_LG, SPACE_XL = 4, 8, 12, 16, 24
RADIUS_SM, RADIUS_MD, RADIUS_LG = 8, 12, 16     # champs et boutons / blocs teintés et tableaux / cartes
CONTROL_HEIGHT = 36                             # hauteur des champs et des boutons

FONT_FAMILY = "Segoe UI"


@lru_cache(maxsize=None)
def font(size: int = 13, weight: str = "normal"):
    """Police partagée (créée à la demande : une CTkFont exige qu'une fenêtre existe déjà)."""
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)
