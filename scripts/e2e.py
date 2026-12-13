#!/usr/bin/env python3
"""Végponttól végpontig ellenőrzés a futó KépMűhely API ellen.

A szkript csak a nyilvános HTTP API-t használja, ezért ugyanaz fut a lokális
folyamat, a Compose stack és a Kubernetes Service ellen. Kilépési kód: 0 = minden
ellenőrzés zöld, 1 = legalább egy piros, 2 = a szkript nem tudott elindulni.

Használat:
    python scripts/e2e.py --start-server
    python scripts/e2e.py --base-url http://127.0.0.1:18080 --report bizonyitek/e2e.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.lib import (  # noqa: E402
    ROOT,
    WEBP_MAGIC,
    CheckFailed,
    LocalServer,
    json_request,
    make_image,
    now,
    request,
    wait_for_job,
)


class Runner:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.checks: list[dict[str, Any]] = []
        self.state: dict[str, Any] = {}

    def check(self, name: str, func: Any) -> None:
        started = time.perf_counter()
        try:
            detail = func()
            status = "pass"
        except (CheckFailed, AssertionError) as exc:
            detail = str(exc)
            status = "fail"
        except Exception as exc:  # a szkript egy hibás lépéstől ne álljon le
            detail = f"{type(exc).__name__}: {exc}"
            status = "fail"
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        self.checks.append({"name": name, "status": status, "detail": detail, "duration_ms": elapsed})
        suffix = f"  ({detail})" if detail and status == "fail" else ""
        print(f"{'PASS' if status == 'pass' else 'FAIL'}  {name}{suffix}")

    @property
    def failures(self) -> int:
        return sum(1 for check in self.checks if check["status"] != "pass")

    @staticmethod
    def require(condition: Any, message: str) -> None:
        if not condition:
            raise CheckFailed(message)


def run_checks(runner: Runner) -> None:
    def health() -> str:
        status, _headers, payload = json_request(runner.base_url, "GET", "/healthz")
        runner.require(status == 200 and payload.get("status") == "ok", f"healthz: HTTP {status}, {payload}")
        return ""

    def ready() -> str:
        status, _headers, payload = json_request(runner.base_url, "GET", "/readyz")
        runner.require(status == 200 and payload.get("status") == "ready", f"readyz: HTTP {status}, {payload}")
        return ""

    def meta() -> str:
        status, _headers, payload = json_request(runner.base_url, "GET", "/api/v1/meta")
        runner.require(status == 200, f"meta: HTTP {status}")
        runner.require("balanced" in payload["presets"], "hiányzik a balanced előbeállítás")
        runner.require(payload["limits"]["max_upload_bytes"] > 0, "hiányzó feltöltési limit")
        return f"{len(payload['presets'])} előbeállítás"

    def homepage() -> str:
        status, headers, raw = request(runner.base_url, "GET", "/")
        runner.require(status == 200 and "text/html" in headers.get("Content-Type", ""), f"főoldal: HTTP {status}")
        runner.require("KépMűhely" in raw.decode("utf-8", "replace"), "a főoldal nem a KépMűhely felület")
        return ""

    image = make_image()
    runner.state["image"] = image

    def upload_job() -> str:
        status, _headers, payload = json_request(
            runner.base_url, "POST", "/api/v1/jobs?filename=e2e.png&preset=balanced", image, {"Content-Type": "image/png"}
        )
        runner.require(status == 202, f"feltöltés: HTTP {status}, {payload}")
        runner.require(payload["state"] == "queued", f"várt queued, kapott {payload['state']}")
        runner.require(payload["id"] == payload["files"]["self"].rsplit("/", 1)[-1], "az id nem egyezik a self URL-lel")
        runner.state["job_id"] = payload["id"]
        return payload["id"]

    def processing() -> str:
        job = wait_for_job(runner.base_url, runner.state["job_id"], ("ready",))
        runner.require(len(job["variants"]) == 3, f"várt 3 származék, kapott {len(job['variants'])}")
        runner.state["job"] = job
        return f"{job['width']}×{job['height']}, származékok készen"

    def downloads() -> str:
        job = runner.state["job"]
        status, headers, raw = request(runner.base_url, "GET", job["files"]["original"])
        runner.require(status == 200 and raw == image, "az eredeti bájtjai nem egyeznek a feltöltöttel")
        runner.require("attachment" in headers.get("Content-Disposition", ""), "hiányzó Content-Disposition")
        for name in ("thumb", "preview", "full"):
            status, headers, raw = request(runner.base_url, "GET", job["files"][name])
            runner.require(status == 200, f"{name}: HTTP {status}")
            runner.require(raw.startswith(WEBP_MAGIC) and raw[8:12] == b"WEBP", f"{name}: nem WebP")
            runner.require(headers.get("Content-Type") == "image/webp", f"{name}: hibás tartalomtípus")
        return "4 fájl letölthető, a WebP-ek érvényesek"

    def dedupe() -> str:
        status, _headers, payload = json_request(
            runner.base_url, "POST", "/api/v1/jobs?filename=e2e.png&preset=balanced", image, {"Content-Type": "image/png"}
        )
        runner.require(status == 200 and payload.get("deduplicated") is True, f"várt deduplikált 200, kapott {status}")
        runner.require(payload["id"] == runner.state["job_id"], "a deduplikáció más feladatot adott")
        return "200 + ugyanaz az id"

    def rejected_unsupported() -> str:
        status, _headers, payload = json_request(
            runner.base_url, "POST", "/api/v1/jobs?filename=hiba.bin", b"ez nem kep", {"Content-Type": "application/octet-stream"}
        )
        runner.require(
            status == 415 and payload.get("error") == "unsupported_image", f"várt 415 unsupported_image, kapott {status} {payload}"
        )
        return "415 unsupported_image"

    def rejected_mismatch() -> str:
        status, _headers, payload = json_request(
            runner.base_url, "POST", "/api/v1/jobs?filename=e2e.png", image, {"Content-Type": "image/jpeg"}
        )
        runner.require(status == 415 and payload.get("error") == "content_type_mismatch", f"várt 415 content_type_mismatch, kapott {status}")
        return "415 content_type_mismatch"

    def rejected_empty() -> str:
        status, _headers, payload = json_request(runner.base_url, "POST", "/api/v1/jobs?filename=ures.png", b"", {"Content-Type": "image/png"})
        runner.require(status == 400 and payload.get("error") == "empty_upload", f"várt 400 empty_upload, kapott {status}")
        return "400 empty_upload"

    def after_errors() -> str:
        status, _headers, payload = json_request(
            runner.base_url, "POST", "/api/v1/jobs?filename=ujra.png", make_image(120, 90), {"Content-Type": "image/png"}
        )
        runner.require(status in (200, 202), f"a hibák után a feltöltés nem működik: HTTP {status}")
        wait_for_job(runner.base_url, payload["id"], ("ready",))
        return "a rendszer a hibaágak után is működik"

    def not_found() -> str:
        status, _headers, payload = json_request(runner.base_url, "GET", f"/api/v1/jobs/{'0' * 32}")
        runner.require(status == 404 and payload.get("error") == "not_found", f"várt 404, kapott {status}")
        return ""

    def listing() -> str:
        status, _headers, payload = json_request(runner.base_url, "GET", "/api/v1/jobs?limit=10")
        runner.require(status == 200 and len(payload["jobs"]) >= 1, f"a lista üres vagy hibás: HTTP {status}")
        status, _headers, payload = json_request(runner.base_url, "GET", "/api/v1/jobs?state=ready")
        runner.require(status == 200 and len(payload["jobs"]) >= 1, "a ready szűrés üres")
        return "lista és állapotszűrés"

    def stats_and_metrics() -> str:
        status, _headers, payload = json_request(runner.base_url, "GET", "/api/v1/stats")
        runner.require(status == 200 and payload["total_jobs"] >= 1, f"stats: HTTP {status}")
        status, _headers, raw = request(runner.base_url, "GET", "/metrics")
        text = raw.decode("utf-8", "replace")
        runner.require(status == 200, f"metrics: HTTP {status}")
        for name in ("kepmuhely_http_requests_total", "kepmuhely_jobs", "kepmuhely_processing_seconds"):
            runner.require(name in text, f"hiányzó metrika: {name}")
        return f"{payload['total_jobs']} feladat, metrikák elérhetők"

    def delete() -> str:
        job_id = runner.state["job_id"]
        status, _headers, _payload = json_request(runner.base_url, "DELETE", f"/api/v1/jobs/{job_id}")
        runner.require(status == 204, f"törlés: HTTP {status}")
        status, _headers, _payload = json_request(runner.base_url, "GET", f"/api/v1/jobs/{job_id}")
        runner.require(status == 404, f"a törölt feladat még olvasható: HTTP {status}")
        return "204, majd 404"

    steps = [
        ("életjel: /healthz", health),
        ("készenlét: /readyz", ready),
        ("meta és limitek", meta),
        ("webes felület", homepage),
        ("kép feltöltése (202)", upload_job),
        ("feldolgozás ready állapotig", processing),
        ("származékok és eredeti letöltése", downloads),
        ("deduplikáció (200)", dedupe),
        ("elutasítás: nem kép (415)", rejected_unsupported),
        ("elutasítás: típuseltérés (415)", rejected_mismatch),
        ("elutasítás: üres feltöltés (400)", rejected_empty),
        ("hibaágak után újra működik", after_errors),
        ("ismeretlen feladat (404)", not_found),
        ("lista és állapotszűrés", listing),
        ("statisztika és metrikák", stats_and_metrics),
        ("törlés (204 → 404)", delete),
    ]
    for name, func in steps:
        runner.check(name, func)


def main() -> int:
    parser = argparse.ArgumentParser(description="KépMűhely végponttól végpontig ellenőrzés")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--start-server", action="store_true", help="lokális API indítása ideiglenes adatkönyvtárral")
    parser.add_argument("--report", default="", help="JSON jelentés útvonala")
    args = parser.parse_args()

    started = time.perf_counter()
    server = LocalServer().start() if args.start_server else None
    runner = Runner(server.base_url if server else args.base_url)
    try:
        print(f"E2E ellenőrzés: {runner.base_url}")
        run_checks(runner)
    finally:
        if server is not None:
            server.cleanup()
    elapsed = round(time.perf_counter() - started, 2)
    passed = len(runner.checks) - runner.failures
    report = {
        "generated_at": now(),
        "base_url": runner.base_url,
        "duration_seconds": elapsed,
        "summary": {"passed": passed, "failed": runner.failures, "total": len(runner.checks)},
        "checks": runner.checks,
    }
    if args.report:
        target = (ROOT / args.report).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Jelentés: {target}")
    print(f"Eredmény: {passed}/{len(runner.checks)} ellenőrzés zöld, {runner.failures} piros ({elapsed} s)")
    return 0 if runner.failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
