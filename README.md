# SENDA — Plataforma Híbrida de Ruteo Geoespacial Bioclimático para Running en CABA

**Trabajo de Fin de Ciclo · UTN FRBA (Centro de E-Learning — IA para Programadores · Nivel 2: Desarrollo de Software en Co-Work)**  
**Autora:** Giselle Analía Berrutti Alba

---

## Propósito

**Senda** resuelve la desconexión entre la planificación fisiológica del running urbano en la Ciudad Autónoma de Buenos Aires (CABA) y el entorno real: olas de calor, asfalto expuesto al sol, saturación peatonal en parques públicos e impacto articular.

La plataforma separa estrictamente:
- **Lógica 100% determinística:** Motor de Ruteo Bioclimático Multivariable con **pre-cómputo por cuadrantes H3 y 6 franjas horarias solares**, caché geoespacial multicapa (latencia `< 50 ms`), ingesta del **Servicio Meteorológico Nacional (SMN)** con respaldo abierto, matriz heurística de concurrencia y **ofuscación GPS *On-Device* de 250 m** (Ley N° 25.326).
- **Inferencia generativa acotada:** Prescripción fisiológica personalizada con **Google Gemini 3.5 Flash Lite** (*Free Tier*, `$0.00 USD`), delimitación XML anti Prompt Injection (`OWASP LLM01`), *Context Caching* y **Circuit Breaker (3.0 s)** con fallback determinístico local.

---

## Arquitectura del Motor Bioclimático

```mermaid
flowchart TB
    OSM["OpenStreetMap + Arbolado GCBA + DEM"] --> H3["Partición Cuadrantes H3 (CABA)"]
    SMN["API Pública SMN (Cron 30 min)"] --> WEIGHT["Pre-Cómputo Batch W(e, t)<br/>6 Franjas Solares + Concurrencia"]
    H3 --> WEIGHT
    WEIGHT --> CACHE["Caché Geoespacial Multicapa<br/>Capa 1: geo:weights | Capa 2: geo:routes"]
    APP["App Móvil PWA (Ofuscación 250m On-Device)"] --> API["FastAPI Monolito Modular<br/>Pydantic + Rate Limit OWASP API4"]
    API --> CACHE
    CACHE --> AI["Gemini 3.5 Flash Lite<br/>Caché IA + Circuit Breaker 3s"]
    AI --> APP
```

---

## Endpoints y Accesos

| Ruta | Descripción |
|---|---|
| `/` | App Móvil PWA Senda (4 pantallas oficiales, mapa Leaflet/OSM, Modo Carrera y ofuscación 250 m) |
| `/telemetry` | Dashboard en vivo de Auditoría de Silicio (latencias P50/P95, caché H3, tokens y Circuit Breaker) |
| `/docs` | Documentación interactiva Swagger / OpenAPI |
| `POST /api/v1/routes/suggest` | Ruteo bioclimático precomputado + prescripción IA |
| `POST /api/v1/sessions/complete` | Persistencia anonimizada post-carrera (RPE cerrado 1–5 + verificación ≥ 250 m) |
| `GET /api/v1/quadrants` | Estado precomputado de sombra por cuadrante H3 y franja horaria |
| `GET /api/v1/telemetry` | Métricas JSON de producción y trazas recientes |

---

## Ciberseguridad OWASP Implementada

- **OWASP LLM01 (Prompt Injection):** Escala gráfica cerrada RPE (1–5), validación estricta Pydantic, delimitadores XML `<contexto_atleta>`, directivas de sistema inmutables y salida forzada JSON Schema (`responseSchema`).
- **OWASP API3 (Gestión de Secretos):** Claves exclusivamente en `.env` / variables de entorno cloud, excluidas en `.gitignore`.
- **Privacidad / Ley N° 25.326:** Recorte matemático de los primeros y últimos 250 m ejecutado localmente en el navegador (*On-Device*) antes de enviar cualquier dato al servidor + aislamiento de Tenancy por `user_id`.
- **OWASP API4 (Rate Limiting & DoS Geoespacial):** Límite de peticiones por IP, cuota diaria de IA por usuario, pre-cómputo batch H3 y Circuit Breaker de 3 s.

---

## Ejecución Local

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Completar GEMINI_API_KEY
uvicorn app.main:app --reload --port 8000
```

Ejecutar suite de tests automatizados:

```bash
pytest -v
```

---

## Despliegue en Producción ($0.00 USD — Vercel + PostgreSQL Neon/Supabase)

El repositorio está listo para despliegue serverless instantáneo (sin *cold starts* de 1 minuto) en **Vercel** (`vercel.json` + `api/index.py`) y también conserva `render.yaml`:
1. Importar `https://github.com/gberrutti/senda` en **Vercel** (`vercel.com/new`).
2. Configurar en *Environment Variables*:
   - `GEMINI_API_KEY` (Google AI Studio Free Tier)
   - `GEMINI_PRIMARY_MODEL=gemini-3.5-flash-lite`
   - `JWT_SECRET` (clave aleatoria larga para firmar tokens JWT)
   - `DATABASE_URL` *(opcional pero recomendado: cadena PostgreSQL gratuita de Neon o Supabase para persistencia permanente de cuentas e historial).*
3. Vercel despliega automáticamente en cada `git push` a `main`.
