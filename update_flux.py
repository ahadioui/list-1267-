#!/usr/bin/env python3
"""Met à jour le flux RSS des communiqués du Comité des sanctions 1267 (ONU).

Utilisation :
    python update_flux.py              met à jour le fichier XML local
    python update_flux.py --test       affiche les nouveautés sans rien écrire
    python update_flux.py --publier    met à jour le fichier directement sur GitHub
                                       (variable d'environnement GITHUB_TOKEN requise)

Dépendances : pip install requests beautifulsoup4
"""
import argparse
import base64
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ---------------------------------------------------------------- Réglages
SOURCE = "https://main.un.org/securitycouncil/en/sanctions/1267/press-releases"
FICHIER = "flux-1267-press-en (3).xml"
DEPOT = "ahadioui/list-1267-"
URL_FLUX = f"https://ahadioui.github.io/list-1267-/{quote(FICHIER)}"
MAX_ARTICLES = 50   # les plus anciens au-delà de ce nombre sont retirés
MAX_PAGES = 5       # pages de la source lues au maximum par exécution
ESSAIS = 3          # tentatives si l'ONU renvoie une page sans tableau
PAUSE = 30          # secondes d'attente entre deux tentatives

TITRE = "ISIL (Da’esh) and Al-Qaida Sanctions Committee (1267): Press Releases"
DESCRIPTION = (
    "Press releases of the Security Council Committee pursuant to resolutions "
    "1267 (1999), 1989 (2011) and 2253 (2015) concerning ISIL (Da’esh), Al-Qaida "
    "and associated individuals, groups, undertakings and entities."
)
# Repère des articles à compléter dès que la page du communiqué est lisible.
PROVISOIRE = "Based on a shortened title; see the press release for full details."
ATOM = "http://www.w3.org/2005/Atom"
ET.register_namespace("atom", ATOM)

MOIS = {m: i for i, m in enumerate(
    "january february march april may june july august september "
    "october november december".split(), 1)}


class Erreur(Exception):
    """Problème qui doit arrêter le programme sans toucher au flux."""


# ---------------------------------------------------------------- Lecture de l'ONU
def creer_session():
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (compatible; flux-1267/1.0; +https://ahadioui.github.io/)"
    s.headers["Accept-Language"] = "en"
    essais = Retry(total=4, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504),
                   allowed_methods=("GET",), raise_on_status=False)
    s.mount("https://", HTTPAdapter(max_retries=essais))
    return s


def telecharger(session, url):
    r = session.get(url, timeout=30)
    r.raise_for_status()
    r.encoding = "utf-8"
    return r.text


def nettoyer(texte):
    return re.sub(r"\s+", " ", texte).strip()


def lire_tableau(html):
    """Extrait [{symbole, date, lien}] du tableau des communiqués."""
    articles = []
    for ligne in BeautifulSoup(html, "html.parser").select("table tr"):
        cellules = ligne.find_all("td")
        if len(cellules) < 3:
            continue
        symbole = re.search(r"SC/\d+", cellules[0].get_text(" "))
        date = re.search(r"(\d{1,2}) ([A-Za-z]+) (\d{4})", nettoyer(cellules[1].get_text(" ")))
        a = cellules[2].find("a", href=True)
        if not (symbole and date and a and date[2].lower() in MOIS):
            print(f"Attention, ligne ignorée : {nettoyer(ligne.get_text(' '))[:120]}",
                  file=sys.stderr)
            continue
        lien = urljoin(SOURCE, a["href"])
        # La source pointe parfois vers la version française : on garde l'anglaise.
        lien = re.sub(r"^(https://press\.un\.org)/[a-z]{2}/", r"\1/en/", lien)
        articles.append({
            "symbole": symbole[0],
            "date": datetime(int(date[3]), MOIS[date[2].lower()], int(date[1]), 12,
                             tzinfo=timezone.utc),
            "lien": lien,
            "titre_liste": nettoyer(a.get_text(" ")),
        })
    return articles


def lire_premiere_page(session):
    """Lit la première page ; réessaie si elle arrive sans tableau, puis explique l'échec."""
    for essai in range(1, ESSAIS + 1):
        html = telecharger(session, SOURCE)
        lignes = lire_tableau(html)
        if lignes:
            return lignes
        page = BeautifulSoup(html, "html.parser")
        titre = nettoyer(page.title.get_text()) if page.title else "(sans titre)"
        print(f"Essai {essai}/{ESSAIS} : page sans tableau. Titre : {titre} | "
              f"{len(html)} caractères | Début : {nettoyer(page.get_text(' '))[:300]}",
              file=sys.stderr)
        if essai < ESSAIS:
            time.sleep(PAUSE)
    raise Erreur("aucun communiqué trouvé : la page de l'ONU a changé ou bloque l'accès.")


def lire_source(session, connus):
    """Lit la première page, puis les suivantes si toutes les lignes sont nouvelles."""
    trouves = {}
    for page in range(MAX_PAGES):
        if page == 0:
            lignes = lire_premiere_page(session)
        else:
            lignes = lire_tableau(telecharger(session, f"{SOURCE}?page={page}"))
        if not lignes:
            break
        for a in lignes:
            trouves.setdefault(a["symbole"], a)
        if not connus or any(a["symbole"] in connus for a in lignes):
            break
    return list(trouves.values())


def titre_complet(session, lien):
    """Titre entier du communiqué (il est tronqué dans le tableau), ou None."""
    try:
        time.sleep(1)
        h1s = BeautifulSoup(telecharger(session, lien), "html.parser").find_all("h1")
    except requests.RequestException as e:
        print(f"Attention, {lien} illisible : {e}", file=sys.stderr)
        return None
    for h1 in h1s:
        texte = nettoyer(h1.get_text(" "))
        if re.search(r"Security Council|Committee|Resolution", texte, re.I):
            return texte
    print(f"Attention, titre introuvable sur {lien}", file=sys.stderr)
    return None


def rediger(symbole, titre, titre_liste=""):
    """Renvoie (title, description) dans le style du flux existant."""
    if titre is None and titre_liste and not titre_liste.endswith(("…", "...")):
        titre = titre_liste  # le titre de la liste est entier
    if titre is None:
        # Titre coupé : on n'utilise que l'action et le nombre s'ils sont lisibles en entier.
        # (« Four… » peut cacher « Fourteen », il est donc refusé.)
        m = re.search(r"Sanctions Committee (Adds|Amends|Removes) "
                      r"(?:([\w-]+) |(\w+teen|eleven|twelve)(?:…|\.\.\.))", titre_liste, re.I)
        if m:
            nombre = (m[2] or m[3]).lower()
            resume = f"{m[1].lower()} {nombre} {'entry' if nombre in ('one', '1') else 'entries'}"
            return (f"{symbole}: Sanctions Committee {resume} on its Sanctions List",
                    f"{symbole}. The ISIL (Da’esh) and Al-Qaida Sanctions Committee {resume} "
                    f"on its Sanctions List. {PROVISOIRE}")
        return (f"{symbole}: Sanctions Committee updates its Sanctions List",
                f"{symbole}. Update to the ISIL (Da’esh) and Al-Qaida Sanctions List. "
                "See the full press release for details.")
    actions = re.findall(r"\b(adds|amends|removes)\s+([\w-]+)\s+(entry|entries)\b", titre, re.I)
    verbes = re.findall(r"\b(?:adds|amends|removes)\b", titre, re.I)
    if actions and len(actions) == len(verbes) and "Sanctions Committee" in titre:
        resume = " and ".join(" ".join(a).lower() for a in actions)
        return (f"{symbole}: Sanctions Committee {resume} on its Sanctions List",
                f"{symbole}. The ISIL (Da’esh) and Al-Qaida Sanctions Committee {resume} "
                "on its Sanctions List. See the press release for the affected entries.")
    # Autre formulation : on reprend le titre officiel, sans l'interpréter.
    return f"{symbole}: {titre}", f"{symbole}. {titre}. See the full press release."


# ---------------------------------------------------------------- Flux RSS
def lire_flux(texte):
    """Lit un flux existant ; tolère la ligne ajoutée par un copier-coller du navigateur."""
    if not texte or not texte.strip():
        return []
    debut = texte.find("<rss")
    if debut < 0:
        raise Erreur(f"{FICHIER} existe mais ne contient pas de flux RSS.")
    articles = []
    for item in ET.fromstring(texte[debut:]).iter("item"):
        articles.append({
            "symbole": item.findtext("guid"),
            "titre": item.findtext("title"),
            "lien": item.findtext("link"),
            "date": parsedate_to_datetime(item.findtext("pubDate")),
            "description": item.findtext("description"),
        })
    return articles


def ecrire_flux(articles):
    rss = ET.Element("rss", version="2.0")
    canal = ET.SubElement(rss, "channel")

    def balise(parent, nom, texte, **attributs):
        ET.SubElement(parent, nom, attributs).text = texte

    balise(canal, "title", TITRE)
    balise(canal, "link", SOURCE)
    balise(canal, "description", DESCRIPTION)
    balise(canal, "language", "en")
    balise(canal, "lastBuildDate", format_datetime(datetime.now(timezone.utc)))
    ET.SubElement(canal, f"{{{ATOM}}}link", href=URL_FLUX, rel="self", type="application/rss+xml")
    for a in articles:
        item = ET.SubElement(canal, "item")
        balise(item, "title", a["titre"])
        balise(item, "link", a["lien"])
        balise(item, "guid", a["symbole"], isPermaLink="false")
        balise(item, "pubDate", format_datetime(a["date"]))
        balise(item, "description", a["description"])
    ET.indent(rss)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="unicode") + "\n"


def mettre_a_jour(session, ancien_texte):
    """Renvoie (nouveau_texte ou None si rien n'a changé, liste des changements)."""
    anciens = {a["symbole"]: a for a in lire_flux(ancien_texte)}
    source = lire_source(session, anciens)
    changements, resultat = [], []
    for s in source:
        ancien = anciens.pop(s["symbole"], None)
        vague = ancien and ancien["titre"].endswith("updates its Sanctions List")
        incomplet = vague or (ancien and PROVISOIRE in (ancien["description"] or ""))
        if ancien and not incomplet:
            resultat.append(ancien)
            continue
        titre = titre_complet(session, s["lien"])
        s["titre"], s["description"] = rediger(s["symbole"], titre, s["titre_liste"])
        if ancien and titre is None and (not vague or s["titre"] == ancien["titre"]):
            resultat.append(ancien)
            continue
        resultat.append(s)
        changements.append(("Complété : " if ancien else "Nouveau : ") + s["titre"])
    resultat += anciens.values()  # articles plus anciens que la page lue
    resultat.sort(key=lambda a: a["date"], reverse=True)
    if not changements:
        return None, []
    return ecrire_flux(resultat[:MAX_ARTICLES]), changements


# ---------------------------------------------------------------- GitHub
class GitHub:
    def __init__(self):
        jeton = os.environ.get("GITHUB_TOKEN")
        if not jeton:
            raise Erreur("la variable d'environnement GITHUB_TOKEN n'est pas définie.")
        self.url = f"https://api.github.com/repos/{DEPOT}/contents/{FICHIER}"
        self.entetes = {"Authorization": f"Bearer {jeton}",
                        "Accept": "application/vnd.github+json"}
        self.sha = None

    def lire(self):
        r = requests.get(self.url, headers=self.entetes, timeout=30)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        self.sha = r.json()["sha"]
        return base64.b64decode(r.json()["content"]).decode("utf-8")

    def ecrire(self, texte, message):
        corps = {"message": message, "content": base64.b64encode(texte.encode()).decode()}
        if self.sha:
            corps["sha"] = self.sha
        r = requests.put(self.url, headers=self.entetes, json=corps, timeout=30)
        if r.status_code in (403, 404):
            raise Erreur(f"GitHub refuse l'écriture : le jeton doit avoir le droit "
                         f"« Contents: Read and write » sur {DEPOT}.")
        r.raise_for_status()


# ---------------------------------------------------------------- Programme
def main():
    p = argparse.ArgumentParser(description="Met à jour le flux RSS du Comité 1267.")
    p.add_argument("--fichier", type=Path, default=Path(__file__).resolve().parent / FICHIER)
    p.add_argument("--publier", action="store_true", help="écrire directement sur GitHub")
    p.add_argument("--test", action="store_true", help="ne rien écrire")
    args = p.parse_args()

    try:
        local = args.fichier.read_text(encoding="utf-8") if args.fichier.exists() else None
        github = GitHub() if args.publier else None
        ancien = (github.lire() or local) if github else local
        nouveau, changements = mettre_a_jour(creer_session(), ancien)
        # Premier envoi : le fichier local est à jour mais absent de GitHub.
        if github and github.sha is None and nouveau is None and ancien:
            nouveau, changements = ecrire_flux(lire_flux(ancien)), ["Premier envoi du flux"]

        if nouveau is None:
            print("Aucune nouveauté : le flux est déjà à jour.")
            return 0
        print("\n".join(changements))
        if args.test:
            print("(mode test : rien n'a été écrit)")
        elif github:
            github.ecrire(nouveau, f"Mise à jour du flux 1267 ({len(changements)})")
            print(f"Publié sur GitHub : {URL_FLUX}")
        else:
            temporaire = args.fichier.with_suffix(".tmp")
            temporaire.write_text(nouveau, encoding="utf-8", newline="\n")
            temporaire.replace(args.fichier)
            print(f"Fichier mis à jour : {args.fichier}")
        return 0
    except (Erreur, requests.RequestException, ET.ParseError) as e:
        print(f"ERREUR, flux inchangé : {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
