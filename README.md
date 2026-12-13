# KépMűhely

Képfeltöltő szolgáltatás: JPEG, PNG és WebP fájlok fogadása, WebP származékok
(bélyegkép, előnézet, teljes méret) előállítása, tartós tárolás és letöltés.
Egy folyamat, SQLite adatbázissal és blobtárral; a feldolgozás háttérszálon fut.

## Követelmények

- Python 3.12+ a helyi futtatáshoz
- Docker és Docker Compose a konténeres futtatáshoz
- kind, Helm, OpenTofu és Ansible a Kubernetes/IaC utakhoz (opcionális)

## Gyors indítás

### Python

```bash
python -m pip install -r requirements.txt
python -m app.server          # http://127.0.0.1:8080, adatok: ./data
```

### Docker Compose

```bash
cp .env.example .env
docker compose up -d --build --wait
```

Opcionális Compose profilok:

| Profil | Tartalom | Elérés |
| --- | --- | --- |
| `--profile obs` | Prometheus + Grafana | http://127.0.0.1:9090, http://127.0.0.1:3000 |
| `--profile edge` | nginx TLS proxy (tanúsítvány: `bash scripts/generate-certs.sh`) | https://127.0.0.1:8443 |
| `--profile load` | k6 terhelési profil | – |

## API

| Metódus | Útvonal | Leírás | Válasz |
| --- | --- | --- | --- |
| `GET` | `/` | Webes felület | 200 HTML |
| `GET` | `/api/v1/meta` | Verzió, limitek, előbeállítások | 200 |
| `POST` | `/api/v1/jobs?filename=&preset=` | Kép feltöltése nyers testtel | 202 új, 200 deduplikált |
| `GET` | `/api/v1/jobs` | Lista (`state`, `limit`, `offset`) | 200 |
| `GET` | `/api/v1/jobs/{id}` | Feladat részletei | 200 |
| `POST` | `/api/v1/jobs/{id}/retry` | Sikertelen feladat újrapróbálása | 202 |
| `DELETE` | `/api/v1/jobs/{id}` | Feladat törlése | 204 |
| `GET` | `/api/v1/jobs/{id}/files/{variant}` | `original`/`thumb`/`preview`/`full` | 200 fájl |
| `GET` | `/api/v1/stats` | Darabszámok, tárhely | 200 |
| `GET` | `/healthz`, `/readyz` | Életjel, készenlét | 200 / 503 |
| `GET` | `/metrics` | Prometheus metrikák | 200 |

Hibaválasz: `{"error": "<kód>", "message": "<üzenet>", "detail": "…",
"request_id": "…"}`.

Példa:

```bash
curl -s -X POST --data-binary @load/fixtures/alap.png \
  -H 'Content-Type: image/png' \
  'http://127.0.0.1:8080/api/v1/jobs?filename=alap.png&preset=balanced'
```

## Konfiguráció

| Változó | Alapértelmezés | Jelentés |
| --- | --- | --- |
| `KEPMUHELY_DATA_DIR` | `./data` | SQLite és blobtár könyvtára |
| `HOST`, `PORT` | `127.0.0.1`, `8080` | kiszolgáló címe |
| `KEPMUHELY_MAX_UPLOAD_BYTES` | `8388608` | feltöltési limit |
| `KEPMUHELY_MAX_PIXELS` | `40000000` | pixel limit |
| `KEPMUHELY_MAX_STORAGE_BYTES` | `536870912` | tárolási kvóta |
| `KEPMUHELY_POLL_SECONDS` | `0.5` | sor-lekérdezés gyakorisága |
| `KEPMUHELY_PROCESSING_DELAY_MS` | `0` | késleltetés teszteléshez |
| `KEPMUHELY_LOG_LEVEL` | `info` | naplózási szint |
| `KEPMUHELY_VERSION`, `KEPMUHELY_REVISION` | `1.0.0`, `local` | build-azonosító |

Titkot a repository nem tartalmaz; a helyi beállítások a `.env` fájlba kerülnek
(`.env.example` minta alapján).

## Ellenőrzés

```bash
python -m unittest discover -s tests -t .   # 50 teszt
python -m ruff check .                      # statikus ellenőrzés
python scripts/e2e.py --start-server        # 16 lépéses E2E
python scripts/incident.py --mode local     # helyreállítási forgatókönyvek
bash scripts/smoke.sh                       # füstpróba futó stack ellen
```

További parancsok a `Makefile`-ban; a CI a `.github/workflows/ci.yml` fájlban van.
Mért ellenőrzések kimenete: [bizonyitek/README.md](bizonyitek/README.md).

## Telepítés

**Kubernetes (kind + Helm + OpenTofu):**

```bash
bash scripts/deploy-kind.sh
cd infra && tofu init && tofu apply
python scripts/e2e.py --base-url http://127.0.0.1:28080
bash scripts/rollback.sh staging
```

Takarítás: `cd infra && tofu destroy`, majd `kind delete cluster --name kepmuhely`.

**Ansible:** `ansible-lint ansible/` és
`ansible-playbook --syntax-check -i ansible/inventory.example.ini ansible/site.yml`.

A részletes telepítési, üzemeltetési és visszaállítási leírás:
[docs/uzemeltetes.md](docs/uzemeltetes.md).

## Dokumentáció

| Fájl | Tartalom |
| --- | --- |
| [docs/architektura.md](docs/architektura.md) | komponensek, adatmodell, döntések |
| [docs/folyamatok.md](docs/folyamatok.md) | felhasználói és helyreállítási folyamatok |
| [docs/uzemeltetes.md](docs/uzemeltetes.md) | telepítés, SLO, riasztások, runbook, biztonság |
| [docs/ai-naplo.md](docs/ai-naplo.md) | AI-használat: elfogadott/elutasított javaslatok |

## Licenc

MIT – lásd [LICENSE](LICENSE).
