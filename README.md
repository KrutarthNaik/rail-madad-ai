# Rail Madad AI – Complaint Management Prototype

A hackathon-ready starter project for an AI-assisted railway grievance workflow. A passenger can submit text plus an image, video, or audio file. The backend extracts available evidence, suggests a category/severity/department, creates a complaint ID, and displays it in a staff dashboard.

> **Important:** This is an independent prototype, not an official Rail Madad application and not connected to production Indian Railways systems. It does not create real railway service requests. Confirm the actual department mapping, escalation policy, privacy rules, and integration process with the railway authorities before any pilot.

## Features included

- Passenger portal for text, image, video, and audio complaint submission.
- Train, coach, seat, journey, and optional passenger details.
- Complaint ID generation and SQLite persistence.
- Baseline text classification for cleanliness, coach maintenance, electrical, water supply, staff behaviour, security, catering, medical assistance, and other issues.
- Initial urgency scoring with explicit critical-keyword escalation suggestions.
- Suggested department routing (mapping is illustrative and must be validated by railway stakeholders).
- Optional CLIP zero-shot image classification, Whisper audio transcription, Tesseract OCR, and OpenCV video frame sampling.
- AI assistant for collecting missing details and providing preliminary guidance.
- Passenger complaint tracking by complaint ID and feedback submission.
- Staff dashboard with complaint filters, status updates, and human-review marking.
- Named staff accounts with admin, staff, and viewer roles, protected staff endpoints, and a recent activity audit trail.
- Passenger tracking responses limited to status and routing fields instead of returning complaint text or extracted media content.
- Analytics for category, severity, department, sentiment, and repeated train/coach/category patterns.
- Feedback sentiment baseline.
- FastAPI Swagger docs at `/docs`.

## 1. Requirements

- Python 3.10 or newer (3.11 recommended).
- pip and a terminal.
- Optional: FFmpeg / platform codecs for some audio/video formats; Tesseract OCR for OCR; sufficient RAM and disk for optional AI models.

## 2. Run locally

From the project folder:

### Windows (PowerShell)

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
.venv\Scripts\python scripts\manage_admin.py bootstrap
.venv\Scripts\python scripts\start_local.py --reload
```

Or run `uvicorn app.main:app --reload` directly from the project directory (`rail-madad-ai`). In local development (`APP_ENV=development`), a missing `SESSION_SECRET` is automatically generated and saved to `.env` on first startup without overwriting existing secrets.

To check authentication readiness or reset an existing administrator/staff password safely:

```powershell
.venv\Scripts\python scripts\manage_admin.py status
.venv\Scripts\python scripts\manage_admin.py reset-password --username <admin_username>
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` for the application and `http://127.0.0.1:8000/docs` for API documentation.

The database `rail_madad.db` and uploaded files in `uploads/` are created automatically on first run.

### Back up local SQLite data

From the project folder, run:

```powershell
.venv\Scripts\python scripts\backup_local_data.py
```

The command creates a timestamped ZIP in `backups/` containing a consistent SQLite snapshot, the current `uploads/` files, and a manifest. Keep the database and uploads in the same backup so complaint records and their evidence remain together. **The ZIP is not encrypted** and can contain sensitive complaint information; protect access to it and encrypt it before storing or transferring it off-device. This helper supports local SQLite only. For PostgreSQL, use the database provider's managed backup/export facility and back up private Blob evidence through its provider controls. Test a restore procedure on a separate copy before relying on backups for recovery.

### Host the prototype with Docker Compose

The container image runs as a non-root user. Compose keeps the SQLite database and uploaded evidence in persistent Docker volumes, uses one worker, restricts the service port to the host loopback interface, and requires production security settings.

1. Copy `.env.example` to `.env`.
2. Set `ALLOWED_HOSTS` to the public domain (hostnames only, comma-separated), choose a `STAFF_USERNAME`, set a strong `STAFF_PASSWORD` of at least 12 characters, and generate `SESSION_SECRET` with the command in the staff sign-in section below.
3. Start the service with:

   ```bash
   docker compose up --build -d
   ```

4. Put a TLS reverse proxy such as the one already provided by your hosting platform in front of `127.0.0.1:8000`. The Compose setup uses secure cookies and HSTS, so staff sign-in requires HTTPS. Keep one app instance and one worker when using the bundled SQLite database. Back up both Docker volumes (database and uploads) together.

The Compose setup is a single-server deployment recipe, not a managed cloud deployment. Its in-process rate limits are best-effort only; apply request limits at the reverse proxy too. Do not expose the service directly over plain HTTP on the public internet.

### Deploy to Vercel

Vercel can run the FastAPI app as a Function. This project includes `vercel.json` and Python 3.12 configuration. **Connect persistent storage before deploying:** Vercel Functions do not provide durable local SQLite or upload directories, so this Vercel mode requires PostgreSQL and a private Vercel Blob store. Complaint submissions without media can use PostgreSQL; media uploads are stored privately in Blob. The server receives files through a Function, so the Vercel upload cap is 4 MB (Vercel's request body limit is 4.5 MB).

1. Create/import this project in Vercel. Add a PostgreSQL database through Vercel Marketplace (for example, Neon) and connect it to the project. Set its pooled connection URL as `DATABASE_URL`.
2. Create a **private** Blob store and connect it to this project. The Python Blob SDK reads `BLOB_STORE_ID` and Vercel's project identity at runtime.
3. Set these Vercel environment variables for Production (and Preview if used):
   - `STAFF_USERNAME`: initial admin username.
   - `STAFF_PASSWORD`: strong initial admin password (12+ characters).
   - `SESSION_SECRET`: random value from `.venv\\Scripts\\python -c "import secrets; print(secrets.token_urlsafe(48))"`.
   - `DATABASE_URL`: pooled PostgreSQL URL supplied by the connected database.
   - `BLOB_STORE_ID`: supplied when the private Blob store is connected.
   - `ALLOWED_HOSTS`: the Vercel deployment hostname plus any custom domain, comma-separated. Vercel deployment hostnames are detected automatically, but configure the custom domain explicitly.
   - `MAX_UPLOAD_MB=4`.
4. Deploy from this project directory with the Vercel CLI: `vercel deploy --prod`.

Production startup rejects SQLite, missing PostgreSQL/Blob configuration, an absent active admin, weak session secrets, insecure cookies, or uploads over 4 MB. It creates the initial admin only on the first startup; the bootstrap credentials can then be removed from Vercel's environment after confirming the account works. Preview and Production should use separate database and Blob resources so preview traffic cannot alter production data.

Vercel's Python runtime currently runs this app as a serverless Function. Use the service for demonstration traffic, not as an offline installation. The current in-process rate limiter is per function instance and is not a substitute for shared rate limiting at scale.

### Load fictional sample complaints

To populate the Passenger, Staff, and Admin portals with an end-to-end showcase dataset, run this from the project folder:

```powershell
.venv\Scripts\python scripts\seed_sample_data.py
```

In addition to the baseline `RM-DEMO-0001` through `RM-DEMO-0010` cases, the seeder idempotently adds `RM-SHOW-*` showcase records without modifying existing accounts or passwords: passenger complaints across `Submitted`, `Assigned`, `In Progress`, `Under Review` (reopened), `Escalated` (critical/SLA overdue), `Resolved` (with synthetic before/after PNG evidence awaiting passenger confirmation), and `Closed` (with feedback and historical cohort resolution durations); staff work-queue assignments and pending duplicate suggestions (`INC-SHOW-202601`); and admin HITL AI corrections, low-confidence AI review items, department staff accounts, proactive maintenance recommendations, notifications, and audit logs. These records are fictional and should not be treated as real railway complaints.

### Use without an internet connection

The app runs locally: once Python and the project requirements are installed, configure a `SESSION_SECRET` and start the server with `uvicorn app.main:app --host 0.0.0.0 --port 8000`, then open `http://127.0.0.1:8000`. Passengers register or sign in before submitting and tracking complaints; each passenger can access only complaints tied to their account. A complaint needs a description or at least one attachment. Passengers can attach up to five image, audio, or video files within the configured combined upload limit; selected files can be previewed and removed before submission. Complaint submission, classification, storage, tracking, dashboard updates, and the rule-based assistant run on the local machine and do not need an internet connection. For multiple devices on the same offline Wi-Fi/LAN, open `http://<server-computer-local-IP>:8000` on each device; keep the server computer and server process running. The app shell is also cached in the browser after its first visit, but saving and retrieving complaints still requires the local server to be running.

The staff dashboard, complaint list, analytics, and status updates require staff sign-in. Copy `.env.example` to `.env`, set an initial admin `STAFF_USERNAME`, a `STAFF_PASSWORD` of at least 12 characters, and set `SESSION_SECRET` to a random value from:

```powershell
.venv\Scripts\python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Restart the server after changing `.env`. Passenger registration and staff sign-in require a `SESSION_SECRET` of at least 32 characters. On first startup, the app creates the configured admin account in the local database; passwords are stored as PBKDF2 hashes. Signed HS256 JWTs are held in HttpOnly, SameSite=Strict cookies. After signing in, an admin can create named accounts and assign one of three roles: **admin** (manage staff and complaints), **staff** (review and update complaints), or **viewer** (read-only dashboard). Disabling a staff user or changing their password revokes their current sessions. The initial `.env` credentials are used only to bootstrap the first account and are not used to overwrite an existing user.

The optional journey lookup validates the 10-digit PNR format but does not connect to an official railway service. `JOURNEY_PROVIDER=disabled` is the default, and passengers can always enter journey details manually. Set `JOURNEY_PROVIDER=mock` only for demonstrations; its clearly labelled sample values are fictional, are not sourced from railway records, and should be reviewed or replaced before submitting. No real provider, endpoint, or credentials are configured. PNR values are used only during lookup, masked in the response, and are not stored with complaints.

`SESSION_COOKIE_SECURE=false` is for local HTTP demos; use HTTPS and set it to `true` for any HTTPS deployment. This is still a prototype security implementation: it has no external identity provider, password recovery, MFA, or centralized audit-log protection.

Install Python packages before going offline. Optional CLIP and Whisper models must also already be present in their local model caches; this app is configured not to download model files at runtime. If they are missing, text classification and complaint storage still work, while those optional media analysis features report unavailable. Google Fonts were removed so the interface uses fonts installed on the device.

## 3. AI capabilities and honest demo behaviour

The default installation is intentionally lightweight. It uses a keyword-based baseline for complaint text and any extracted transcript/OCR text. A media upload with no readable text and with visual/audio models disabled is saved, but its result has low confidence and requires manual review. Do not present baseline output as a trained model or claim its illustrative confidence is a measured accuracy score.

Optional model setup:

```bash
pip install -r requirements-ai.txt
```

Install the Tesseract application separately if OCR is required, then make sure `tesseract` is on your PATH.

Copy `.env.example` to `.env` and choose the capabilities you want:

```dotenv
ENABLE_CLIP=true
CLIP_MODEL_ID=openai/clip-vit-base-patch32
ENABLE_WHISPER=true
WHISPER_MODEL_SIZE=base
ENABLE_OCR=true
TESSERACT_CMD=
ENABLE_VIDEO_ANALYSIS=true
AI_LOCAL_FILES_ONLY=true
```

- **CLIP:** Uses `openai/clip-vit-base-patch32` for zero-shot image labels over decoded pixel data. Weights must already be available locally (`AI_LOCAL_FILES_ONLY=true` disables runtime downloads). Pre-cache once while online: `python -c "from transformers import CLIPModel, CLIPProcessor; CLIPProcessor.from_pretrained('openai/clip-vit-base-patch32'); CLIPModel.from_pretrained('openai/clip-vit-base-patch32')"`.
- **Whisper:** Uses `faster-whisper` (`base` multilingual model by default on CPU `int8`) to translate supported speech into English for baseline classification. Pre-cache once while online: `python -c "from faster_whisper import WhisperModel; WhisperModel('base', device='cpu', compute_type='int8')"`.
- **OCR:** Uses `pytesseract` with EXIF rotation correction and grayscale autocontrast; install the Tesseract system executable and ensure `tesseract` is on `PATH` (or set `TESSERACT_CMD`).
- **Video:** OpenCV samples up to `MAX_VIDEO_FRAMES` interior representative frames, deduplicates near-identical frames, and sends sampled frames to CLIP/OCR.
- **Smoke test:** Run `.venv\Scripts\python scripts\smoke_test_ai_inference.py` (pass `--image`, `--audio`, `--video`, or `--require-real-models`) to verify which modalities execute real inference vs fallback on your machine.

If an optional package, local model, system dependency, or media decoder is unavailable, the service records a processing note and continues where possible. Passengers can review the extracted text and suggested category, severity, department, and summary before submitting. Confidence values are rule-based triage signals, not measured model accuracy; uncertain predictions are marked for human review.

### SLA targets and scheduled automatic escalation

Default prototype SLA targets are **Critical: 15 min**, **High: 60 min**, **Medium: 4 hours (240 min)**, and **Low: 24 hours (1440 min)** (configurable via `SLA_*_MINUTES` in `.env` or by an admin via `/api/admin/sla-policy`). **These are demonstration targets only, not official Indian Railways response guarantees.**

The SLA check job (`scripts/run_sla_check.py` and `/api/cron/sla`) is idempotent and excludes `Resolved` and `Closed` complaints. **Automatic escalation only runs when an external scheduler is configured and verified:**

- **Local (Windows Task Scheduler / cron):** Run `.venv\Scripts\python scripts\run_sla_check.py` (or `python scripts/run_sla_check.py` in a cron entry such as `*/5 * * * *`) every 1–5 minutes.
- **Docker Compose:** Schedule `docker compose exec -T rail-madad-ai python scripts/run_sla_check.py` via host `cron` or a `systemd` timer every 1–5 minutes.
- **Serverless / Vercel:** Set a strong `CRON_SECRET` (16+ characters) in Vercel environment variables and configure a cron job (Vercel Cron or external scheduler) to call `POST /api/cron/sla` with header `Authorization: Bearer <CRON_SECRET>`.

## 4. Test the application

```bash
pip install pytest
pytest -q
```

Quick API checks:

```bash
curl http://127.0.0.1:8000/api/health
curl http://127.0.0.1:8000/api/analytics
```

Example text-only complaint (multipart form):

```bash
curl -X POST http://127.0.0.1:8000/api/complaints \
  -F "train_number=12951" \
  -F "coach_number=B2" \
  -F "description=The washroom is dirty and there is no water in the tap"
```

The response contains a generated `complaint_id`. Use it to look up the complaint:

```bash
curl http://127.0.0.1:8000/api/complaints/RM-YYYYMMDD-ABC123
```

## 5. Main API endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/health` | Health check |
| GET | `/api/config` | Public configuration and optional AI status |
| POST | `/api/staff/login` | Sign in to the staff console |
| POST | `/api/staff/logout` | Sign out of the staff console |
| GET/POST | `/api/staff/users` | List or create named staff accounts (admin only) |
| PATCH | `/api/staff/users/{username}` | Change a staff role, password, or enabled status (admin only) |
| GET | `/api/audit` | Read recent staff actions (staff only) |
| POST | `/api/complaints` | Submit text/media complaint |
| GET | `/api/complaints` | List and filter complaints |
| GET | `/api/complaints/{complaint_id}` | Track a complaint |
| PATCH | `/api/complaints/{complaint_id}/status` | Staff status / assignment update |
| POST | `/api/complaints/{complaint_id}/feedback` | Save passenger feedback and sentiment |
| GET | `/api/analytics` | Dashboard metrics and recurring patterns |
| POST | `/api/chatbot` | Preliminary assistant response |

## 6. Project structure

```text
rail-madad-ai/
├── app/
│   ├── main.py                   # FastAPI routes and application startup
│   ├── config.py                 # Environment settings
│   ├── database.py               # SQLAlchemy engine and session
│   ├── models.py                 # Complaint database model
│   ├── schemas.py                # Request/response validation
│   ├── services/
│   │   ├── ai_pipeline.py        # Multimodal orchestration and optional CLIP
│   │   ├── audio.py              # Optional Whisper transcription
│   │   ├── classifier.py         # Category and urgency baseline
│   │   ├── media.py              # Image metadata, OCR, video frames
│   │   ├── routing.py             # Department routing rules
│   │   ├── analytics.py          # Metrics, recurring patterns, sentiment
│   │   └── chatbot.py            # Passenger assistant logic
│   └── static/
│       ├── index.html            # Frontend structure
│       ├── styles.css            # Responsive styling
│       └── app.js                # Frontend API calls and interactions
├── tests/                        # Unit tests
├── scripts/                      # Helper scripts
├── requirements.txt
├── requirements-ai.txt
├── .env.example
├── Dockerfile
└── docker-compose.yml
```

## 7. Suggested next development steps for SIH

1. **Create a labelled dataset:** Use consented and appropriately licensed sample images/audio/videos, labelled by category, severity, language, and the correct destination department. Include a `not sure / other` class.
2. **Evaluate each modality separately:** Report per-class precision, recall, F1-score, confusion matrix, and false-negative rate for critical complaints. Split train/test data by source/train/coach where possible to reduce leakage.
3. **Improve urgency policy:** Have railway domain experts define the severity rubric. Critical rules should use conservative escalation and must not depend on visual confidence alone.
4. **Add human-in-the-loop controls:** Let staff correct category, severity, department, and OCR/transcript details. Store corrections as labelled examples for future retraining.
5. **Complete production safeguards:** Add an approved retention/deletion schedule, encrypted backups and storage, malware scanning, consent notices, centralized/tamper-resistant audit logs, and externally enforced rate limits before real-world use.
6. **Integrate only through approved interfaces:** Obtain official API specifications, credentials, and approval. Until then, demonstrate against a mock Rail Madad adapter and clearly label it as simulated.
7. **Measure real outcomes:** Compare end-to-end registration time and resolution time against a defined baseline. Measure satisfaction and routing correction rates, not just model accuracy.

## 8. Known limitations

- The default classifier is a transparent keyword baseline, not a trained railway-specific model.
- Optional CLIP classification is zero-shot and can confuse visually similar categories. It is not a validated railway safety detector.
- OCR may fail on blur, glare, low resolution, or multilingual signage.
- Audio transcription quality depends on language, noise, accent, codec, and model size. The default app does not automatically translate every Indian language.
- The sentiment detector uses simple keyword matching and is only a demonstration.
- The dashboard contains only records stored in this local prototype database.
- Metadata can be absent, stripped, or inaccurate. GPS is not assumed to represent the train's current location.
- Staff authentication and role checks are implemented, but this prototype has no MFA, password recovery, managed identity provider, approved retention schedule, malware scanning, or centralized audit-log protection. Do not use real passenger personal information until those controls and railway privacy requirements are reviewed.

## Licence

Use and adapt for educational and hackathon prototyping. Add your institution/team's preferred licence before publishing publicly.
