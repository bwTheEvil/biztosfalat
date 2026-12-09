"""Közös segédfüggvények: letöltés, HTML-tisztítás, listaoldal-lapozás, állapotmentés."""
import datetime as dt
import html
import json
import re
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

BASE = "https://portal.nebih.gov.hu"
UA = "Mozilla/5.0 (compatible; nebih-figyelo/1.0)"
HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / "data"


def fetch(url, retries=3, data=None, headers=None, timeout=45):
    last = None
    for i in range(retries):
        try:
            h = {"User-Agent": UA, "Accept-Language": "hu"}
            h.update(headers or {})
            req = urllib.request.Request(url, headers=h, data=data)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"Letöltés sikertelen: {url}: {last}")


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def now_iso():
    return dt.datetime.now().replace(microsecond=0).isoformat()


# ------------------------------------------------------------------- listák
def page_url(list_url, portlet, recordset, cur):
    p = f"_{portlet}_"
    return (f"{list_url}?p_p_id={portlet}&p_p_lifecycle=0&p_p_state=normal&p_p_mode=view"
            f"&{p}struts_action=%2Fdynamic_data_lists%2Fview_record_set&{p}redirect="
            f"&{p}recordSetId={recordset}&{p}cur={cur}&{p}delta=200&{p}resetCur=false")


def parse_list(page):
    """A NÉBIH Liferay-listák 'data-table' sorai: id, dátum, 2 további oszlop."""
    out = []
    for row in re.findall(r'<tr class="data-table-row[^"]*">(.*?)</tr>', page, re.S):
        cells = [clean(c) for c in re.findall(r'<td class="col">(.*?)</td>', row, re.S)]
        m = re.search(r'_(\d{6,})"', row)
        if len(cells) >= 3 and m:
            d = re.match(r"(\d{4})\.\s?(\d{2})\.\s?(\d{2})", cells[0])
            out.append({"id": m.group(1),
                        "date": f"{d.group(1)}-{d.group(2)}-{d.group(3)}" if d else cells[0],
                        "c1": cells[1], "c2": cells[2]})
    return out


def fetch_list(list_url, portlet, recordset):
    items, seen = [], set()
    for cur in range(1, 21):
        rows = parse_list(fetch(page_url(list_url, portlet, recordset, cur)))
        new = [r for r in rows if r["id"] not in seen]
        if not new:
            break
        for r in new:
            seen.add(r["id"])
            items.append(r)
        if len(rows) < 200:
            break
    if not items:
        raise RuntimeError(f"A lista üres – az oldal szerkezete megváltozhatott: {list_url}")
    return items


def detail_fields(page):
    """A részletoldal címkézett mezői: {címke: nyers HTML}; a 'Részletek' címkéje üres lehet."""
    out = []
    for label, body in re.findall(
            r'<div class="field-wrapper-content[^"]*">\s*<label>(.*?)</label>(.*?)</div>\s*(?=<div class="field-wrapper-content|</div>\s*<div class="button-holder)',
            page, re.S):
        out.append((clean(label), body))
    return out


# --------------------------------------------------------------- szanálás
class Sanitizer(HTMLParser):
    """A részletek HTML-jéből csak a biztonságos, szöveges elemeket tartja meg."""
    ALLOWED = {"p", "strong", "b", "em", "i", "br", "ul", "ol", "li", "a", "img", "table", "tr", "td", "th", "tbody", "thead", "h4", "h5"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []

    @staticmethod
    def _abs(u):
        return u if u.startswith("http") else BASE + u if u.startswith("/") else u

    def handle_starttag(self, tag, attrs):
        if tag not in self.ALLOWED:
            return
        a = dict(attrs)
        if tag == "a" and a.get("href", "").lower().startswith(("http", "/")):
            self.out.append(f'<a href="{html.escape(self._abs(a["href"]))}" target="_blank" rel="noopener">')
        elif tag == "img" and a.get("src"):
            self.out.append(f'<img loading="lazy" alt="" src="{html.escape(self._abs(a["src"]))}">')
        elif tag not in ("a", "img"):
            self.out.append(f"<{tag}>")

    def handle_endtag(self, tag):
        if tag in self.ALLOWED and tag not in ("br", "img"):
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        self.out.append(html.escape(data))


def sanitize(raw_html):
    s = Sanitizer()
    s.feed(raw_html)
    return "".join(s.out).strip()


# ------------------------------------------------------------------ állapot
def load_json(name, default):
    p = DATA_DIR / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def save_json(name, obj, indent=1):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8")
