"""Kifogásolt növényvédőszer-maradék jogsértések: https://portal.nebih.gov.hu/kifogasolt-novenyvedoszer-maradek-jogsertesek

A lista a mintavett zöldség/gyümölcs terméket, a hatóanyagot, a mért és a megengedett értéket közli, és a forgalmazót.
Adatvédelem: a forgalmazók többsége magánszemély / egyéni termelő (név és lakcím). Ezek adatait NEM tároljuk és nem
jelenítjük meg; csak a jogi személyiségű cég (Kft., Zrt., Bt. stb.) neve és települése kerül az állapotba.
"""
import re
import sys

from common import BASE, clean, fetch, load_json, now_iso, save_json

LIST_URL = BASE + "/kifogasolt-novenyvedoszer-maradek-jogsertesek"
STATE = "residues.json"
LEGAL = re.compile(r"\b(Kft|Zrt|Nyrt|Bt|Kkt|Szövetkezet|Rt)\b\.?|Korlátolt Felelősségű Társaság|Részvénytársaság", re.I)
PERSONAL = re.compile(r"egyéni vállalkozó|\be\.\s?v\.|őstermelő|kistermelő|egyéni cég", re.I)


def parse(page):
    rows = []
    for tr in re.findall(r'<tr class="data-table-row[^"]*">(.*?)</tr>', page, re.S):
        c = [clean(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(c) < 8:
            continue
        d = re.match(r"(\d{4})\.\s?(\d{2})\.\s?(\d{2})", c[1])
        try:
            limit, measured = float(c[6].replace(",", ".")), float(c[7].replace(",", "."))
        except ValueError:
            limit = measured = None
        rec = {"no": c[0], "date": f"{d.group(1)}-{d.group(2)}-{d.group(3)}" if d else c[1], "origin": c[2],
               "product": c[4], "substance": c[5], "limit": limit, "measured": measured, "company": None, "city": None}
        dist = c[3]
        if LEGAL.search(dist) and not PERSONAL.search(dist):
            m = re.search(r"^(.*?)[,\s]+(\d{4})\s+([^\s,]+)", dist)
            if m:
                rec["company"], rec["city"] = m.group(1).strip(" ,"), m.group(3).strip()
            else:
                lm = LEGAL.search(dist)
                rec["company"] = dist[:lm.end()].strip(" ,")
        rows.append(rec)
    return rows


def sync():
    state = load_json(STATE, {"items": {}, "runs": []})
    run_at = now_iso()
    rows = parse(fetch(LIST_URL))
    if not rows:
        raise RuntimeError("A szermaradék-lista üres – az oldal szerkezete megváltozhatott")
    first_run = not state["items"]
    new_ids, seen = [], set()
    for r in rows:
        k = f'{r["date"]}-{r["no"]}'
        seen.add(k)
        old = state["items"].get(k)
        r.update({"id": k, "url": LIST_URL, "missing": False, "first_seen": old["first_seen"] if old else run_at})
        if not old:
            new_ids.append(k)
        state["items"][k] = r
    gone = []
    for k, r in state["items"].items():
        if k not in seen and not r.get("missing"):
            r["missing"] = True
            gone.append(k)
    state["runs"].append({"at": run_at, "total": len(rows), "new": new_ids, "removed": gone, "first_run": first_run})
    state["runs"] = state["runs"][-200:]
    save_json(STATE, state)
    return state, new_ids, [], gone, first_run


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    st, n, _, g, f = sync()
    print(len(st["items"]), "tétel;", sum(1 for x in st["items"].values() if x["company"]), "jogi személy;", len(n), "új")
