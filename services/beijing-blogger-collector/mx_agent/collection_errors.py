"""Small public error vocabulary. Never return exception text to the browser."""
from __future__ import annotations

ERROR_MESSAGES = {
    "video_parse_timeout": "未取得可下载的视频地址。请确认作品公开，稍后重试，或重新复制完整视频链接。",
    "video_link_invalid": "链接暂时无法识别或作品已不可见。请重新复制公开作品的链接。",
    "image_parse_timeout": "已识别为图文，但抖音页面未返回可用的原图或正文。可稍后重试。",
    "source_login_required": "抖音页面要求登录或验证。请在采集端完成登录/验证后重试。",
    "source_network_error": "连接抖音或下载资源超时。已保留本地内容，可稍后重试。",
    "video_conversion_timeout": "视频转换超时。下载缓存保留24小时，点击重试可继续处理。",
    "video_conversion_failed": "视频转换失败。下载缓存保留24小时，可点击重试。",
    "video_download_failed": "视频下载或保存失败。已保留原有作品，可点击重试。",
    "comments_failed": "作品已保存，但评论采集失败。点击重试会复用媒体并重新采集评论。",
    "export_failed": "本地作品已保存，打包发送失败。可点击“补发/重试发送”。",
    "task_interrupted": "上次任务因服务退出而中断。已保留本地内容，请手动重试。",
    "collection_failed": "本次采集未完成。已保留本地内容，可点击重试；仍失败时请重新复制链接。",
}


def failure_code(error: BaseException | str, phase: str = "") -> str:
    explicit = getattr(error, "public_code", "")
    if explicit in ERROR_MESSAGES:
        return explicit
    text = str(error).lower()
    if phase == "comments":
        return "comments_failed"
    if any(word in text for word in ("登录", "验证码", "captcha", "login required")):
        return "source_login_required"
    if "没有捕获到可下载" in text or "解析超时" in text:
        return "video_parse_timeout"
    if any(word in text for word in ("连接抖音", "connection", "timed out", "timeout", "超时")):
        return "source_network_error"
    if any(word in text for word in ("链接", "作品公开", "video id", "作品 id")):
        return "video_link_invalid"
    if phase in {"download", "transcode", "cached_source"}:
        return "video_download_failed"
    return "collection_failed"


def error_message(code: str) -> str:
    return ERROR_MESSAGES.get(code, ERROR_MESSAGES["collection_failed"])
