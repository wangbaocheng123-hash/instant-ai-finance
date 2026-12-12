"""Submit bounded pieces of one blogger recording and collect them in order."""

from __future__ import annotations

import tempfile
import time
import uuid
import wave
from pathlib import Path
from typing import Any, Callable

from . import doubao_asr
from .doubao_asr import DoubaoAsrUnavailable


SEGMENT_SECONDS = 5 * 60
SCOPE = "blogger"


def recognize(
    source: Path,
    work_id: int,
    media_hash: str,
    cached: dict[str, Any],
    *,
    max_duration_seconds: int,
    reserve: Callable[[], str | None],
    persist: Callable[[], None],
) -> dict[str, Any] | str:
    batch = cached.get("asr_batch")
    if batch and batch["media_hash"] != media_hash:
        raise DoubaoAsrUnavailable("视频文件已变化，已保留旧分段结果。", code="asr_media_changed", stage="extract")
    if batch and cached.get("approved_audio_retry") == "pending":
        # Refresh paid requests first. Resubmit only recordings the provider ended.
        _collect_parts(batch["parts"], persist, query_once=True)
        batch["parts"] = _shorten_timed_out_parts(batch["parts"])
        cached["approved_audio_retry"] = "prepared"
        persist()

    blocked, error = None, None
    if batch is None or any(_needs_submission(part) for part in batch["parts"]):
        with tempfile.TemporaryDirectory(prefix="instant-ai-blogger-asr-") as temp:
            audio = Path(temp) / "recording.wav"
            frames, rate = doubao_asr.extract_recording(
                source, audio, max_duration_seconds=max_duration_seconds, allow_aac_padding=True,
            )
            if batch is None:
                cap = SEGMENT_SECONDS * rate
                count = (frames + cap - 1) // cap
                batch = {
                    "media_hash": media_hash,
                    "frames": frames,
                    "rate": rate,
                    "parts": [{"end": frames * i // count} for i in range(1, count + 1)],
                }
                cached["asr_batch"] = batch
                persist()
            elif (batch["frames"], batch["rate"]) != (frames, rate):
                raise DoubaoAsrUnavailable("音频长度已变化，已保留旧分段结果。", code="asr_media_changed", stage="extract")
            blocked, error = _submit_parts(audio, work_id, batch["parts"], reserve, persist)

    parts = batch["parts"]
    query_error = _collect_parts(parts, persist)
    if all(part.get("state") == "done" for part in parts):
        text = "\n".join(part["text"] for part in parts if part["text"]).strip()
        if not text:
            raise DoubaoAsrUnavailable("各段均没有可识别的人声。", code="no_speech", stage="query")
        return {"text": text, "engine": "doubao-recording-asr-2.0"}
    if error is not None:
        raise error
    if query_error is not None:
        raise query_error
    if blocked:
        return blocked
    raise DoubaoAsrUnavailable("分段识别尚未完整返回。", stage="query")


def _needs_submission(part: dict[str, Any]) -> bool:
    return part.get("state") != "done" and not part.get("task_id")


def _shorten_timed_out_parts(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    recovered = []
    start = 0
    for part in parts:
        end = int(part["end"])
        terminal = part.get("terminal_code")
        if part.get("state") == "done" or terminal not in doubao_asr.TERMINAL_TIMEOUT_CODES:
            recovered.append(part)
        else:
            if terminal == "55001010" and end - start > 1:
                recovered.append({"end": start + (end - start) // 2})
            recovered.append({"end": end})
        start = end
    return recovered


def _submit_parts(
    audio: Path,
    work_id: int,
    parts: list[dict[str, Any]],
    reserve: Callable[[], str | None],
    persist: Callable[[], None],
) -> tuple[str | None, DoubaoAsrUnavailable | None]:
    segment = audio.with_name("segment.wav")
    with wave.open(str(audio), "rb") as recording:
        for index, part in enumerate(parts):
            if not _needs_submission(part):
                continue
            start = int(parts[index - 1]["end"]) if index else 0
            size = int(part["end"]) - start
            part_audio = audio
            if len(parts) > 1:
                recording.setpos(start)
                data = recording.readframes(size)
                if len(data) != size * recording.getnchannels() * recording.getsampwidth():
                    raise DoubaoAsrUnavailable("音频分段不完整。", code="extract_failed", stage="extract")
                with wave.open(str(segment), "wb") as output:
                    output.setparams(recording.getparams())
                    output.writeframes(data)
                part_audio = segment
            blocked = reserve()
            if blocked:
                return blocked, None
            task_id = str(uuid.uuid4())

            def checkpoint() -> None:
                part.update(task_id=task_id, state="sending")
                persist()

            try:
                doubao_asr.submit_recording(part_audio, work_id, task_id, scope=SCOPE,
                                            ttl=20 * 60, checkpoint=checkpoint, timeout=30.0)
            except DoubaoAsrUnavailable as error:
                if doubao_asr.rejected_submission(error):
                    part.pop("task_id", None)
                part["state"] = "submit_failed"
                persist()
                return None, error
            part["state"] = "accepted"
            persist()
    return None, None


def _collect_parts(
    parts: list[dict[str, Any]],
    persist: Callable[[], None],
    *,
    query_once: bool = False,
) -> DoubaoAsrUnavailable | None:
    pending = [part for part in parts if part.get("task_id") and part.get("state") != "done"]
    failure = None
    for part in pending[:]:
        if part.get("terminal_code") in doubao_asr.TERMINAL_TIMEOUT_CODES:
            pending.remove(part)
            failure = DoubaoAsrUnavailable("豆包已结束该识别任务。", code="recognition_rejected", stage="query", provider_code=part["terminal_code"])
    deadline = time.monotonic() + doubao_asr.result_wait_seconds(SEGMENT_SECONDS)
    while pending and time.monotonic() < deadline:
        for part in pending[:]:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            task_id = part["task_id"]
            try:
                state, text = doubao_asr.query_recording(task_id, timeout=min(12.0, remaining))
            except DoubaoAsrUnavailable as error:
                if error.code in doubao_asr.TRANSIENT_QUERY_ERRORS:
                    _set_state(part, "query_retry", persist)
                    continue
                pending.remove(part)
                if failure is None:
                    failure = error
                if error.stage == "query" and error.provider_code in doubao_asr.TERMINAL_TIMEOUT_CODES:
                    part["terminal_code"] = error.provider_code
                    part["state"] = "failed"
                    persist()
                    doubao_asr.revoke_recording(task_id, SCOPE)
                else:
                    _set_state(part, "query_failed", persist)
                continue
            if state == "done":
                pending.remove(part)
                part.update(state="done", text=text)
                persist()
                doubao_asr.revoke_recording(task_id, SCOPE)
            else:
                _set_state(part, state, persist)
        if query_once:
            break
        if pending:
            time.sleep(min(4.0, max(0.0, deadline - time.monotonic())))
    if failure is None and pending:
        failure = DoubaoAsrUnavailable("分段识别等待超时，任务编号已保留。", code="result_timeout", stage="query")
    return failure


def _set_state(part: dict[str, Any], state: str, persist: Callable[[], None]) -> None:
    if part.get("state") != state:
        part["state"] = state
        persist()
