"""HTTP szerződés-tesztek: a valódi API válaszai, állapotgéppel együtt."""

from __future__ import annotations

import unittest

from tests.support import TestServer, image_bytes, noisy_png_bytes, request, request_json, running_server, upload, wait_for_job


class HttpCase(unittest.TestCase):
    def setUp(self) -> None:
        self.server = TestServer()

    def tearDown(self) -> None:
        self.server.close()

    def test_healthz_es_readyz(self) -> None:
        status, _headers, payload = request_json(self.server, "GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        status, _headers, payload = request_json(self.server, "GET", "/readyz")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ready")

    def test_fooldal_es_statikus_fajlok(self) -> None:
        status, headers, body = request(self.server, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("KépMűhely", body.decode("utf-8"))
        self.assertIn("Content-Security-Policy", headers)
        status, headers, _body = request(self.server, "GET", "/static/app.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers["Content-Type"])
        status, headers, _body = request(self.server, "GET", "/static/app.js")
        self.assertEqual(status, 200)
        self.assertIn("text/javascript", headers["Content-Type"])

    def test_meta(self) -> None:
        status, _headers, payload = request_json(self.server, "GET", "/api/v1/meta")
        self.assertEqual(status, 200)
        self.assertIn("balanced", payload["presets"])
        self.assertIn("tiny", payload["presets"])
        self.assertEqual(payload["limits"]["max_upload_bytes"], 8 * 1024 * 1024)
        self.assertIn("thumb", payload["downloadable_variants"])

    def test_teljes_utvonal_feltoltes_feldolgozas_letoltes(self) -> None:
        original = image_bytes("PNG", (1600, 900))
        status, headers, job = upload(self.server, original, filename="nyaralás.png")
        self.assertEqual(status, 202)
        self.assertEqual(job["state"], "queued")
        self.assertEqual(headers["Location"], f"/api/v1/jobs/{job['id']}")
        ready = wait_for_job(self.server, job["id"], ("ready",))
        self.assertEqual(len(ready["variants"]), 3)
        self.assertEqual((ready["width"], ready["height"]), (1600, 900))

        status, headers, data = request(self.server, "GET", f"/api/v1/jobs/{job['id']}/files/original")
        self.assertEqual(status, 200)
        self.assertEqual(data, original)
        self.assertIn("attachment", headers["Content-Disposition"])

        expected_edge = {"thumb": 320, "preview": 1280, "full": None}
        for variant in ready["variants"]:
            status, headers, data = request(self.server, "GET", variant["url"])
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], "image/webp")
            self.assertEqual(data[:4], b"RIFF")
            self.assertEqual(data[8:12], b"WEBP")
            edge = expected_edge[variant["name"]]
            if edge is not None:
                self.assertLessEqual(max(variant["width"], variant["height"]), edge)
        self.assertEqual(ready["variants"][2]["width"], 1600)

    def test_deduplikacio(self) -> None:
        data = image_bytes("PNG", (320, 240))
        status, _headers, first = upload(self.server, data)
        self.assertEqual(status, 202)
        status, _headers, second = upload(self.server, data)
        self.assertEqual(status, 200)
        self.assertTrue(second["deduplicated"])
        self.assertEqual(first["id"], second["id"])

    def test_nem_kep_415(self) -> None:
        status, _headers, payload = upload(self.server, b"ez nem kep")
        self.assertEqual(status, 415)
        self.assertEqual(payload["error"], "unsupported_image")

    def test_tartalomtipus_elteres_415(self) -> None:
        status, _headers, payload = upload(self.server, image_bytes("PNG"), content_type="image/jpeg")
        self.assertEqual(status, 415)
        self.assertEqual(payload["error"], "content_type_mismatch")

    def test_ures_feltoltes_400(self) -> None:
        status, _headers, payload = upload(self.server, b"")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "empty_upload")

    def test_ismeretlen_elobeallitas_400(self) -> None:
        status, _headers, payload = upload(self.server, image_bytes("PNG", (64, 64)), preset="nagy")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "unknown_preset")

    def test_ismeretlen_feladat_404(self) -> None:
        status, headers, payload = request_json(self.server, "GET", f"/api/v1/jobs/{'0' * 32}")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"], "not_found")
        self.assertIn("request_id", payload)
        self.assertIn("x-request-id", {name.lower() for name in headers})

    def test_torles(self) -> None:
        _status, _headers, job = upload(self.server, image_bytes("PNG", (200, 100)))
        wait_for_job(self.server, job["id"], ("ready",))
        status, _headers, _payload = request_json(self.server, "DELETE", f"/api/v1/jobs/{job['id']}")
        self.assertEqual(status, 204)
        status, _headers, _payload = request_json(self.server, "GET", f"/api/v1/jobs/{job['id']}")
        self.assertEqual(status, 404)

    def test_lista_es_statisztika(self) -> None:
        status, _headers, payload = request_json(self.server, "GET", "/api/v1/jobs")
        self.assertEqual(status, 200)
        self.assertEqual(payload["jobs"], [])
        upload(self.server, image_bytes("PNG", (120, 80)))
        status, _headers, payload = request_json(self.server, "GET", "/api/v1/jobs")
        self.assertEqual(len(payload["jobs"]), 1)
        status, _headers, payload = request_json(self.server, "GET", "/api/v1/jobs?state=ismeretlen")
        self.assertEqual(status, 400)
        status, _headers, payload = request_json(self.server, "GET", "/api/v1/jobs?limit=999")
        self.assertEqual(status, 400)
        status, _headers, payload = request_json(self.server, "GET", "/api/v1/stats")
        self.assertEqual(status, 200)
        self.assertEqual(payload["total_jobs"], 1)
        self.assertGreater(payload["storage_bytes"], 0)

    def test_metrikak(self) -> None:
        status, headers, body = request(self.server, "GET", "/metrics")
        self.assertEqual(status, 200)
        text = body.decode("utf-8")
        self.assertIn("text/plain", headers["Content-Type"])
        for name in ("kepmuhely_http_requests_total", "kepmuhely_jobs", "kepmuhely_build_info", "kepmuhely_storage_bytes"):
            self.assertIn(name, text)

    def test_nem_tamogatott_metodus_405(self) -> None:
        _status, _headers, job = upload(self.server, image_bytes("PNG", (64, 64)))
        status, headers, payload = request_json(self.server, "POST", f"/api/v1/jobs/{job['id']}/files/thumb")
        self.assertEqual(status, 405)
        self.assertEqual(payload["error"], "method_not_allowed")
        self.assertEqual(headers["Allow"], "GET")


class LimitsCase(unittest.TestCase):
    def test_tul_nagy_fajl_413(self) -> None:
        with running_server(KEPMUHELY_MAX_UPLOAD_BYTES=2048) as server:
            status, _headers, payload = upload(server, noisy_png_bytes((200, 200)))
        self.assertEqual(status, 413)
        self.assertEqual(payload["error"], "upload_too_large")

    def test_pixel_limit_400(self) -> None:
        with running_server(KEPMUHELY_MAX_PIXELS=10_000) as server:
            status, _headers, payload = upload(server, image_bytes("PNG", (500, 500)))
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "image_too_large")


class FaultCase(unittest.TestCase):
    def test_meghibasodas_es_kezi_ujraprobalas(self) -> None:
        with running_server(KEPMUHELY_ALLOW_FAULTS=1, KEPMUHELY_FAULT="fail-once") as server:
            status, _headers, job = upload(server, image_bytes("PNG", (320, 240)))
            self.assertEqual(status, 202)
            failed = wait_for_job(server, job["id"], ("failed",))
            self.assertEqual(failed["error"]["reason"], "injected_process_error")
            status, _headers, retried = request_json(server, "POST", f"/api/v1/jobs/{job['id']}/retry")
            self.assertEqual(status, 202)
            self.assertIn(retried["state"], ("queued", "processing"))
            reloaded = wait_for_job(server, job["id"], ("ready",))
            self.assertEqual(reloaded["state"], "ready")

    def test_feldolgozas_alatti_torles_409(self) -> None:
        with running_server(KEPMUHELY_PROCESSING_DELAY_MS=1500) as server:
            _status, _headers, job = upload(server, image_bytes("PNG", (320, 240)))
            wait_for_job(server, job["id"], ("processing",))
            status, _headers, payload = request_json(server, "DELETE", f"/api/v1/jobs/{job['id']}")
            self.assertEqual(status, 409)
            self.assertEqual(payload["error"], "job_processing")
            wait_for_job(server, job["id"], ("ready",))

    def test_leallitott_munkaszal_utan_nem_ready(self) -> None:
        server = TestServer()
        try:
            server.app.stop()
            status, _headers, payload = request_json(server, "GET", "/readyz")
        finally:
            server.close()
        self.assertEqual(status, 503)
        self.assertEqual(payload["reason"], "worker_not_running")


if __name__ == "__main__":
    unittest.main()
