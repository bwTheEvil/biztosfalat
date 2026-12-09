"""Termékvisszahívások: https://portal.nebih.gov.hu/termekvisszahivas"""
import hashlib
import re
import sys
import time

from common import (BASE, clean, detail_fields, fetch, fetch_list, load_json, now_iso, sanitize,
                    save_json)

LIST_URL = BASE + "/termekvisszahivas"
DETAIL_URL = BASE + "/l/termekvisszahivas/{id}"
PORTLET = "com_liferay_dynamic_data_lists_web_portlet_DDLDisplayPortlet_INSTANCE_V7CbHUFUlkoI"
RECORDSET = "1150861"
STATE = "recalls.json"

CATS = [
    ("allergen", r"allergén|glutén|laktóz|tej|mogyoró|mandula|szója|szezám|zeller|mustár|diófélék|tojás|hal\b|rák\b|kén-dioxid|szulfit"),
    ("micro", r"mikrobiol|salmonell|listeri|e\. ?coli|penész|élesztő|bacillus|rovar|kórokozó|romlott|toxin|norovírus|hőkezel"),
    ("foreign", r"idegen anyag|műanyag|fém|üveg|csont|polisztirol|fémdarab|idegen test"),
    ("chem", r"növényvédő|peszticid|etilén-oxid|szermaradék|nehézfém|ólom|kadmium|higany|aflatoxin|ochratoxin|etilén|szudán|színezék|tiltott"),
]


def categorize(problem, title=""):
    """Az indok (probléma) a mérvadó; a terméknév csak akkor számít, ha az indokból nem derül ki kategória
    (különben pl. a „tonhal” nevű termék halcsont-szilánk miatti visszahívása allergénnek látszana)."""
    def find(text):
        t = text.lower()
        return [k for k, rx in CATS if re.search(rx, t)]
    return find(problem) or find(title) or ["other"]


def parse_detail(page):
    fields = dict(detail_fields(page))
    body = fields.get("Részletek", "")
    meta = {}
    for k in ("Bejelentő", "Visszahívás módja", "RASFF referencia szám", "Gyártó", "Forgalmazók", "Forgalmazó", "Márka", "Márkák", "Származási ország", "Intézkedés"):
        m = re.search(rf"<strong>\s*{re.escape(k)}[^<]*</strong>(.*?)</p>", body, re.S)
        if m:
            meta[k] = clean(m.group(1)).lstrip(":").strip()
    images = []                       # a hivatalos közlés termékképei (a NÉBIH oldalára hivatkozunk, nem másoljuk át)
    for m in re.finditer(r'<img[^>]+src="([^"]+)"', body):
        u = m.group(1).replace("&amp;", "&")
        u = "https://portal.nebih.gov.hu" + u if u.startswith("/") else u
        if u.startswith("https://") and u not in images:
            images.append(u)
    return {"details_html": sanitize(body), "details_text": clean(body), "meta": meta, "images": images[:8]}


def sync():
    state = load_json(STATE, {"items": {}, "runs": []})
    run_at = now_iso()
    listing = fetch_list(LIST_URL, PORTLET, RECORDSET)
    first_run = not state["items"]
    new_ids, upd_ids, gone_ids, seen = [], [], [], set()
    for it in listing:
        iid = it["id"]
        seen.add(iid)
        base = {"id": iid, "date": it["date"], "title": it["c1"], "problem": it["c2"], "url": DETAIL_URL.format(id=iid)}
        old = state["items"].get(iid)
        try:
            det = parse_detail(fetch(DETAIL_URL.format(id=iid)))
            time.sleep(0.25)
        except Exception as e:  # noqa: BLE001
            print(f"  ! visszahívás részletei nem elérhetők ({iid}): {e}", file=sys.stderr)
            det = {k: old.get(k, [] if k == "images" else "") for k in ("details_html", "details_text", "meta", "images")} if old else \
                {"details_html": "", "details_text": "", "meta": {}, "images": []}
        fp = hashlib.sha1("|".join([base["title"], base["problem"], base["date"], det["details_text"]]).encode()).hexdigest()[:12]
        rec = {**base, **det, "fingerprint": fp, "categories": categorize(base["problem"], base["title"]), "missing": False}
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
    for iid, rec in state["items"].items():
        if iid not in seen and not rec.get("missing"):
            rec["missing"] = True
            gone_ids.append(iid)
    state["runs"].append({"at": run_at, "total": len(listing), "new": new_ids, "updated": upd_ids,
                          "removed": gone_ids, "first_run": first_run})
    state["runs"] = state["runs"][-200:]
    save_json(STATE, state)
    return state, new_ids, upd_ids, gone_ids, first_run
