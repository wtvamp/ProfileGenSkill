"""The ComfyUI backend waits for a prompt with no time limit: only completion, a failed run or a
lost prompt ends the wait, and an unreachable server is retried."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from profilegen.backends import comfyui  # noqa: E402
from profilegen.backends.base import BackendError  # noqa: E402

PID = "p-1"
DONE = {PID: {"outputs": {"9": {"images": [{"filename": "x.png"}]}}, "status": {"status_str": "success"}}}
RUNNING = {"queue_running": [[0, PID, {}, {}, []]], "queue_pending": []}
PENDING = {"queue_running": [], "queue_pending": [[1, PID, {}, {}, []]]}
EMPTY = {"queue_running": [], "queue_pending": []}


def _script(monkeypatch, responses):
    """Feed get_json one scripted response per call; an Exception instance is raised instead."""
    calls = []

    def fake_get_json(url, *a, **k):
        calls.append(url)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(comfyui.http, "get_json", fake_get_json)
    return calls


def test_waits_far_beyond_any_old_deadline(monkeypatch):
    # 1000 polls at 1.5 s is 25 minutes of queued/running time: well past the old 600 s limit.
    polls = []
    for i in range(1000):
        polls += [{}, PENDING if i < 200 else RUNNING]
    _script(monkeypatch, polls + [DONE])
    slept = []
    entry = comfyui.wait_for_history("http://c", PID, sleep=slept.append)
    assert entry["outputs"] and len(slept) == 1000


def test_an_unreachable_server_is_retried_not_abandoned(monkeypatch):
    down = BackendError("Connection error to http://c/history/p-1: [Errno 65] No route to host")
    restarting = BackendError("HTTP 502 from http://c/history/p-1: bad gateway")
    _script(monkeypatch, [down] * 50 + [restarting, {}, RUNNING, DONE])
    assert comfyui.wait_for_history("http://c", PID, sleep=lambda s: None)["outputs"]


def test_a_single_miss_between_queue_and_history_is_a_race_not_a_loss(monkeypatch):
    # Finished between the /history and /queue calls: missing from both once, then in history.
    _script(monkeypatch, [{}, EMPTY, DONE])
    assert comfyui.wait_for_history("http://c", PID, sleep=lambda s: None)["outputs"]


def test_a_prompt_gone_from_both_queue_and_history_is_lost(monkeypatch):
    _script(monkeypatch, [{}, RUNNING] + [{}, EMPTY] * 3)
    with pytest.raises(BackendError, match="neither the queue nor the history"):
        comfyui.wait_for_history("http://c", PID, sleep=lambda s: None)


def test_a_failed_run_reports_comfyuis_error(monkeypatch):
    failed = {
        PID: {
            "outputs": {},
            "status": {
                "status_str": "error",
                "messages": [["execution_error", {"exception_message": "CUDA out of memory"}]],
            },
        }
    }
    _script(monkeypatch, [{}, RUNNING, failed])
    with pytest.raises(BackendError, match="CUDA out of memory"):
        comfyui.wait_for_history("http://c", PID, sleep=lambda s: None)


def test_client_errors_are_not_retried(monkeypatch):
    _script(monkeypatch, [BackendError("HTTP 404 from http://c/history/p-1: not found")])
    with pytest.raises(BackendError, match="HTTP 404"):
        comfyui.wait_for_history("http://c", PID, sleep=lambda s: None)


def test_the_timeout_setting_is_gone():
    from profilegen import config

    source = Path(config.__file__).read_text()
    assert "comfyui_timeout_s" not in source and "COMFYUI_TIMEOUT_S" not in source
