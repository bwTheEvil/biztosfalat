"""NÉBIH Veszélyzóna: a leggyakoribb élelmiszer-veszélyek (kórokozók, szennyezők, allergének) szakmai leírása.

https://portal.nebih.gov.hu/veszelyzona – ez nem közlés, hanem ismeretanyag: az oldalon a közlések mellett
„Mit jelent?” magyarázatként, valamint szótárként jelenik meg. A leírásokat a részletoldalakról gyűjtjük,
és csak az új vagy hiányzó tételeket töltjük le újra.
"""
import re
import sys
import time

from common import BASE, clean, detail_fields, fetch, load_json, now_iso, save_json

LIST_URL = BASE + "/veszelyzona"
DETAIL_URL = BASE + "/l/veszelyzona/{id}"
STATE = "veszelyzona.json"


def plain(html_text):
    t = re.sub(r"<br\s*/?>|</p>|</li>", "\n", html_text)
    t = re.sub(r"<[^>]+>", " ", t)
    import html
    t = html.unescape(t).replace("\xa0", " ")
    return "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in t.split("\n") if ln.strip())


def sync():
    state = load_json(STATE, {"items": {}})
    page = fetch(LIST_URL)
    ids = list(dict.fromkeys(re.findall(r"/l/veszelyzona/(\d+)", page)))
    if not ids:
        raise RuntimeError("A Veszélyzóna lista üres – az oldal szerkezete megváltozhatott")
    got = 0
    for i in ids:
        if i in state["items"] and state["items"][i].get("text"):
            continue
        try:
            f = {k: v for k, v in detail_fields(fetch(DETAIL_URL.format(id=i)))}
        except Exception as e:  # noqa: BLE001
            print(f"  ! veszélyzóna tétel nem elérhető ({i}): {e}", file=sys.stderr)
            continue
        time.sleep(0.25)
        name = plain(f.get("Név", ""))
        if not name:
            continue
        state["items"][i] = {"id": i, "name": name, "cat": plain(f.get("Főkategória", "")), "sub": plain(f.get("Alkategória", "")),
                             "text": plain(f.get("Leírás", "")), "url": DETAIL_URL.format(id=i)}
        got += 1
    for i in [k for k in state["items"] if k not in ids]:
        del state["items"][i]
    state["updated"] = now_iso()
    save_json(STATE, state)
    return state, got


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    st, n = sync()
    print(len(st["items"]), "szócikk,", n, "újonnan letöltve")
    for x in list(st["items"].values())[:3]:
        print("-", x["name"], "|", x["cat"], "|", x["sub"], "|", len(x["text"]), "kar.")
