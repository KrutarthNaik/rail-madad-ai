from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in sorted(ROOT.rglob("*")):
    if any(part in {".venv", "__pycache__", ".pytest_cache"} for part in path.parts):
        continue
    rel = path.relative_to(ROOT)
    indent = "  " * (len(rel.parts) - 1)
    print(f"{indent}{rel.name}{'/' if path.is_dir() else ''}")
