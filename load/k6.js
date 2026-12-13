// KépMűhely terhelési szerződés (k6).
//
// A profil a teljes felhasználói útvonalat méri: feltöltés -> feldolgozás
// kivárása -> előnézet letöltése. Minden iteráció egyedi PNG-t tölt fel (a
// forráskép végére véletlen bájtok kerülnek), így a deduplikáció nem rövidíti
// le a mérést, a feldolgozás valóban lefut.
//
// Futtatás Compose-ban:
//   docker compose --profile load run --rm k6
// Más cél ellen:
//   k6 run -e TARGET_URL=https://pelda.example load/k6.js
import http from 'k6/http';
import { check, sleep } from 'k6';

const BASE = __ENV.TARGET_URL || 'http://127.0.0.1:8080';
const PNG = new Uint8Array(open('./fixtures/alap.png', 'b'));

export const options = {
  scenarios: {
    steady: {
      executor: 'constant-arrival-rate',
      rate: Number(__ENV.K6_RATE || 2),
      timeUnit: '1s',
      duration: __ENV.K6_DURATION || '30s',
      preAllocatedVUs: 5,
      maxVUs: 10,
    },
  },
  thresholds: {
    checks: ['rate>0.99'],
    http_req_duration: ['p(95)<500'],
    dropped_iterations: ['count==0'],
  },
};

function uniquePng() {
  const extra = new Uint8Array(16);
  for (let i = 0; i < extra.length; i += 1) {
    extra[i] = Math.floor(Math.random() * 256);
  }
  const combined = new Uint8Array(PNG.length + extra.length);
  combined.set(PNG);
  combined.set(extra, PNG.length);
  return combined.buffer;
}

export default function () {
  const upload = http.post(`${BASE}/api/v1/jobs?filename=load.png&preset=balanced`, uniquePng(), {
    headers: { 'Content-Type': 'image/png' },
    tags: { name: 'feltoltes' },
  });
  const accepted = check(upload, { 'feltöltés 202': (response) => response.status === 202 });
  if (!accepted) {
    return;
  }
  const job = upload.json();
  let ready = null;
  for (let attempt = 0; attempt < 100; attempt += 1) {
    const state = http.get(`${BASE}/api/v1/jobs/${job.id}`, { tags: { name: 'allapot' } });
    if (state.status === 200) {
      const payload = state.json();
      if (payload.state === 'ready') {
        ready = payload;
        break;
      }
      if (payload.state === 'failed') {
        check(false, { 'feldolgozás nem hibásodott meg': () => false });
        break;
      }
    }
    sleep(0.05);
  }
  check(ready, {
    'feldolgozás ready': (value) => value !== null,
    'három származék kész': (value) => value !== null && value.variants.length === 3,
  });
  if (ready) {
    const preview = http.get(`${BASE}/api/v1/jobs/${job.id}/files/preview`, {
      tags: { name: 'elonezet' },
      responseType: 'binary',
    });
    check(preview, { 'előnézet letölthető': (response) => response.status === 200 && response.body.byteLength > 100 });
  }
  sleep(0.2);
}
