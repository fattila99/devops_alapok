# Bizonyítékok

Ez a mappa a futtatott ellenőrzések gépi kimenetét tartalmazza. Minden fájl
mellett ott van az előállító parancs és az az állítás, amelyet igazol. A
környezet: Windows 11, Python 3.12.14, Docker Desktop 29.9.3, kind v0.33.0,
Helm v4.3.2, OpenTofu v1.13.9, Trivy 0.76.2; az Ansible-ellenőrzés Linux
konténerben futott (ansible-core 2.21, ansible-lint 26.11).

| Fájl | Előállító parancs | Mit igazol |
| --- | --- | --- |
| [tests.txt](tests.txt) | `python -m unittest discover -s tests -t . -v` | 50 teszt zöld |
| [lint.txt](lint.txt) | `python -m ruff check .` | statikus ellenőrzés tiszta |
| [local-e2e.json](local-e2e.json) | `python scripts/e2e.py --start-server --report …` | 16/16 E2E helyi folyamat ellen |
| [incident-report.json](incident-report.json) | `python scripts/incident.py --mode local --report …` | SIGKILL → visszasorolás (3,05 s, 2 kísérlet) + kézi retry |
| [docker-e2e.json](docker-e2e.json) | `python scripts/e2e.py --base-url http://127.0.0.1:8080 …` | 16/16 E2E a Compose stack ellen |
| [docker-incident.json](docker-incident.json) | `python scripts/incident.py --mode docker --report …` | konténer-folyamat SIGKILL → restart policy → 2 kísérlet |
| [docker-stack.txt](docker-stack.txt) | `docker compose ps` | a stack szolgáltatásai egészségesek |
| [docker-security.txt](docker-security.txt) | `docker inspect kepmuhely-api-1 …` | nem root, read-only, cap_drop, no-new-privileges |
| [compose-config.txt](compose-config.txt) | `docker compose config --quiet` + `--services` | a Compose fájl érvényes |
| [prometheus-target.json](prometheus-target.json) | `curl …/api/v1/query?query=up{job="kepmuhely-api"}` | a scrape-cél `up=1` |
| [k6-summary.txt](k6-summary.txt) | `docker compose --profile load run --rm k6` | 144/144 ellenőrzés, p95 44 ms, 0% hiba |
| [trivy-image.txt](trivy-image.txt) | `trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 kepmuhely:local` | 0 HIGH/CRITICAL sebezhetőség |
| [trivy-fs.txt](trivy-fs.txt) | `trivy fs --scanners vuln,secret,misconfig …` | 0 találat a repository fán |
| [sbom-summary.json](sbom-summary.json) | `trivy image --format cyclonedx --output …` | CycloneDX 1.7 SBOM, 140 komponens |
| [kubeconform.txt](kubeconform.txt) | `kubeconform -strict -summary …` | 9 renderelt Kubernetes objektum érvényes |
| [helm-lint.txt](helm-lint.txt) | `helm lint deploy/helm/kepmuhely -f values-staging.yaml` | a chart lintje tiszta |
| [helm-rendered-staging.yaml](helm-rendered-staging.yaml) | `helm template … -f values-staging.yaml` | staging renderelés (ConfigMap, PVC, Service, Deployment) |
| [helm-rendered-production-like.yaml](helm-rendered-production-like.yaml) | `helm template … -f values-production-like.yaml` | production-like renderelés (Ingress is) |
| [tofu.txt](tofu.txt) | `tofu fmt -check`, `tofu init`, `tofu validate` | az OpenTofu modul érvényes |
| [kubernetes-tofu-outputs.json](kubernetes-tofu-outputs.json) | `tofu output -json` | a telepítés kimenetei (release `deployed`) |
| [kubernetes-tofu-state.txt](kubernetes-tofu-state.txt) | `tofu state list` | a kezelt erőforrások (namespace + Helm release) |
| [kubernetes-e2e.json](kubernetes-e2e.json) | e2e a NodePorton (`http://127.0.0.1:28080`) | 16/16 E2E Kubernetes alatt |
| [kubernetes-helm-history.txt](kubernetes-helm-history.txt) | `helm history kepmuhely -n staging` | install → upgrade → rollback revíziók |
| [kubernetes-rollback.json](kubernetes-rollback.json) | verzióváltás + `helm rollback` + füstpróba | 8 388 608 → 1 048 576 → 8 388 608, smoke 6/6 |
| [kubernetes-incident.json](kubernetes-incident.json) | `python scripts/incident.py --mode k8s …` | Pod-újraindítás feldolgozás közben, 0 sikertelen feladat |
| [kubernetes-resources.txt](kubernetes-resources.txt) | `kubectl get all,pvc -o wide` | Pod fut, PVC Bound |
| [kubernetes-image.txt](kubernetes-image.txt) | `kubectl get pod -o jsonpath=…image` | a klaszterben a `kepmuhely:local` image fut |
| [kubernetes-helm-list.txt](kubernetes-helm-list.txt) | `helm list -n staging` | a release a várt állapotban |
| [ansible-lint.txt](ansible-lint.txt) | `docker run … sh scripts/check-ansible.sh` | ansible-lint 0 failure/0 warning (production profil) + syntax-check |

## Hogyan álltak elő a fájlok

Az ellenőrzések a projekt gyökeréből futottak, a `Makefile` céljai ugyanezeket a
parancsokat használják. A shell-szkriptek Windows alatt Git Bash-ben futottak; a
bizonyítékok időpontja 2026-12-13.
