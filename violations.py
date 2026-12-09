"""Jogsértések: https://portal.nebih.gov.hu/jogsertesek

A NÉBIH csak a jogsértő (jogi személy) nevét és címét közli. A fogyasztó számára a konkrét
hely (étterem, pékség, bolt) a fontos, ezért a címet az OpenStreetMap Nominatim szolgáltatással
feloldjuk: megnézzük, milyen élelmiszeres / vendéglátó pontok vannak a címen. Ez AUTOMATIKUS
KÖVETKEZTETÉS, nem hivatalos azonosítás – a kimenetben mindenhol így is van jelölve.

Adatvédelem: a "vezető tisztségviselő" magánszemély-nevét szándékosan nem tároljuk és nem jelenítjük meg.
"""
import hashlib
import html
import re
import sys
import time
import unicodedata
import urllib.parse
from html.parser import HTMLParser

from common import BASE, clean, detail_fields, fetch, fetch_list, load_json, now_iso, save_json
import json

LIST_URL = BASE + "/jogsertesek"
DETAIL_URL = BASE + "/l/jogsertesek/{id}"
PORTLET = "com_liferay_dynamic_data_lists_web_portlet_DDLDisplayPortlet_INSTANCE_CK0s4rGZPX76"
RECORDSET = "1139029"
STATE = "violations.json"
GEOCACHE = "geocache.json"
VENUE_V = 2                # a helyfeloldás verziója: növelve minden tétel újra feloldásra kerül
REFETCH_DAYS = 60          # ennyi napnál frissebb tételek részleteit minden futáskor újra letöltjük


# ----------------------------------------------------------- részletek
class FieldParser(HTMLParser):
    """A 'Részletek' blokk <strong>kulcs</strong> érték párjait szedi ki."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.fields = {}            # kulcs -> {"text": str, "links": [..]}
        self.cur = "_intro"
        self.in_key = False
        self.key_buf = ""
        self._ensure("_intro")

    def _ensure(self, k):
        self.fields.setdefault(k, {"text": "", "links": []})

    def handle_starttag(self, tag, attrs):
        if tag in ("strong", "b"):
            self.in_key, self.key_buf = True, ""
        elif tag == "br":
            self.fields[self.cur]["text"] += "\n"
        elif tag == "a":
            href = dict(attrs).get("href", "")
            if href:
                self.fields[self.cur]["links"].append(href if href.startswith("http") else BASE + href)

    def handle_endtag(self, tag):
        if tag in ("strong", "b") and self.in_key:
            self.in_key = False
            k = re.sub(r"\s+", " ", self.key_buf.replace("\xa0", " ")).strip().rstrip(":").strip()
            if k:
                self.cur = k
                self._ensure(k)
        elif tag in ("p", "li", "div"):
            self.fields[self.cur]["text"] += "\n"

    def handle_data(self, data):
        if self.in_key:
            self.key_buf += data
        else:
            self.fields[self.cur]["text"] += re.sub(r"[ \t\r\n\xa0]+", " ", data)


def norm_text(t):
    lines = [re.sub(r"\s+", " ", l.replace("\xa0", " ")).strip() for l in t.split("\n")]
    return "\n".join(l for l in lines if l).strip().strip("-").strip()


def parse_detail(page):
    flds = detail_fields(page)
    body = flds[-1][1] if flds else ""
    p = FieldParser()
    p.feed(body)
    out = {"address_raw": "", "product": "", "items": "", "description": "", "authority": "", "news": "", "news_links": [], "extra": {}}
    for k, v in p.fields.items():
        text = norm_text(v["text"])
        kl = k.lower()
        if kl.startswith("jogsértő címe"):
            out["address_raw"] = text
        elif "vezető tisztségviselő" in kl:
            continue                                  # magánszemély neve: nem tároljuk
        elif kl == "termék":
            out["product"] = text
        elif kl.startswith("termék pontos"):
            out["items"] = text
        elif kl.startswith("a feltárt szabálytalanság"):
            out["description"] = text
        elif kl.startswith("a jogsértést megállapító"):
            out["authority"] = text
        elif kl.startswith("kapcsolódó hír"):
            out["news"], out["news_links"] = text, v["links"]
        elif k != "_intro" and text and text != "-":
            out["extra"][k] = text
    return out


# ------------------------------------------------------------ besorolás
SECTORS = [
    ("catering", "Vendéglátás / közétkeztetés", r"vendéglát|közétkeztet|étterem|büfé|kifőzde|étkezde|menza|konyha|cukrászd|pizz|gyorsétterem|kebab|bár\b|kocsma|söröző|kávézó|cafe|bistro|catering|szálloda|hotel|panzió"),
    ("bakery", "Pékség / cukrászat", r"péks|pékár|pékség|sütöd|cukrász|kenyér|sütemény|pékáru"),
    ("meat", "Hús- / halfeldolgozás", r"hús|húsfeldolgoz|vágóhíd|hal\b|halászati|szalámi|felvágott|baromfi"),
    ("retail", "Kereskedelem / bolt", r"kereskedelm|nagykereskedelm|bolt|áruház|diszkont|szupermarket|élelmiszerbolt|piac|import|export|ABC"),
    ("producer", "Gyártás / feldolgozás", r"gyártás|gyártó|feldolgoz|előállít|malom|tejüzem|italgyár|palackoz|csomagol"),
]
SECTOR_NAMES = {k: n for k, n, _ in SECTORS} | {"other": "Egyéb"}


def sector_of(activity, name):
    # a tevékenység a döntő; a cégnév csak pótlás
    for text in (activity, name):
        t = text.lower()
        for k, _, rx in SECTORS:
            if re.search(rx, t, re.I):
                return k
    return "other"


HAZARDS = [
    ("pest", "Kártevő / rágcsáló", r"kártevő|rágcsáló|egér|patkány|csótány|rovar|moly|rágcsál"),
    ("unsafe", "Nem biztonságos élelmiszer", r"nem biztons|romlott|penész|salmonell|listeri|egészségre ártalmas|emberi fogyasztásra alkalmatlan"),
    ("trace", "Nyomon követhetetlen / jelöletlen", r"nyomon követ|nyomonkövet|jelöletlen|jelölés nélkül|származás.{0,20}nem igazol|eredet.{0,20}nem igazol"),
    ("expired", "Lejárt szavatosság", r"lejárt|szavatossági idő|minőségmegőrzési idő.{0,30}(lejár|túl)|fogyaszthatósági.{0,30}(lejár|túl)"),
    ("hygiene", "Higiéniai hiányosság", r"higién|tisztít|szennyez|piszkos|takarít|kézmosó|fertőtlen"),
    ("allergen", "Allergén-jelölés", r"allergén"),
    ("fraud", "Fogyasztók megtévesztése", r"megtéveszt|hamis|hamisít|nem megfelelő megnevez|valótlan"),
]
HAZARD_NAMES = {k: n for k, n, _ in HAZARDS}

ACTIONS = [
    ("withdrawn", "Forgalomból kivonás / megsemmisítés", r"forgalomból.{0,30}(kivon|vissza)|zár alá|megsemmisít|forgalomba hozatal.{0,20}(megtilt|tilt)"),
    ("suspended", "Működés felfüggesztése / bezárás", r"felfüggeszt|bezár|bezárás|működés.{0,20}(megtilt|szüntet)|tevékenység.{0,20}(megtilt|szüntet)"),
    ("fine", "Bírság", r"bírság"),
    ("staff", "Munkavégzés korlátozása", r"munkavégzés|foglalkoztatott.{0,40}(korlát|megtilt)"),
]
ACTION_NAMES = {k: n for k, n, _ in ACTIONS}


def tags(text, table):
    return [k for k, _, rx in table if re.search(rx, text, re.I)]


def fine_amount(text):
    m = re.search(r"(\d[\d \.]{2,})\s*(?:,-)?\s*(?:Ft|forint)", text.replace("\xa0", " "))
    return re.sub(r"[ \.]", "", m.group(1)) if m else None


# ---------------------------------------------------- cím és hely
ZIP_CITY = re.compile(r"(\d{4}),?\s+(Budapest)\s*,?\s*([^,;]+)|(\d{4}),?\s+([A-ZÁÉÍÓÖŐÚÜŰ][\wáéíóöőúüű\.\- ]*?)\s*,\s*([^,;]+)")


def extract_site(address_raw):
    """A jogsértés helyszínéül szolgáló cím (ellenőrzés helyszíne/telephely, ha van; különben az első)."""
    t = address_raw.replace("\xa0", " ")
    low = t.lower()
    start = 0
    for marker in ("ellenőrzés helyszíne", "ellenőrzés helye", "telephely", "üzlet címe", "egység címe", "létesítmény címe"):
        i = low.find(marker)
        if i >= 0:
            start = i
            break
    m = ZIP_CITY.search(t[start:]) or ZIP_CITY.search(t)
    if not m:
        return None
    g = m.groups()
    zip_, city, street = (g[0], g[1], g[2]) if g[0] else (g[3], g[4].strip(), g[5])
    street = street.strip()
    street = re.split(r"\bhrsz\b|\bHU\d", street)[0].strip(" .,;")
    # "Hungária körút 30. A. ép. 5. em" -> "Hungária körút 30" (a geokódoló csak az utca + házszámot érti)
    m2 = re.match(r"^(.*?[^\d\s])\s+(\d+(?:\s*[/\-]\s*\d+)?)\b", street)
    if m2:
        street = f"{m2.group(1)} {re.sub(r'\s+', '', m2.group(2))}"
    return {"zip": zip_, "city": city, "street": street}


STOP = set("kft kfttársaság zrt nyrt bt kkt kft. korlátolt felelősségű társaság részvénytársaság zártkörűen működő közkereseti betéti "
           "kereskedelmi szolgáltató és a az the ltd gmbh egyéni vállalkozó ev e.v. magyarország hungary".split())


def deaccent(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def name_tokens(s):
    return {w for w in re.findall(r"[a-z0-9]{4,}", deaccent(s)) if w not in {deaccent(x) for x in STOP}}


FOOD_AMENITY = {"restaurant", "cafe", "fast_food", "pub", "bar", "biergarten", "food_court", "canteen", "ice_cream", "bakery"}
FOOD_SHOP = {"bakery", "pastry", "butcher", "supermarket", "convenience", "greengrocer", "deli", "confectionery", "seafood",
             "beverages", "alcohol", "farm", "wholesale", "frozen_food", "health_food", "general", "kiosk",
             "department_store", "mall", "chocolate", "cheese", "tea", "coffee", "spices", "food", "ice_cream", "dairy"}
FOOD_CRAFT = {"bakery", "confectionery", "brewery", "caterer", "winery", "distillery", "butcher", "cheese_maker"}
KIND_HU = {"restaurant": "étterem", "cafe": "kávézó", "fast_food": "gyorsétterem", "pub": "kocsma", "bar": "bár",
           "canteen": "étkezde", "food_court": "ételudvar", "ice_cream": "fagylalt", "bakery": "pékség", "pastry": "cukrászda",
           "butcher": "hentes", "supermarket": "szupermarket", "convenience": "ábécé/vegyesbolt", "greengrocer": "zöldséges",
           "deli": "csemege", "confectionery": "édességbolt", "seafood": "halbolt", "beverages": "italbolt", "alcohol": "italbolt",
           "wholesale": "nagykereskedés", "general": "vegyesbolt", "kiosk": "kioszk", "department_store": "áruház", "mall": "bevásárlóközpont",
           "caterer": "catering", "brewery": "sörfőzde", "winery": "borászat", "biergarten": "sörkert"}


def geocode(q, cache):
    """Nominatim, 1 kérés/mp, cache-elve. Hiba esetén None (nem cache-eljük, holnap újra próbáljuk)."""
    if q in cache:
        return cache[q]
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({
        "q": q, "format": "jsonv2", "addressdetails": 1, "namedetails": 1, "limit": 12,
        "countrycodes": "hu", "accept-language": "hu"})
    try:
        res = json.loads(fetch(url, retries=2, headers={"User-Agent": "nebih-figyelo/1.0 (fogyasztoi-tajekoztato)"}))
    except Exception as e:  # noqa: BLE001
        print(f"  ! geokódolás nem sikerült ({q}): {e}", file=sys.stderr)
        time.sleep(2)
        return None
    time.sleep(1.1)
    cache[q] = [{"name": (r.get("namedetails") or {}).get("name") or r.get("name") or "",
                 "cat": r.get("category"), "type": r.get("type"), "lat": r.get("lat"), "lon": r.get("lon"),
                 "house": (r.get("address") or {}).get("house_number", ""),
                 "road": (r.get("address") or {}).get("road", "")} for r in res]
    return cache[q]


OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
_OVP_FAILS = [0]


def overpass_pois(lat, lon, cache):
    """Névvel és házszámmal rendelkező OSM-pontok a koordináta körül (60 m). Hiba esetén None."""
    key = f"ovp:{float(lat):.5f},{float(lon):.5f}"
    if key in cache:
        return cache[key]
    if _OVP_FAILS[0] >= 4:          # megszakító: ebben a futásban már többször nem válaszolt, nem blokkoljuk tovább
        return None
    ql = f'[out:json][timeout:20];nwr(around:60,{lat},{lon})["name"]["addr:housenumber"];out tags 80;'
    body = urllib.parse.urlencode({"data": ql}).encode()
    for host in OVERPASS:
        try:
            res = json.loads(fetch(host, retries=1, data=body, headers={"User-Agent": "nebih-figyelo/1.0 (fogyasztoi-tajekoztato)"}, timeout=25))
        except Exception:  # noqa: BLE001
            time.sleep(1)
            continue
        _OVP_FAILS[0] = 0
        time.sleep(1.2)
        cache[key] = [{"name": e["tags"].get("name", ""), "cat": next((c for c in ("amenity", "shop", "craft") if c in e["tags"]), None),
                       "type": e["tags"].get("amenity") or e["tags"].get("shop") or e["tags"].get("craft"),
                       "house": e["tags"].get("addr:housenumber", ""), "road": e["tags"].get("addr:street", "")}
                      for e in res.get("elements", [])]
        return cache[key]
    _OVP_FAILS[0] += 1
    print(f"  ! Overpass nem elérhető ({key}) [{_OVP_FAILS[0]}/4]", file=sys.stderr)
    return None


def housenumber(street):
    m = re.search(r"(\d+)\s*(?:[/\-]\s*\w+)?\s*\.?\s*([a-zA-Z])?\b", street)
    return m.group(1).lower() if m else None


def is_food(r):
    return (r["cat"] == "amenity" and r["type"] in FOOD_AMENITY) or (r["cat"] == "shop" and r["type"] in FOOD_SHOP) \
        or (r["cat"] == "craft" and r["type"] in FOOD_CRAFT)


def resolve_venue(site, company, cache):
    """-> {"query","map","lat","lon","matches":[{name,kind}],"confidence"} vagy None"""
    if not site:
        return None
    q = f'{site["street"]}, {site["city"]}, {site["zip"]}'
    res = geocode(q, cache)
    if res is None:
        return None
    hn = housenumber(site["street"])
    pts = [r for r in res if r["lat"]]
    lat, lon = (pts[0]["lat"], pts[0]["lon"]) if pts else (None, None)
    cands = []
    if hn:
        pois = list(res)
        if lat:
            pois += overpass_pois(lat, lon, cache) or []
        first = deaccent(site["street"]).split()[0] if site["street"] else ""
        for r in pois:
            if not (r["name"] and is_food(r)):
                continue
            if (r["house"] or "").lower().split("/")[0].rstrip(".a-z") != hn:
                continue
            if r.get("road") and first and deaccent(r["road"]).split()[0] != first:
                continue
            cands.append(r)
    ct = name_tokens(company)
    conf, matches = "none", []
    for r in cands:
        if ct & name_tokens(r["name"]):
            matches.append(r)
    if matches:
        conf, show = "name", matches
    elif len(cands) == 1:
        conf, show = "single", cands
    elif cands:
        conf, show = "multiple", cands
    else:
        show = []
    seen, venues = set(), []
    for r in show:
        key = r["name"].lower()
        if key not in seen:
            seen.add(key)
            venues.append({"name": r["name"], "kind": KIND_HU.get(r["type"], r["type"] or "")})
    return {"query": q, "lat": lat, "lon": lon, "matches": venues[:6], "confidence": conf}


def maps_link(company, site, address_raw):
    q = f'{company} {site["street"]}, {site["zip"]} {site["city"]}' if site else f"{company} {address_raw[:80]}"
    return "https://www.google.com/maps/search/?api=1&query=" + urllib.parse.quote(q)


# -------------------------------------------------------------- sync
def sync():
    state = load_json(STATE, {"items": {}, "runs": []})
    cache = load_json(GEOCACHE, {})
    run_at = now_iso()
    listing = fetch_list(LIST_URL, PORTLET, RECORDSET)
    first_run = not state["items"]
    today = time.strftime("%Y-%m-%d")
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - REFETCH_DAYS * 86400))
    new_ids, upd_ids, gone_ids, seen = [], [], [], set()
    geo_failed = 0
    for n, it in enumerate(listing, 1):
        iid = it["id"]
        seen.add(iid)
        old = state["items"].get(iid)
        need = old is None or it["date"] >= cutoff or not old.get("fetched")
        det, det_ok = None, False
        if need:
            try:
                det = parse_detail(fetch(DETAIL_URL.format(id=iid)))
                det_ok = True
                time.sleep(0.25)
            except Exception as e:  # noqa: BLE001
                print(f"  ! jogsértés részletei nem elérhetők ({iid}): {e}", file=sys.stderr)
        if det is None and old:
            det = {k: old.get(k, "" if k != "extra" and k != "news_links" else ({} if k == "extra" else []))
                   for k in ("address_raw", "product", "items", "description", "authority", "news", "news_links", "extra")}
        if det is None:
            det = {"address_raw": "", "product": "", "items": "", "description": "", "authority": "",
                   "news": "", "news_links": [], "extra": {}}
        name, activity = it["c2"], it["c1"]
        fp = hashlib.sha1("|".join([name, activity, it["date"], det["address_raw"], det["description"], det["items"]]).encode()).hexdigest()[:12]
        site = extract_site(det["address_raw"])
        text = " ".join([activity, det["product"], det["description"], det["items"]])
        rec = {
            "id": iid, "date": it["date"], "name": name, "activity": activity, "url": DETAIL_URL.format(id=iid),
            **det,
            "site": site,
            "sector": sector_of(activity, name),
            "hazards": tags(text, HAZARDS),
            "actions": tags(det["description"], ACTIONS),
            "fine": fine_amount(det["description"]),
            "fingerprint": fp, "missing": False,
            "fetched": bool(old and old.get("fetched")) or need and det_ok,
        }
        # helyfeloldás: csak ha új a tétel, változott a cím, vagy eddig nem sikerült
        prev = old.get("venue") if old else None
        if prev is not None and old.get("site") == site and old.get("venue_v") == VENUE_V:
            rec["venue"] = prev
        else:
            rec["venue"] = resolve_venue(site, name, cache) if site else None
            if site and rec["venue"] is None:
                geo_failed += 1
        rec["venue_v"] = VENUE_V
        rec["web"] = (old or {}).get("web", [])
        rec["map"] = maps_link(name, site, det["address_raw"])
        if old is None:
            rec["first_seen"] = rec["changed_at"] = run_at
            new_ids.append(iid)
        else:
            rec["first_seen"] = old["first_seen"]
            if old["fingerprint"] != fp:
                rec["changed_at"] = run_at
                upd_ids.append(iid)
            else:
                rec["changed_at"] = old.get("changed_at", old["first_seen"])
        state["items"][iid] = rec
        if n % 40 == 0:
            print(f"  … {n}/{len(listing)} jogsértés feldolgozva", file=sys.stderr)
            save_json(GEOCACHE, cache)
    for iid, rec in state["items"].items():
        if iid not in seen and not rec.get("missing"):
            rec["missing"] = True
            gone_ids.append(iid)
    state["runs"].append({"at": run_at, "total": len(listing), "new": new_ids, "updated": upd_ids,
                          "removed": gone_ids, "first_run": first_run, "geo_failed": geo_failed})
    state["runs"] = state["runs"][-200:]
    save_json(STATE, state)
    save_json(GEOCACHE, cache, indent=None)
    return state, new_ids, upd_ids, gone_ids, first_run
