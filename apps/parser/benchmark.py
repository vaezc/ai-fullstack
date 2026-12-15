"""Reproducible Chinese fixtures; no private files or cloud OCR calls."""
import json
import sys
import time
from importlib.metadata import version
from pathlib import Path

import pymupdf as fitz

from server import parse_bytes

OUTPUT = Path(__file__).resolve().parents[2] / ".data" / "parser-evaluation"


def make_fixtures():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for kind in ("scan", "table", "screenshot"):
        doc = fitz.open()
        page = doc.new_page(width=595, height=842)
        page.insert_text((48, 60), "差旅报销制度（合成测试资料）", fontname="china-s", fontsize=20)
        page.insert_text((48, 110), "员工前往武汉出差，住宿费每晚不超过350元。", fontname="china-s", fontsize=16)
        if kind == "table":
            for row, values in enumerate((("城市", "住宿上限", "餐补"), ("武汉", "350元/晚", "80元/天"), ("上海", "500元/晚", "100元/天"))):
                for col, value in enumerate(values):
                    rect = fitz.Rect(48 + col * 160, 150 + row * 55, 208 + col * 160, 205 + row * 55)
                    page.draw_rect(rect)
                    page.insert_text((rect.x0 + 10, rect.y0 + 32), value, fontname="china-s", fontsize=16)
        else:
            page.insert_text((48, 160), "报销须在返回后15个工作日内提交发票。", fontname="china-s", fontsize=16)
        pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5))
        if kind == "screenshot":
            pix.save(str(OUTPUT / "screenshot.png"))
        else:
            # Image-only PDFs force real OCR, rather than embedded text extraction.
            scanned = fitz.open()
            target = scanned.new_page(width=595, height=842)
            target.insert_image(target.rect, stream=pix.tobytes("png"))
            if kind == "scan":
                second = scanned.new_page(width=595, height=842)
                second.insert_image(second.rect, stream=pix.tobytes("png"))
            scanned.save(str(OUTPUT / f"{kind}.pdf"))
            scanned.close()
        doc.close()


def main():
    make_fixtures()
    backend = sys.argv[1] if len(sys.argv) > 1 else "structure"
    import os
    os.environ["DOCUMENT_PARSER_BACKEND"] = backend
    report = {"backend": backend, "fixture_origin": "synthetic Chinese documents", "versions": {
        name: version(name) for name in ("paddleocr", "paddlepaddle", "paddlex")}, "results": []}
    for name in ("scan.pdf", "table.pdf", "screenshot.png"):
        start = time.perf_counter()
        try:
            result = parse_bytes((OUTPUT / name).read_bytes(), name)
            (OUTPUT / f"{backend}-{name}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
            text = "\n".join(b["content"] for b in result["blocks"])
            row = {"file": name, "seconds": round(time.perf_counter() - start, 2),
                   "page_count": result["page_count"], "blocks": len(result["blocks"]),
                   "has_wuhan": "武汉" in text, "has_350": "350" in text,
                   "has_350_after_whitespace_normalization": "350" in "".join(text.split()),
                   "has_table": any(b["block_type"] == "table" for b in result["blocks"])}
        except Exception as exc:
            import traceback
            traceback.print_exc()
            row = {"file": name, "seconds": round(time.perf_counter() - start, 2), "error": str(exc)}
        report["results"].append(row)
        (OUTPUT / f"{backend}-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
