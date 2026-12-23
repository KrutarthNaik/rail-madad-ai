# Rail Madad AI — Vercel Deployment Guide

> **Important Prototype Notice:** Rail Madad AI is an independent hackathon/demonstration prototype and is **not** officially affiliated with or integrated into Indian Railways / production Rail Madad systems. Journey lookups are disabled (`JOURNEY_PROVIDER=disabled`) or simulated (`JOURNEY_PROVIDER=mock`), SLA targets are demonstration targets, and the assistant uses a deterministic hybrid rule/state pipeline rather than a paid LLM.

---

## 1. Required Vercel Project Settings

| Setting | Recommended Value |
| :--- | :--- |
| **Framework Preset** | FastAPI / Other (auto-detected via `app/main.py` + `vercel.json`) |
| **Root Directory** | `.` (or `rail-madad-ai` if repo contains a nested project directory; ensure `vercel.json`, `requirements.txt`, `app/` sit at the Vercel Root Directory) |
| **Python Runtime** | `3.12` (pinned in `.python-version`) |
| **Build Command** | Leave empty / default |
| **Output Directory** | Leave empty / default |
| **Install Command** | Default (`pip install -r requirements.txt`) |
| **Function Config (`vercel.json`)** | `app/main.py` (`maxDuration: 60`, `includeFiles: "app/static/**"`) |

---

## 2. GitHub Repository Import

1. Sign in to the Vercel Dashboard and click **Add New → Project**.
2. Import the GitHub repository (`KrutarthNaik/rail-madad-ai`), confirm **Root Directory**, and keep **Include files outside the root directory** off unless required.
3. Add PostgreSQL and Private Blob storage integrations **before** promoting to production, and configure the required environment variables separately for **Production** and **Preview**.

---

## 3. PostgreSQL Database Setup (Neon / Vercel Marketplace)

Vercel Serverless Functions have no durable local SQLite storage; SQLite is explicitly blocked when `VERCEL=1`.

1. In your Vercel project, go to **Storage → Marketplace Database → Neon (Serverless Postgres)** (or connect an external TLS-enabled PostgreSQL database).
2. Use the **pooled** connection string with TLS (`?sslmode=require`) as `DATABASE_URL` (or Vercel Marketplace's `POSTGRES_URL`; e.g., `postgresql://user:pass@ep-pooler.region.aws.neon.tech/neondb?sslmode=require`).
3. Use a **separate** Neon branch/database for Preview deployments so Preview testing cannot alter Production complaints or accounts.
4. Optionally configure `DIRECT_DATABASE_URL` (Neon's **unpooled/direct** connection string; Vercel/Neon integrations may also inject `DATABASE_URL_UNPOOLED` or `POSTGRES_URL_NON_POOLING`) so DDL migrations bypass PgBouncer transaction pooling.
5. `app/database.py` binds SQLAlchemy on Vercel with `NullPool`, `connect_timeout=DB_CONNECT_TIMEOUT` (default `10s`), and `pool_pre_ping=True`. PostgreSQL migration locks and health checks apply transaction-local `lock_timeout` and `statement_timeout` via `set_config(..., true)` and guard DDL inside a single connection/transaction using `pg_advisory_xact_lock` (never holding a second pooled connection).
6. Cold starts run a fast read-only `schema_is_current()` check and skip migrations/backfills when tables and columns are already present. For controlled deployments outside serverless requests, set `RUN_MIGRATIONS_ON_STARTUP=false` and run:
   ```bash
   python scripts/migrate_db.py
   ```
   If `DATABASE_URL`/`POSTGRES_URL` is missing or unreachable on Vercel, module import and startup still succeed in degraded mode so `/` loads and `/api/health` returns a fast, sanitized HTTP `503` (never falling back to SQLite). Never reset or auto-seed production data.

---

## 4. Private Vercel Blob Configuration

1. Go to **Storage → Create Database → Blob** and set access mode to **Private** (never Public, because passenger evidence may contain sensitive or personal content).
2. Connect the store to both **Production** and **Preview** environments (separate stores recommended).
3. Vercel injects `BLOB_READ_WRITE_TOKEN` (and/or `BLOB_STORE_ID`); `validate_production_settings()` blocks startup if neither is configured when `VERCEL=1`.
4. All uploads use `access="private"` (`complaints/<complaint_id>/...`), size-checked within Vercel's **4.5 MB** hard request body limit (`MAX_UPLOAD_MB=4`). Downloads flow exclusively through authenticated API endpoint `/api/complaints/{complaint_id}/attachments/{attachment_id}` after ownership/RBAC verification.

---

## 5. Required Environment Variables

| Variable | Required? | Safe Example / Notes |
| :--- | :--- | :--- |
| `APP_ENV` | Mandatory | `production` (auto-defaults to `production` when `VERCEL=1`) |
| `DATABASE_URL` | Mandatory | `postgresql://USER:PASSWORD@HOST-pooler.neon.tech/DB?sslmode=require` |
| `DIRECT_DATABASE_URL` | Recommended | Unpooled direct Neon URL for migrations (auto-falls back to `DATABASE_URL_UNPOOLED` / `POSTGRES_URL_NON_POOLING`) |
| `RUN_MIGRATIONS_ON_STARTUP` | Optional | `auto` (default: fast skip when schema is current), `true`, or `false` (use `scripts/migrate_db.py`) |
| `DB_CONNECT_TIMEOUT`, `DB_POOL_TIMEOUT` | Optional | Seconds (`10` default) for connection/pool checkout timeouts |
| `DB_STATEMENT_TIMEOUT_MS`, `DB_LOCK_TIMEOUT_MS` | Optional | Milliseconds (`15000` / `10000` defaults) for PostgreSQL transaction-local timeouts |
| `SESSION_SECRET` | Mandatory | Random `>= 32` chars (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `SESSION_COOKIE_SECURE` | Mandatory | `true` |
| `ENABLE_HSTS` | Mandatory | `true` |
| `MAX_UPLOAD_MB` | Mandatory | `4` (must be `<= 4` on Vercel) |
| `ALLOWED_HOSTS` | Mandatory | Exact custom domains comma-separated (e.g. `railmadad.example.com`). Vercel auto-merges `VERCEL_URL`, `VERCEL_BRANCH_URL`, and `VERCEL_PROJECT_PRODUCTION_URL`. |
| `STAFF_USERNAME` | Initial Setup | `admin.ops` (bootstraps first enabled admin if none exists; may be removed after verification) |
| `STAFF_PASSWORD` | Initial Setup | Strong password (`>= 12` chars, non-placeholder) |
| `CRON_SECRET` | Recommended | Random `>= 16` chars (`Bearer` token for `/api/cron/sla`) |
| `BLOB_STORE_ID` / `BLOB_READ_WRITE_TOKEN` | Auto (Vercel Blob) | Provisioned by connecting Private Vercel Blob store |
| `VERCEL`, `VERCEL_URL`, `VERCEL_BRANCH_URL`, `VERCEL_PROJECT_PRODUCTION_URL` | Auto (Vercel) | Injected automatically by Vercel |
| `JOURNEY_PROVIDER` | Optional | `disabled` (default) or `mock` (clearly labelled demo journeys) |
| `ENABLE_CLIP`, `ENABLE_WHISPER`, `ENABLE_OCR`, `ENABLE_VIDEO_ANALYSIS` | Optional | Set `false` for `ENABLE_CLIP` / `ENABLE_WHISPER` on Vercel standard bundles |

---

## 6. Build and Deployment Instructions

1. Push changes to a preview branch first (or merge via PR) to inspect a Vercel **Preview** deployment before production release.
2. Vercel installs `requirements.txt` (`10` lightweight packages including `fastapi`, `sqlalchemy`, `psycopg[binary]`, `PyJWT`, `Pillow`, `vercel`) while `.vercelignore` excludes local DBs, `.venv`, tests, uploads, caches, and heavy ML scripts/requirements so the function package remains well below Vercel's 500 MB Python bundle limit.
3. Verify `/api/health` returns `200 OK` on Preview before promoting or deploying `main`.

---

## 7. Initial Administrator Account Setup

1. Set `STAFF_USERNAME` and a strong `STAFF_PASSWORD` (`>= 12` chars) before the first deployment boot.
2. On first startup, `bootstrap_admin()` creates that `admin` account with a PBKDF2-SHA256 hash (`310,000` iterations) inside a concurrency-safe transaction. It never overwrites passwords or re-enables disabled accounts on subsequent restarts.
3. Once signed in, use **Staff Access** in the Admin Control Centre to create individual department `staff` and `viewer` accounts. Optionally clear `STAFF_PASSWORD` after confirming admin access.

---

## 8. SLA Scheduling Configuration

`/api/cron/sla` supports both `GET` and `POST`, requires `Authorization: Bearer <CRON_SECRET>`, and runs `run_sla_escalations()` idempotently.

- **Vercel Hobby Plan Limitation:** Vercel Cron Jobs on Hobby run at most **once per day** (`"0 0 * * *"`) with jitter—too slow for 15-minute Critical or 60-minute High prototype targets.
- **Recommended Hobby Setup (External Scheduler):** Trigger `GET` or `POST https://<your-domain>/api/cron/sla` every 5–15 minutes using GitHub Actions scheduled workflows or an external uptime/cron runner (`Authorization: Bearer ${{ secrets.CRON_SECRET }}`), or trigger manually via Admin Control Centre → **Audit & SLA → Run SLA check**.
- **Vercel Pro Plan Option:** If upgraded to Pro, add `"crons": [{ "path": "/api/cron/sla", "schedule": "*/5 * * * *" }]` to `vercel.json`.

---

## 9. AI Capability Limitations and Configuration

- `requirements.txt` intentionally omits `torch`, `transformers`, `faster-whisper`, `pytesseract`, and `opencv-python-headless` (`requirements-ai.txt`) to keep cold starts fast and respect Vercel's Python bundle size limit.
- In standard Vercel deployments, `/api/config` honestly reports `clip_image_model_enabled`, `whisper_audio_transcription_enabled`, and binary runtime readiness as unavailable (`false`), falling back cleanly to rule-based classification, emergency priority rules, and human-review flagging (`manual_review_required=True`).
- The AI Assistant runs a deterministic, passenger-isolated 6-stage intent/context pipeline and does not use paid external LLM APIs.

---

## 10. Post-Deployment Verification Checklist

1. `GET /api/health` → `200 {"status": "ok", "database": "ok", ...}` (and `503` if DB unreachable).
2. `GET /api/auth/status` → `{"auth_configured": true, "staff_auth_configured": true, "admin_configured": true}`.
3. Register & log in as a passenger; submit a text + `< 4 MB` image complaint (`POST /api/complaints`); verify `RM-...` tracking timeline renders cleanly.
4. Reload `/`, open DevTools → Application → Service Workers, confirm `rail-madad-shell-v22` activates and `/api/*` requests are never stored in Cache Storage.
5. Sign in as Admin (`/api/staff/login`), inspect attachment preview/download (`/api/complaints/{id}/attachments/{att_id}`), test SLA check (`POST /api/admin/sla/run`), and verify cross-passenger isolation (`404` on foreign complaint IDs).
6. Test `/api/cron/sla`: `401` without Bearer token; `200` with `Bearer $CRON_SECRET`.

---

## 11. Troubleshooting Common Vercel Errors

- **`400 Invalid Host header`:** Add custom domain to `ALLOWED_HOSTS` (hostnames only, no `https://`).
- **`Unsafe production configuration: Persistent PostgreSQL DATABASE_URL...`:** Verify `DATABASE_URL` uses `postgresql://` or `postgresql+psycopg://` (never `sqlite:///`).
- **`413 Payload Too Large` on upload:** Ensure total multipart upload size per complaint/resolution is `<= 4 MB` (`MAX_UPLOAD_MB=4`). Vercel enforces a 4.5 MB platform request ceiling.
- **`503 Private media storage is not configured`:** Connect Private Blob store so `BLOB_READ_WRITE_TOKEN` or `BLOB_STORE_ID` is injected, and confirm store access mode is **Private**.
- **Stale frontend assets after deploy:** Served `/service-worker.js` with `Cache-Control: no-cache`; perform one hard refresh or wait for SW activation.

---

## 12. Database Backup and Rollback Procedures

- **Database Backups:** Enable Neon Point-in-Time Recovery (PITR) / snapshots in the Neon Console and take a branch/snapshot before schema changes. Avoid running `scripts/seed_sample_data.py` against production.
- **Application Rollback:** In Vercel Dashboard → **Deployments**, select the last verified green deployment → **Instant Rollback**. Since schema migrations are strictly additive (`ADD COLUMN IF NOT EXISTS`), prior application versions remain compatible with existing rows.

---

## 13. Known Prototype and Hosting Limitations

- **In-memory rate limiting:** `enforce_rate_limit()` operates per warm serverless instance, not globally across edge regions; enable Vercel WAF / Firewall rate rules for public production traffic.
- **Malware scanning:** Uploads verify extensions, MIME headers, binary magic signatures, and Pillow image integrity, but no antivirus/ClamAV engine is attached.
- **Auth scope:** No email password reset, MFA, or external railway SSO is implemented.
- **4.5 MB request cap & Range reads:** Videos/audio larger than `4 MB` require client-side compression or direct presigned upload architecture (not included in prototype scope); private Blob downloads buffer the `< 4 MB` object in memory prior to Range slicing.
