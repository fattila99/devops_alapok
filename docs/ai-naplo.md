# AI-használat jegyzetei

A fejlesztés során AI-kódsegédet használtam ötletelésre, kódváz írására, tesztesetek
és dokumentáció szövegezésére. A döntéseket én hoztam, a beadott kódot átnéztem,
futtattam és értem. Minden állítás mellett futtatott ellenőrzés van; a kimenetek a
[bizonyitek/](../bizonyitek/README.md) mappában találhatók.

## Elfogadott javaslatok (ellenőrzéssel)

| Javaslat | Ellenőrzés | Eredmény |
| --- | --- | --- |
| Nyers testű feltöltés multipart helyett | E2E feltöltés/letöltés mindhárom környezetben | egyszerűbb API, 16/16 zöld |
| `prometheus-client` saját regiszter helyett | `/metrics` tartalom + Prometheus `up=1` | szabványos metrikák, 5 riasztás betöltve |
| Trivy egy eszközzel (scan + CycloneDX SBOM) | `trivy image` / `trivy fs` / SBOM | 0 HIGH/CRITICAL, 140 komponens |
| Helm chart egy Deploymentdel + PVC-vel | `helm lint`, `helm template`, kubeconform 9/9, kind telepítés | telepítés, rollback működik |
| A háttérfeldolgozás induláskori visszasorolása | SIGKILL-es forgatókönyv helyben és Dockerben | `attempts=2`, 3,05 s / 3,98 s |
| A feldolgozás háttérszálon, az API-val egy folyamatban | E2E válaszidők, k6 p95 44 ms | egyszerűbb üzemeltetés, nincs mért hátrány |

## Elutasított vagy módosított javaslatok

| Javaslat | Miért utasítottam el / módosítottam | Bizonyíték |
| --- | --- | --- |
| OpenTofu kezelje a kind klasztert is (`kind_cluster` provider) | Windows alatt a provider `docker info` hívása és a kubeconfig-feloldás nem volt stabil; a klaszter helyi teszt-eszköz | sikertelen `tofu apply`; utána klaszter bootstrap szkript, OpenTofu a namespace + Helm release |
| Konténeren belül `SIGKILL` a PID 1-nek | A kernel a névtér init folyamatát védi, a jel nem ölte meg a folyamatot | a konténer futott tovább; helyette `init: true` + az alkalmazás-gyermekfolyamat SIGKILL-je |
| Kubernetes `--force --grace-period=0` Pod-törlés mint összeomlás | A folyamat a SIGTERM után befejezte a feladatot, nem maradt `processing` állapot | `attempts=1`, 0 sikertelen feladat; a forgatókönyv szabályos újraindításra és adatvesztés-mentességre módosítva |
| Syft + Grype a Trivy mellett | Két eszköz ugyanarra; a Trivy SBOM-ot és scan-t is ad | egy eszköz, kevesebb konfiguráció |
| Kézzel írt OpenAPI-szerződés + szerződésteszt | 14 útvonalnál a karbantartási költség nagyobb, mint a haszon; az E2E és a HTTP-tesztek fedik | a szerződésfájl és a hozzá tartozó teszt törölve |
| `pip-audit` a CI-ban | A Trivy repository-vizsgálat ugyanazt a függőségi CVE-lefedettséget adja | `trivy fs --scanners vuln …` 0 találat |

## Menet közben talált és javított hibák

Ezeket a futtatott ellenőrzések mutatták meg; a javítás után a tesztek és az E2E
ismét zöldek lettek.

1. **413-as válasz versenyhelyzete.** A nagy testtel küldött kérésnél a kliens
   `ConnectionAbortedError`-t kapott, mert a szerver a test elolvasása előtt
   lezárta a kapcsolatot. Javítás: a szerver a limit feletti testet eldobja
   (legfeljebb 1 MiB-ig), és utána küldi a 413-at.
2. **Retry-teszt versenyhelyzete.** A `retry` válaszában a feladat állapota lehet
   `queued` vagy már `processing`; a teszt a valós szerződést ellenőrzi.
3. **Hamis pozitív titok-scan.** A Trivy a helyben generált TLS-kulcsokat
   (`proxy/certs/`) titoknak látta; a scan a generált, nem verziókövetett mappát
   kizárja, a repóban nincs titok. A `.trivyignore` kivétele a base image
   build-történetéből származó setuptools-hamis pozitív, indoklással.
4. **`HOST`/`KEPMUHELY_HOST` eltérés.** A konténer a `127.0.0.1`-re kötött,
   ezért kívülről nem válaszolt, miközben a konténeren belüli healthcheck zöld
   volt. A konfiguráció egységesen `HOST`/`PORT` nevet használ.
5. **Számok Helmben.** A Helm a YAML-számokat lebegőpontosan kezeli; a `quote`
   nélkül `8.388608e+06` került a ConfigMapba. Javítás: `int64`/`float64`
   konverzió a sablonokban, a ConfigMap-értékek idézőjelben.

## Emberi ellenőrzés

- **Küszöbértékek** (SLO, riasztás, terhelés): a mért értékekből kalibráltam
  (p95 44 ms, feldolgozás ~0,5 s).
- **Biztonsági döntések** (jogosultság, titokkezelés, TLS): emberi döntés, itt
  csak a minimálisan indokolt konfiguráció szerepel.
- **Verziószámok és image tagek**: minden használt tag létezését ellenőriztem
  (Docker Hub, GitHub release-ek); a bizonyítékok tényleges futtatásból
  származnak.
- **Bizonyíték nélküli állítások**: csak azt állítom, amit futtatás igazolt;
  az élő Argo CD, a valódi szerver Ansible és a felhő-IaC nem futott le.
