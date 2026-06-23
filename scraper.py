from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Callable

from playwright.sync_api import BrowserContext, Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

from utils import (
    BROWSER_PROFILE_DIR,
    MAX_VIDEOS,
    DateFilter,
    InputProfile,
    ProfileResult,
    VideoData,
    find_first,
    format_tiktok_time,
    keep_metric_text,
    now_text,
    safe_join_tiktok_video_url,
    to_timestamp,
)


LogFn = Callable[[str], None]
StopFn = Callable[[], bool]
PLATFORM_RETRY_ATTEMPTS = 5
PLATFORM_RETRY_DELAY_MS = 10_000


class TikTokScraper:
    def __init__(
        self,
        profile_dir: Path = BROWSER_PROFILE_DIR,
        headless: bool = False,
        proxy: dict | None = None,
        browser_channel: str | None = None,
        log: LogFn | None = None,
    ) -> None:
        self.profile_dir = Path(profile_dir)
        self.headless = headless
        self.proxy = proxy
        self.browser_channel = browser_channel
        self.log = log or (lambda message: None)

    def open_login_browser(self) -> None:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as p:
            context = self._launch_context(p, headless=False)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto("https://www.tiktok.com/", wait_until="domcontentloaded", timeout=60000)
                self.log("Login browser opened. Please log in to TikTok manually, then close the browser.")
                while len(context.pages) > 0:
                    time.sleep(1)
            finally:
                self._safe_close_context(context)

    def check_login_status(self) -> tuple[bool, str]:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as p:
            context = self._launch_context(p, headless=False)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto("https://www.tiktok.com/", wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(4000)
                text = _safe_body_text(page)
                cookies = context.cookies("https://www.tiktok.com/")
                cookie_names = {str(cookie.get("name", "")).lower() for cookie in cookies}
                login_cookie_names = {
                    "sessionid",
                    "sessionid_ss",
                    "sid_tt",
                    "sid_guard",
                    "uid_tt",
                    "uid_tt_ss",
                    "passport_csrf_token",
                    "passport_csrf_token_default",
                }
                has_login_cookie = bool(cookie_names & login_cookie_names)
                if has_login_cookie and not _has_visible_logged_out_ui(page):
                    return True, "已检测到 TikTok 浏览器登录状态。"
                if _has_logged_in_ui(page, text):
                    return True, "已从页面界面检测到 TikTok 登录状态。"
                if _looks_verification_challenge(text):
                    return False, "检测到验证码或访问验证提示，可能需要在登录浏览器中手动处理。"
                if has_login_cookie:
                    return False, "检测到登录 cookie，但页面仍显示登录入口，可能登录已过期。"
                return False, "未确认登录状态，请点击“打开登录浏览器”手动登录。"
            except Exception as exc:
                return False, f"登录状态检测失败：{exc}"
            finally:
                self._safe_close_context(context)

    def scrape_many(
        self,
        profiles: list[InputProfile],
        stop_requested: StopFn | None = None,
        progress: Callable[[int, int, ProfileResult], None] | None = None,
        date_filter: DateFilter | None = None,
    ) -> list[ProfileResult]:
        stop_requested = stop_requested or (lambda: False)
        date_filter = date_filter or DateFilter()
        results: list[ProfileResult] = []
        self.profile_dir.mkdir(parents=True, exist_ok=True)

        with sync_playwright() as p:
            context = self._launch_context(p, headless=self.headless)
            try:
                for index, profile in enumerate(profiles, start=1):
                    if stop_requested():
                        self.log("User stopped scraping.")
                        break

                    try:
                        result = self.scrape_profile(context, profile, stop_requested, date_filter)
                    except Exception as exc:
                        result = self._failed_result(profile, "error", str(exc))
                        self.log(f"{profile.username} failed; recorded and continuing: {exc}")
                        if _is_context_broken_error(exc):
                            self.log("Browser context looks broken. Restarting browser context.")
                            self._safe_close_context(context)
                            context = self._launch_context(p, headless=self.headless)

                    results.append(result)
                    if progress:
                        progress(index, len(profiles), result)
            finally:
                self._safe_close_context(context)
        return results

    def scrape_profile(
        self,
        context: BrowserContext,
        profile: InputProfile,
        stop_requested: StopFn,
        date_filter: DateFilter | None = None,
    ) -> ProfileResult:
        date_filter = date_filter or DateFilter()
        result = ProfileResult(username=profile.username, profile_url=profile.profile_url, scraped_at=now_text())
        self.log(f"正在访问：{profile.profile_url}")
        page: Page | None = None
        captured_payloads: list[dict] = []
        skipped_item_list_count = 0

        try:
            page = context.new_page()

            def on_response(response) -> None:
                nonlocal skipped_item_list_count
                if "/api/post/item_list/" not in response.url:
                    return
                payload = self._read_item_list_response(response)
                if payload is None:
                    skipped_item_list_count += 1
                    return
                captured_payloads.append(payload)
                self.log("已捕获有效 /api/post/item_list/ 响应。")

            page.on("response", on_response)
            page.goto(profile.profile_url, wait_until="domcontentloaded", timeout=70000)
            self._wait_for_api_or_page(page, captured_payloads, stop_requested)
            if skipped_item_list_count and not captured_payloads:
                self.log(f"跳过 {skipped_item_list_count} 个无效 item_list 响应，继续 fallback。")

            body_text = _safe_body_text(page)
            if _looks_platform_retry_later(body_text):
                body_text = self._retry_platform_error_page(page, profile.profile_url, stop_requested)
                if _looks_platform_retry_later(body_text):
                    result.status = "platform_retry_later"
                    result.error_message = "TikTok 页面提示出错了/请稍后重试，可能是 IP、地区、风控或平台临时问题。"
                    self.log(f"{profile.username} 页面连续提示稍后重试，已记录并继续下一个。")
                    return result

            if _looks_blocked(body_text):
                result.status = "login_or_verification_required"
                result.error_message = "检测到验证码或访问验证提示。"
                self.log(result.error_message)
                return result

            self._fill_profile_from_page(page, result)
            if captured_payloads and date_filter.enabled:
                result.videos = self._collect_filtered_videos(page, captured_payloads, profile.username, date_filter, stop_requested)
                result.video_count_on_first_page = len(result.videos)
                self.log(f"日期筛选后保留 {result.video_count_on_first_page} 条作品。")
            elif captured_payloads:
                result.videos = self._parse_videos_from_item_list(captured_payloads[-1], profile.username)[:MAX_VIDEOS]
                result.video_count_on_first_page = len(result.videos)
                self.log(f"item_list 解析到 {result.video_count_on_first_page} 条作品。")
            else:
                self.log("没有捕获到有效 item_list，开始 fallback 到 DOM。")
                result.videos = self._parse_videos_from_dom(page)
                result.video_count_on_first_page = len(result.videos)
                self.log(f"DOM fallback 解析到 {result.video_count_on_first_page} 条作品。")

            if not result.videos:
                result.status = "no_videos"
                result.error_message = "未抓到第一页作品数据，可能页面未加载、账号无公开视频或被限制。"
            else:
                result.status = "success"
            self.log(f"{profile.username} 采集完成：{result.status}")
            return result
        except PlaywrightTimeoutError as exc:
            result.status = "timeout"
            result.error_message = f"页面加载超时：{exc}"
            self.log(result.error_message)
            return result
        except Exception as exc:
            result.status = "error"
            result.error_message = str(exc)
            self.log(f"{profile.username} 采集失败：{exc}")
            if _is_context_broken_error(exc):
                raise
            return result
        finally:
            if page is not None:
                self._safe_close_page(page)

    def _failed_result(self, profile: InputProfile, status: str, error_message: str) -> ProfileResult:
        return ProfileResult(
            username=profile.username,
            profile_url=profile.profile_url,
            status=status,
            error_message=error_message,
            scraped_at=now_text(),
        )

    def _launch_context(self, playwright, headless: bool) -> BrowserContext:
        options = {
            "user_data_dir": str(self.profile_dir),
            "headless": headless,
            "proxy": self.proxy,
            "viewport": {"width": 1366, "height": 900},
            "locale": "zh-CN",
            "timezone_id": "Asia/Shanghai",
            "args": ["--disable-blink-features=AutomationControlled"],
        }
        channels = [self.browser_channel] if self.browser_channel else [None, "msedge", "chrome"]
        last_error: Exception | None = None
        for channel in channels:
            try:
                launch_options = dict(options)
                if channel:
                    launch_options["channel"] = channel
                return playwright.chromium.launch_persistent_context(**launch_options)
            except Exception as exc:
                last_error = exc
                if channel:
                    self.log(f"浏览器通道 {channel} 启动失败，尝试下一个可用通道。")
        raise RuntimeError(
            "无法启动 Playwright 浏览器。请运行 `python -m playwright install chromium`，"
            "或安装 Microsoft Edge / Google Chrome 后重试。"
        ) from last_error

    def _safe_close_context(self, context: BrowserContext) -> None:
        try:
            context.close()
        except Exception as exc:
            if _is_already_closed_error(exc):
                return
            self.log(f"关闭浏览器时出现异常：{exc}")

    def _safe_close_page(self, page: Page) -> None:
        try:
            page.close()
        except Exception as exc:
            if _is_already_closed_error(exc):
                return
            self.log(f"关闭页面时出现异常：{exc}")

    def _read_item_list_response(self, response) -> dict | None:
        try:
            if response.status != 200:
                return None
            content_type = response.headers.get("content-type", "")
            if "json" not in content_type.lower():
                return None
            text = response.text()
            if not text or not text.strip():
                return None
            payload = json.loads(text)
            items = payload.get("itemList") or payload.get("items")
            if not isinstance(items, list):
                return None
            return payload
        except Exception:
            return None

    def _wait_for_api_or_page(self, page: Page, payloads: list[dict], stop_requested: StopFn) -> None:
        deadline = time.time() + 20
        while time.time() < deadline:
            if stop_requested() or payloads:
                return
            page.wait_for_timeout(500)
        page.mouse.wheel(0, 900)
        deadline = time.time() + 12
        while time.time() < deadline:
            if stop_requested() or payloads:
                return
            page.wait_for_timeout(500)

    def _retry_platform_error_page(self, page: Page, profile_url: str, stop_requested: StopFn) -> str:
        body_text = _safe_body_text(page)
        for attempt in range(1, PLATFORM_RETRY_ATTEMPTS + 1):
            if stop_requested() or not _looks_platform_retry_later(body_text):
                return body_text
            self.log(
                f"TikTok 页面提示出错/稍后重试，{PLATFORM_RETRY_DELAY_MS // 1000}s 后第 {attempt}/{PLATFORM_RETRY_ATTEMPTS} 次重试。"
            )
            page.wait_for_timeout(PLATFORM_RETRY_DELAY_MS)
            try:
                page.goto(profile_url, wait_until="domcontentloaded", timeout=70000)
                page.wait_for_timeout(3000)
            except Exception as exc:
                self.log(f"平台错误页重试加载失败：{exc}")
            body_text = _safe_body_text(page)
        return body_text

    def _collect_filtered_videos(
        self,
        page: Page,
        payloads: list[dict],
        username: str,
        date_filter: DateFilter,
        stop_requested: StopFn,
    ) -> list[VideoData]:
        videos_by_url: dict[str, VideoData] = {}
        processed_payload_ids: set[int] = set()
        stop_by_date = False
        no_new_rounds = 0

        def consume_payloads() -> int:
            nonlocal stop_by_date
            added = 0
            for payload in list(payloads):
                payload_id = id(payload)
                if payload_id in processed_payload_ids:
                    continue
                processed_payload_ids.add(payload_id)
                parsed = self._parse_videos_from_item_list(payload, username)
                if not parsed:
                    continue
                timestamps = [video.create_ts for video in parsed if video.create_ts is not None]
                if timestamps and min(timestamps) < (date_filter.start_ts or 0):
                    stop_by_date = True
                for video in parsed:
                    if not date_filter.includes(video.create_ts):
                        continue
                    key = video.url or video.title or str(video.create_ts)
                    if key and key not in videos_by_url:
                        videos_by_url[key] = video
                        added += 1
            return added

        consume_payloads()
        for scroll_index in range(1, date_filter.max_scroll_pages + 1):
            if stop_requested() or stop_by_date:
                break
            before_payload_count = len(payloads)
            before_video_count = len(videos_by_url)
            self.log(f"日期筛选已滚动 {scroll_index}/{date_filter.max_scroll_pages} 页。")
            page.mouse.wheel(0, 1400)
            page.wait_for_timeout(date_filter.scroll_wait_ms)
            consume_payloads()
            if len(payloads) == before_payload_count and len(videos_by_url) == before_video_count:
                no_new_rounds += 1
            else:
                no_new_rounds = 0
            if no_new_rounds >= 3:
                self.log("连续多次滚动没有新作品响应，停止滚动。")
                break
        return list(videos_by_url.values())

    def _parse_videos_from_item_list(self, payload: dict, username: str) -> list[VideoData]:
        items = payload.get("itemList") or payload.get("items") or []
        videos: list[VideoData] = []
        for item in items[:MAX_VIDEOS]:
            stats = item.get("stats") or {}
            stats_v2 = item.get("statsV2") or {}
            video_id = item.get("id") or item.get("itemId")
            author_name = find_first(item, ("uniqueId",)) or username
            create_ts = to_timestamp(item.get("createTime"))
            videos.append(
                VideoData(
                    views=keep_metric_text(stats.get("playCount") or stats_v2.get("playCount")),
                    likes=keep_metric_text(stats.get("diggCount") or stats_v2.get("diggCount")),
                    comments=keep_metric_text(stats.get("commentCount") or stats_v2.get("commentCount")),
                    favorites=keep_metric_text(stats.get("collectCount") or stats_v2.get("collectCount")),
                    title=keep_metric_text(item.get("desc")),
                    publish_time=format_tiktok_time(create_ts),
                    url=item.get("shareUrl") or safe_join_tiktok_video_url(author_name, video_id),
                    create_ts=create_ts,
                )
            )
        return videos

    def _fill_profile_from_page(self, page: Page, result: ProfileResult) -> None:
        data = self._read_embedded_json(page)
        if data:
            account = _extract_account_info(data, result.username)
            result.display_name = account.get("display_name") or keep_metric_text(find_first(data, ("nickname", "displayName")))
            result.followers = account.get("followers") or keep_metric_text(find_first(data, ("followerCount", "followers")))
            result.following = account.get("following") or keep_metric_text(find_first(data, ("followingCount", "following")))
            result.likes = account.get("likes") or keep_metric_text(find_first(data, ("heartCount", "likes")))

        text = _safe_body_text(page)
        if not result.followers:
            result.followers = _extract_near_label(text, "Followers")
        if not result.following:
            result.following = _extract_near_label(text, "Following")
        if not result.likes:
            result.likes = _extract_near_label(text, "Likes")
        if not result.display_name:
            result.display_name = _first_non_empty_line(text)

    def _read_embedded_json(self, page: Page) -> dict:
        for selector in ("script#__UNIVERSAL_DATA_FOR_REHYDRATION__", "script#SIGI_STATE"):
            try:
                raw = page.locator(selector).text_content(timeout=1500)
                if raw:
                    return json.loads(raw)
            except Exception:
                continue
        return {}

    def _parse_videos_from_dom(self, page: Page) -> list[VideoData]:
        videos: list[VideoData] = []
        anchors = page.locator('a[href*="/video/"]')
        count = min(anchors.count(), MAX_VIDEOS)
        seen: set[str] = set()
        for index in range(count):
            try:
                anchor = anchors.nth(index)
                href = anchor.get_attribute("href") or ""
                if not href or href in seen:
                    continue
                seen.add(href)
                text = anchor.inner_text(timeout=1500)
                videos.append(
                    VideoData(
                        views=_extract_view_text(text),
                        title=_clean_dom_title(text),
                        url=href if href.startswith("http") else f"https://www.tiktok.com{href}",
                    )
                )
            except Exception:
                continue
        return videos


def _safe_body_text(page: Page) -> str:
    try:
        return page.locator("body").inner_text(timeout=5000)
    except Exception:
        return ""


def _looks_blocked(text: str) -> bool:
    lowered = text.lower()
    markers = ["verify", "captcha", "\u9a8c\u8bc1\u7801", "please wait", "security check"]
    return any(marker in lowered for marker in markers)


def _looks_platform_retry_later(text: str) -> bool:
    lowered = text.lower()
    markers = [
        "\u51fa\u9519\u4e86",
        "\u5f88\u62b1\u6b49",
        "\u8bf7\u7a0d\u540e\u91cd\u8bd5",
        "something went wrong",
        "please try again later",
        "try again later",
    ]
    return any(marker in lowered for marker in markers)


def _looks_verification_challenge(text: str) -> bool:
    return _looks_blocked(text)


def _has_logged_in_ui(page: Page, text: str) -> bool:
    selectors = [
        '[data-e2e="profile-icon"]',
        '[data-e2e="nav-profile"]',
        '[data-e2e="upload-icon"]',
        'a[href="/upload"]',
        'a[href*="/upload"]',
    ]
    for selector in selectors:
        try:
            if page.locator(selector).count() > 0:
                return True
        except Exception:
            continue

    lowered = text.lower()
    logged_in_markers = ["upload", "\u4e0a\u4f20", "profile", "view profile", "\u6d88\u606f", "inbox"]
    logged_out_markers = ["log in", "sign up", "\u767b\u5f55", "\u6ce8\u518c"]
    return any(marker in lowered for marker in logged_in_markers) and not any(
        marker in lowered for marker in logged_out_markers
    )


def _has_visible_logged_out_ui(page: Page) -> bool:
    selectors = [
        '[data-e2e="top-login-button"]',
        '[data-e2e="login-button"]',
        'button:has-text("Log in")',
        'button:has-text("\u767b\u5f55")',
        'a:has-text("Log in")',
        'a:has-text("\u767b\u5f55")',
    ]
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if locator.count() > 0 and locator.is_visible(timeout=500):
                return True
        except Exception:
            continue
    return False


def _extract_near_label(text: str, label: str) -> str:
    pattern = rf"([0-9][0-9.,]*\s*[KMBkmb\u4e07\u4ebf]?)\s*{re.escape(label)}"
    match = re.search(pattern, text)
    return match.group(1).strip() if match else ""


def _extract_view_text(text: str) -> str:
    match = re.search(r"([0-9][0-9.,]*\s*[KMBkmb\u4e07\u4ebf]?)", text or "")
    return match.group(1).strip() if match else ""


def _clean_dom_title(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[0] if lines else ""


def _extract_account_info(data: object, username: str) -> dict[str, str]:
    for node in _walk_dicts(data):
        user = node.get("user")
        stats = node.get("stats")
        if isinstance(user, dict) and isinstance(stats, dict):
            unique_id = keep_metric_text(user.get("uniqueId"))
            if username and unique_id and unique_id.lower() != username.lower():
                continue
            return {
                "display_name": keep_metric_text(user.get("nickname")),
                "followers": keep_metric_text(stats.get("followerCount")),
                "following": keep_metric_text(stats.get("followingCount")),
                "likes": keep_metric_text(stats.get("heartCount") or stats.get("diggCount")),
            }

    for node in _walk_dicts(data):
        if not {"followerCount", "heartCount"}.intersection(node.keys()):
            continue
        return {
            "display_name": keep_metric_text(node.get("nickname")),
            "followers": keep_metric_text(node.get("followerCount")),
            "following": keep_metric_text(node.get("followingCount")),
            "likes": keep_metric_text(node.get("heartCount") or node.get("diggCount")),
        }
    return {}


def _walk_dicts(data: object):
    if isinstance(data, dict):
        yield data
        for value in data.values():
            yield from _walk_dicts(value)
    elif isinstance(data, list):
        for item in data:
            yield from _walk_dicts(item)


def _first_non_empty_line(text: str) -> str:
    for line in text.splitlines():
        clean = line.strip()
        if clean:
            return clean[:100]
    return ""


def _is_already_closed_error(exc: Exception) -> bool:
    message = str(exc).lower()
    markers = [
        "target page, context or browser has been closed",
        "browser has been closed",
        "targetclosederror",
        "e pipe",
        "epipe",
    ]
    return any(marker in message for marker in markers)


def _is_context_broken_error(exc: Exception) -> bool:
    message = str(exc).lower()
    markers = [
        "failed to open a new tab",
        "target.createtarget",
        "browsercontext.new_page",
        "target page, context or browser has been closed",
        "browser has been closed",
    ]
    return any(marker in message for marker in markers)
