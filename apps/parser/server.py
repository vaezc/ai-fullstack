"""Local-only document parsing service. Run one worker: model calls are serialized."""
import io
import multiprocessing
import os
import queue
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import pymupdf as fitz
import numpy as np
from fastapi import FastAPI, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError

@asynccontextmanager
async def lifespan(_app):
    try:
        yield
    finally:
        stop_worker()


app = FastAPI(title="Local document parser", lifespan=lifespan)
_lock = threading.Lock()
_pipeline = None
_slot_lock = threading.Lock()
_process = None
_requests = None
_responses = None
_model_loaded = False
MAX_BYTES = int(os.getenv("DOCUMENT_MAX_FILE_BYTES", str(20 * 1024 * 1024)))
MAX_PAGES = int(os.getenv("DOCUMENT_MAX_PAGES", "30"))
MAX_PIXELS = 20_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class ParserBusy(Exception):
    pass


class ParserTimeout(Exception):
    pass


def _inference_loop(requests, responses):
    while True:
        content, filename = requests.get()
        try:
            responses.put(("ok", parse_bytes(content, filename)))
        except (ValueError, fitz.FileDataError, UnidentifiedImageError, Image.DecompressionBombError):
            responses.put(("invalid", None))
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Document inference failed")
            responses.put(("error", None))


def _start_worker():
    global _process, _requests, _responses
    context = multiprocessing.get_context("spawn")
    _requests = context.Queue(maxsize=1)
    _responses = context.Queue(maxsize=1)
    _process = context.Process(target=_inference_loop, args=(_requests, _responses), daemon=True)
    _process.start()


def stop_worker():
    global _process, _requests, _responses, _model_loaded
    if _process is not None:
        _process.terminate()
        _process.join(timeout=3)
        if _process.is_alive():
            _process.kill()
            _process.join(timeout=3)
    for channel in (_requests, _responses):
        if channel is not None:
            channel.cancel_join_thread()
            channel.close()
    _process = _requests = _responses = None
    _model_loaded = False


def run_isolated(content: bytes, filename: str) -> dict:
    global _model_loaded
    # Do not queue abandoned requests behind slow inference. The durable worker
    # can retry explicitly after the active request has finished.
    if not _slot_lock.acquire(blocking=False):
        raise ParserBusy()
    try:
        if _process is None or not _process.is_alive():
            stop_worker()
            _start_worker()
        _requests.put((content, filename), timeout=1)
        try:
            state, result = _responses.get(timeout=float(os.getenv("DOCUMENT_PARSER_PROCESS_TIMEOUT_SECONDS", "1800")))
        except queue.Empty:
            # HTTP timeouts alone cannot stop CPU/C++ inference. Kill its process
            # so a stuck model does not block all following uploads indefinitely.
            stop_worker()
            raise ParserTimeout() from None
        if state == "invalid":
            raise ValueError("文件无法解析。")
        if state != "ok":
            stop_worker()
            raise RuntimeError("推理失败。")
        _model_loaded = True
        return result
    finally:
        _slot_lock.release()


def get_pipeline():
    global _pipeline
    if _pipeline is None:
        from paddleocr import PaddleOCRVL, PPStructureV3
        backend = os.getenv("DOCUMENT_PARSER_BACKEND", "structure")
        device = os.getenv("DOCUMENT_PARSER_DEVICE", "cpu")
        if backend == "structure":
            _pipeline = PPStructureV3(device=device, enable_mkldnn=False, use_doc_orientation_classify=False,
                                      use_doc_unwarping=False, use_formula_recognition=False,
                                      use_seal_recognition=False, use_chart_recognition=False)
        elif backend == "vl":
            _pipeline = PaddleOCRVL(device=device, enable_mkldnn=False)
        else:
            raise RuntimeError("DOCUMENT_PARSER_BACKEND must be structure or vl")
    return _pipeline


def parse_bytes(content: bytes, filename: str) -> dict:
    ext = Path(filename).suffix.lower()
    if len(content) > MAX_BYTES or not content:
        raise ValueError("文件为空或超过大小限制。")
    if ext not in {".pdf", ".png", ".jpg", ".jpeg"}:
        raise ValueError("不支持的文件格式。")
    pdf = None
    image = None
    try:
        if ext == ".pdf":
            if not content.startswith(b"%PDF-"):
                raise ValueError("PDF 文件已损坏。")
            pdf = fitz.open(stream=content, filetype="pdf")
            if pdf.needs_pass or not 1 <= len(pdf) <= MAX_PAGES:
                raise ValueError("PDF 已加密或页数超出限制。")
            page_count = len(pdf)
        else:
            image = Image.open(io.BytesIO(content))
            expected = "PNG" if ext == ".png" else "JPEG"
            if image.format != expected or image.width * image.height > MAX_PIXELS:
                raise ValueError("图片格式或像素大小不符合要求。")
            page_count = 1
        blocks = []
        with _lock:
            pipeline = get_pipeline()
            for index in range(page_count):
                if pdf is not None:
                    page = pdf[index]
                    scale = min(2.0, 2000 / max(page.rect.width, page.rect.height))
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                    rgb = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                else:
                    rgb = image.convert("RGB")
                    rgb.thumbnail((2400, 2400))
                width, height = rgb.size
                # PaddleOCR accepts OpenCV-style BGR arrays.
                for result in pipeline.predict(np.array(rgb)[:, :, ::-1].copy()):
                    data = result.json
                    data = data.get("res", data)
                    for block in data.get("parsing_res_list", []):
                        text = block.get("block_content", "").strip()
                        if not text:
                            continue
                        bbox = block.get("block_bbox")
                        blocks.append({
                            "page_number": index + 1,
                            "block_type": block.get("block_label", "text"),
                            "content": text,
                            "bbox": [float(bbox[0]) / width, float(bbox[1]) / height,
                                     float(bbox[2]) / width, float(bbox[3]) / height] if bbox is not None else None,
                        })
        if not blocks:
            raise ValueError("未识别到文字。")
        return {"parser": os.getenv("DOCUMENT_PARSER_BACKEND", "structure"),
                "page_count": page_count, "blocks": blocks}
    finally:
        if pdf is not None:
            pdf.close()
        if image is not None:
            image.close()


@app.get("/health")
def health():
    return {"status": "ok", "model_loaded": _model_loaded, "busy": _slot_lock.locked(),
            "backend": os.getenv("DOCUMENT_PARSER_BACKEND", "structure")}


@app.post("/parse")
def parse(file: UploadFile):
    content = file.file.read(MAX_BYTES + 1)
    try:
        return run_isolated(content, file.filename or "")
    except ParserBusy:
        raise HTTPException(status_code=503, detail="解析服务正在处理其他文件，请稍后重试。") from None
    except ParserTimeout:
        raise HTTPException(status_code=504, detail="文档解析超时，已释放处理资源，请拆分文件后重试。") from None
    except (ValueError, fitz.FileDataError, UnidentifiedImageError, Image.DecompressionBombError):
        raise HTTPException(status_code=422, detail="文件损坏、加密、无文字或超过处理限制。") from None
    except Exception:
        # No filenames, file contents or model paths in public errors.
        import logging
        logging.getLogger(__name__).exception("Document inference failed")
        raise HTTPException(status_code=503, detail="文档解析暂时失败。") from None
