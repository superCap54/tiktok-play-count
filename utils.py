from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


APP_DIR = Path(__file__).resolve().parent
BROWSER_PROFILE_DIR = APP_DIR / "browser_profile"
MAX_VIDEOS = 30


def normalize_username(username: str | None) -> str:
    value = (username or "").strip()
    if not value:
        return ""
    if value.startswith(("http://", "https://")):
        return username_from_url(value)
    value = value.lstrip("@").strip()
    return value.split("?")[0].split("/")[0].strip()


def username_from_url(url: str | None) -> str:
    value = (url or "").strip()
    if not value:
        return ""
    match = re.search(r"tiktok\.com/@([^/?#]+)", value)
    return match.group(1).strip() if match else ""


def normalize_profile_url(username: str | None, profile_url: str | None) -> tuple[str, str]:
    url = (profile_url or "").strip()
    name = normalize_username(username)

    if url:
        if not url.startswith(("http://", "https://")):
            url = f"https://www.tiktok.com/@{normalize_username(url)}"
        url_name = username_from_url(url)
        if url_name:
            name = url_name
        return name, url

    if name:
        return name, f"https://www.tiktok.com/@{name}"

    return "", ""


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def keep_metric_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def find_first(data: Any, keys: tuple[str, ...]) -> Any:
    if isinstance(data, dict):
        for key in keys:
            if key in data and data[key] not in (None, ""):
                return data[key]
        for value in data.values():
            found = find_first(value, keys)
            if found not in (None, ""):
                return found
    elif isinstance(data, list):
        for item in data:
            found = find_first(item, keys)
            if found not in (None, ""):
                return found
    return ""


def safe_join_tiktok_video_url(username: str, video_id: str | None) -> str:
    if not video_id:
        return ""
    clean_name = normalize_username(username)
    if not clean_name:
        return ""
    return f"https://www.tiktok.com/@{clean_name}/video/{video_id}"


def format_tiktok_time(value: Any) -> str:
    timestamp = to_timestamp(value)
    if timestamp is None:
        return "" if value in (None, "") else str(value).strip()
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")


def to_timestamp(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def date_to_start_timestamp(value: date) -> int:
    return int(datetime.combine(value, datetime.min.time()).timestamp())


def date_to_end_timestamp(value: date) -> int:
    return int(datetime.combine(value, datetime.max.time()).timestamp())


@dataclass
class DateFilter:
    enabled: bool = False
    start_ts: int | None = None
    end_ts: int | None = None
    max_scroll_pages: int = 20
    scroll_wait_ms: int = 2500

    def includes(self, timestamp: int | None) -> bool:
        if not self.enabled:
            return True
        if timestamp is None:
            return False
        if self.start_ts is not None and timestamp < self.start_ts:
            return False
        if self.end_ts is not None and timestamp > self.end_ts:
            return False
        return True

    def is_older_than_start(self, timestamp: int | None) -> bool:
        return self.enabled and self.start_ts is not None and timestamp is not None and timestamp < self.start_ts


@dataclass
class InputProfile:
    username: str
    profile_url: str
    notes: str = ""


@dataclass
class VideoData:
    views: str = ""
    likes: str = ""
    comments: str = ""
    favorites: str = ""
    title: str = ""
    publish_time: str = ""
    url: str = ""
    create_ts: int | None = None


@dataclass
class ProfileResult:
    username: str
    profile_url: str
    display_name: str = ""
    bio: str = ""
    followers: str = ""
    following: str = ""
    likes: str = ""
    video_count_on_first_page: int = 0
    videos: list[VideoData] = field(default_factory=list)
    status: str = "pending"
    error_message: str = ""
    scraped_at: str = ""


def video_output_headers() -> list[str]:
    return ["用户名", "作品链接", "播放量", "点赞数", "评论数", "收藏数", "作品名称", "发布时间"]


def account_output_headers() -> list[str]:
    return ["用户名", "主页链接", "粉丝数量", "点赞数量", "状态", "错误信息", "采集时间"]


def output_headers() -> list[str]:
    return video_output_headers()


def is_tiktok_url(url: str) -> bool:
    try:
        return "tiktok.com" in urlparse(url).netloc.lower()
    except ValueError:
        return False
