# Deployment readiness

## Current status: free-tier demo path

`vercel.json` builds the existing Flask template into a static Vercel frontend. Set `DPD_API_BASE` to the HTTPS backend URL at build time. `render.yaml` describes a single free Docker web service running the current Flask backend and included model files; its health endpoint is `/api/health`.

The free Render service has no persistent disk and may sleep or restart. The browser UI therefore saves up to ten reports in that browser's local storage; this is not shared across devices. Active scan jobs are held in the backend process and can be lost if the free service restarts during a scan. A persistent backend database or durable queue needs a paid service or a separately connected free database with its own lifecycle limits. Do not describe the free-tier setup as production-grade durability.

The frontend build requires `DPD_API_BASE` and refuses to silently point production scans at localhost or the Vercel frontend itself.

## Backend and free-tier limits

This repository is a Flask application with local traditional ML artifacts, local OCR through Node/Tesseract.js, and a URL crawler that starts sandboxed Playwright Chromium. The model artifacts are small (about 1.4 MB for text and 0.12 MB for visual), but that does not include the native browser and its operating-system dependencies.

The Flask scanner runs as a container backend rather than a Vercel function. It loads the existing saved text and visual model artifacts, uses the existing OCR worker, and installs Playwright Chromium in the container. The process-local job store is suitable only for a single backend instance and a demo: a restart during a scan loses its job state.

Render's no-cost service may sleep or restart and has an ephemeral filesystem. The UI uses browser-local storage for saved reports. This is not a shared server-side history service and does not survive browser data clearing or transfer across devices. A durable queue or shared database requires separate infrastructure and may not remain free.

Before connecting Vercel, set its build variable `DPD_API_BASE` to the Render HTTPS URL. Set Render's `CORS_ORIGINS` to the exact Vercel domain and `TRUSTED_HOSTS` to the Render host. The frontend and backend must be deployed and tested together; a successful static build alone does not verify scanning.

## Local verification

Use the Python environment documented in `README.md`. Start Flask with `python app.py`, then open the configured local port. For URL scans, the host must have Playwright Chromium installed and permit its sandbox to start. The automated rendered-browser fixture is skipped when this host cannot start sandboxed Chromium; that is a blocked integration test, not a successful crawl test.

