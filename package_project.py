"""Package the challenge source, generated dataset, and submission."""

from io import BytesIO
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parent
FILES = (
    "bot.py", "conversation_handlers.py", "dataset_tools.py", "demo.py", "server.py", "service.py",
    "verify.py", "judge_simulator.py", "run_judge.py", "package_project.py", "submission.jsonl", "README.md",
    "requirements.txt", "Dockerfile", ".dockerignore", "render.yaml",
)


def archive_bytes():
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED, compresslevel=9) as archive:
        files = [ROOT / name for name in FILES]
        for directory in ("dataset", "static"):
            files.extend(path for path in (ROOT / directory).rglob("*")
                         if path.is_file() and path.suffix in {".py", ".json", ".html", ".css", ".js"})
        for path in sorted(files):
            archive.write(path, Path("vera-magicpin-challenge") / path.relative_to(ROOT))
    return buffer.getvalue()


if __name__ == "__main__":
    destination = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "vera-magicpin-challenge.zip"
    destination.write_bytes(archive_bytes())
    print(destination)
