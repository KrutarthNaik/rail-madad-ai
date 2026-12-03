"""Create a consistent local SQLite + uploads backup archive.

Run from the project directory with the same environment as the app:
    python scripts/backup_local_data.py

This helper intentionally supports SQLite deployments only. PostgreSQL backups
should be made with the database provider's managed backup/export facility.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.config import get_settings


def sqlite_database_path(database_url: str) -> Path:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        raise SystemExit(
            "This backup command supports SQLite only. Use your PostgreSQL provider's "
            "managed backup/export tool for PostgreSQL databases."
        )
    if url.database in (None, "", ":memory:"):
        raise SystemExit("A file-backed SQLite database is required for backups.")
    path = Path(url.database)
    return path.resolve()


def snapshot_database(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise SystemExit(f"SQLite database does not exist: {source}")
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(destination)
    try:
        src.backup(dst)
        dst.commit()
    finally:
        with closing(src), closing(dst):
            pass


def create_backup(output_dir: Path) -> Path:
    settings = get_settings()
    database_path = sqlite_database_path(settings.database_url)
    upload_dir = settings.upload_dir
    if upload_dir.resolve() == output_dir.resolve() or upload_dir.resolve() in output_dir.resolve().parents:
        raise SystemExit("Backup output must not be inside the uploads directory.")

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_dir.mkdir(parents=True, exist_ok=True)
    archive_path = output_dir / f"rail-madad-backup-{timestamp}.zip"

    with tempfile.TemporaryDirectory(prefix="rail-madad-backup-") as temporary:
        temporary_dir = Path(temporary)
        database_snapshot = temporary_dir / "rail_madad.db"
        snapshot_database(database_path, database_snapshot)

        upload_snapshot = temporary_dir / "uploads"
        if upload_dir.exists():
            shutil.copytree(upload_dir, upload_snapshot, symlinks=False)
        else:
            upload_snapshot.mkdir()

        upload_files = [path for path in upload_snapshot.rglob("*") if path.is_file()]
        manifest = {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "database": "database/rail_madad.db",
            "uploads_directory": "uploads/",
            "upload_file_count": len(upload_files),
            "upload_bytes": sum(path.stat().st_size for path in upload_files),
            "encrypted": False,
        }

        try:
            with ZipFile(archive_path, "x", compression=ZIP_DEFLATED) as archive:
                archive.write(database_snapshot, "database/rail_madad.db")
                archive.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
                for path in upload_files:
                    archive.write(path, (Path("uploads") / path.relative_to(upload_snapshot)).as_posix())
        except Exception:
            archive_path.unlink(missing_ok=True)
            raise

    return archive_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up the local SQLite database and uploaded evidence.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("backups"),
        help="Directory for the backup archive (default: ./backups)",
    )
    args = parser.parse_args()
    archive_path = create_backup(args.output_dir.resolve())
    print(f"Backup created: {archive_path}")
    print("The archive is not encrypted. Store it somewhere access-controlled and encrypt it before off-device storage.")


if __name__ == "__main__":
    main()
