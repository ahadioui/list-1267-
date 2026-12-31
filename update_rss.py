import requests
from bs4 import BeautifulSoup
from datetime import datetime, timezone
import xml.etree.ElementTree as ET
import re

URL = "https://un.org"
SELF_URL = "https://ahadioui.github.io/flux-1718/flux-1267-press-en.xml"
OUTPUT_FILE = "flux-1267-press-en.xml"
ATOM_NS = "http://w3.org"

def fetch_and_generate():
    headers = {"User-Agent": "Mozilla/5.0"}
    resp = requests.get(URL, headers=headers, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    # Déclaration de l'espace de noms Atom officiel
    ET.register_namespace("atom", ATOM_NS)
    
    # Création de l'élément racine sans dupliquer xmlns:atom
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = "ISIL (Da’esh) and Al-Qaida Sanctions Committee (1267): Press Releases"
    ET.SubElement(channel, "link").text = URL
    ET.SubElement(channel, "description").text = "Press releases of the Security Council Committee pursuant to resolutions 1267 (1999), 1989 (2011) and 2253 (2015)."
    ET.SubElement(channel, "language").text = "en"
    ET.SubElement(channel, "lastBuildDate").text = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
    
    # Balise atom:link auto-référencée
    ET.SubElement(channel, f"{{{ATOM_NS}}}link", {
        "href": SELF_URL,
        "rel": "self",
        "type": "application/rss+xml"
    })

    rows = soup.select("table tbody tr")[:20]
    for row in rows:
        cols = row.find_all("td")
        if len(cols) < 3:
            continue

        symbol = cols[0].get_text(strip=True)
        date_str = cols[1].get_text(strip=True)
        raw_title = cols[2].get_text(strip=True)

        # Parsing de la date (ex: 29 December 2026)
        try:
            dt = datetime.strptime(date_str, "%d %B %Y").replace(hour=12, tzinfo=timezone.utc)
        except ValueError:
            dt = datetime.now(timezone.utc)

        pub_date = dt.strftime("%a, %d %b %Y %H:%M:%S +0000")
        year = dt.strftime("%Y")
        slug = re.sub(r"[^a-zA-Z0-9]", "", symbol).lower()
        item_link = f"https://un.org{year}/{slug}.doc.htm"

        # Vérifie si un lien direct existe dans la cellule du titre
        a_tag = cols[2].find("a", href=True)
        if a_tag and a_tag["href"].startswith("http"):
            item_link = a_tag["href"]

        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = f"{symbol}: {raw_title}"
        ET.SubElement(item, "link").text = item_link
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = symbol
        ET.SubElement(item, "pubDate").text = pub_date
        ET.SubElement(item, "description").text = f"{symbol}. {raw_title}. See the press release for details."

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    tree.write(OUTPUT_FILE, encoding="utf-8", xml_declaration=True)

if __name__ == "__main__":
    fetch_and_generate()
