"""Copy only this feature's synthetic fixtures/results and verification logs."""
import json
import shutil
from pathlib import Path

root = Path(__file__).resolve().parents[1]
destination = root / "docs" / "reviews" / "2026-12-14-document-parsing-assets"
destination.mkdir(parents=True, exist_ok=True)
evaluation = root / ".data" / "parser-evaluation"
for backend in ("structure", "vl"):
    report = json.loads((evaluation / f"{backend}-report.json").read_text())
    report["timing_note"] = "CPU wall time; first file includes model initialization and possibly downloads"
    for row in report["results"]:
        path = evaluation / f"{backend}-{row['file']}.json"
        if path.exists():
            blocks = json.loads(path.read_text())["blocks"]
            text = "\n".join(block["content"] for block in blocks)
            row["has_350_after_whitespace_normalization"] = "350" in "".join(text.split())
    (destination / f"{backend}-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
for name in ("http-smoke-report.json", "structure-table.pdf.json", "vl-scan.pdf.json"):
    shutil.copyfile(evaluation / name, destination / name)
for name in ("api-tests-final", "parser-tests-final", "web-tests-final", "web-build-final"):
    shutil.copyfile(Path("/tmp") / f"ai-fullstack-{name}.log", destination / f"{name}.log")
print(destination)
