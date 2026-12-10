"""Validate and expand a public Douyin work link without starting Chromium."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urljoin, urlsplit

import requests


class VideoLinkError(ValueError):
    pass


MAX_BATCH_LINKS = 20
LINK_PATTERN = r'https?://[^\s<>"，。！？（）()\[\]{}]+'
WORK_PATH_PATTERN = r"/(video|note|article)/(\d{15,22})"


def normalize_video_links(text: str) -> list[str]:
    """Validate the entire paste before enqueueing anything; no network calls."""
    if not isinstance(text, str) or not text.strip() or len(text) > 16000:
        raise VideoLinkError("请粘贴视频或图文链接，最多20条、16000字。")
    links = re.findall(LINK_PATTERN, text.replace("\\_", "_"))
    if not links:
        raise VideoLinkError("未找到抖音作品链接，请重新复制。")
    if len(links) > MAX_BATCH_LINKS:
        raise VideoLinkError("每批最多20条链接，请分批加入。")
    result = []
    for index, link in enumerate(links, 1):
        try:
            normalized = normalize_video_link(link)
        except VideoLinkError as exc:
            raise VideoLinkError(f"第{index}个链接无效，请填写抖音作品链接；本批尚未加入队列。") from exc
        if normalized not in result:
            result.append(normalized)
    return result


def normalize_video_link(text: str) -> str:
    if not isinstance(text, str) or not text.strip() or len(text) > 4096:
        raise VideoLinkError("请粘贴一条抖音视频或图文链接（最多 4096 字）。")
    links = re.findall(LINK_PATTERN, text.replace("\\_", "_"))
    normalized = set()
    for link in links:
        try:
            parsed = urlsplit(link.rstrip(".,;；！!？?）"))
            if parsed.username or parsed.password or parsed.port not in (None, 80, 443):
                raise ValueError
            host = (parsed.hostname or "").lower()
            path = parsed.path.rstrip("/")
            if host == "v.douyin.com" and re.fullmatch(r"/[A-Za-z0-9_-]{1,128}", path):
                normalized.add(f"https://v.douyin.com{path}/")
                continue
            if host in {"douyin.com", "www.douyin.com"}:
                match = re.fullmatch(WORK_PATH_PATTERN, path)
                work_id = parse_qs(parsed.query).get("modal_id", [""])[0]
            elif host == "www.iesdouyin.com":
                match = re.fullmatch(f"/share{WORK_PATH_PATTERN}", path)
                work_id = ""
            else:
                raise ValueError
            if match:
                work_path, work_id = match.groups()
            elif re.fullmatch(r"\d{15,22}", work_id):
                work_path = "video"
            else:
                raise ValueError
            normalized.add(f"https://www.douyin.com/{work_path}/{work_id}")
        except ValueError as exc:
            raise VideoLinkError("请粘贴抖音视频或图文的链接，或者复制该作品的完整分享文案。") from exc
    if len(normalized) != 1:
        raise VideoLinkError("每次只能指定一条作品，请粘贴它的抖音链接或完整分享文案。")
    return normalized.pop()


def resolve_video_link(text: str) -> dict[str, str]:
    url = normalize_video_link(text)
    for _ in range(5):
        if url.startswith("https://www.douyin.com/"):
            return {"video_url": url, "video_id": url.rsplit("/", 1)[1]}
        try:
            with requests.get(
                url, headers={"User-Agent": "Mozilla/5.0"}, stream=True,
                allow_redirects=False, timeout=(5, 10),
            ) as response:
                if response.status_code not in {301, 302, 303, 307, 308}:
                    raise VideoLinkError("短链接暂时无法识别，请检查作品是否公开，或粘贴浏览器中的完整作品地址。")
                location = response.headers.get("Location", "")
                if not location:
                    raise VideoLinkError("短链接没有返回作品地址，请重新复制分享链接。")
                # Validate every redirect before making another network request.
                url = normalize_video_link(urljoin(url, location))
        except requests.RequestException as exc:
            raise VideoLinkError("连接抖音超时或失败，请稍后重试，或粘贴完整作品地址。") from exc
    raise VideoLinkError("短链接跳转次数过多，请粘贴完整作品地址。")
