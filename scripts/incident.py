#!/usr/bin/env python3
"""Helyreállítási forgatókönyvek futtatása és gépi bizonyíték készítése.

Három mód:
  local   – folyamat SIGKILL-lel, majd újraindítás (a félbeszakadt feladat visszasorolva)
  docker  – a Compose `api` konténer megölése; a restart policy indítja újra
  k8s     – a Kubernetes Pod törlése; a Deployment új Podot indít

A helyreállítás mechanizmusa a termékben van: induláskor a `processing` állapotú
feladatok visszakerülnek a `queued` sorba. A szkript ezt a felhasználói útvonalon
keresztül igazolja (a feladat végül `ready`).

Használat:
    python scripts/incident.py --mode local --report bizonyitek/incident-local.json
    python scripts/incident.py --mode docker --base-url http://127.0.0.1:8080
    python scripts/incident.py --mode k8s --base-url http://127.0.0.1:18080 --namespace staging
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.lib import (  # noqa: E402
    CheckFailed,
    LocalServer,
    ROOT,
    json_request,
    make_image,
    now,
    upload,
    wait_for_health,
    wait_for_job,
)


def job_state(base_url: str, job_id: str) -> dict[str, Any]:
    status, _headers, payload = json_request(base_url, "GET", f"/api/v1/jobs/{job_id}")
    if status != 200:
        raise CheckFailed(f"a(z) {job_id} feladat nem olvasható: HTTP {status}")
    return payload


def wait_for_state(base_url: str, job_id: str, state: str, timeout: float = 15.0) -> dict[str, Any]:
    return wait_for_job(base_url, job_id, (state,), timeout=timeout)


def scenario_crash_restart() -> dict[str, Any]:
    """Feldolgozás közben SIGKILL, majd újraindítás: a feladat befejeződik."""
    image = make_image(400, 300)
    with tempfile.TemporaryDirectory(prefix="kepmuhely-crash-") as directory:
        data_dir = Path(directory)
        overrides = {"KEPMUHELY_PROCESSING_DELAY_MS": "2500"}
        server = LocalServer(data_dir=data_dir, env_overrides=overrides).start()
        timeline: list[dict[str, Any]] = []
        try:
            job = upload(server.base_url, image)
            job_id = job["id"]
            timeline.append({"at": now(), "event": "feltoltes_202", "job_id": job_id})
            processing = wait_for_state(server.base_url, job_id, "processing", timeout=15)
            timeline.append({"at": now(), "event": "feldolgozas_kozben", "attempts": processing["attempts"]})
            server.kill()
            timeline.append({"at": now(), "event": "folyamat_sigkill"})
            restart_started = time.monotonic()
            server = LocalServer(data_dir=data_dir, env_overrides=overrides).start()
            timeline.append({"at": now(), "event": "ujrainditva"})
            ready = wait_for_state(server.base_url, job_id, "ready", timeout=60)
            elapsed = round(time.monotonic() - restart_started, 2)
            timeline.append({"at": now(), "event": "ready", "attempts": ready["attempts"], "elapsed_s": elapsed})
            if ready["state"] != "ready":
                raise CheckFailed("a feladat nem fejeződött be az újraindítás után")
            if int(ready["attempts"]) < 2:
                raise CheckFailed(f"várt legalább 2 kísérlet (megszakítás + újrafeldolgozás), kapott {ready['attempts']}")
            return {
                "name": "összeomlás és újraindítás",
                "status": "pass",
                "job_id": job_id,
                "elapsed_seconds": elapsed,
                "attempts": ready["attempts"],
                "timeline": timeline,
            }
        finally:
            server.cleanup()


def scenario_manual_retry() -> dict[str, Any]:
    """Feldolgozási hiba után a feladat `failed`, kézi újrapróbálásra `ready` lesz."""
    image = make_image(240, 180)
    server = LocalServer(
        env_overrides={"KEPMUHELY_ALLOW_FAULTS": "1", "KEPMUHELY_FAULT": "fail-once"}
    ).start()
    timeline: list[dict[str, Any]] = []
    try:
        job = upload(server.base_url, image)
        job_id = job["id"]
        failed = wait_for_state(server.base_url, job_id, "failed", timeout=15)
        reason = ((failed.get("error") or {}).get("reason")) if failed.get("error") else None
        timeline.append({"at": now(), "event": "failed", "reason": reason})
        if reason != "injected_process_error":
            raise CheckFailed(f"várt injected_process_error, kapott {reason!r}")
        status, _headers, retried = json_request(server.base_url, "POST", f"/api/v1/jobs/{job_id}/retry")
        if status != 202:
            raise CheckFailed(f"a retry nem 202-t adott: HTTP {status}")
        timeline.append({"at": now(), "event": "retry_202", "state": retried["state"]})
        ready = wait_for_state(server.base_url, job_id, "ready", timeout=45)
        timeline.append({"at": now(), "event": "ready", "attempts": ready["attempts"]})
        return {
            "name": "kézi újrapróbálás",
            "status": "pass",
            "job_id": job_id,
            "reason": reason,
            "attempts": ready["attempts"],
            "timeline": timeline,
        }
    finally:
        server.cleanup()


def _check_delay_enabled(base_url: str) -> int:
    status, _headers, payload = json_request(base_url, "GET", "/api/v1/meta")
    if status != 200:
        raise CheckFailed(f"a /api/v1/meta nem érhető el: HTTP {status}")
    delay = int(payload.get("processing_delay_ms") or 0)
    if delay < 500:
        raise CheckFailed(
            "A futtatott környezetben nincs feldolgozási késleltetés (KEPMUHELY_PROCESSING_DELAY_MS), "
            "ezért a feldolgozás közbeni leállás nem mérhető reprodukálhatóan."
        )
    return delay


def scenario_external(mode: str, base_url: str, namespace: str, compose_project: str) -> dict[str, Any]:
    """A futó környezet folyamatának/konténerének/Podjának leállítása."""
    delay = _check_delay_enabled(base_url)
    image = make_image(400, 300)
    job = upload(base_url, image)
    job_id = job["id"]
    timeline: list[dict[str, Any]] = [{"at": now(), "event": "feltoltes_202", "job_id": job_id}]
    processing = wait_for_state(base_url, job_id, "processing", timeout=15)
    timeline.append({"at": now(), "event": "feldolgozas_kozben", "attempts": processing["attempts"], "delay_ms": delay})
    if mode == "docker":
        # A konténer init folyamata (tini) a PID 1, az alkalmazás külön
        # gyermekfolyamat. A futó Python-folyamatot SIGKILL-lel leállítjuk; a
        # konténer emiatt kilép, és a restart policy újraindítja.
        killer = (
            "import glob, os, signal\n"
            "for path in glob.glob('/proc/[0-9]*/cmdline'):\n"
            "    try:\n"
            "        data = open(path, 'rb').read().decode('utf-8', 'ignore')\n"
            "    except OSError:\n"
            "        continue\n"
            "    if 'app.server' in data and int(path.split('/')[2]) != os.getpid():\n"
            "        os.kill(int(path.split('/')[2]), signal.SIGKILL)\n"
        )
        command = ["docker", "compose", "exec", "-T", "api", "python", "-c", killer]
        environment = {**os.environ, "COMPOSE_PROJECT_NAME": compose_project}
        subprocess.run(command, cwd=ROOT, check=False, capture_output=True, env=environment)
        timeline.append({"at": now(), "event": "alkalmazas_folyamat_sigkill"})
        wait_for_health(base_url, timeout=90)
        ready = wait_for_state(base_url, job_id, "ready", timeout=120)
        if int(ready["attempts"]) < 2:
            raise CheckFailed(f"várt legalább 2 kísérlet, kapott {ready['attempts']}")
        return {
            "name": "docker újraindítás (összeomlás után)",
            "status": "pass",
            "job_id": job_id,
            "attempts": ready["attempts"],
            "timeline": timeline,
        }

    # Kubernetes: a Pod szabályos leállítása (SIGTERM, grace period), majd az új
    # Pod átveszi a szolgáltatást. A feldolgozó szálnak a leállítás előtti
    # türelmi időben be kell fejeznie a feladatot – adatvesztés nem lehet.
    subprocess.run(
        ["kubectl", "delete", "pod", "-l", "app.kubernetes.io/name=kepmuhely", "-n", namespace, "--wait=false"],
        cwd=ROOT,
        check=True,
    )
    timeline.append({"at": now(), "event": "pod_torles_inditva"})
    deadline = time.monotonic() + 120
    outage_started: float | None = None
    outage_seconds = 0.0
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base_url + "/healthz", timeout=2) as response:
                healthy = int(response.status) == 200
        except (urllib.error.URLError, ConnectionError, OSError):
            healthy = False
        if not healthy and outage_started is None:
            outage_started = time.monotonic()
        if healthy and outage_started is not None:
            outage_seconds = round(time.monotonic() - outage_started, 2)
            break
        time.sleep(0.2)
    ready = wait_for_state(base_url, job_id, "ready", timeout=120)
    _status, _headers, stats = json_request(base_url, "GET", "/api/v1/stats")
    failed = int((stats.get("jobs") or {}).get("failed", 0))
    if failed != 0:
        raise CheckFailed(f"a pod-újraindítás után {failed} sikertelen feladat maradt")
    timeline.append({"at": now(), "event": "ready", "attempts": ready["attempts"], "outage_s": outage_seconds})
    return {
        "name": "kubernetes pod újraindítás feldolgozás közben",
        "status": "pass",
        "job_id": job_id,
        "attempts": ready["attempts"],
        "outage_seconds": outage_seconds,
        "failed_jobs": failed,
        "timeline": timeline,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="KépMűhely helyreállítási forgatókönyvek")
    parser.add_argument("--mode", choices=("local", "docker", "k8s"), default="local")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--namespace", default="staging")
    parser.add_argument("--compose-project", default="kepmuhely")
    parser.add_argument("--report", default="", help="JSON jelentés útvonala")
    args = parser.parse_args()

    started = time.perf_counter()
    scenarios: list[dict[str, Any]] = []
    failures = 0
    if args.mode == "local":
        plans = [("összeomlás és újraindítás", scenario_crash_restart), ("kézi újrapróbálás", scenario_manual_retry)]
    else:
        plans = [(f"{args.mode} újraindítás", lambda: scenario_external(args.mode, args.base_url, args.namespace, args.compose_project))]
    for name, plan in plans:
        try:
            result = plan()
            scenarios.append(result)
            print(f"PASS  {name}: {result.get('elapsed_seconds', '-')} s, attempts={result.get('attempts')}")
        except CheckFailed as exc:
            failures += 1
            scenarios.append({"name": name, "status": "fail", "detail": str(exc)})
            print(f"FAIL  {name}: {exc}")
        except Exception as exc:  # a jelentés akkor is készüljön el, ha egy lépés elszáll
            failures += 1
            scenarios.append({"name": name, "status": "fail", "detail": f"{type(exc).__name__}: {exc}"})
            print(f"FAIL  {name}: {type(exc).__name__}: {exc}")
    elapsed = round(time.perf_counter() - started, 2)
    passed = len(scenarios) - failures
    report = {
        "generated_at": now(),
        "mode": args.mode,
        "duration_seconds": elapsed,
        "summary": {"passed": passed, "failed": failures, "total": len(scenarios)},
        "scenarios": scenarios,
    }
    if args.report:
        target = (ROOT / args.report).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Jelentés: {target}")
    print(f"Eredmény: {passed}/{len(scenarios)} forgatókönyv zöld ({elapsed} s)")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
