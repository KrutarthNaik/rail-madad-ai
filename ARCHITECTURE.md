# System Architecture

## High-level component flow

```mermaid
flowchart TD
    A[Passenger web portal] --> B[FastAPI upload endpoint]
    B --> C[File validation and storage]
    C --> D{Media type}
    D -->|Image| E[Metadata + optional OCR + optional CLIP]
    D -->|Video| F[OpenCV frame sampling + optional CLIP/OCR]
    D -->|Audio| G[Optional faster-whisper translation to English]
    D -->|Text| H[Complaint text]
    E --> I[Evidence aggregation]
    F --> I
    G --> I
    H --> I
    I --> J[Category and urgency classifier]
    J --> K[Department routing rules]
    K --> L[Complaint record in SQLite]
    L --> M[Staff dashboard and status updates]
    L --> N[Analytics and recurring-pattern summaries]
    M --> O[Passenger status tracking and feedback]
    O --> N
```

## Backend layers

- **API layer (`app/main.py`):** validates requests, accepts uploads, exposes complaint, chatbot, feedback, status and analytics endpoints.
- **Persistence (`app/database.py`, `app/models.py`):** SQLAlchemy ORM with SQLite by default. Switch `DATABASE_URL` to PostgreSQL for a deployment-oriented setup.
- **AI orchestration (`app/services/ai_pipeline.py`):** calls the modality-specific extractors, combines evidence and invokes the classifier.
- **AI adapters:** `media.py` handles EXIF/OCR/video frames; `audio.py` handles optional speech translation; CLIP inference is isolated in `ai_pipeline.py`.
- **Decision logic (`classifier.py`, `routing.py`):** produces a suggested category, severity and department. It is intentionally replaceable with a model trained on reviewed railway complaint data.
- **Analytics (`analytics.py`):** calculates metrics directly from the prototype database and finds repeated train/coach/category combinations.
- **Frontend (`app/static`):** static HTML/CSS/JavaScript served by FastAPI; no separate Node build is required.

## Design safeguards

1. Classifications and department assignments are suggestions, not authoritative railway decisions.
2. Critical words trigger an emergency-control recommendation, but the interface also tells passengers to contact railway staff / appropriate emergency channels immediately.
3. A media upload with no available model evidence is marked low-confidence for manual review rather than silently inventing a category.
4. The demo stores uploaded files locally and does not expose them through a public static route.
5. Real integration requires approved official APIs, authenticated roles, access controls, audit trails and data-retention rules.
