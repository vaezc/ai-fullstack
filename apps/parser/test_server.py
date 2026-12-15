import time

import pytest

import server


def blocked_inference(requests, responses):
    requests.get()
    time.sleep(30)


def successful_inference(requests, responses):
    while True:
        requests.get()
        responses.put(("ok", {"parser": "test", "page_count": 1, "blocks": []}))


@pytest.fixture(autouse=True)
def cleanup():
    yield
    server.stop_worker()


def test_timeout_terminates_inference_and_next_request_recovers(monkeypatch):
    monkeypatch.setenv("DOCUMENT_PARSER_PROCESS_TIMEOUT_SECONDS", "0.2")
    monkeypatch.setattr(server, "_inference_loop", blocked_inference)
    server._start_worker()
    process = server._process
    with pytest.raises(server.ParserTimeout):
        server.run_isolated(b"test", "test.png")
    assert not process.is_alive()
    assert not server._slot_lock.locked()
    monkeypatch.setattr(server, "_inference_loop", successful_inference)
    monkeypatch.setenv("DOCUMENT_PARSER_PROCESS_TIMEOUT_SECONDS", "5")
    assert server.run_isolated(b"test", "test.png")["page_count"] == 1


def test_busy_parser_does_not_queue_abandoned_requests():
    server._slot_lock.acquire()
    try:
        with pytest.raises(server.ParserBusy):
            server.run_isolated(b"test", "test.png")
        assert server._process is None
    finally:
        server._slot_lock.release()


def test_invalid_files_and_page_limit_rejected_before_loading_model(monkeypatch):
    def should_not_load():
        raise AssertionError("invalid input must not initialize model")
    monkeypatch.setattr(server, "get_pipeline", should_not_load)
    with pytest.raises(ValueError):
        server.parse_bytes(b"not a pdf", "bad.pdf")
    pdf = server.fitz.open()
    for _ in range(31):
        pdf.new_page()
    with pytest.raises(ValueError, match="页数"):
        server.parse_bytes(pdf.tobytes(), "long.pdf")
    pdf.close()
