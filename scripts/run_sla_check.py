"""Idempotent SLA deadline check and automatic escalation CLI command."""

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import Base, SessionLocal, engine, migrate_sla_schema
from app.services.sla import run_sla_escalations


def main() -> int:
    Base.metadata.create_all(bind=engine)
    migrate_sla_schema()
    db = SessionLocal()
    try:
        result = run_sla_escalations(db, actor="sla_cli")
        print(json.dumps(result))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
