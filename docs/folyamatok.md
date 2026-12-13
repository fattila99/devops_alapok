# Felhasználói folyamatok

Négy dokumentált folyamat: kettő normál, egy hibaág és egy helyreállítási út.
Mindegyik végigvihető a webes felületen és az API-n is. A kimenetek tényleges
futtatásból származnak; a gépi bizonyíték a [bizonyitek/](../bizonyitek/README.md)
mappában van.

Előkészítés (bármelyik folyamathoz):

```bash
export BASE_URL=http://127.0.0.1:8080     # PowerShell: $env:BASE_URL = "http://127.0.0.1:8080"
```

---

## F1 – Feltöltés, feldolgozás, letöltés (boldog út)

**Cél:** egy képet feltölteni, megvárni a feldolgozást, és letölteni a
származékokat.

1. Nyisd meg a `http://127.0.0.1:8080` címet, válassz egy JPEG/PNG/WebP képet,
   majd a „Kiegyensúlyozott” előbeállítást. A kártya „Várakozik”, majd
   „Feldolgozás”, végül „Kész” állapotba kerül.
2. A kész kártyán négy letöltési link van: bélyegkép, előnézet, teljes WebP és
   az eredeti.

Ugyanez API-val:

```bash
curl -s -X POST --data-binary @load/fixtures/alap.png \
  -H 'Content-Type: image/png' \
  "$BASE_URL/api/v1/jobs?filename=alap.png&preset=balanced" -o job.json
python -m json.tool job.json          # 202 Created, state: queued, Location

JOB=$(python -c "import json;print(json.load(open('job.json'))['id'])")
curl -s "$BASE_URL/api/v1/jobs/$JOB" | python -m json.tool   # state: ready
curl -s -o thumb.webp   "$BASE_URL/api/v1/jobs/$JOB/files/thumb"
curl -s -o preview.webp "$BASE_URL/api/v1/jobs/$JOB/files/preview"
curl -s -o full.webp    "$BASE_URL/api/v1/jobs/$JOB/files/full"
curl -s -o eredeti.png  "$BASE_URL/api/v1/jobs/$JOB/files/original"
```

**Várt eredmény:** 202, majd `ready`; három WebP (RIFF/WEBP fejléc), az eredeti
bájtazonos a feltöltöttel; a felület négy letöltési linket mutat.

**Mért értékek:**

| Környezet | Teljes E2E (16 ellenőrzés) | Feldolgozás |
| --- | --- | --- |
| helyi folyamat | 1,6 s | 640×480 PNG → három WebP, ~0,5 s |
| Compose stack | 0,89 s | ugyanaz konténerben |
| Kubernetes (staging, 1,5 s szándékos késleltetéssel) | 4,33 s | késleltetés + kódolás |

---

## F2 – Elutasított feltöltés és javítás (hibaág)

**Cél:** a felhasználó rossz fájlt tölt fel, értelmezhető hibát kap, és a
következő próbálkozás sikerül.

| Bemenet | Válasz | Gépi kód | Hol keletkezik |
| --- | --- | --- | --- |
| szövegfájl / GIF | 415 | `unsupported_image` | `processing.inspect` |
| csonka PNG | 415 | `corrupt_image` | `processing.inspect` |
| PNG bájtok `image/jpeg` fejléccel | 415 | `content_type_mismatch` | `create_job` |
| 9 MiB fájl (8 MiB limit) | 413 | `upload_too_large` | `_read_body` |
| 1200×1200 kép 1 MP limittel | 400 | `image_too_large` | `create_job` |
| `preset=nagy` | 400 | `unknown_preset` | `domain.preset` |
| üres test | 400 | `empty_upload` | `create_job` |
| betelt kvóta | 507 | `storage_full` | `create_job` |

```bash
# 1. nem kép
curl -s -X POST --data-binary 'ez nem kep' -H 'Content-Type: image/png' \
  "$BASE_URL/api/v1/jobs?filename=hiba.bin"
# {"error":"unsupported_image", ...}

# 2. javított feltöltés
curl -s -X POST --data-binary @load/fixtures/alap.png -H 'Content-Type: image/png' \
  "$BASE_URL/api/v1/jobs?filename=alap.png"
```

**Várt eredmény:** a kérés 4xx, a rendszer állapota nem változik, a hiba `reason`
kódja a válaszban és a `kepmuhely_uploads_total{result="rejected"}` metrikában is
megjelenik. Az E2E a hibaágak után egy új feltöltéssel igazolja, hogy a rendszer
tovább működik.

**Mért eredmény:** a 16 E2E ellenőrzésből 3 hibaág (415, 415, 400) és 1
„hibaágak után újra működik” ellenőrzés zöld mindhárom környezetben.

---

## F3 – Összeomlás és helyreállítás

**Cél:** a feldolgozás közben SIGKILL-t kapó folyamat után a felhasználó
észrevétlenül (a feldolgozás újraindulásával) megkapja a kész képet.

```bash
python scripts/incident.py --mode local --report bizonyitek/incident-report.json
```

A szkript lépései:

1. API indul `KEPMUHELY_PROCESSING_DELAY_MS=2500` beállítással (a feldolgozás
   láthatóan lassú, hogy a megszakítás mérhető legyen).
2. Feltöltés 202-vel; a háttérszál `processing` állapotba veszi (`attempts=1`).
3. A folyamat SIGKILL-t kap – nincs takarítás, a feladat `processing` marad.
4. Új folyamat indul: induláskor a `requeue_processing` visszasorolja a feladatot.
5. A háttérszál újra felveszi (`attempts=2`) és befejezi.

**Mért eredmény:** 3,05 s a SIGKILL és a `ready` között; `attempts=2`.

**Konténerben ugyanez** a folyamat összeomlásával (a `tini` init alatt futó
Python-folyamat SIGKILL-je; a Docker restart policy indítja újra):

```bash
KEPMUHELY_PROCESSING_DELAY_MS=2500 docker compose up -d --wait
python scripts/incident.py --mode docker --report bizonyitek/docker-incident.json
```

**Mért eredmény:** 3,98 s, `attempts=2`, a konténer `restart policy` újraindította.

**Kubernetes alatt** a Pod-újraindítás szabályos leállítással történt (a
folyamat SIGTERM-et kap, a levelező szál a türelmi időben befejezi a feladatot):

```bash
python scripts/incident.py --mode k8s --base-url http://127.0.0.1:28080 \
  --namespace staging --report bizonyitek/kubernetes-incident.json
```

**Mért eredmény:** a feladat `ready` lett, 0 sikertelen feladat, a kiesés
21,2 s volt (egy replika, `ReadWriteOnce` kötet). A SIGKILL-ág
(visszasorolás + `attempts=2`) a helyi és a Docker-forgatókönyvben igazolt; a
Kubernetes itt a szabályos leállás adatvesztés-mentességét mutatja.

---

## F4 – Sikertelen feldolgozás és kézi újrapróbálás

**Cél:** egy feldolgozási hiba ne ragadjon el: a felhasználó lássa az okot, és
tudja újraindítani a munkát.

```bash
python scripts/incident.py --mode local   # második forgatókönyv
```

A szándékos hibamód (`KEPMUHELY_ALLOW_FAULTS=1`, `KEPMUHELY_FAULT=fail-once`)
az első feladat feldolgozásakor `injected_process_error` hibát ad; a feladat
`failed` lesz. Ezután:

```bash
curl -s -X POST "$BASE_URL/api/v1/jobs/<id>/retry"   # 202, queued
```

**Mért eredmény:** a `retry` után a feladat `ready`, `attempts=2`. A
hibamód `ALLOW_FAULTS=1` nélkül nem kapcsolható be (a konfiguráció validálja).

**Miért van hiba-injektálás?** Mert enélkül a hibaág csak elméletben létezne. A
kapcsoló éles környezetben nem aktiválható véletlenül, és a naplóban
`job_failed` esemény jelzi.

---

## Törlés, deduplikáció és idempotencia (kiegészítő ág)

- `DELETE /api/v1/jobs/{id}` → 204, majd ugyanarra az azonosítóra 404. A fájlok
  is törlődnek. Feldolgozás alatt 409 (`job_processing`).
- Ugyanaz a fájl kétszer: 202, majd 200 `deduplicated: true`, ugyanazzal az
  azonosítóval. A `sha256` és az előbeállítás együtt számít.
- A törölt feladat fájljának letöltése 404, nem marad „szellem” hivatkozás.
- A `GET /api/v1/jobs/{id}/files/{variant}` `ETag`-et ad; `If-None-Match`
  egyezésre 304-et.
