from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook

from excel_io import create_template, read_template, write_results
from scraper import TikTokScraper, _looks_platform_retry_later
from utils import (
    DateFilter,
    ProfileResult,
    VideoData,
    date_to_end_timestamp,
    date_to_start_timestamp,
    keep_metric_text,
    normalize_profile_url,
)


def test_metric_text_kept() -> None:
    assert keep_metric_text("256") == "256"
    assert keep_metric_text("125.8K") == "125.8K"
    assert keep_metric_text("1.2M") == "1.2M"


def test_normalize_profile_url() -> None:
    assert normalize_profile_url("@kingbach", "") == ("kingbach", "https://www.tiktok.com/@kingbach")
    assert normalize_profile_url("", "https://www.tiktok.com/@kingbach?lang=en") == (
        "kingbach",
        "https://www.tiktok.com/@kingbach?lang=en",
    )
    assert normalize_profile_url("", "kingbach") == ("kingbach", "https://www.tiktok.com/@kingbach")


def test_excel_template() -> None:
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "template.xlsx"
        create_template(path)
        assert path.exists()
        profiles = read_template(path)
        assert len(profiles) == 2
        assert profiles[0].profile_url == "https://www.tiktok.com/@kingbach"


def test_result_workbook_has_video_and_account_sheets() -> None:
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "results.xlsx"
        result = ProfileResult(
            username="demo",
            profile_url="https://www.tiktok.com/@demo",
            followers="1.2M",
            likes="8.8M",
            status="success",
            scraped_at="2026-06-23 12:00:00",
            videos=[
                VideoData(
                    url="https://www.tiktok.com/@demo/video/1",
                    views="125.8K",
                    likes="1K",
                    comments="2",
                    favorites="3",
                    title="作品",
                    publish_time="2026-06-23 12:00:00",
                )
            ],
        )
        write_results(path, [result])
        workbook = load_workbook(path)
        assert workbook.sheetnames == ["作品明细", "账号信息"]
        assert [cell.value for cell in workbook["作品明细"][1]] == [
            "用户名",
            "作品链接",
            "播放量",
            "点赞数",
            "评论数",
            "收藏数",
            "作品名称",
            "发布时间",
        ]
        assert [cell.value for cell in workbook["账号信息"][1]] == [
            "用户名",
            "主页链接",
            "粉丝数量",
            "点赞数量",
            "状态",
            "错误信息",
            "采集时间",
        ]


def test_platform_retry_later_detection() -> None:
    assert _looks_platform_retry_later("\u51fa\u9519\u4e86\n\u5f88\u62b1\u6b49\uff01\u8bf7\u7a0d\u540e\u91cd\u8bd5\u3002")
    assert _looks_platform_retry_later("Something went wrong. Please try again later.")


def test_date_filter_range() -> None:
    start = date_to_start_timestamp(date(2026, 6, 1))
    end = date_to_end_timestamp(date(2026, 6, 30))
    date_filter = DateFilter(enabled=True, start_ts=start, end_ts=end)
    assert date_filter.includes(date_to_start_timestamp(date(2026, 6, 15)))
    assert not date_filter.includes(date_to_start_timestamp(date(2026, 5, 31)))
    assert date_filter.is_older_than_start(date_to_start_timestamp(date(2026, 5, 31)))


def test_item_list_parser_keeps_create_timestamp() -> None:
    scraper = TikTokScraper()
    payload = {
        "itemList": [
            {
                "id": "123",
                "desc": "demo",
                "createTime": 1782098668,
                "author": {"uniqueId": "demo"},
                "stats": {
                    "playCount": "125.8K",
                    "diggCount": "1K",
                    "commentCount": "2",
                    "collectCount": "3",
                },
            }
        ]
    }
    videos = scraper._parse_videos_from_item_list(payload, "demo")
    assert len(videos) == 1
    assert videos[0].views == "125.8K"
    assert videos[0].create_ts == 1782098668


if __name__ == "__main__":
    test_metric_text_kept()
    test_normalize_profile_url()
    test_excel_template()
    test_result_workbook_has_video_and_account_sheets()
    test_platform_retry_later_detection()
    test_date_filter_range()
    test_item_list_parser_keeps_create_timestamp()
    print("基础测试通过")
