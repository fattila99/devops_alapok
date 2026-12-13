# Architektúra

## Kiindulás: mekkora rendszerre tervezünk?

Egy fő, egy gép, egy lemez. Ez a méret határozza meg a döntéseket: nem érdemes
külön adatbázis-szervert, üzenetsort és objektumtárat üzemeltetni egy olyan
szolgáltatáshoz, amelynek csúcsterhelése néhány feltöltés másodpercenként. A
rendszer ennek megfelelően **egy SQLite-fájlra és egy blobkönyvtárra** épül,
**egy folyamattal**. Ahol nagyobb méretnél más lenne a választás, ezt a
dokumentum jelzi.

## Komponensek

| Komponens | Felelősség | Nem felelős érte |
| --- | --- | --- |
| `api` (HTTP, 8080) | kérésfogadás, validálás, sha256, sor írása, letöltés, felület, metrikák | – |
| háttérszál (`kepmuhely-worker`) | sor-feldolgozás, WebP kódolás, származékok írása | felhasználói forgalom kiszolgálása |
| SQLite (`/data/kepmuhely.sqlite3`) | feladatok, állapotok, származék-metaadatok | fájltartalom tárolása |
| blobtár (`/data/blobs/<job>/`) | eredeti fájl + három WebP származék | metaadatok |
| nginx (edge, 8443) | TLS, HSTS, `/metrics` tiltása kívülről | alkalmazáslogika |
| Prometheus + Grafana | scrape, riasztás, dashboard, SLO | alkalmazásállapot módosítása |
| Helm + Argo CD | kívánt állapot deklarálása, szinkronizálás | image építése |

## Adatmodell

```sql
CREATE TABLE jobs (
    id            TEXT PRIMARY KEY,
    state         TEXT NOT NULL,      -- queued | processing | ready | failed
    preset        TEXT NOT NULL,      -- balanced | tiny
    filename      TEXT NOT NULL,      -- emberi név (letöltésnél)
    content_type  TEXT NOT NULL,      -- felismert MIME
    size          INTEGER NOT NULL,   -- forrás bájtok
    sha256        TEXT NOT NULL,      -- deduplikációhoz
    width, height INTEGER,
    original_file TEXT NOT NULL,      -- blobs/<id>/original.png
    variants      TEXT NOT NULL,      -- JSON: származékok metaadatai
    variants_bytes INTEGER NOT NULL,
    reason, error TEXT,               -- hiba gépi kódja + üzenet
    attempts      INTEGER NOT NULL,   -- hány feldolgozás indult
    created_at, updated_at, started_at, finished_at TEXT
);
CREATE UNIQUE INDEX ux_jobs_dedupe ON jobs(sha256, preset) WHERE state <> 'failed';
```

- **`state`** a teljes állapotgép: `queued → processing → ready | failed`. A
  `failed` állapotból a `retry` visszatesz `queued`-be.
- **`variants` JSON**: egy feladatnak legfeljebb három származéka van, és
  mindig együtt olvassuk őket; külön tábla nem éri meg.
- **`sha256` + `preset` részleges egyedi index**: ez adja a deduplikációt
  adatbázis-szinten, versenyhelyzet-biztosan. A `failed` feladat nem blokkolja
  ugyanazon fájl újrafeltöltését.
- **`attempts`**: a feldolgozási kísérletek száma; a helyreállítási bizonyíték
  mutatja, hogy egy megszakadt feldolgozás után 2-re nő.

### Állapotgép

```text
          ┌─────────┐   claim    ┌────────────┐   siker   ┌───────┐
  upload  │ queued  │───────────►│ processing │──────────►│ ready │
 ────────►└─────────┘            └─────┬──────┘           └───┬───┘
             ▲                          │ hiba                 │ retry
             │  retry (kézi)            ▼                      │
             │                    ┌────────┐                   │
             └────────────────────│ failed │◄──────────────────┘
                                  └────────┘
     Újraindítás: processing ──► queued  (a félbeszakadt feladat újra feldolgozható)
```

## Kérés életciklus

```text
kliens                api                          SQLite         háttérszál
  │  POST nyers test   │                              │               │
  ├───────────────────►│ Content-Length ellenőrzés    │               │
  │                    │ kép fejléc + verify          │               │
  │                    │ limitek + kvóta + sha256     │               │
  │                    ├─ INSERT ────────────────────►│               │
  │                    ├─ blob írás (atomic)         │               │
  │  202 + Location    │                              │               │
  │◄───────────────────┤                              │  claim        │
  │                    │                              │◄──────────────┤
  │                    │                              │  processing   │
  │                    │                              │  WebP kódolás │
  │                    │                              │◄──────────────┤
  │  GET állapot       │                              │  ready        │
  ├───────────────────►├─ SELECT ────────────────────►│               │
  │  GET fájl          │                              │               │
  ├───────────────────►├─ blob olvasás ──────────────►│               │
```

A feltöltés **nem** dolgozza fel a képet: csak a fejlécet és a dekódolhatóságot
ellenőrzi, a teljes dekódolás a háttérszálon történik. A feltöltési végpont így
gyors marad, és egy nagy kép memóriahasználata nem az API kiszolgáló szálát
terheli.

## Döntési jegyzék

| Döntés | Indoklás | Alternatíva, amit elvetettünk |
| --- | --- | --- |
| SQLite + blobkönyvtár | egy gép, egy lemez, néhány feltöltés/s; nincs hálózati hiba, nincs külön szerver | PostgreSQL + S3: ezen a méreten üzemeltetési overhead |
| Egy folyamat + háttérszál | kisebb felület, egy Deployment/Compose service, egyszerűbb helyreállítás | külön worker folyamat: több mozgó alkatrész, nincs mért előnye ennél a terhelésnél |
| Nyers test feltöltés (`--data-binary`) | nincs multipart-parser; a HTTP-szerződés a lehető legegyszerűbb | multipart: bonyolultabb parser, ugyanazt tudja |
| `http.server` + saját route-tábla | 14 útvonal, egy multipart nélküli feltöltés; a teljes kérésfeldolgozás látható | FastAPI/Flask: újabb futásidejű függőség és verzió |
| `prometheus-client` | szabványos metrikaformátum, kevés saját kód | saját regiszter: több kód, ugyanaz az eredmény |
| Trivy (scan + SBOM) | egy eszköz a sebezhetőségre, titokra, misconfigra és SBOM-ra | Syft + Grype: két eszköz, ugyanaz a lefedettség |
| Helm + Argo CD | deklaratív kiadás, két környezet, rollback | kézi `kubectl apply`: nincs verziótörténet és rollback |
| OpenTofu (namespace + Helm release) | a klaszter utáni kívánt állapot kódban; `plan`/`apply`/`destroy` | teljes klaszter-provisionálás felhőben: nincs felhő a kurzuson |
| Ansible (Docker + Compose stack) | idempotens hoszt-konfiguráció | kézi szervertelepítés: nem reprodukálható |

## Konkurencia és tartósság

| Kérdés | Megoldás | Miért ez |
| --- | --- | --- |
| Ki írhat az adatbázisba? | WAL mód, rövid tranzakciók | egy szerverre elég |
| Ki kapja a feladatot? | `BEGIN IMMEDIATE` + `SELECT … LIMIT 1` + `UPDATE … WHERE state='queued'` | a tranzakció zárja a versenyhelyzetet |
| Mi történik összeomláskor? | induláskor `processing → queued` visszasorolás | nincs külön watchdog, a helyreállítás a termékben van |
| Mi történik az API halála közben? | a blob írás atomikus (`tmp` + `os.replace`), a sor külön tranzakció | nincs félkész fájl |
| Ismételt feltöltés? | `(sha256, preset)` részleges egyedi index | 200 és a meglévő feladat; nem duplikál |
| Ugyanaz a feladat kétszer? | a `complete_job`/`fail_job` csak `processing` állapotból frissít | egy lejárt feldolgozás nem írhat felül új eredményt |

## Hibamódok

| Hiba | Mit lát a felhasználó | Mi történik a háttérben |
| --- | --- | --- |
| Nem kép / sérült fájl | 415 `unsupported_image` / `corrupt_image` | a feltöltés el sem jut a sorba |
| Túl nagy fájl | 413 `upload_too_large` | a testet eldobjuk, a kapcsolat zárul |
| Túl nagy pixelméret | 400 `image_too_large` | a fejléc alapján dönt, dekódolás nélkül |
| Betelt kvóta | 507 `storage_full` | a sor nem nő tovább; a törlés szabadít fel helyet |
| Folyamat összeomlik | `processing`, majd `ready` | induláskor visszasorolás, újrafeldolgozás |
| Feldolgozás hibája | `failed` + `reason` a felületen | kézi `retry` |
| Adatbázis elérhetetlen | `readyz` 503, Kubernetes kiveszi a podot | a folyamat él, de nem kap forgalmat |
| Törölt feladat feldolgozás közben | – | törlés 409; előbb be kell fejeződnie |

## Méretezés és a következő lépés

A jelenlegi méret egy szerver. Ha a terhelés nő, a sorrend:

1. **Több API-példány** – a PVC `ReadWriteOnce` miatt csak egy node-on; ezért a
   chart egy replikát használ.
2. **Külső adatbázis** (PostgreSQL) – az írás már nem egyetlen folyamathoz kötött.
3. **Objektumtár** (S3-kompatibilis) – a blobok kikerülnek a PVC-ről.
4. **Üzenetsor** – csak akkor, ha a sor már nem fér el az adatbázisban.

Ezek a lépések mindaddig nem indokoltak, amíg egy gép és egy lemez elég.

## Biztonsági határok

```text
internet ──► nginx (TLS, HSTS, /metrics tiltva) ──► api (nem root, read-only)
                                                        │
                                            volume /data (uid 10001)
```

- Az image nem root (`10001:10001`), a gyökérfájlrendszer read-only, a
  képességek eldobva (`cap_drop: ALL`), `no-new-privileges`.
- A Kubernetes Deployment ugyanezt a `securityContext`-et használja, tmpfs
  `/tmp`-vel és letiltott service account tokennel.
- A `/metrics` az edge proxyn **nem** érhető el kívülről; a scrape a belső
  hálózaton történik.
- A rendszer egyfelhasználós; felhasználói hitelesítést a feladatkiírás nem ír
  elő, ezért a hálózati határ védi.
