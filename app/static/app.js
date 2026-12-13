"use strict";

// A felület csak a publikus HTTP API-t használja; nincs inline script (CSP).
const API = "/api/v1";
const ALLAPOT = { queued: "Várakozik", processing: "Feldolgozás", ready: "Kész", failed: "Hiba" };
const SZARMAZEK = { thumb: "Bélyegkép", preview: "Előnézet", full: "Teljes WebP", original: "Eredeti" };

const $ = (id) => document.getElementById(id);
let pollId = null;

async function keres(path, options) {
  const response = await fetch(path, options);
  const text = await response.text();
  let payload = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch (error) {
    payload = null;
  }
  if (!response.ok) {
    const message = payload && payload.message ? payload.message : `HTTP ${response.status}`;
    const failure = new Error(message);
    failure.status = response.status;
    throw failure;
  }
  return payload;
}

function uzenet(szoveg, tipus) {
  const elem = $("uzenet");
  elem.textContent = szoveg;
  elem.className = `uzenet ${tipus}`;
  elem.hidden = false;
}

function bájtok(ertek) {
  const egysegek = ["B", "KiB", "MiB", "GiB"];
  let szam = Number(ertek) || 0;
  let index = 0;
  while (szam >= 1024 && index < egysegek.length - 1) {
    szam /= 1024;
    index += 1;
  }
  return index === 0 ? `${Math.round(szam)} ${egysegek[index]}` : `${szam.toFixed(1)} ${egysegek[index]}`;
}

function idopont(iso) {
  if (!iso) return "–";
  const datum = new Date(iso);
  return Number.isNaN(datum.getTime()) ? "–" : datum.toLocaleTimeString("hu-HU");
}

async function betoltMeta() {
  const meta = await keres(`${API}/meta`);
  const valaszto = $("preset");
  valaszto.replaceChildren();
  for (const [nev, adat] of Object.entries(meta.presets)) {
    const opcio = document.createElement("option");
    opcio.value = nev;
    opcio.textContent = adat.label;
    valaszto.append(opcio);
  }
  $("korlat").textContent =
    `Feltöltési limit: ${bájtok(meta.limits.max_upload_bytes)} · ` +
    `pixel limit: ${Number(meta.limits.max_pixels).toLocaleString("hu-HU")} · ` +
    `tárolási kvóta: ${bájtok(meta.limits.max_storage_bytes)}`;
}

function munkaKartya(job) {
  const kartya = document.createElement("article");
  kartya.className = "munka";

  const fej = document.createElement("div");
  fej.className = "munka-fej";
  const nev = document.createElement("span");
  nev.className = "munka-nev";
  nev.textContent = job.filename;
  const allapot = document.createElement("span");
  allapot.className = `allapot ${job.state}`;
  allapot.textContent = ALLAPOT[job.state] || job.state;
  fej.append(nev, allapot);
  kartya.append(fej);

  const meta = document.createElement("p");
  meta.className = "munka-meta";
  const meret = job.width && job.height ? `${job.width}×${job.height} · ` : "";
  meta.textContent = `${meret}${bájtok(job.size)} · ${job.preset} · feltöltve ${idopont(job.created_at)}`;
  kartya.append(meta);

  if (job.state === "failed" && job.error) {
    const hiba = document.createElement("p");
    hiba.className = "munka-hiba";
    hiba.textContent = `${job.error.reason}: ${job.error.message}`;
    kartya.append(hiba);
  }

  if (job.state === "ready") {
    const linkek = document.createElement("div");
    linkek.className = "munka-linkek";
    for (const [kulcs, cimke] of Object.entries(SZARMAZEK)) {
      const link = document.createElement("a");
      link.href = job.files[kulcs];
      link.download = kulcs === "original" ? job.filename : `${job.id}-${kulcs}.webp`;
      link.textContent = cimke;
      linkek.append(link);
    }
    kartya.append(linkek);
  }

  const muveletek = document.createElement("div");
  muveletek.className = "munka-muveletek";
  if (job.state === "failed") {
    const ujra = document.createElement("button");
    ujra.type = "button";
    ujra.textContent = "Újrapróbálás";
    ujra.addEventListener("click", () => muvelet(ujra, `${API}/jobs/${job.id}/retry`, "POST"));
    muveletek.append(ujra);
  }
  if (job.state !== "processing") {
    const torles = document.createElement("button");
    torles.type = "button";
    torles.className = "veszely";
    torles.textContent = "Törlés";
    torles.addEventListener("click", () => muvelet(torles, `${API}/jobs/${job.id}`, "DELETE"));
    muveletek.append(torles);
  }
  if (muveletek.childElementCount > 0) kartya.append(muveletek);
  return kartya;
}

async function muvelet(gomb, url, method) {
  gomb.disabled = true;
  try {
    await keres(url, { method });
    await betoltMunkak();
  } catch (error) {
    uzenet(error.message, "hiba");
  } finally {
    gomb.disabled = false;
  }
}

async function betoltMunkak() {
  if (pollId !== null) {
    clearTimeout(pollId);
    pollId = null;
  }
  try {
    const data = await keres(`${API}/jobs?limit=20`);
    const lista = $("munkak");
    lista.replaceChildren();
    if (!data.jobs || data.jobs.length === 0) {
      const ures = document.createElement("p");
      ures.className = "ures";
      ures.textContent = "Még nincs feltöltött kép.";
      lista.append(ures);
    } else {
      for (const job of data.jobs) lista.append(munkaKartya(job));
    }
    const counts = data.counts || {};
    $("osszesites").textContent =
      `${counts.queued || 0} várakozik · ${counts.processing || 0} feldolgozás · ` +
      `${counts.ready || 0} kész · ${counts.failed || 0} hiba`;
    const aktiv = (data.jobs || []).some((job) => job.state === "queued" || job.state === "processing");
    if (aktiv) pollId = setTimeout(betoltMunkak, 2000);
  } catch (error) {
    uzenet(`A lista betöltése nem sikerült: ${error.message}`, "hiba");
  }
}

async function feltoltes(event) {
  event.preventDefault();
  const fajl = $("fajl").files[0];
  if (!fajl) return;
  const gomb = $("feltoltes-gomb");
  gomb.disabled = true;
  try {
    const kereses = new URLSearchParams({ filename: fajl.name, preset: $("preset").value });
    const valasz = await fetch(`${API}/jobs?${kereses}`, {
      method: "POST",
      headers: { "Content-Type": fajl.type || "application/octet-stream" },
      body: fajl,
    });
    const adat = await valasz.json().catch(() => ({}));
    if (!valasz.ok) throw new Error(adat.message || `HTTP ${valasz.status}`);
    uzenet(
      adat.deduplicated
        ? "Ez a kép már fel van töltve; a meglévő feladatot jelenítem meg."
        : "Feltöltés elindult; a feldolgozás a háttérben fut.",
      "siker",
    );
    event.target.reset();
    $("fajlnev").textContent = "Válassz JPEG, PNG vagy WebP képet…";
    await betoltMunkak();
  } catch (error) {
    uzenet(error.message, "hiba");
  } finally {
    gomb.disabled = false;
  }
}

function inicializalas() {
  $("fajl").addEventListener("change", (event) => {
    const fajl = event.target.files[0];
    $("fajlnev").textContent = fajl ? fajl.name : "Válassz JPEG, PNG vagy WebP képet…";
  });
  $("feltoltes-urlap").addEventListener("submit", feltoltes);
  betoltMeta()
    .then(betoltMunkak)
    .catch((error) => uzenet(`A kezdőoldal betöltése nem sikerült: ${error.message}`, "hiba"));
}

document.addEventListener("DOMContentLoaded", inicializalas);
