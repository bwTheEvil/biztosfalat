"""Konkrét hely (étterem, pékség, bolt) azonosítása TÖBB független forrásból (OSINT).

A NÉBIH a jogsértőt cégnévvel és címmel közli. Itt a cég mögötti üzlet/márka nevét több módszerrel keressük,
és csak az egyező találatokat emeljük ki, a forrásokkal együtt:

  osm      OpenStreetMap: a címen (házszám) bejegyzett élelmiszeres/vendéglátó pontok  (violations.py, ingyenes)
  osm-név  OpenStreetMap Nominatim: a cégnévből képzett névre keresve, a címhez közel   (ingyenes)
  gmaps    Google Térkép  (Apify: compass/crawler-google-places)
  web      sima Google-keresés a cégnévre + címre  (Apify: apify/google-search-scraper)
  értékelő célzott Google-keresés TripAdvisor / Wolt / Foodpanda / Facebook oldalakra (ugyanaz az Apify actor)

Egy hely akkor "megbízhatóbb", ha több forrás is ugyanazt adja, vagy a neve egyezik a cégnévvel.
Az eredmény automatikus következtetés, nem hivatalos azonosítás.

Token: APIFY_TOKEN környezeti változó, vagy az APIFY_ENV_FILE által megadott .env, vagy ./.env
(a .env nem kerül verziókezelésbe). A token fejlécben megy, soha nem kerül URL-be vagy logba.
Token nélkül az Apify-s lépések csendben kimaradnak, az ingyenes források továbbra is futnak.
"""
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from common import HERE, load_json, save_json
from violations import deaccent, geocode, housenumber, is_food, name_tokens, KIND_HU

API = "https://api.apify.com/v2"
MAPS_ACTOR = "compass~crawler-google-places"
SEARCH_ACTOR = "apify~google-search-scraper"
MAPS_CACHE, WEB_CACHE = "placescache.json", "webcache.json"
MAPS_PER_QUERY = 3
COST_MAPS_PER_PLACE, COST_PER_SEARCH = 0.005, 0.004      # tájékoztató becslés
LISTING_DOMAINS = ("tripadvisor", "wolt.", "foodpanda", "facebook.com", "wolt.com", "mapsmarker", "restaurantguru", "nyitvatartas",
                   "szallas", "google.com/maps", "pizzaforte", "netpincer", "arukereso")
LEGAL = re.compile(r"\b(korlátolt felelősségű társaság|részvénytársaság|zártkörűen működő|nyilvánosan működő|kft\.?|zrt\.?|nyrt\.?|bt\.?|kkt\.?|e\.v\.|egyéni vállalkozó|"
                   r"vendéglátó(?:ipari)?|kereskedelmi|szolgáltató|és|társaság)\b", re.I)
FOOD_RX = re.compile(r"étterem|bár\b|kávézó|pékség|pék\b|cukrászd|pizz|bolt|élelmiszer|hentes|büfé|pub\b|söröző|kifőzde|étkez|"
                     r"gyorsétterem|kebab|bisztró|bistro|vendéglő|csárda|fagylalt|zöldség|csemege|szupermarket|diszkont|"
                     r"restaurant|cafe|coffee|bakery|\bbar\b|store|market|grocery|food|catering|butcher|deli|canteen|pastry|takeaway|"
                     r"borászat|sörfőzde|szálloda|hotel|panzió|vendégház|konyha|menza|taverna|pizzéria|grill|sushi|gyros", re.I)


def token():
    t = os.environ.get("APIFY_TOKEN")
    if t:
        return t.strip()
    for f in filter(None, [os.environ.get("APIFY_ENV_FILE"), str(HERE / ".env")]):
        p = Path(f)
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.startswith("APIFY_TOKEN="):
                    return line.split("=", 1)[1].strip().strip('"')
    return None


# ------------------------------------------------------------------ Apify
def _api(tok, path, data=None, method="GET", timeout=60):
    req = urllib.request.Request(f"{API}{path}", data=json.dumps(data).encode() if data is not None else None, method=method,
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Apify hiba {e.code}: {e.read().decode('utf-8', 'replace')[:300]}") from None


def call_actor(tok, actor, run_input, timeout=900):
    """Aszinkron futtatás + lekérdezés (a szinkron végpont 300 mp-nél megszakad). Az eredmény a dataset elemei."""
    run = _api(tok, f"/acts/{actor}/runs?timeout={timeout}", run_input, "POST")["data"]
    rid, t0 = run["id"], time.time()
    status = run["status"]
    while status in ("READY", "RUNNING"):
        if time.time() - t0 > timeout + 60:
            _api(tok, f"/actor-runs/{rid}/abort", {}, "POST")
            raise RuntimeError(f"Apify futás időtúllépés ({rid})")
        time.sleep(8)
        status = _api(tok, f"/actor-runs/{rid}")["data"]["status"]
    # részeredményt időtúllépés esetén is megtartunk (a dataset addig tartalmaz adatot)
    items = _api(tok, f"/actor-runs/{rid}/dataset/items?clean=true&format=json", timeout=120)
    if status != "SUCCEEDED":
        print(f"  ! Apify futás státusza: {status} ({rid}); {len(items)} elem megvan", file=sys.stderr)
    return items


def run_maps(tok, queries):
    return call_actor(tok, MAPS_ACTOR, {
        "searchStringsArray": queries, "maxCrawledPlacesPerSearch": MAPS_PER_QUERY,
        "language": "hu", "countryCode": "hu", "skipClosedPlaces": False, "scrapePlaceDetailPage": False,
        "maxImages": 0, "maxReviews": 0, "includeWebResults": False})


def run_search(tok, queries):
    return call_actor(tok, SEARCH_ACTOR, {
        "queries": "\n".join(queries), "resultsPerPage": 6, "maxPagesPerQuery": 1,
        "countryCode": "hu", "languageCode": "hu", "mobileResults": False})


# ------------------------------------------------------------- segédek
def short_name(company):
    s = LEGAL.sub(" ", company)
    return re.sub(r"\s+", " ", s).strip(" ,.-")


def site_of(rec):
    return rec.get("site")


def first_word(street):
    return deaccent(street).split()[0] if street else ""


def addr_in_text(text, site):
    """A szövegben szerepel-e az utca neve és a házszám együtt?"""
    t = deaccent(text)
    first, hn = first_word(site["street"]), housenumber(site["street"])
    return bool(first and hn and first in t and re.search(rf"(?<!\d){hn}(?!\d)", t.split(first, 1)[-1]))


def km(a_lat, a_lon, b_lat, b_lon):
    p = math.pi / 180
    x = math.sin((b_lat - a_lat) * p / 2) ** 2 + math.cos(a_lat * p) * math.cos(b_lat * p) * math.sin((b_lon - a_lon) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(x))


def key_of(name):
    return " ".join(sorted(name_tokens(name))) or deaccent(name)


def queries_for(rec):
    s = rec.get("site")
    if not s:
        return None
    sn = short_name(rec["name"]) or rec["name"]
    return {
        "maps": f'{rec["name"]} {s["street"]} {s["city"]} {s["zip"]}',
        "web": f'{rec["name"]} {s["street"]} {s["city"]}',
        "social": f'{sn} {s["street"]} {s["city"]} (site:tripadvisor.hu OR site:wolt.com OR site:facebook.com OR site:foodpanda.hu)',
    }


# ----------------------------------------------------------- források
def osm_by_name(rec, cache):
    """OSM-név: a cégnévből képzett névre keres, és a címhez közeli (<=150 m) élelmiszeres pontokat tartja meg."""
    s, v = rec.get("site"), rec.get("venue") or {}
    if not s or not v.get("lat"):
        return []
    sn = short_name(rec["name"])
    if len(sn) < 4:
        return []
    res = geocode(f'{sn}, {s["city"]}', cache) or []
    out = []
    for r in res:
        if not r["lat"] or not r["name"] or not is_food(r):
            continue
        if km(float(v["lat"]), float(v["lon"]), float(r["lat"]), float(r["lon"])) <= 0.15:
            out.append({"name": r["name"], "kind": KIND_HU.get(r["type"], r["type"] or ""), "src": "osm-név", "url": ""})
    return out


def maps_candidates(rec, found):
    s = rec["site"]
    out = []
    for p in found:
        addr = " ".join(str(p.get(k) or "") for k in ("address", "street", "city", "postalCode"))
        if p.get("closed") or not addr_in_text(addr, s):
            continue
        cats = " ".join([p["category"], " ".join(p["categories"])])
        if NOT_FOOD.search(cats) or not FOOD_RX.search(" ".join([cats, p["title"]])):
            continue
        out.append({"name": p["title"], "kind": p["category"], "src": "gmaps", "url": p["url"]})
    return out


# nem élelmiszeres Google-kategóriák (pl. „Táncosok boltja”, ruha-, cipő-, ékszerbolt): a „bolt” szó önmagában félrevezető
NOT_FOOD = re.compile(r"tánc|ruha|cipő|ékszer|játék|könyv|virág|autó|ingatlan|iroda|szépség|fodrász|gyógyszer|elektron|telefon|bútor|szalon|divat|óra|optika|sport|edzőterem|szálloda|szállás|hotel|panzió|apartman|ügyvéd|bank|biztosít", re.I)

# hirdetés-/szlogenszerű oldalcímek nem helynevek
BAD_NAME = re.compile(r"[!?]|közelében|kiadó|eladó|szoba|apartman|szálláshely|ingatlan|lakás|állás|akció|vásárol|\bár(ak)?\b|legjobb|ajánlat|\bTOP\b", re.I)


def first_segment(title):
    seg = re.split(r"\s[-–|•·]\s", title)[0].strip()
    return re.sub(r"\s*\(.*?\)\s*$", "", seg)[:80]


def web_evidence(rec, results):
    """(releváns találatok, névjelöltek). Névjelölt csak értékelő/étlap-oldalról, ha a házszámos cím is szerepel benne."""
    s = rec["site"]
    ct = name_tokens(short_name(rec["name"]) or rec["name"])
    keep, cands = [], []
    for r in results:
        text = r["title"] + " " + r["snippet"]
        addr = addr_in_text(text + " " + r["url"], s)
        named = bool(ct and len(ct & name_tokens(text)) >= min(2, len(ct)))
        if not (addr or named):
            continue
        keep.append({**r, "addr": addr, "domain": urlparse(r["url"]).netloc.replace("www.", "")})
        if addr and any(d in r["url"].lower() for d in LISTING_DOMAINS):
            nm = first_segment(r["title"])
            if 3 <= len(nm) <= 45 and not BAD_NAME.search(nm):
                cands.append({"name": nm, "kind": "", "src": "web", "url": r["url"]})
    keep.sort(key=lambda r: (not r["addr"], not any(d in r["url"].lower() for d in LISTING_DOMAINS)))
    return keep[:5], cands


# ------------------------------------------------------------- összesítés
def merge(rec, osm, extra):
    """Az összes forrás jelöltjeit egyesíti; a végső venue.matches és venue.confidence itt készül."""
    cands = {}
    for c in list(osm) + list(extra):
        k = key_of(c["name"])
        e = cands.setdefault(k, {"name": c["name"], "kind": c.get("kind", ""), "sources": [], "url": ""})
        if c["src"] not in e["sources"]:
            e["sources"].append(c["src"])
        e["kind"] = e["kind"] or c.get("kind", "")
        e["url"] = e["url"] or c.get("url", "")
    ct = name_tokens(short_name(rec["name"]) or rec["name"])
    lst = list(cands.values())
    named = [c for c in lst if ct & name_tokens(c["name"])]
    multi = [c for c in lst if len(c["sources"]) >= 2]
    if named:
        conf, show = "name", named
    elif multi:
        conf, show = "multi", multi
    elif len(lst) == 1:
        conf, show = "single", lst
    elif lst:
        conf, show = "multiple", lst
    else:
        conf, show = "none", []
    show = sorted(show, key=lambda c: -len(c["sources"]))[:6]
    return show, conf


# ------------------------------------------------------------- fő belépő
def enrich(state, days=180, dry_run=False, limit=None, maps=True, web=True):
    """A bizonytalan helyű (és friss) jogsértéseket több forrásból egészíti ki. Visszaadja a (maps, keresés) lekérdezések számát."""
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    recs = [r for r in state["items"].values() if r.get("site") and not r.get("missing") and r["date"] >= cutoff]
    tok = token()
    gcache = load_json("geocache.json", {})
    mc, wc = load_json(MAPS_CACHE, {}), load_json(WEB_CACHE, {})

    # 1) ingyenes: OSM név alapján
    for r in recs:
        v = r.setdefault("venue", None) or {"query": "", "lat": None, "lon": None, "matches": [], "confidence": "none"}
        v.setdefault("osm", [dict(m, src="osm") for m in v.get("matches", []) if "sources" not in m])
        r["venue"] = v
        if not dry_run:
            v["osm_name"] = osm_by_name(r, gcache)
    save_json("geocache.json", gcache, indent=None)

    # 2) Apify – csak ami még nincs a gyorsítótárban
    n_maps = n_search = 0
    if tok:
        todo_maps = list(dict.fromkeys(q["maps"] for r in recs if (q := queries_for(r)) and q["maps"] not in mc))
        todo_web = list(dict.fromkeys(q[k] for r in recs if (q := queries_for(r)) for k in ("web", "social") if q[k] not in wc))
        if limit:
            todo_maps, todo_web = todo_maps[:limit], todo_web[:limit * 2]
        n_maps, n_search = (len(todo_maps) if maps else 0), (len(todo_web) if web else 0)
        est = n_maps * MAPS_PER_QUERY * COST_MAPS_PER_PLACE + n_search * COST_PER_SEARCH
        print(f"  Apify: {n_maps} Google Térkép + {n_search} Google-keresés lekérdezés, becsült költség ~${est:.2f}", file=sys.stderr)
        if not dry_run:
            if maps:
                for i in range(0, len(todo_maps), 50):
                    chunk = todo_maps[i:i + 50]
                    by_q = {q: [] for q in chunk}
                    for it in run_maps(tok, chunk):
                        if it.get("searchString") in by_q:
                            by_q[it["searchString"]].append({
                                "title": it.get("title") or "", "category": it.get("categoryName") or "",
                                "categories": it.get("categories") or [], "address": it.get("address") or "",
                                "street": it.get("street") or "", "city": it.get("city") or "",
                                "postalCode": it.get("postalCode") or "", "url": it.get("url") or "",
                                "closed": bool(it.get("permanentlyClosed"))})
                    mc.update(by_q)
                    save_json(MAPS_CACHE, mc, indent=None)
            if web:
                for i in range(0, len(todo_web), 50):
                    chunk = todo_web[i:i + 50]
                    got = {q: [] for q in chunk}
                    for it in run_search(tok, chunk):
                        term = (it.get("searchQuery") or {}).get("term")
                        if term in got:
                            got[term] = [{"title": (x.get("title") or "")[:160], "url": x.get("url") or "",
                                          "snippet": (x.get("description") or "")[:260]} for x in it.get("organicResults") or []]
                    wc.update(got)
                    save_json(WEB_CACHE, wc, indent=None)
    if dry_run:
        return n_maps, n_search

    # 3) összesítés a gyorsítótárakból
    for r in recs:
        v, q = r["venue"], queries_for(r)
        extra = list(v.get("osm_name", []))
        if q["maps"] in mc:
            extra += maps_candidates(r, mc[q["maps"]])
        evid = []
        for k in ("web", "social"):
            if q[k] in wc:
                ev, cands = web_evidence(r, wc[q[k]])
                evid += [e for e in ev if e["url"] not in {x["url"] for x in evid}]
                extra += cands
        r["web"] = evid[:5]
        v["matches"], v["confidence"] = merge(r, v.get("osm", []), extra)
        v["sources_checked"] = ["osm", "osm-név"] + (["gmaps"] if q["maps"] in mc else []) + (["web"] if q["web"] in wc else [])
    return n_maps, n_search
