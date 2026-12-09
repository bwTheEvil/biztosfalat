"""Cégszintű kiegészítés a feldolgozó (hús-, hal-, gyártó) cégekhez: milyen termékeket, márkákat gyártanak, hol kaphatók.

Csak a jogi személyről (cégről) gyűjt nyilvános webes találatokat. A cégvezetők, tulajdonosok magánszemély-adatait
nem keresi és nem tárolja: a cégjegyzéki / céginformációs oldalakat és a személyekre utaló találatokat kiszűri.
Az eredményt a rekord `co_web` mezőjébe teszi (legfeljebb 3 hivatkozás: cím, URL, domain).
"""
import re
import sys
import time
from urllib.parse import urlparse

from common import load_json, save_json
from places import call_actor, deaccent, name_tokens, run_search, short_name, token  # noqa: F401

CACHE = "cocache.json"
SECTORS = {"meat", "producer"}
COST_PER_SEARCH = 0.004
# céginformációs / cégjegyzéki / közösségi-szakmai profil oldalak: ezek a vezetők nevét is tartalmazzák, ezért kihagyjuk
SKIP_DOMAINS = ("ceginfo", "opten", "companywall", "e-cegjegyzek", "cegtar", "ceginformacio", "felho.hu", "creditonline", "firmania",
                "nemzeticegtar", "kompass", "cegkereso", "ceginformaciok", "linkedin", "zoominfo", "dnb.com", "adatbazis", "cegadatbazis",
                "ceglexikon", "cegek.hu", "hirado", "birosag", "kozbeszerzes", "tenderguru", "aeo.hu", "arukereso")
SKIP_TEXT = re.compile(r"ügyvezet|tulajdonos|cégvezet|vezérigazgat|elnök|alapító|önéletrajz|cégkivonat|beszámoló|adószám|cégjegyzék|insolvency|felszámol|csőd|végelszámol", re.I)
SKIP_DOMAINS += ("nebih.gov.hu", "kormany.hu", "reddit", "acquireeu", "emis.com", "infobel", "cylex", "huekkereso", "vercel.app", "wikipedia")
# csak jogi személyiségű cégekről keresünk; az egyéni vállalkozók, őstermelők, kistermelők neve magánszemély neve lehet
LEGAL = re.compile(r"\b(Kft|Zrt|Nyrt|Bt|Kkt|Korlátolt Felelősségű Társaság|Részvénytársaság|Szövetkezet|Rt)\b\.?", re.I)
RETAIL = re.compile(r"(?<![a-z])(spar|tesco|auchan|lidl|aldi|penny|cba|coop|metro|interspar)(?![a-z])", re.I)  # kiskereskedelmi láncok: fogyasztói szempontból nem feldolgozók
PERSONAL = re.compile(r"egyéni vállalkozó|\be\.\s?v\.|őstermelő|kistermelő|egyéni cég", re.I)


def companies(state):
    """{cégkulcs: (rövid név, település, [rekordok])} a feldolgozó cégekről."""
    out = {}
    for r in state["items"].values():
        if r.get("missing") or r.get("sector") not in SECTORS:
            continue
        if not LEGAL.search(r["name"]) or PERSONAL.search(r["name"]) or RETAIL.search(r["name"]):
            continue
        sn = short_name(r["name"]) or r["name"]
        k = " ".join(sorted(name_tokens(sn))) or deaccent(sn)
        e = out.setdefault(k, {"name": sn, "city": (r.get("site") or {}).get("city", ""), "recs": []})
        e["recs"].append(r)
    return out


def query(co):
    return f'"{co["name"]}" termékek márka kapható {co["city"]}'.strip()


def keep(co, results):
    ct = name_tokens(co["name"])
    out = []
    for x in results:
        url = x.get("url") or ""
        dom = urlparse(url).netloc.replace("www.", "")
        text = f'{x.get("title","")} {x.get("snippet","")}'
        if any(d in dom.lower() for d in SKIP_DOMAINS) or SKIP_TEXT.search(text):
            continue
        if ct and len(ct & name_tokens(x.get("title", "") + " " + url)) < min(2, len(ct)):
            continue
        out.append({"title": (x.get("title") or dom)[:90], "url": url, "domain": dom})
        if len(out) == 3:
            break
    return out


def enrich_companies(state, dry_run=False):
    cos = companies(state)
    cache = load_json(CACHE, {})
    todo = [(k, c) for k, c in cos.items() if query(c) not in cache]
    est = len(todo) * COST_PER_SEARCH
    print(f"  Cégszintű keresés: {len(todo)} új feldolgozó cég, becsült költség ~${est:.2f}", file=sys.stderr)
    tok = token()
    if tok and todo and not dry_run:
        qs = [query(c) for _, c in todo]
        for i in range(0, len(qs), 40):
            chunk = qs[i:i + 40]
            got = {q: [] for q in chunk}
            for it in run_search(tok, chunk):
                term = (it.get("searchQuery") or {}).get("term")
                if term in got:
                    got[term] = [{"title": (x.get("title") or "")[:160], "url": x.get("url") or "",
                                  "snippet": (x.get("description") or "")[:260]} for x in it.get("organicResults") or []]
            cache.update(got)
            save_json(CACHE, cache, indent=None)
    if dry_run:
        return len(todo)
    n = 0
    for r in state["items"].values():
        r.pop("co_web", None)
    for c in cos.values():
        links = keep(c, cache.get(query(c), []))
        for r in c["recs"]:
            r["co_web"] = links
        n += bool(links)
    return n
