BiztosFalat

Naponta letölti a NÉBIH **termékvisszahívásait** és **jogsértéseit**, kiemeli, ami új vagy frissült,
és egy kereshető egyoldalas weboldalt (`docs/index.html`) készít belőle.

- `update.py` – belépési pont (`--offline`: csak az oldal újraépítése; `--only recalls|violations`)
- `recalls.py`, `violations.py` – a két forrás lekérése és értelmezése
- `residues.py` – kifogásolt növényvédőszer-maradék jogsértések (magánszemély forgalmazók adatai nélkül; csak cégnév és település)
- `veszelyzona.py` – NÉBIH Veszélyzóna szakmai leírásai: szótár és „Háttér” magyarázat a visszahívásoknál
- `common.py` – közös letöltő/HTML-tisztító függvények
- `places.py` – többforrású helyazonosítás (OSM, Google Térkép és webes keresés az Apify-on át)
- `site_template.html` – az oldal sablonja („biztosfalat.hu”: fogyasztóbarát felület)
- `impresszum_template.html` – az impresszum oldal sablonja (kimenet: `docs/impresszum.html`)
- `theme.js` – világos/sötét téma váltó (az oldal építésekor a `docs/` mappába másolódik)
- `szotar_template.html` – a „Veszélyek szótára” külön oldal sablonja (kimenet: `docs/szotar.html`)
- `data/` – mentett állapot (ebből tudja, mi új), `geocache.json` a címfeloldás gyorsítótára
- `.github/workflows/daily.yml` – napi GitHub Actions futtatás, az eredményt visszacommitolja

## Üzembe helyezés (GitHub Pages)

1. Tedd fel a mappát egy GitHub-tárolóba (a `data/` és `docs/` mappákkal együtt).
2. Settings → Pages → *Deploy from a branch* → `main` / `/docs`.
3. Actions → „Napi frissítés” → *Run workflow* (kipróbáláshoz), onnantól naponta fut.

## A „hely a címen” működése (többforrású OSINT)

A NÉBIH a jogsértőt cégnévvel és címmel közli. Hogy a fogyasztó lássa, melyik hely az, több forrásból
következtetünk rá, és minden találat mellett ott a forrás jelzése:

| jelzés | forrás | költség |
|---|---|---|
| `osm` | OpenStreetMap: Nominatim + Overpass, az adott házszámú, névvel rendelkező pontok | ingyenes |
| `osm-név` | OpenStreetMap: a cégnév rövidített alakja a cím 150 m-es körzetében | ingyenes |
| `gmaps` | Google Térkép (Apify `compass~crawler-google-places`) | ~$0,005 / találat |
| `web` | Google webes keresés (Apify `apify~google-search-scraper`): cégnév + cím, valamint célzott keresés a tripadvisor / wolt / facebook / foodpanda oldalakon | ~$0,004 / keresés |

Az Apify-lépések csak a `--places-days` (alap: 180) napnál frissebb, még bizonytalan helyű tételekre futnak,
az eredmény gyorsítótárba kerül (`data/placescache.json`, `data/webcache.json`), így naponta csak az új tételek költenek.
Az első teljes futás ~$3, utána naponta jellemzően centekben mérhető.

**Apify-token:** helyben a `APIFY_TOKEN` környezeti változóból, vagy egy `.env` fájlból (`APIFY_TOKEN=...`, a `.gitignore` kizárja),
vagy az `APIFY_ENV_FILE` által mutatott fájlból olvassa. GitHub Actionsben: Settings → Secrets and variables → Actions →
*New repository secret* → `APIFY_TOKEN`. Token nélkül a futás hibátlanul lefut, csak az OSM-források dolgoznak.

Az eredmény **automatikus következtetés**, nem hivatalos azonosítás, tévedhet. A vezető tisztségviselők magánszemély-neveit nem tároljuk.

## A felület (fogyasztóknak)

Komoly, magázó hangú, emoji nélküli felület, amely kérdésre válaszol („Mit közölt a hatóság erről a helyről vagy termékről?”):

- **Egy keresőmező** étteremre, boltra, márkára, termékre, településre, utcára; a találatok fölött verdikt (hány találat, ebből hány súlyos; vagy „nincs találat, ami nem garancia”).
- **Térkép és grafikonok**: Magyarország-térkép az ellenőrzött helyszínekkel (kattintható pontok), heti idősor súlyosság szerint, problématípus-, tevékenység- és településsávok. A sávokra kattintva a lista szűrődik.
- **Súlyosság és magyarázat**: színes sáv és szöveges jelölés (Súlyos / Közepes / Enyhébb); minden kártyán a közlés oka, a jelentése és a teendő. A jogi személy helyett a **konkrét hely neve** a főcím, alatta a cég. Ha ugyanannak a cégnek több közlése is van, a kártya hivatkozik rájuk (cégnév egyezése alapján).
- **Személyre szabás** (csak a böngészőben, `localStorage`): település, allergiák (14 EU-allergén), „kamra”. Ha egy visszahívás érint valamit, az oldal tetején figyelmeztet; „Személyesen releváns” szűrő.
- **Közelemben**: böngészős helymeghatározással távolság szerinti lista (a pozíció nem hagyja el az eszközt).
- **Visszafogott játékosítás**: pontok és szintek (Kezdő → Mester), napi sorozat, jelvények; helyben tárolva, a profilban egy gombbal törölhető.
- **Megosztható közlések**: `#r-<id>` / `#v-<id>` mélylink, a megosztott kártya legfelül jelenik meg.

**Tudatos korlát:** a cégek vezetőinek (magánszemélyek) nevét nem gyűjtjük, és nem kötjük össze más vállalkozásokkal; ez adatvédelmi és jogi okokból nem része az oldalnak.

## Helyek képei, logói

Az „Ellenőrzött helyek” kártyáin alapból az üzlet nevének kezdőbetűje látszik. Kép vagy logó a `data/venue_images.json` fájlban adható meg, a fájlok a `docs/img/venues/` mappába kerülnek (csak olyan képet tegyen ide, amelynek felhasználására jogosult):

```json
{
  "fitzkey chimney cake": {"src": "img/venues/fitzkey.png", "credit": "Fitzkey"}
}
```

A kulcs a hely neve kisbetűvel, ékezetek és írásjelek nélkül (az azonosított hely neve, ennek hiányában a cégnév rövid alakja).
