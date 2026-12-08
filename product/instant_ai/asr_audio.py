"""Short-lived, task-scoped audio delegation for the recording ASR provider."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

from .paths import LIBRARY_ROOT
from .blogger_ingest import DEFAULT_BLOGGER_AGENT_ROOT


AUDIO_PREFIX = "/api/asr-audio/"
TASK_ID = re.compile(r"[0-9a-f]{32}")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


class AsrAudioStore:
    def __init__(self, root: Path, origin: str = "https://grandpaamu.com", *, scope: str = "blogger"):
        self.root = root
        self.origin = origin.rstrip("/")
        if scope not in {"blogger", "model-mr"}:
            raise ValueError("Invalid ASR audio scope")
        self.scope = scope

    def create(self, task_id: str, audio: Path, *, ttl: int = 2400) -> str:
        parsed = urlsplit(self.origin)
        if (not TASK_ID.fullmatch(task_id) or parsed.scheme != "https" or not parsed.hostname
                or parsed.username or parsed.password or parsed.port not in {None, 443}
                or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
            raise ValueError("语音任务的音频读取地址配置无效。")
        self.cleanup()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        token = secrets.token_urlsafe(32)
        target = self.root / f"{task_id}.wav"
        # Never expose a symlink or original video path through this capability.
        with audio.open("rb") as source, target.open("xb") as dest:
            os.chmod(target, 0o600)
            shutil.copyfileobj(source, dest)
        metadata = {
            "token_hash": hashlib.sha256(token.encode()).hexdigest(),
            "expires": int(time.time()) + min(max(ttl, 300), 3600),
            "size": target.stat().st_size,
        }
        with (self.root / f"{task_id}.json").open("x", encoding="utf-8") as out:
            os.chmod(out.name, 0o600)
            json.dump(metadata, out)
        return f"{self.origin}{AUDIO_PREFIX}{self.scope}/{task_id}?token={quote(token)}"

    def resolve(self, task_id: str, token: str) -> Path | None:
        if not TASK_ID.fullmatch(task_id) or not TOKEN.fullmatch(token):
            return None
        meta = self.root / f"{task_id}.json"
        audio = self.root / f"{task_id}.wav"
        try:
            if meta.is_symlink() or audio.is_symlink():
                return None
            data = json.loads(meta.read_text(encoding="utf-8"))
            if int(data["expires"]) <= time.time():
                self.remove(task_id)
                return None
            supplied = hashlib.sha256(token.encode()).hexdigest()
            if not hmac.compare_digest(supplied, str(data["token_hash"])):
                return None
            if audio.is_file() and audio.stat().st_size == int(data["size"]):
                return audio
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return None

    def remove(self, task_id: str) -> None:
        if TASK_ID.fullmatch(task_id):
            for suffix in (".json", ".wav"):
                try:
                    (self.root / f"{task_id}{suffix}").unlink(missing_ok=True)
                except OSError:
                    pass  # An in-flight read may still hold the file on Windows.

    def cleanup(self) -> None:
        if not self.root.exists():
            return
        now = time.time()
        for path in list(self.root.glob("*.json"))[:128]:
            if TASK_ID.fullmatch(path.stem) and not path.is_symlink():
                try:
                    if int(json.loads(path.read_text())["expires"]) <= now:
                        self.remove(path.stem)
                except (OSError, ValueError, KeyError, TypeError):
                    pass
        # A crash between copying audio and writing its manifest leaves no
        # readable capability. Reclaim that orphan after the maximum lease.
        for audio in list(self.root.glob("*.wav"))[:128]:
            if TASK_ID.fullmatch(audio.stem) and not audio.is_symlink():
                try:
                    if audio.stat().st_mtime < now - 3600 and not audio.with_suffix(".json").exists():
                        audio.unlink(missing_ok=True)
                except OSError:
                    pass


ASR_AUDIO_STORES = {
    "blogger": AsrAudioStore(DEFAULT_BLOGGER_AGENT_ROOT / "cache" / "asr-audio", scope="blogger"),
    "model-mr": AsrAudioStore(LIBRARY_ROOT / "model-mr" / "cache" / "asr-audio", scope="model-mr"),
}
