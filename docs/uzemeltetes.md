# Üzemeltetés

Ez a dokumentum a telepítést, a mérési szerződést, a riasztásokat és a
helyreállítási lépéseket írja le. A bizonyítékok a
[bizonyitek/](../bizonyitek/README.md) mappában vannak.

## Telepítési utak

| Út | Parancs | Mit bizonyít |
| --- | --- | --- |
| helyi folyamat | `python -m app.server` | a kód működik Docker nélkül is |
| Compose | `docker compose up -d --build --wait` | reprodukálható, egygépes stack |
| Compose + megfigyelés | `docker compose --profile obs up -d --wait` | scrape, riasztás, dashboard |
| Compose + TLS | `bash scripts/generate-certs.sh && docker compose --profile edge up -d --build --wait` | 308 → 200, TLS 1.3, `/metrics` tiltva |
| kind + Helm + OpenTofu | `bash scripts/deploy-kind.sh && cd infra && tofu init && tofu apply` | deklaratív Kubernetes telepítés |
| GitOps | `deploy/argocd/applications.yaml` | kívánt állapot a Gitben (staging auto-sync, production-like kézi) |
| Ansible | `ansible-lint ansible/` + `ansible-playbook --syntax-check …` | idempotens hoszt-konfiguráció |

**Környezetek elkülönítése:**

- `values-staging.yaml`: NodePort 30080, 1,5 s feldolgozási késleltetés,
  1 GiB PVC.
- `values-production-like.yaml`: szigorúbb limitek (4 MiB feltöltés, 24 MP),
  Ingress engedélyezve, késleltetés nélkül.
- A staging automatikusan szinkronizál a `main` ágról (Argo CD), a
  production-like kézi syncPolicy-t kap.

## Mérési szerződés (SLI/SLO)

A `/metrics` a `prometheus-client` szabványos formátumában ad adatot; a
Prometheus 5 másodpercenként scrape-el, a Grafana dashboard és a riasztások
deklaratívan, fájlból töltődnek be.

| SLI | Metrika | SLO (cél) | Miért ezt |
| --- | --- | --- | --- |
| Rendelkezésre állás | `up{job="kepmuhely-api"}` | 99% / 30 nap | a scrape sikeressége a legegyszerűbb életjel |
| Kiszolgálási hibaarány | `5xx / összes` arány | < 1% | a felhasználót a hibás válasz zavarja |
| Feltöltés késleltetése | `kepmuhely_http_request_seconds` p95 | < 500 ms | a feltöltés gyors; a feldolgozás aszinkron |
| Feldolgozás késleltetése | `kepmuhely_processing_seconds` p95 | < 5 s | 640×480 PNG három WebP-re ~0,5 s |
| Sor torlódása | `kepmuhely_jobs{state="queued"}` | < 20 feladat 2 percig | a feldolgozó szál lemaradását jelzi |
| Tárolási kvóta | `kepmuhely_storage_usage_ratio` | < 90% | betelt lemez = feltöltési hiba |

A mérés célja nem a 100%, hanem hogy a felhasználói út romlása **mérhető** és
**riasztásra** váltható legyen. A dashboard ehhez 8 panelt tartalmaz
(forgalom, hibaarány, p95, feldolgozási idő, állapotok, up, tárolt bájtok,
kvóta).

## Riasztások és runbook

A riasztások a [observability/alerts.yml](../observability/alerts.yml) fájlban
vannak (5 szabály). Mindegyikhez tartozik diagnózis és beavatkozás:

| Riasztás | Tünet | Első diagnózis | Beavatkozás | Ellenőrzés |
| --- | --- | --- | --- | --- |
| `KepmuhelyApiDown` | `up == 0` 30 s-ig | `docker compose ps`, `kubectl -n staging get pods`, `/healthz` | folyamat/Pod újraindítás, napló: `docker compose logs api` | `up == 1`, `/readyz` 200 |
| `KepmuhelyHighErrorRate` | 5xx > 5% 2 percig | `/metrics`, napló `http_request` `status>=500`, `job_crashed` | hiba okának javítása; ha kell, előző verzióra rollback | hibaarány < 1%, E2E |
| `KepmuhelyQueueBacklog` | `queued > 20` 2 percig | `kepmuhely_queue_oldest_seconds`, feldolgozási idő, CPU | feldolgozó szál lassulásának oka (nagy képek, memória); limit/erőforrás | sor ürül, p95 < 5 s |
| `KepmuhelyProcessingSlow` | feldolgozás p95 > 5 s | minta: nagy pixelméret, memóriaszűkösség, lassú lemez | limitek felülvizsgálata; példány erőforrás növelése | p95 < 5 s |
| `KepmuhelyStorageNearQuota` | kvóta > 90% | `/api/v1/stats` `storage_bytes` | régi feladatok törlése, kvóta növelése dokumentált döntéssel | `storage_usage_ratio` < 90% |

**Skálázás:** egy replika fut (SQLite + RWO kötet). Ha a terhelés nő, először
külső adatbázis és objektumtár kell (lásd
[architektúra: méretezés](architektura.md#méretezés-és-a-következő-lépés)).

## Verzióváltás és visszaállítás

```bash
# kiadás: image tag + chart
helm upgrade kepmuhely deploy/helm/kepmuhely -n staging \
  -f deploy/helm/kepmuhely/values-staging.yaml --wait

# visszaállítás az előző revízióra + füstpróba
bash scripts/rollback.sh staging
```

**Mért eredmény (staging, kind):** `maxUploadBytes` 8 388 608 → 1 048 576 a
verzióváltás után (`/api/v1/meta`), majd `helm rollback` után vissza
8 388 608; a füstpróba 6/6 zöld. Helm-történet: install → upgrade → rollback
(3 revízió). Bizonyíték: [bizonyitek/kubernetes-rollback.json](../bizonyitek/kubernetes-rollback.json).

A kiadás automatizált része a [.github/workflows/release.yml](../.github/workflows/release.yml):
tag pushra image-et publikál GHCR-be, CycloneDX SBOM-ot és checksumot készít,
keyless aláírást ad (cosign), GitHub Release-t hoz létre, és a
`values-staging.yaml` image tagjét commitolja – ezt a kívánt állapotot
szinkronizálja az Argo CD.

## Terhelési szerződés

A [load/k6.js](../load/k6.js) a teljes felhasználói utat méri: feltöltés →
feldolgozás kivárása → előnézet letöltése. Minden iteráció egyedi PNG-t tölt
fel (a forrás végére véletlen bájtok kerülnek), így a deduplikáció nem rövidíti
le a mérést.

```bash
docker compose --profile load run --rm k6
# vagy: K6_DURATION=10s K6_RATE=2 docker compose --profile load run --rm k6
```

**Küszöbök:** ellenőrzések aránya > 99%, HTTP p95 < 500 ms, elveszett iteráció
= 0. **Mért eredmény (20 s, 2 feltöltés/s):** 144/144 ellenőrzés zöld, 0%
hibás kérés, p95 44,3 ms, 0 elveszett iteráció. A feldolgozás a háttérben fut,
ezért a HTTP-válaszidő nem tartalmazza a WebP-kódolást – ezt a
`kepmuhely_processing_seconds` méri külön.

## Biztonsági ellátási lánc

- **Image:** nem root (`10001:10001`), read-only gyökér, `cap_drop: ALL`,
  `no-new-privileges`, a base image csomagjai buildkor frissítve.
- **Szkennelés:** Trivy image (HIGH/CRITICAL kapu) és repository-vizsgálat
  (sebezhetőség, titok, misconfig). Mért eredmény: **0 HIGH/CRITICAL**,
  a base image build-történetéből származó setuptools-hamis pozitív
  dokumentált kivétel a [.trivyignore](../.trivyignore) fájlban.
- **SBOM:** CycloneDX 1.7, 140 komponens (Trivy), a CI artifactként és a
  release-hez csatolva.
- **Titkok:** a repository nem tartalmaz titkot; a helyi beállítások a `.env`
  fájlba kerülnek. A Trivy titok-scan a fán 0 találatot ad.
- **Aláírás:** a release workflow cosign keyless aláírást készít (GitHub OIDC);
  ez csak CI-ban, publikált image mellett értelmezhető.

## Incidens és postmortem

A blameless postmortem szerkezete: hatás → idővonal → kiváltó esemény /
hozzájáruló tényezők / hiányzó védelem → mi működött jól → kontrollok
(felelős, határidő, elfogadási bizonyíték) → maradó bizonytalanság.

**Lejátszott példa (2026-12-13, helyi kind klaszter):**

| Mező | Tartalom |
| --- | --- |
| Hatás | Egy felhasználói feltöltés feldolgozása a Pod-újraindítás alatt; a szolgáltatás 21,2 s-ig nem válaszolt (egy replika) |
| Kiváltó esemény | `kubectl delete pod` feldolgozás közben (szabályos SIGTERM, 30 s grace) |
| Mi történt | A feldolgozó szál a türelmi időben befejezte a feladatot; az új Pod a PVC-n ugyanazt az adatbázist látta; a feladat `ready`, 0 sikertelen feladat |
| Mi működött jól | nincs adatvesztés, a `processing` állapot nem ragadt be, a napló `job_completed` eseménye igazolja |
| Hiányzó védelem | egy replika miatt kiesés; több replika külső adatbázist és objektumtárat igényel |
| Kontroll | a kiesés mérése és dokumentálása; a több-replikás út az architektúra-dokumentumban tervezett |
| Maradó bizonytalanság | a hálózati kiesés hossza a klaszter terhelésétől is függ; nem mértük több node-on |

A **SIGKILL-ág** (nincs türelmi idő, a feladat `processing` marad) a helyi és a
Docker-forgatókönyvben igazolt: újraindítás után visszasorolás és
újrafeldolgozás történt (`attempts=2`).
