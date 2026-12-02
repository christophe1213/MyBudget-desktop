"""Icônes de l'interface, dessinées avec Pillow : nettes à toutes les échelles et indépendantes des polices
installées (un emoji ou un symbole peut s'afficher en carré vide selon le poste).

Chaque icône est dessinée en grand (4x) puis réduite par customtkinter à la taille demandée.
"""
from __future__ import annotations

from functools import lru_cache

import customtkinter as ctk
from PIL import Image, ImageDraw

_BASE = 72   # taille du dessin d'origine, en pixels


@lru_cache(maxsize=None)
def calendar_icon(color: str, size: int = 18):
    """Petit calendrier : en-tête plein, deux anneaux, grille de six jours. Créé à la demande (CTkImage exige Tk)."""
    image = Image.new("RGBA", (_BASE, _BASE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((7, 13, 65, 65), radius=11, outline=color, width=5)
    draw.rounded_rectangle((7, 13, 65, 31), radius=11, fill=color)
    draw.rectangle((7, 24, 65, 31), fill=color)
    for x in (21, 45):                                     # anneaux de reliure
        draw.rounded_rectangle((x, 5, x + 6, 20), radius=3, fill=color)
    for x in (19, 33, 47):                                 # jours
        for y in (40, 52):
            draw.rounded_rectangle((x, y, x + 6, y + 6), radius=2, fill=color)
    return ctk.CTkImage(light_image=image, dark_image=image, size=(size, size))
