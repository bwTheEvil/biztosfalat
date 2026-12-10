#!/usr/bin/env python3
"""Napi frissítés: letölti a NÉBIH visszahívásokat és jogsértéseket, és legenerálja a docs/index.html oldalt.

    python update.py                 # minden forrás + oldal
    python update.py --offline       # csak az oldal újragenerálása a mentett adatokból
    python update.py --only recalls  # vagy: --only violations / residues
"""
import argparse
import json
import sys

import companies
import places
import recalls
import residues
import veszelyzona
import violations
from common import HERE, load_json, now_iso

OUT = HERE / "docs" / "index.html"


def build_glossary(tpl):
    """A Veszélyek szótára külön oldal (docs/szotar.html): teljes szövegekkel, a főoldal csak rövid kivonatot hordoz."""
    import re
    style = re.search(r"<style>(.*?)</style>", tpl, re.S).group(1)
    sprite = re.search(r"(<svg width=\"0\".*?</defs></svg>)", tpl, re.S).group(1)
    items = load_json(veszelyzona.STATE, {"items": {}})["items"].values()
    data = {"generated": now_iso(),
            "hazdb": [{"n": x["name"], "c": x["cat"], "t": x["text"], "u": x["url"]} for x in items]}
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    t = (HERE / "szotar_template.html").read_text(encoding="utf-8")
    t = t.replace("__STYLE__", style).replace("__SPRITE__", sprite).replace("__DATA__", blob)
    (OUT.parent / "szotar.html").write_text(t, encoding="utf-8")

    # Impresszum: ugyanaz a stílus és ikonkészlet, csak a generálás időpontja kell bele
    t = (HERE / "impresszum_template.html").read_text(encoding="utf-8")
    t = t.replace("__STYLE__", style).replace("__SPRITE__", sprite).replace("__DATA__", json.dumps({"generated": now_iso()}))
    (OUT.parent / "impresszum.html").write_text(t, encoding="utf-8")


def build():
    tpl = (HERE / "site_template.html").read_text(encoding="utf-8")
    data = {
        "generated": now_iso(),
        "recalls": load_json(recalls.STATE, {"items": {}, "runs": []}),
        "violations": load_json(violations.STATE, {"items": {}, "runs": []}),
        "residues": load_json(residues.STATE, {"items": {}, "runs": []}),
        "hazdb": [{"n": x["name"], "c": x["cat"], "t": x["text"][:560], "u": x["url"]}
                  for x in load_json(veszelyzona.STATE, {"items": {}})["items"].values()],
        "venue_images": load_json("venue_images.json", {}),   # kézzel gondozott képek/logók: {"hely neve (kisbetűs, ékezet nélkül)": {"src": "img/venues/x.png", "credit": "..."}}
        "sectors": violations.SECTOR_NAMES, "hazards": violations.HAZARD_NAMES, "actions": violations.ACTION_NAMES,
    }
    # a futásnaplóból csak az utolsó néhány kell az oldalra
    for k in ("recalls", "violations", "residues"):
        data[k]["runs"] = data[k]["runs"][-3:]
        for it in data[k]["items"].values():
            it.pop("fingerprint", None)
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    page = (tpl.replace("__DATA__", blob).replace("__RECALL_URL__", recalls.LIST_URL).replace("__VIOL_URL__", violations.LIST_URL))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page, encoding="utf-8")
    build_glossary(tpl)
    (OUT.parent / "theme.js").write_text((HERE / "theme.js").read_text(encoding="utf-8"), encoding="utf-8")
    (OUT.parent / ".nojekyll").write_text("", encoding="utf-8")
    (OUT.parent / "CNAME").write_text("biztosfalat.hu\n", encoding="utf-8")   # GitHub Pages egyéni domain
    return OUT


def report(title, items, new_ids, upd_ids, gone_ids, first_run, line):
    print(f"\n== {title}: {sum(1 for x in items.values() if not x.get('missing'))} tétel ==")
    if first_run:
        print("Első futás: az állapot felépült, minden tétel 'ismert'-ként mentve.")
    shown = False
    for label, ids in (("ÚJ", [] if first_run else new_ids), ("FRISSÜLT", upd_ids), ("ELTŰNT a listáról", gone_ids)):
        for i in ids:
            print(f"[{label}] {line(items[i])}\n         {items[i]['url']}")
            shown = True
    if not shown and not first_run:
        print("Nincs változás az előző ellenőrzés óta.")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--only", choices=["recalls", "violations", "residues", "hazards"])
    ap.add_argument("--places-days", type=int, default=180, help="ennyi napnál frissebb jogsértésekhez keresünk részletesebb helyadatot")
    args = ap.parse_args()
    failed = []
    if not args.offline:
        if args.only in (None, "recalls"):
            try:
                st, *rest = recalls.sync()
                report("Termékvisszahívások", st["items"], *rest, line=lambda r: f"{r['date']}  {r['title']} – {r['problem']}")
            except Exception as e:  # noqa: BLE001
                failed.append("recalls")
                print(f"::warning::Visszahívások lekérése sikertelen: {e}", file=sys.stderr)
        if args.only in (None, "hazards"):
            try:
                _, got = veszelyzona.sync()
                print(f"\n== Veszélyzóna szótár: {got} új/frissített szócikk ==")
            except Exception as e:  # noqa: BLE001
                print(f"::warning::Veszélyzóna lekérése sikertelen: {e}", file=sys.stderr)
        if args.only in (None, "residues"):
            try:
                st, *rest = residues.sync()
                report("Szermaradék-jogsértések", st["items"], *rest,
                       line=lambda r: f"{r['date']}  {r['product']} – {r['substance']}" + (f" ({r['company']})" if r.get("company") else ""))
            except Exception as e:  # noqa: BLE001
                failed.append("residues")
                print(f"::warning::Szermaradék-lista lekérése sikertelen: {e}", file=sys.stderr)
        if args.only in (None, "violations"):
            try:
                st, *rest = violations.sync()
                try:
                    places.enrich(st, days=args.places_days)       # több forrás: OSM-név, Google Térkép, webes keresés
                except Exception as e:  # noqa: BLE001
                    print(f"::warning::Helyazonosítás (Apify/OSINT) részben sikertelen: {e}", file=sys.stderr)
                try:
                    companies.enrich_companies(st)                 # feldolgozó cégek termékei/értékesítése (cégszint, személyek nélkül)
                except Exception as e:  # noqa: BLE001
                    print(f"::warning::Cégszintű kiegészítés sikertelen: {e}", file=sys.stderr)
                from common import save_json
                save_json(violations.STATE, st)
                where = lambda r: (r.get("venue") or {}).get("matches") or []
                report("Jogsértések", st["items"], *rest,
                       line=lambda r: f"{r['date']}  {r['name']} ({r['site']['city'] if r.get('site') else '?'})"
                                      + (f" – hely: {', '.join(m['name'] for m in where(r))}" if where(r) else ""))
            except Exception as e:  # noqa: BLE001
                failed.append("violations")
                print(f"::warning::Jogsértések lekérése sikertelen: {e}", file=sys.stderr)
    print(f"\nOldal: {build()}")
    if len(failed) == 3 or (args.only and failed):
        sys.exit(1)


if __name__ == "__main__":
    main()
