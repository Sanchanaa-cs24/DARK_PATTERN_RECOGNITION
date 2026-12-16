# Deployment readiness

## Current status: free-tier demo path

`vercel.json` builds the existing Flask template into a static Vercel frontend. Set `DPD_API_BASE` to the HTTPS backend URL at build time. `render.yaml` describes a single free Docker web service running the current Flask backend and included model files; its health endpoint is `/api/health`.

The free Render service has no persistent disk and may sleep or restart. The browser UI therefore saves up to ten reports in that browser's local storage; this is not shared across devices. Active scan jobs are held in the backend process and can be lost if the free service restarts during a scan. A persistent backend database or durable queue needs a paid service or a separately connected free database with its own lifecycle limits. Do not describe the free-tier setup as production-grade durability.

The frontend build requires `DPD_API_BASE` and refuses to silently point production scans at localhost or the Vercel frontend itself.

## Full-production limitations

This repository is a Flask application with local traditional ML artifacts, local OCR through Node/Tesseract.js, and a URL crawler that starts sandboxed Playwright Chromium. The model artifacts are small (about 1.4 MB for text and 0.12 MB for visual), but that does not include the native browser and its operating-system dependencies.

Vercel supports Flask on its Python runtime. Its documented standard Python bundle limit is 500 MB uncompressed, and its function duration depends on the plan (Hobby max 300 seconds; Pro/Enterprise up to 800 seconds, with a 1,800-second beta option). Those limits alone do not make this project deployable: this app stores scan jobs and report cache in process memory, uses a background `ThreadPoolExecutor` while the browser polls separate HTTP requests, saves history to local SQLite, and expects a sandbox-capable Chromium executable. Serverless requests can run on separate or recycled instances, so the current polling jobs and local history cannot be relied on to survive or be visible across invocations. The 50-page crawler can also exceed a single function's practical execution window.

## Deployment architecture needed

Keep the current Flask scanner as a long-running backend/container on a host that supports sandboxed Chromium, and put the public UI on Vercel only if the UI is separated into a static/client build. Add a durable queue and shared job store for scan status, a managed database for history, and object storage for screenshots/reports before presenting this as a multi-user production deployment. Configure the browser binary and OCR runtime explicitly on the backend. Preserve the existing SSRF checks and add production CORS origins only for the real UI domain.

No `vercel.json` rewrite is included: routing all Flask requests to a function would make the UI look deployable while leaving the in-memory polling jobs, SQLite history, browser binary, and scanner lifecycle unresolved. Do not deploy this directory to Vercel as a functioning scanner until the backend and storage architecture above is implemented and exercised in a Vercel preview plus its backend host.

## Local verification

Use the Python environment documented in `README.md`. Start Flask with `python app.py`, then open the configured local port. For URL scans, the host must have Playwright Chromium installed and permit its sandbox to start. The automated rendered-browser fixture is skipped when this host cannot start sandboxed Chromium; that is a blocked integration test, not a successful crawl test.

