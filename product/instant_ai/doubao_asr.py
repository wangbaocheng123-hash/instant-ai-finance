from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import time
import uuid
import wave
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .asr_audio import ASR_AUDIO_STORES


ASR_API_BASE_URL = "https://openspeech.bytedance.com/api/v3/auc/bigmodel"
ASR_SUBMIT_URL = f"{ASR_API_BASE_URL}/submit"
ASR_QUERY_URL = f"{ASR_API_BASE_URL}/query"
DEFAULT_RESOURCE_ID = "volc.seedasr.auc"
PENDING_RECOGNITION_CODES = {"20000001": "recognizing", "20000002": "provider_queue"}
TERMINAL_TIMEOUT_CODES = {"55001010", "55001011"}
TRANSIENT_QUERY_ERRORS = {"request_timeout", "http_429", "http_500", "http_502", "http_503", "http_504"}


class DoubaoAsrUnavailable(RuntimeError):
    def __init__(self, message: str, *, code: str = "asr_failed", stage: str = "asr", provider_code: str = ""):
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.provider_code = provider_code if provider_code.isdigit() and len(provider_code) <= 12 else ""


def is_configured() -> bool:
    api_key = os.environ.get("INSTANT_AI_DOUBAO_ASR_API_KEY", "").strip()
    app_id = os.environ.get("INSTANT_AI_DOUBAO_ASR_APP_ID", "").strip()
    access_key = os.environ.get("INSTANT_AI_DOUBAO_ASR_ACCESS_KEY", "").strip()
    return bool(api_key or (app_id and access_key))


def transcribe_video(source: Path, work_id: int, *, scope: str = "model-mr", max_duration_seconds: int | None = None,
                     checkpoint: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    if not is_configured():
        raise DoubaoAsrUnavailable("云端尚未安全配置豆包语音凭据。")
    safe_scope = "blogger" if scope == "blogger" else "model-mr"
    with tempfile.TemporaryDirectory(prefix=f"instant-ai-{safe_scope}-doubao-{work_id}-") as temp:
        audio_path = Path(temp) / "audio.wav"
        frames, rate = extract_recording(source, audio_path, max_duration_seconds=max_duration_seconds)
        duration = frames / rate
        task_id = str(uuid.uuid4())
        wait_seconds = result_wait_seconds(duration)
        def save_task() -> None:
            if checkpoint:
                checkpoint({"task_id": task_id, "duration_seconds": round(duration, 3), "wait_seconds": wait_seconds})
        headers = submit_recording(audio_path, work_id, task_id, scope=safe_scope,
                                   ttl=wait_seconds + 300, checkpoint=save_task)
        result = _wait_for_result(task_id, headers, timeout_seconds=wait_seconds)
        revoke_recording(task_id, safe_scope)
    return _transcription_result(result)


def extract_recording(
    source: Path,
    audio_path: Path,
    *,
    max_duration_seconds: int | None,
    allow_aac_padding: bool = False,
) -> tuple[int, int]:
    source = source.resolve()
    if not source.is_file():
        raise DoubaoAsrUnavailable("这条作品没有可识别的本地视频。")
    ffmpeg = _find_ffmpeg()
    _extract_audio(ffmpeg, source, audio_path)
    with wave.open(str(audio_path), "rb") as audio:
        frames, rate = audio.getnframes(), audio.getframerate()
    if (allow_aac_padding and max_duration_seconds is not None
            and 0 < frames - max_duration_seconds * rate <= rate // 4
            and _is_aac_padding_at_limit(source, frames, rate, max_duration_seconds)):
        _extract_audio(ffmpeg, source, audio_path, duration_seconds=max_duration_seconds)
        with wave.open(str(audio_path), "rb") as audio:
            frames, rate = audio.getnframes(), audio.getframerate()
    if max_duration_seconds is not None and frames > max_duration_seconds * rate:
        raise DoubaoAsrUnavailable(f"视频超过{math.ceil(max_duration_seconds / 60)}分钟识别时长上限，未提交付费识别。", code="duration_limit", stage="extract")
    if frames <= 0 or audio_path.stat().st_size > 100 * 1024 * 1024:
        raise DoubaoAsrUnavailable("提取后的音频为空或超过100MB。", code="extract_failed", stage="extract")
    return frames, rate


def _is_aac_padding_at_limit(source: Path, frames: int, rate: int, limit: int) -> bool:
    """Confirm the extra samples fit one AAC packet past the declared track."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "a",
             "-show_entries", "stream=codec_name,duration_ts,time_base,sample_rate:format=duration",
             "-of", "json", str(source)],
            capture_output=True, text=True, timeout=10, check=True,
        )
        media = json.loads(result.stdout)
        streams = media["streams"]
        if len(streams) != 1 or streams[0]["codec_name"] != "aac":
            return False
        track = streams[0]
        duration = int(track["duration_ts"]) * Fraction(track["time_base"])
        file_duration = Fraction(media["format"]["duration"])
        padding = Fraction(frames, rate) - duration
        # One sample allows for rounding when FFmpeg resamples the track.
        packet = Fraction(1024, int(track["sample_rate"])) + Fraction(1, rate)
        return 0 < file_duration <= limit and 0 < duration <= limit and 0 < padding <= packet
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, ZeroDivisionError):
        return False


def submit_recording(audio_path: Path, work_id: int, task_id: str, *, scope: str, ttl: int,
                     checkpoint: Callable[[], None], timeout: float = 180.0) -> Mapping[str, str]:
    headers = _headers(task_id)
    audio_store = ASR_AUDIO_STORES[scope]
    task_key = uuid.UUID(task_id).hex
    payload = {
        "user": {"uid": f"instant-ai-{scope}-{work_id}"},
        "audio": {"url": audio_store.create(task_key, audio_path, ttl=ttl),
                  "format": "wav", "codec": "raw", "rate": 16000, "bits": 16, "channel": 1},
        "request": {
            "model_name": "bigmodel",
            "enable_itn": True,
            "enable_punc": True,
            "enable_ddc": False,
            "enable_speaker_info": False,
            "enable_channel_split": False,
            "show_utterances": True,
            "vad_segment": False,
            "sensitive_words_filter": "",
        },
    }
    try:
        # Write the UUID before sending, so an ambiguous response is only queried.
        checkpoint()
    except Exception:
        audio_store.remove(task_key)
        raise
    try:
        response_headers, response = _post_json(ASR_SUBMIT_URL, headers, payload, timeout=timeout)
        code = _status_code(response_headers, response)
        if code != "20000000" and code not in PENDING_RECOGNITION_CODES:
            reason = "submit_rejected" if code.startswith("45") and code.isdigit() else "submit_unconfirmed"
            raise DoubaoAsrUnavailable(_error_message("豆包识别任务提交失败", response_headers, response),
                                       code=reason, stage="submit", provider_code=code)
    except DoubaoAsrUnavailable as error:
        if rejected_submission(error):
            audio_store.remove(task_key)
        raise
    return headers


def rejected_submission(error: DoubaoAsrUnavailable) -> bool:
    return error.stage == "submit" and error.code in {"submit_rejected", "http_400", "http_401", "http_403", "http_413", "http_429"}


def revoke_recording(task_id: str, scope: str) -> None:
    ASR_AUDIO_STORES[scope].remove(uuid.UUID(task_id).hex)


def query_recording(task_id: str, *, timeout: float) -> tuple[str, str]:
    """Return one standard task's state and its text once complete."""
    code, response = _query_once(_headers(str(uuid.UUID(task_id))), timeout)
    if code == "20000000":
        return "done", _transcription_result(response)["text"]
    if code == "20000003":
        return "done", ""  # A silent segment contributes no words.
    return PENDING_RECOGNITION_CODES[code], ""


def result_wait_seconds(duration: float) -> int:
    # Queueing and recognition get a budget independent of playable duration.
    return max(900, min(1800, math.ceil(max(duration, 0) * 1.5) + 300))


def resume_transcription(task_id: str, duration: float = 0, *, scope: str = "model-mr") -> dict[str, Any]:
    try:
        parsed_id = uuid.UUID(task_id)
    except (ValueError, AttributeError):
        raise DoubaoAsrUnavailable("任务编号无效，未重新提交识别。", code="invalid_task") from None
    result = _wait_for_result(str(parsed_id), _headers(str(parsed_id)), timeout_seconds=result_wait_seconds(duration))
    revoke_recording(str(parsed_id), "blogger" if scope == "blogger" else "model-mr")
    return _transcription_result(result)


def _transcription_result(result: dict[str, Any]) -> dict[str, Any]:
    result_payload = result.get("result") if isinstance(result.get("result"), dict) else {}
    utterances = [
        item for item in result_payload.get("utterances", [])
        if isinstance(item, dict) and str(item.get("text") or "").strip()
    ] if isinstance(result_payload.get("utterances"), list) else []
    text = "\n".join(str(item.get("text") or "").strip() for item in utterances).strip()
    if not text:
        text = str(result_payload.get("text") or "").strip()
    if not text:
        raise DoubaoAsrUnavailable("豆包没有返回可确认的识别文字。")
    audio_info = result.get("audio_info") if isinstance(result.get("audio_info"), dict) else {}
    try:
        duration_seconds = round(float(audio_info.get("duration") or 0) / 1000.0, 3) or None
    except (TypeError, ValueError):
        duration_seconds = None
    return {
        "text": text,
        "engine": "doubao-recording-asr-2.0",
        "cached": False,
        "message": f"豆包识别完成，共 {len(utterances)} 个分句；结果尚未保存，请核对后点击“保存正式原文”。",
        "utterance_count": len(utterances),
        "duration_seconds": duration_seconds,
    }


def _find_ffmpeg() -> str:
    configured = os.environ.get("INSTANT_AI_FFMPEG", "").strip()
    candidate = (shutil.which(configured) if configured else None) or configured or shutil.which("ffmpeg") or ""
    if not candidate or not Path(candidate).is_file():
        raise DoubaoAsrUnavailable("服务器没有可用的 ffmpeg，无法提取视频音频。")
    return candidate


def _extract_audio(ffmpeg: str, source: Path, output: Path, *, duration_seconds: int | None = None) -> None:
    command = [ffmpeg, "-y", "-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"]
    if duration_seconds is not None:
        command.extend(["-t", str(duration_seconds)])
    command.append(str(output))
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise DoubaoAsrUnavailable("服务器无法执行视频音频提取或提取超时。", code="extract_failed", stage="extract") from error
    if result.returncode != 0 or not output.is_file():
        if "does not contain any stream" in (result.stderr or "").casefold():
            raise DoubaoAsrUnavailable("视频没有音轨，无法进行语音识别。")
        raise DoubaoAsrUnavailable("视频音频提取失败。")


def _headers(task_id: str) -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json; charset=utf-8",
        "X-Api-Resource-Id": os.environ.get("INSTANT_AI_DOUBAO_ASR_RESOURCE_ID", DEFAULT_RESOURCE_ID).strip() or DEFAULT_RESOURCE_ID,
        "X-Api-Request-Id": task_id,
        "X-Api-Sequence": "-1",
    }
    api_key = os.environ.get("INSTANT_AI_DOUBAO_ASR_API_KEY", "").strip()
    if api_key:
        headers["X-Api-Key"] = api_key
        return headers
    app_id = os.environ.get("INSTANT_AI_DOUBAO_ASR_APP_ID", "").strip()
    access_key = os.environ.get("INSTANT_AI_DOUBAO_ASR_ACCESS_KEY", "").strip()
    if not app_id or not access_key:
        raise DoubaoAsrUnavailable("云端尚未安全配置豆包语音凭据。")
    headers["X-Api-App-Key"] = app_id
    headers["X-Api-Access-Key"] = access_key
    return headers


def _post_json(url: str, headers: Mapping[str, str], payload: dict[str, Any], timeout: float) -> tuple[Mapping[str, str], dict[str, Any]]:
    request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=dict(headers), method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            value = json.loads(raw) if raw.strip() else {}
            if not isinstance(value, dict):
                raise DoubaoAsrUnavailable("豆包语音接口返回格式不正确。")
            return dict(response.headers.items()), value
    except HTTPError as error:
        raise DoubaoAsrUnavailable(f"豆包语音接口请求失败（HTTP {error.code}）。", code=f"http_{error.code}", stage="submit" if url == ASR_SUBMIT_URL else "query") from error
    except (URLError, TimeoutError, OSError) as error:
        raise DoubaoAsrUnavailable("语音接口连接失败或请求超时；请核对任务，未自动重新提交。", code="request_timeout", stage="submit" if url == ASR_SUBMIT_URL else "query") from error


def _wait_for_result(task_id: str, headers: Mapping[str, str], timeout_seconds: float = 900.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            code, response = _query_once(headers, min(90.0, max(1.0, deadline - time.monotonic())), terminate_on_silence=True)
        except DoubaoAsrUnavailable as error:
            if error.code not in TRANSIENT_QUERY_ERRORS:
                raise
            # Queries are read-only; retry them, never repeat the paid submit.
            time.sleep(min(5.0, max(0.0, deadline - time.monotonic())))
            continue
        if code == "20000000":
            return response
        time.sleep(2.0)
    raise DoubaoAsrUnavailable(f"识别等待超过{math.ceil(timeout_seconds / 60)}分钟；任务已保留，核对后可继续查询，不会重新提交。", code="result_timeout", stage="query")


def _query_once(headers: Mapping[str, str], timeout: float, *, terminate_on_silence: bool = False) -> tuple[str, dict[str, Any]]:
    response_headers, response = _post_json(ASR_QUERY_URL, headers, {}, timeout=timeout)
    code = _status_code(response_headers, response)
    if code == "20000000" or code in PENDING_RECOGNITION_CODES or (code == "20000003" and not terminate_on_silence):
        return code, response
    raise DoubaoAsrUnavailable(_error_message("豆包识别失败", response_headers, response),
                               code="recognition_rejected", stage="query", provider_code=code)


def _status_code(headers: Mapping[str, str], payload: Mapping[str, Any]) -> str:
    for key, value in headers.items():
        if key.casefold() == "x-api-status-code":
            return str(value).strip()
    return str(payload.get("code") or "").strip()


def _error_message(prefix: str, headers: Mapping[str, str], payload: Mapping[str, Any]) -> str:
    code = _status_code(headers, payload) or "未知状态"
    # Upstream messages can echo private URLs or credentials. Expose only a
    # numeric correlation code, never arbitrary provider response text.
    safe_code = code if code.isdigit() and len(code) <= 12 else "未知状态"
    return f"{prefix}（状态码 {safe_code}），请核对接口权限、音频读取或提供器任务记录。"
