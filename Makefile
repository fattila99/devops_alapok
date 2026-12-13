# KépMűhely – gyakori fejlesztői és üzemeltetési parancsok.
# A célok a repository gyökeréből futnak; Windows alatt Git Bash/WSL ajánlott.
PY ?= python
BASE_URL ?= http://127.0.0.1:8080
IMAGE ?= kepmuhely:local

.PHONY: help install run test lint e2e incident up obs edge down logs smoke load helm-lint helm-template tofu ansible security verify clean

help:
	@echo "install   – fejlesztői függőségek telepítése"
	@echo "run       – API indítása helyben (alapértelmezés: 127.0.0.1:8080)"
	@echo "test      – unittest készlet"
	@echo "lint      – ruff statikus ellenőrzés"
	@echo "e2e       – 16 lépéses végponttól végpontig ellenőrzés, bizonyítékkal"
	@echo "incident  – összeomlás/újraindítás és kézi retry bizonyítéka"
	@echo "up/obs/edge/down/logs – Compose stack, megfigyelhetőség, TLS proxy"
	@echo "smoke     – füstpróba a futó stack ellen"
	@echo "load      – k6 terhelési profil"
	@echo "helm-*    – Helm lint és render"
	@echo "tofu      – OpenTofu fmt/init/validate"
	@echo "ansible   – ansible-lint és syntax-check"
	@echo "security  – Trivy repository- és image-vizsgálat"
	@echo "verify    – a helyi ellenőrzések együtt (test, lint, e2e, incident)"
	@echo "clean     – a stack és a kötetek törlése (destruktív!)"

install:
	$(PY) -m pip install -r requirements-dev.txt

run:
	$(PY) -m app.server

test:
	$(PY) -m unittest discover -s tests -t . -v

lint:
	$(PY) -m ruff check .

e2e:
	$(PY) scripts/e2e.py --start-server --report bizonyitek/local-e2e.json

incident:
	$(PY) scripts/incident.py --mode local --report bizonyitek/incident-report.json

up:
	docker compose up -d --build --wait

obs:
	docker compose --profile obs up -d --wait

edge:
	bash scripts/generate-certs.sh
	docker compose --profile edge up -d --build --wait

down:
	docker compose --profile obs --profile edge --profile load down

logs:
	docker compose logs -f --tail=100

smoke:
	bash scripts/smoke.sh

load:
	docker compose --profile load run --rm k6

helm-lint:
	helm lint deploy/helm/kepmuhely -f deploy/helm/kepmuhely/values-staging.yaml

helm-template:
	helm template kepmuhely deploy/helm/kepmuhely -f deploy/helm/kepmuhely/values-staging.yaml

tofu:
	cd infra && tofu fmt -check -recursive && tofu init -backend=false -input=false && tofu validate

ansible:
	ansible-lint ansible/
	ansible-playbook --syntax-check -i ansible/inventory.example.ini ansible/site.yml

security:
	trivy fs --scanners vuln,secret,misconfig --severity HIGH,CRITICAL --exit-code 1 .
	trivy image --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 $(IMAGE)

verify: test lint e2e incident

clean:
	docker compose --profile obs --profile edge --profile load down -v
