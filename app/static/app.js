/**
 * SENDA — Frontend Mobile-First PWA
 * Implementa las 4 pantallas oficiales, mapa Leaflet/OSM con trazado bioclimático,
 * ofuscación GPS real On-Device de 250 metros (Ley 25.326) y Heurísticas de Nielsen.
 */

const AUTH_TOKEN_KEY = "senda_jwt_token";
const AUTH_USER_KEY = "senda_user_profile";

const state = {
  authMode: "login",
  token: null,
  user: null,
  km: 8.5,
  selectedCoords: { lat: -34.5665, lon: -58.4195 },
  currentRoute: null,
  alternativeIndex: 0,
  abortController: null,
  runTimer: null,
  geoWatchId: null,
  runPaused: false,
  screenLocked: false,
  runElapsedSec: 0,
  runDistanceKm: 0,
  recordedTrack: [],
  simIndex: 0,
  selectedRpe: 3,
  tour: {
    active: false,
    step: 0,
    busy: false,
  },
  maps: {
    preview: null,
    route: null,
    run: null,
    summary: null,
  },
  layers: {
    previewMarker: null,
    routeGroup: null,
    runGroup: null,
    runRunnerMarker: null,
    summaryGroup: null,
  },
};

function getActiveUserId() {
  return (state.user && state.user.user_id) || "usr_demo_guest";
}

function authHeaders(extra = {}) {
  const h = { ...extra };
  if (state.token) {
    h["Authorization"] = `Bearer ${state.token}`;
  }
  return h;
}

function resetAuthForm({ switchToLogin = true } = {}) {
  const form = document.getElementById("auth-form");
  if (form) form.reset();
  ["auth-name", "auth-email", "auth-password"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.value = "";
  });
  setBanner("auth-feedback", null, "");
  if (switchToLogin) {
    state.authMode = "login";
    const tabLogin = document.getElementById("tab-login");
    const tabReg = document.getElementById("tab-register");
    const regFields = document.getElementById("register-fields");
    const submitBtn = document.getElementById("btn-auth-submit");
    if (tabLogin) tabLogin.classList.add("active");
    if (tabReg) tabReg.classList.remove("active");
    if (regFields) regFields.style.display = "none";
    if (submitBtn) submitBtn.textContent = "Ingresar";
  }
}

function setAuthSession(token, user) {
  state.token = token;
  state.user = user;
  localStorage.setItem(AUTH_TOKEN_KEY, token);
  localStorage.setItem(AUTH_USER_KEY, JSON.stringify(user));
  resetAuthForm({ switchToLogin: true });

  const greeting = document.getElementById("user-greeting");
  if (greeting) {
    greeting.textContent = `👤 ${user.full_name || "Corredor"}`;
  }
  const levelSel = document.getElementById("opt-level");
  if (levelSel && user.runner_level) {
    levelSel.value = user.runner_level;
  }
  showScreen("screen-home");
  if (!state.maps.preview) {
    initPreviewMap();
  }
  loadWeather(state.selectedCoords.lat, state.selectedCoords.lon);
  loadHistory();
}

function clearAuthSession() {
  if (state.tour.active) {
    stopDemoTour({ restoreHome: false });
  }
  state.token = null;
  state.user = null;
  localStorage.removeItem(AUTH_TOKEN_KEY);
  localStorage.removeItem(AUTH_USER_KEY);
  resetAuthForm({ switchToLogin: true });
  showScreen("screen-auth");
}

async function restoreSessionOrShowLogin() {
  const savedToken = localStorage.getItem(AUTH_TOKEN_KEY);
  const savedUserRaw = localStorage.getItem(AUTH_USER_KEY);
  if (!savedToken || !savedUserRaw) {
    showScreen("screen-auth");
    return;
  }
  try {
    const resp = await fetch("/api/v1/auth/me", {
      headers: { Authorization: `Bearer ${savedToken}` },
    });
    if (!resp.ok) throw new Error("expired");
    const freshUser = await resp.json();
    setAuthSession(savedToken, freshUser);
  } catch {
    clearAuthSession();
  }
}

/* ==================== UTILIDADES GEOESPACIALES ON-DEVICE ==================== */
function haversineMeters(a, b) {
  const R = 6371000;
  const toRad = (deg) => (deg * Math.PI) / 180;
  const dLat = toRad(b[0] - a[0]);
  const dLon = toRad(b[1] - a[1]);
  const s =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(a[0])) * Math.cos(toRad(b[0])) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.atan2(Math.sqrt(s), Math.sqrt(1 - s));
}

/**
 * OFUSCACIÓN LOCAL ON-DEVICE (Ley Nacional N° 25.326)
 * Recorta los primeros 250 m y los últimos 250 m de la traza GPS EN EL DISPOSITIVO
 * antes de sincronizar cualquier resumen con el servidor.
 */
function obfuscateTrackOnDevice(rawTrack, radiusMeters = 250) {
  if (!rawTrack || rawTrack.length < 4) {
    return { safeTrack: [], trimmedTrackStart: rawTrack || [], trimmedTrackEnd: [], trimmedCount: rawTrack ? rawTrack.length : 0 };
  }

  let startIdx = 0;
  let accStart = 0;
  while (startIdx < rawTrack.length - 2 && accStart < radiusMeters) {
    accStart += haversineMeters(rawTrack[startIdx], rawTrack[startIdx + 1]);
    startIdx++;
  }

  let endIdx = rawTrack.length - 1;
  let accEnd = 0;
  while (endIdx > startIdx + 1 && accEnd < radiusMeters) {
    accEnd += haversineMeters(rawTrack[endIdx], rawTrack[endIdx - 1]);
    endIdx--;
  }

  const trimmedStart = rawTrack.slice(0, startIdx + 1);
  const trimmedEnd = rawTrack.slice(endIdx);
  const safeTrack = rawTrack.slice(startIdx, endIdx + 1);
  const trimmedCount = startIdx + (rawTrack.length - 1 - endIdx);

  return { safeTrack, trimmedTrackStart: trimmedStart, trimmedTrackEnd: trimmedEnd, trimmedCount };
}

function formatMMSS(totalSec) {
  const m = Math.floor(totalSec / 60);
  const s = Math.floor(totalSec % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

/* ==================== NAVEGACIÓN ENTRE PANTALLAS ==================== */
function showScreen(screenId) {
  document.querySelectorAll(".screen").forEach((el) => el.classList.remove("active"));
  document.getElementById(screenId).classList.add("active");
  setTimeout(() => {
    Object.values(state.maps).forEach((m) => {
      if (m) m.invalidateSize();
    });
  }, 80);
}

function setBanner(elId, type, htmlContent) {
  const el = document.getElementById(elId);
  el.className = "feedback-banner";
  if (!type) {
    el.innerHTML = "";
    return;
  }
  el.classList.add(type);
  el.innerHTML = htmlContent;
}

/* ==================== INICIALIZACIÓN DE MAPAS LEAFLET (OSM) ==================== */
function createOsmMap(elementId, center, zoom = 14) {
  const map = L.map(elementId, { zoomControl: false, attributionControl: false }).setView(center, zoom);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 18,
  }).addTo(map);
  return map;
}

function isInArgentina(lat, lon) {
  return lat >= -55.5 && lat <= -21.5 && lon >= -74.0 && lon <= -53.0;
}

function setOriginPoint(lat, lon, labelText) {
  state.selectedCoords = { lat: Number(lat.toFixed(5)), lon: Number(lon.toFixed(5)) };
  if (state.maps.preview && state.layers.previewMarker) {
    state.maps.preview.setView([lat, lon], 15);
    state.layers.previewMarker.setLatLng([lat, lon]);
  }
  const hint = document.getElementById("origin-hint");
  if (hint) {
    hint.innerHTML = `📍 Partida: <strong>${labelText}</strong> (${state.selectedCoords.lat}, ${state.selectedCoords.lon})`;
  }
  loadWeather(state.selectedCoords.lat, state.selectedCoords.lon);
}

function initPreviewMap() {
  const { lat, lon } = state.selectedCoords;
  state.maps.preview = createOsmMap("map-preview", [lat, lon], 14);
  state.layers.previewMarker = L.circleMarker([lat, lon], {
    radius: 9,
    color: "#264335",
    fillColor: "#486955",
    fillOpacity: 0.9,
    weight: 3,
  }).addTo(state.maps.preview);

  state.maps.preview.on("click", (ev) => {
    const { lat: cLat, lng: cLon } = ev.latlng;
    if (!isInArgentina(cLat, cLon)) {
      setBanner("home-feedback", "error", "Seleccioná un punto dentro de la República Argentina.");
      return;
    }
    setBanner("home-feedback", null, "");
    document.querySelectorAll(".park-chip").forEach((c) => c.classList.remove("active"));
    setOriginPoint(cLat, cLon, "Punto elegido en mapa");
  });
}

/* ==================== CLIMA EN VIVO SMN (ESTACIÓN MÁS CERCANA) ==================== */
async function loadWeather(lat = state.selectedCoords.lat, lon = state.selectedCoords.lon) {
  try {
    const resp = await fetch(`/api/v1/weather?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}`);
    if (!resp.ok) throw new Error("SMN offline");
    const w = await resp.json();
    const strip = document.getElementById("weather-strip");
    strip.className = "weather-strip";
    if (w.alert === "YELLOW") strip.classList.add("alert-warn");
    if (w.alert === "ORANGE" || w.alert === "RED") strip.classList.add("alert-danger");

    document.getElementById("weather-main").textContent = `${w.temp_c}°C (ST ${w.feels_like_c}°C) · ${w.condition}`;
    document.getElementById("weather-sub").textContent = `Humedad ${w.humidity_pct}% · Viento ${w.wind_kmh} km/h · ${w.source}`;
    document.getElementById("weather-badge").textContent = w.alert !== "NONE" ? `ALERTA ${w.alert}` : w.weather_mode;
  } catch {
    document.getElementById("weather-main").textContent = "Clima en modo respaldo";
    document.getElementById("weather-sub").textContent = "Sin conexión al feed SMN; el ruteo local sigue operativo.";
  }
}

/* ==================== PANTALLA 1 -> 2: SUGERIR RUTA (Y ALTERNATIVAS) ==================== */
async function requestSuggestedRoute(altIndex = 0) {
  // Heurística de Nielsen #5: Validación previa en frontend antes de consumir API/tokens
  if (isNaN(state.km) || state.km < 1 || state.km > 30) {
    setBanner("home-feedback", "error", "La distancia objetivo debe estar entre 1.0 y 30.0 km.");
    return;
  }

  state.alternativeIndex = altIndex;
  const btn = document.getElementById("btn-suggest");
  const altBtn = document.getElementById("btn-alt-route");
  btn.disabled = true;
  if (altBtn) {
    altBtn.disabled = true;
    altBtn.textContent = "⏳ Buscando trazado alternativo seguro...";
  }

  // Heurística de Nielsen #1 (Visibilidad) + #3 (Control: botón cancelar)
  state.abortController = new AbortController();
  setBanner(
    "home-feedback",
    "info",
    `<span>Calculando ruta bioclimática H3 y prescripción IA...</span>
     <button id="btn-cancel-req" type="button" style="border:none;background:#264335;color:#fff;border-radius:8px;padding:4px 9px;font-size:11px;cursor:pointer;">Cancelar</button>`
  );
  document.getElementById("btn-cancel-req").onclick = () => {
    if (state.abortController) state.abortController.abort();
  };

  const payload = {
    user_id: getActiveUserId(),
    start_coords: state.selectedCoords,
    target_distance_km: state.km,
    require_elevation: document.getElementById("opt-elev").checked,
    prioritize_shade: document.getElementById("opt-shade").checked,
    preferred_surfaces: ["COMPACTED_EARTH", "RUBBER"],
    runner_level: document.getElementById("opt-level").value,
    alternative_index: altIndex,
    timestamp: document.getElementById("opt-slot").value || null,
  };

  try {
    const resp = await fetch("/api/v1/routes/suggest", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
      signal: state.abortController.signal,
    });

    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}));
      throw new Error(errData.detail || `Error del servidor (HTTP ${resp.status})`);
    }

    const data = await resp.json();
    state.currentRoute = data;
    setBanner("home-feedback", null, "");
    renderSuggestedRoute(data);
    showScreen("screen-route");
    if (state.tour.active && state.tour.step === 0) {
      renderTourStep(1);
    }
    return true;
  } catch (err) {
    // Heurística de Nielsen #9: Mensajes claros sin filtrar trazas crudas
    if (err.name === "AbortError") {
      setBanner("home-feedback", "info", "<span>Solicitud cancelada por el usuario.</span>");
    } else {
      setBanner("home-feedback", "error", err.message || "No pudimos calcular tu ruta. Revisá tu conexión e intentá nuevamente.");
    }
    return false;
  } finally {
    btn.disabled = false;
    if (altBtn) {
      altBtn.disabled = false;
      const optNum = (state.alternativeIndex % 3) + 1;
      altBtn.textContent = `🔄 Probar otra ruta (Opción ${optNum} de 3)`;
    }
    state.abortController = null;
  }
}

function renderSuggestedRoute(route) {
  document.getElementById("route-cache-badge").textContent =
    `${route.geo_cache_status} · ${route.routing_latency_ms} ms`;
  document.getElementById("r-duration").textContent = `${route.estimated_duration_min} min`;
  document.getElementById("r-km").textContent = `${route.exact_distance_km} km`;
  document.getElementById("r-elev").textContent = `${route.elevation_gain_m} m`;
  document.getElementById("r-shade").textContent = `${route.shade_coverage_pct}%`;

  const rx = route.ai_prescription;
  document.getElementById("ai-source-pill").textContent =
    rx.source === "GEMINI_LIVE"
      ? `GEMINI LIVE · ${rx.tokens_input + rx.tokens_output} tok`
      : rx.source;
  document.getElementById("ai-advice").textContent = rx.advice;
  document.getElementById("ai-hydration").textContent = `💧 ${rx.hydration_tip}`;
  const safetyPrefix = route.safety_verified ? `🛡️ ${route.safety_note}` : `⚠️ ${route.safety_note}`;
  document.getElementById("route-meta-extra").textContent =
    `${safetyPrefix} · 📍 ${route.zone_name} · ${route.surface_mix}`;

  // Mostrar todas las calles del recorrido en etiquetas prolijas (sin cortarse)
  const streetsBox = document.getElementById("route-streets-box");
  const streetsPills = document.getElementById("route-streets-pills");
  if (route.street_names && route.street_names.length) {
    streetsBox.style.display = "block";
    streetsPills.innerHTML = route.street_names
      .map((st) => `<span class="street-pill">${st}</span>`)
      .join("");
  } else {
    streetsBox.style.display = "none";
    streetsPills.innerHTML = "";
  }

  const altBtn = document.getElementById("btn-alt-route");
  if (altBtn) {
    const optNum = ((route.alternative_index || 0) % 3) + 1;
    altBtn.textContent = `🔄 Probar otra ruta (Opción ${optNum} de 3)`;
  }
  document.getElementById("dock-target-pace").textContent = rx.target_pace_min_km;

  if (!state.maps.route) {
    state.maps.route = createOsmMap("map-route", route.coordinates[0], 14);
    state.layers.routeGroup = L.layerGroup().addTo(state.maps.route);
  }
  state.layers.routeGroup.clearLayers();

  const poly = L.polyline(route.coordinates, {
    color: "#264335",
    weight: 5,
    opacity: 0.92,
  }).addTo(state.layers.routeGroup);

  L.circleMarker(route.coordinates[0], {
    radius: 8,
    color: "#FAF8F5",
    fillColor: "#264335",
    fillOpacity: 1,
    weight: 3,
  })
    .bindPopup(`Inicio · ${route.zone_name}`)
    .addTo(state.layers.routeGroup);

  // Marcar segmentos destacados con % de sombra
  route.segments.slice(0, 8).forEach((seg) => {
    const shadePct = Math.round(seg.shade * 100);
    L.circleMarker([seg.lat, seg.lon], {
      radius: 4.5,
      color: shadePct >= 75 ? "#264335" : "#C47D22",
      fillColor: shadePct >= 75 ? "#486955" : "#E8A23C",
      fillOpacity: 0.95,
      weight: 1.5,
    })
      .bindPopup(`<strong>${seg.street}</strong><br/>Sombra estimada: ${shadePct}%<br/>Superficie: ${seg.surface}`)
      .addTo(state.layers.routeGroup);
  });

  setTimeout(() => {
    state.maps.route.invalidateSize();
    state.maps.route.fitBounds(poly.getBounds(), { padding: [22, 22] });
  }, 100);
}

/* ==================== PANTALLA 3: MODO CARRERA ==================== */
function startRunMode() {
  if (!state.currentRoute) return;
  const route = state.currentRoute;
  state.runPaused = false;
  state.screenLocked = false;
  state.runElapsedSec = 0;
  state.runDistanceKm = 0;
  state.simIndex = 0;
  state.recordedTrack = [route.coordinates[0]];

  document.getElementById("btn-pause-run").textContent = "⏸";
  document.getElementById("btn-lock-screen").textContent = "Lock";
  document.getElementById("live-pace").textContent = route.ai_prescription.target_pace_min_km;
  document.getElementById("live-km").textContent = "0.00";
  document.getElementById("live-time").textContent = "00:00";

  showScreen("screen-run");
  if (state.tour.active && state.tour.step === 1) {
    renderTourStep(2);
  }

  if (!state.maps.run) {
    state.maps.run = createOsmMap("map-run", route.coordinates[0], 15);
    state.layers.runGroup = L.layerGroup().addTo(state.maps.run);
  }
  state.layers.runGroup.clearLayers();
  const poly = L.polyline(route.coordinates, { color: "#486955", weight: 4, opacity: 0.65, dashArray: "6 6" }).addTo(
    state.layers.runGroup
  );
  state.layers.runRunnerMarker = L.circleMarker(route.coordinates[0], {
    radius: 9,
    color: "#FAF8F5",
    fillColor: "#264335",
    fillOpacity: 1,
    weight: 3,
  }).addTo(state.layers.runGroup);

  setTimeout(() => {
    state.maps.run.invalidateSize();
    state.maps.run.fitBounds(poly.getBounds(), { padding: [20, 20] });
  }, 100);

  if (state.runTimer) clearInterval(state.runTimer);
  if (state.geoWatchId !== null && navigator.geolocation) {
    navigator.geolocation.clearWatch(state.geoWatchId);
    state.geoWatchId = null;
  }

  const [pMin, pSec] = (route.ai_prescription.target_pace_min_km || "05:20").split(":").map(Number);
  const targetPaceSec = (pMin || 5) * 60 + (pSec || 20);

  // En modo GPS real (por defecto), usamos watchPosition continuo en el celular
  if (!document.getElementById("opt-simulate-gps").checked && navigator.geolocation) {
    state.recordedTrack = [];
    state.geoWatchId = navigator.geolocation.watchPosition(
      (pos) => {
        if (state.runPaused || document.getElementById("opt-simulate-gps").checked) return;
        const pt = [pos.coords.latitude, pos.coords.longitude];
        if (!state.recordedTrack.length) {
          state.recordedTrack.push(pt);
          state.layers.runRunnerMarker.setLatLng(pt);
          state.maps.run.panTo(pt);
          return;
        }
        const last = state.recordedTrack[state.recordedTrack.length - 1];
        const delta = haversineMeters(last, pt);
        // Filtrar ruido GPS (< 4 m) o saltos irreales (> 80 m)
        if (delta >= 4 && delta <= 80) {
          state.recordedTrack.push(pt);
          state.runDistanceKm += delta / 1000;
          state.layers.runRunnerMarker.setLatLng(pt);
          state.maps.run.panTo(pt);
        }
      },
      () => {},
      { enableHighAccuracy: true, maximumAge: 2000, timeout: 10000 }
    );
  }

  state.runTimer = setInterval(() => {
    if (state.runPaused) return;
    const simulate = document.getElementById("opt-simulate-gps").checked;

    if (simulate) {
      const coords = route.coordinates;
      if (!state.recordedTrack.length) state.recordedTrack.push(coords[0]);
      if (state.simIndex < coords.length - 1) {
        const stepPts = Math.max(1, Math.floor(coords.length / 24));
        const targetIdx = Math.min(coords.length - 1, state.simIndex + stepPts);
        let deltaKm = 0;
        while (state.simIndex < targetIdx) {
          const prev = coords[state.simIndex];
          state.simIndex++;
          const next = coords[state.simIndex];
          deltaKm += haversineMeters(prev, next) / 1000;
          state.recordedTrack.push(next);
        }
        state.runDistanceKm += deltaKm;
        const jitter = 0.97 + Math.random() * 0.06;
        state.runElapsedSec += Math.max(8, Math.round(deltaKm * targetPaceSec * jitter));
        state.layers.runRunnerMarker.setLatLng(coords[state.simIndex]);
      } else {
        state.runDistanceKm = route.exact_distance_km;
        finishRunMode();
        return;
      }
    } else {
      state.runElapsedSec += 1;
    }

    const displayKm = simulate ? Math.min(route.exact_distance_km, state.runDistanceKm) : state.runDistanceKm;
    document.getElementById("live-km").textContent = displayKm.toFixed(2);
    document.getElementById("live-time").textContent = formatMMSS(state.runElapsedSec);
    if (displayKm >= 0.05) {
      const paceSec = Math.round(state.runElapsedSec / displayKm);
      document.getElementById("live-pace").textContent = formatMMSS(Math.min(900, Math.max(180, paceSec)));
    } else {
      document.getElementById("live-pace").textContent = "--:--";
    }
  }, 1000);
}

function finishRunMode() {
  if (state.runTimer) {
    clearInterval(state.runTimer);
    state.runTimer = null;
  }
  if (state.geoWatchId !== null && navigator.geolocation) {
    navigator.geolocation.clearWatch(state.geoWatchId);
    state.geoWatchId = null;
  }
  const route = state.currentRoute;
  const isSimulated = document.getElementById("opt-simulate-gps").checked;
  const fullTrack = state.recordedTrack.length >= 4 && !isSimulated ? state.recordedTrack : route.coordinates;
  const obf = obfuscateTrackOnDevice(fullTrack, 250);
  state.lastObfuscation = obf;

  const [pMin, pSec] = (route.ai_prescription.target_pace_min_km || "05:20").split(":").map(Number);
  const targetPaceSec = (pMin || 5) * 60 + (pSec || 20);

  const realKm = Number(state.runDistanceKm.toFixed(2));
  let finalKm = realKm;
  let finalSec = Math.max(1, state.runElapsedSec);
  if (isSimulated) {
    if (realKm < 0.8) {
      finalKm = Math.min(route.exact_distance_km, Math.max(1.25, Number((route.exact_distance_km * 0.4).toFixed(2))));
      finalSec = Math.round(finalKm * targetPaceSec);
    }
  }
  const paceStr = finalKm >= 0.05 ? formatMMSS(Math.round(finalSec / finalKm)) : "00:00";

  state.pendingSummary = {
    distance_km: Math.max(0.1, finalKm),
    duration_sec: Math.max(30, finalSec),
    avg_pace_min_km: paceStr === "00:00" ? route.ai_prescription.target_pace_min_km : paceStr,
    trimmed_points_count: obf.trimmedCount,
    canSave: finalKm >= 0.1,
  };

  document.getElementById("goal-complete-block").style.display = "block";
  document.getElementById("history-only-header").style.display = "none";
  document.getElementById("sum-km").textContent = `${finalKm.toFixed(2)} km`;
  document.getElementById("sum-time").textContent = formatMMSS(finalSec);
  document.getElementById("sum-pace").textContent = paceStr;
  document.getElementById("privacy-trim-banner").textContent =
    "🔒 Inicio y fin ocultos en un radio de 250 m para cuidar tu privacidad.";

  const saveBtn = document.getElementById("btn-save-session");
  if (finalKm < 0.1) {
    saveBtn.disabled = true;
    setBanner(
      "summary-feedback",
      "info",
      "<span>No se registró desplazamiento GPS (&lt; 100 m). Salí a correr con GPS activo o tildá 'Modo Demo' para simular.</span>"
    );
  } else {
    saveBtn.disabled = false;
    setBanner("summary-feedback", null, "");
  }
  showScreen("screen-summary");
  if (state.tour.active && state.tour.step === 2) {
    renderTourStep(3);
  }

  if (!state.maps.summary) {
    state.maps.summary = createOsmMap("map-summary", fullTrack[0], 14);
    state.layers.summaryGroup = L.layerGroup().addTo(state.maps.summary);
  }
  state.layers.summaryGroup.clearLayers();

  // Tramos recortados (en gris punteado — jamás salen del dispositivo)
  if (obf.trimmedTrackStart.length > 1) {
    L.polyline(obf.trimmedTrackStart, { color: "#9AA59E", weight: 4, dashArray: "4 6" }).addTo(state.layers.summaryGroup);
  }
  if (obf.trimmedTrackEnd.length > 1) {
    L.polyline(obf.trimmedTrackEnd, { color: "#9AA59E", weight: 4, dashArray: "4 6" }).addTo(state.layers.summaryGroup);
  }
  // Tramo seguro anonimizado (verde musgo)
  const mainPoly = L.polyline(obf.safeTrack.length > 1 ? obf.safeTrack : fullTrack, {
    color: "#264335",
    weight: 5,
  }).addTo(state.layers.summaryGroup);

  setTimeout(() => {
    state.maps.summary.invalidateSize();
    state.maps.summary.fitBounds(mainPoly.getBounds(), { padding: [16, 16] });
  }, 100);
}

/* ==================== PANTALLA 4: GUARDAR SESIÓN OFUSCADA ==================== */
async function saveSession() {
  const route = state.currentRoute;
  const sum = state.pendingSummary;
  if (!route || !sum) return;

  const btn = document.getElementById("btn-save-session");
  btn.disabled = true;

  const payload = {
    user_id: getActiveUserId(),
    route_id: route.route_id,
    zone_name: route.zone_name,
    distance_km: sum.distance_km,
    duration_sec: sum.duration_sec,
    avg_pace_min_km: sum.avg_pace_min_km,
    elevation_gain_m: route.elevation_gain_m,
    shade_coverage_pct: route.shade_coverage_pct,
    rpe_score: state.selectedRpe,
    obfuscation_applied_m: 250,
    trimmed_points_count: sum.trimmed_points_count,
  };

  try {
    const resp = await fetch("/api/v1/sessions/complete", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error(`Error al guardar (HTTP ${resp.status})`);
    const data = await resp.json();
    setBanner("summary-feedback", "info", `<span>✓ ${data.next_calibration_note}</span>`);
    await loadHistory();
    if (state.tour.active && state.tour.step === 3) {
      renderTourStep(4);
    }
    return true;
  } catch (err) {
    setBanner("summary-feedback", "error", err.message || "Error al sincronizar la sesión.");
    return false;
  } finally {
    btn.disabled = false;
  }
}

const EFFORT_LABELS = {
  1: "😌 Muy fácil",
  2: "🙂 Cómodo",
  3: "😊 Equilibrado",
  4: "😅 Exigente",
  5: "🥵 Al límite",
};

async function loadHistory() {
  try {
    const resp = await fetch(`/api/v1/sessions?user_id=${encodeURIComponent(getActiveUserId())}`, {
      headers: authHeaders(),
    });
    if (!resp.ok) return;
    const rows = await resp.json();
    const container = document.getElementById("history-container");
    if (!rows.length) {
      container.innerHTML =
        `<div class="history-item" style="justify-content:center;color:#4F5D55;">Todavía no guardaste carreras. ¡Terminá tu primer recorrido para verlo acá!</div>`;
      return;
    }
    container.innerHTML =
      `<div style="font-size:11.5px;font-weight:700;color:#4F5D55;margin-top:4px;">TUS CARRERAS GUARDADAS (${rows.length})</div>` +
      rows
        .slice(0, 8)
        .map(
          (r) => `
          <div class="history-item">
            <div>
              <strong>${r.zone_name}</strong><br/>
              <span style="color:#4F5D55;">${r.distance_km} km · ${r.avg_pace_min_km}/km · 🌳 ${r.shade_coverage_pct}% sombra</span>
            </div>
            <span class="cache-badge">${EFFORT_LABELS[r.rpe_score] || "😊 Equilibrado"}</span>
          </div>`
        )
        .join("");
  } catch {
    // silencioso
  }
}

/* ==================== EVENTOS UI ==================== */
function bindEvents() {
  const updateKm = (val) => {
    state.km = Math.max(1.0, Math.min(25.0, Math.round(val * 2) / 2));
    document.getElementById("km-display").textContent = state.km.toFixed(1);
    document.getElementById("km-slider").value = state.km;
  };

  document.getElementById("km-minus").onclick = () => updateKm(state.km - 0.5);
  document.getElementById("km-plus").onclick = () => updateKm(state.km + 0.5);
  document.getElementById("km-slider").oninput = (e) => updateKm(parseFloat(e.target.value));

  document.querySelectorAll(".park-chip").forEach((chip) => {
    chip.onclick = () => {
      document.querySelectorAll(".park-chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      const [lat, lon] = chip.dataset.coords.split(",").map(Number);
      setBanner("home-feedback", null, "");
      setOriginPoint(lat, lon, chip.textContent.trim());
    };
  });

  async function runAddressSearch() {
    const q = document.getElementById("address-search").value.trim();
    const box = document.getElementById("search-results");
    if (q.length < 3) {
      setBanner("home-feedback", "error", "Escribí al menos 3 letras de una calle, parque o ciudad de Argentina.");
      return;
    }
    setBanner("home-feedback", "info", "<span>Buscando ubicación en OpenStreetMap Argentina...</span>");
    try {
      const resp = await fetch(`/api/v1/geocode?q=${encodeURIComponent(q)}`);
      if (!resp.ok) throw new Error("No se pudo buscar la dirección.");
      const data = await resp.json();
      setBanner("home-feedback", null, "");
      if (!data.results || !data.results.length) {
        box.className = "search-results";
        setBanner("home-feedback", "error", "No encontramos esa dirección en Argentina. Probá agregando la ciudad o provincia.");
        return;
      }
      box.innerHTML = data.results
        .map(
          (r) =>
            `<button class="search-result-btn" type="button" data-lat="${r.lat}" data-lon="${r.lon}" data-label="${r.label.replace(/"/g, "&quot;")}">📍 ${r.label}</button>`
        )
        .join("");
      box.className = "search-results open";
      box.querySelectorAll(".search-result-btn").forEach((b) => {
        b.onclick = () => {
          document.querySelectorAll(".park-chip").forEach((c) => c.classList.remove("active"));
          setOriginPoint(Number(b.dataset.lat), Number(b.dataset.lon), b.dataset.label);
          document.getElementById("address-search").value = b.dataset.label;
          box.className = "search-results";
        };
      });
    } catch (err) {
      setBanner("home-feedback", "error", err.message || "Error al consultar Nominatim.");
    }
  }

  document.getElementById("btn-search-addr").onclick = runAddressSearch;
  document.getElementById("address-search").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      runAddressSearch();
    }
  });

  document.getElementById("btn-gps").onclick = () => {
    if (!navigator.geolocation) {
      setBanner("home-feedback", "error", "Tu navegador no soporta geolocalización.");
      return;
    }
    setBanner("home-feedback", "info", "<span>Obteniendo tu ubicación GPS localmente (On-Device)...</span>");
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const lat = Number(pos.coords.latitude.toFixed(5));
        const lon = Number(pos.coords.longitude.toFixed(5));
        if (!isInArgentina(lat, lon)) {
          setBanner("home-feedback", "info", "<span>Tu GPS está fuera de Argentina; podés tocar cualquier punto del mapa o buscar una ciudad argentina.</span>");
          return;
        }
        document.querySelectorAll(".park-chip").forEach((c) => c.classList.remove("active"));
        setOriginPoint(lat, lon, "Mi ubicación GPS");
        setBanner("home-feedback", "info", "<span>✓ Punto de partida y clima SMN fijados en tu GPS actual (On-Device).</span>");
      },
      () => setBanner("home-feedback", "error", "No diste permiso de GPS; podés buscar tu ciudad/calle o tocar el mapa.")
    );
  };

  ["opt-shade", "opt-elev"].forEach((id) => {
    const inp = document.getElementById(id);
    inp.onchange = () => inp.parentElement.classList.toggle("active", inp.checked);
  });

  document.getElementById("btn-suggest").onclick = () => requestSuggestedRoute(0);
  document.getElementById("btn-alt-route").onclick = () =>
    requestSuggestedRoute((state.alternativeIndex + 1) % 3);
  document.getElementById("btn-back-home").onclick = () => showScreen("screen-home");
  document.getElementById("btn-recalc").onclick = () => showScreen("screen-home");
  document.getElementById("btn-start-run").onclick = startRunMode;
  document.getElementById("btn-view-history").onclick = async () => {
    document.getElementById("goal-complete-block").style.display = "none";
    document.getElementById("history-only-header").style.display = "block";
    await loadHistory();
    showScreen("screen-summary");
  };

  document.getElementById("btn-pause-run").onclick = () => {
    if (state.screenLocked) return;
    state.runPaused = !state.runPaused;
    document.getElementById("btn-pause-run").textContent = state.runPaused ? "▶" : "⏸";
  };

  document.getElementById("btn-lock-screen").onclick = () => {
    state.screenLocked = !state.screenLocked;
    document.getElementById("btn-lock-screen").textContent = state.screenLocked ? "Unlock" : "Lock";
    document.getElementById("btn-pause-run").style.opacity = state.screenLocked ? "0.4" : "1";
    document.getElementById("btn-finish-run").style.opacity = state.screenLocked ? "0.4" : "1";
  };

  document.getElementById("btn-finish-run").onclick = () => {
    if (state.screenLocked) return;
    finishRunMode();
  };

  document.querySelectorAll(".rpe-btn").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll(".rpe-btn").forEach((b) => b.classList.remove("selected"));
      btn.classList.add("selected");
      state.selectedRpe = Number(btn.dataset.rpe);
    };
  });

  document.getElementById("btn-save-session").onclick = saveSession;
  document.getElementById("btn-new-route").onclick = () => showScreen("screen-home");
}

function bindAuthEvents() {
  const tabLogin = document.getElementById("tab-login");
  const tabReg = document.getElementById("tab-register");
  const regFields = document.getElementById("register-fields");
  const submitBtn = document.getElementById("btn-auth-submit");

  tabLogin.onclick = () => {
    state.authMode = "login";
    tabLogin.classList.add("active");
    tabReg.classList.remove("active");
    regFields.style.display = "none";
    submitBtn.textContent = "Ingresar";
    setBanner("auth-feedback", null, "");
  };

  tabReg.onclick = () => {
    state.authMode = "register";
    tabReg.classList.add("active");
    tabLogin.classList.remove("active");
    regFields.style.display = "block";
    submitBtn.textContent = "Crear mi cuenta";
    setBanner("auth-feedback", null, "");
  };

  document.getElementById("auth-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const email = document.getElementById("auth-email").value.trim();
    const password = document.getElementById("auth-password").value;
    const fullName = document.getElementById("auth-name").value.trim();
    const runnerLevel = document.getElementById("auth-level").value;

    if (state.authMode === "register" && fullName.length < 2) {
      setBanner("auth-feedback", "error", "Ingresá tu nombre (mínimo 2 letras).");
      return;
    }

    submitBtn.disabled = true;
    setBanner("auth-feedback", "info", "<span>Validando credenciales...</span>");
    try {
      const endpoint = state.authMode === "register" ? "/api/v1/auth/register" : "/api/v1/auth/login";
      const body =
        state.authMode === "register"
          ? { email, password, full_name: fullName, runner_level: runnerLevel }
          : { email, password };
      const resp = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        if (resp.status === 409) {
          document.getElementById("auth-password").value = "";
        }
        throw new Error(data.detail || "No pudimos iniciar sesión.");
      }
      resetAuthForm({ switchToLogin: true });
      setAuthSession(data.access_token, data.user);
    } catch (err) {
      setBanner("auth-feedback", "error", err.message || "Error de autenticación.");
    } finally {
      submitBtn.disabled = false;
    }
  };

  document.getElementById("btn-demo-login").onclick = async () => {
    const btn = document.getElementById("btn-demo-login");
    btn.disabled = true;
    try {
      const resp = await fetch("/api/v1/auth/demo", { method: "POST" });
      const data = await resp.json();
      if (!resp.ok) throw new Error("No pudimos crear la sesión demo.");
      setAuthSession(data.access_token, data.user);
      startDemoTour(0);
    } catch (err) {
      setBanner("auth-feedback", "error", err.message);
    } finally {
      btn.disabled = false;
    }
  };

  document.getElementById("btn-logout").onclick = clearAuthSession;
  const replayBtn = document.getElementById("btn-replay-tour");
  if (replayBtn) {
    replayBtn.onclick = () => startDemoTour(0);
  }
}

/* ==================== TOUR INTERACTIVO (MODO DEMO) ==================== */
const DEMO_TOUR_STEPS = [
  {
    title: "1. Elegí tu punto de partida y distancia",
    desc: "Senda toma el clima real del SMN y te deja elegir cualquier calle, parque o ciudad de Argentina, los kilómetros y si priorizás sombra. Probemos una salida de 5 km en Bosques de Palermo.",
    highlight: ".km-box",
    primaryLabel: "Generar ruta de ejemplo →",
    secondaryLabel: null,
    onPrimary: async () => {
      state.km = 5.0;
      document.getElementById("km-display").textContent = "5.0";
      document.getElementById("km-slider").value = "5";
      document.getElementById("opt-shade").checked = true;
      document.getElementById("chip-shade").classList.add("active");
      document.querySelectorAll(".park-chip").forEach((c) => c.classList.remove("active"));
      const firstChip = document.querySelector(".park-chip");
      if (firstChip) firstChip.classList.add("active");
      setOriginPoint(-34.5665, -58.4195, "Bosques de Palermo");
      await requestSuggestedRoute(0);
    },
  },
  {
    title: "2. Ruta segura arbolada + Coach IA",
    desc: "Trazamos calles reales evitando zonas inseguras y priorizando sombra. Abajo, la IA (Gemini) calcula tu ritmo, hidratación y consejo según el clima actual. También podés probar otras 2 rutas alternativas.",
    highlight: ".ai-card",
    primaryLabel: "Simular carrera en vivo →",
    secondaryLabel: "🔄 Otra ruta",
    onSecondary: async () => {
      await requestSuggestedRoute((state.alternativeIndex + 1) % 3);
    },
    onPrimary: async () => {
      const simCheck = document.getElementById("opt-simulate-gps");
      if (simCheck) simCheck.checked = true;
      startRunMode();
    },
  },
  {
    title: "3. Seguimiento en vivo (simulado en demo)",
    desc: "Al salir a correr usa el GPS real de tu celular. En esta demo simulamos el avance sobre el mapa para mostrarte el punto en movimiento, el ritmo en vivo y los controles de pausa y bloqueo.",
    highlight: "#map-run",
    primaryLabel: "Terminar y ver privacidad →",
    secondaryLabel: null,
    onPrimary: async () => {
      finishRunMode();
    },
  },
  {
    title: "4. Privacidad de 250 m y cómo te sentiste",
    desc: "Antes de guardar, Senda recorta los primeros y últimos 250 m (línea gris punteada) en tu propio celular para no revelar tu casa. Elegí tu sensación de esfuerzo para calibrar la próxima salida.",
    highlight: ".rpe-card",
    primaryLabel: "Guardar en historial →",
    secondaryLabel: null,
    onPrimary: async () => {
      await saveSession();
    },
  },
  {
    title: "5. ¡Listo! Ya conocés cómo funciona Senda",
    desc: "Tu carrera de prueba ya aparece abajo en 'Tus carreras guardadas'. Ahora podés explorar libremente cualquier ciudad de Argentina, revisar la Telemetría IA arriba o crear tu cuenta gratuita.",
    highlight: "#history-container",
    primaryLabel: "Explorar libremente",
    secondaryLabel: "Crear mi cuenta",
    onSecondary: async () => {
      stopDemoTour({ restoreHome: false });
      clearAuthSession();
      const tabReg = document.getElementById("tab-register");
      if (tabReg) tabReg.click();
    },
    onPrimary: async () => {
      stopDemoTour({ restoreHome: true });
    },
  },
];

function clearTourHighlights() {
  document.querySelectorAll(".tour-highlight").forEach((el) => el.classList.remove("tour-highlight"));
}

function renderTourStep(stepIdx) {
  const bar = document.getElementById("demo-tour-bar");
  const step = DEMO_TOUR_STEPS[stepIdx];
  if (!bar || !step) return;

  state.tour.active = true;
  state.tour.step = stepIdx;
  bar.style.display = "block";

  document.getElementById("demo-tour-badge").textContent =
    `🧭 MODO DEMO · Paso ${stepIdx + 1} de ${DEMO_TOUR_STEPS.length}`;
  document.getElementById("demo-tour-title").textContent = step.title;
  document.getElementById("demo-tour-desc").textContent = step.desc;

  const dotsEl = document.getElementById("demo-tour-dots");
  dotsEl.innerHTML = DEMO_TOUR_STEPS.map((_, idx) => {
    const cls = idx === stepIdx ? "active" : idx < stepIdx ? "done" : "";
    return `<span class="demo-tour-dot ${cls}"></span>`;
  }).join("");

  const priBtn = document.getElementById("demo-tour-next");
  priBtn.textContent = step.primaryLabel;
  priBtn.disabled = false;

  const secBtn = document.getElementById("demo-tour-secondary");
  if (step.secondaryLabel) {
    secBtn.textContent = step.secondaryLabel;
    secBtn.style.display = "inline-block";
    secBtn.disabled = false;
  } else {
    secBtn.style.display = "none";
  }

  clearTourHighlights();
  if (step.highlight) {
    const target = document.querySelector(step.highlight);
    if (target) {
      target.classList.add("tour-highlight");
    }
  }
  bar.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function startDemoTour(stepIdx = 0) {
  if (stepIdx === 0) {
    showScreen("screen-home");
  }
  renderTourStep(stepIdx);
}

function stopDemoTour({ restoreHome = false } = {}) {
  state.tour.active = false;
  state.tour.busy = false;
  clearTourHighlights();
  const bar = document.getElementById("demo-tour-bar");
  if (bar) bar.style.display = "none";

  // Restaurar GPS real por defecto al salir del tour guiado
  const simCheck = document.getElementById("opt-simulate-gps");
  if (simCheck) simCheck.checked = false;

  if (restoreHome) {
    showScreen("screen-home");
  }
}

function bindTourEvents() {
  const closeBtn = document.getElementById("demo-tour-close");
  const nextBtn = document.getElementById("demo-tour-next");
  const secBtn = document.getElementById("demo-tour-secondary");

  if (closeBtn) {
    closeBtn.onclick = () => stopDemoTour({ restoreHome: false });
  }
  if (nextBtn) {
    nextBtn.onclick = async () => {
      if (state.tour.busy) return;
      const step = DEMO_TOUR_STEPS[state.tour.step];
      if (!step || !step.onPrimary) return;
      state.tour.busy = true;
      nextBtn.disabled = true;
      const prevLabel = nextBtn.textContent;
      nextBtn.textContent = "⏳ Cargando...";
      try {
        await step.onPrimary();
      } finally {
        state.tour.busy = false;
        if (state.tour.active && DEMO_TOUR_STEPS[state.tour.step] === step) {
          nextBtn.textContent = prevLabel;
          nextBtn.disabled = false;
        }
      }
    };
  }
  if (secBtn) {
    secBtn.onclick = async () => {
      if (state.tour.busy) return;
      const step = DEMO_TOUR_STEPS[state.tour.step];
      if (!step || !step.onSecondary) return;
      state.tour.busy = true;
      secBtn.disabled = true;
      try {
        await step.onSecondary();
      } finally {
        state.tour.busy = false;
        secBtn.disabled = false;
      }
    };
  }
}

window.addEventListener("DOMContentLoaded", () => {
  bindAuthEvents();
  bindEvents();
  bindTourEvents();
  restoreSessionOrShowLogin();
});
