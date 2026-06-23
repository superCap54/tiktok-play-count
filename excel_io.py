from __future__ import annotations

from pathlib import Path
from typing import Iterable

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from utils import (
    InputProfile,
    ProfileResult,
    account_output_headers,
    normalize_profile_url,
    video_output_headers,
)


TEMPLATE_HEADERS = ["profile_url", "notes"]


def create_template(path: str | Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "profiles"
    sheet.append(TEMPLATE_HEADERS)
    sheet.append(["https://www.tiktok.com/@kingbach", "示例：只填 TikTok 博主主页链接"])
    sheet.append(["https://www.tiktok.com/@tiktok", "示例：每行一个博主主页"])
    _style_header(sheet)
    _autosize(sheet)
    workbook.save(path)


def read_template(path: str | Path) -> list[InputProfile]:
    workbook = load_workbook(path)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        return []

    header_map = {
        str(value).strip().lower(): index
        for index, value in enumerate(rows[0])
        if value is not None and str(value).strip()
    }
    profiles: list[InputProfile] = []
    for row in rows[1:]:
        profile_url = _cell(row, header_map.get("profile_url"))
        notes = _cell(row, header_map.get("notes"))
        name, url = normalize_profile_url("", profile_url)
        if name or url:
            profiles.append(InputProfile(username=name, profile_url=url, notes=notes))
    return profiles


def write_results(path: str | Path, results: Iterable[ProfileResult]) -> None:
    result_list = list(results)
    workbook = Workbook()

    video_sheet = workbook.active
    video_sheet.title = "作品明细"
    video_sheet.append(video_output_headers())
    for result in result_list:
        if result.videos:
            for video in result.videos:
                video_sheet.append(
                    [
                        result.username,
                        video.url,
                        video.views,
                        video.likes,
                        video.comments,
                        video.favorites,
                        video.title,
                        video.publish_time,
                    ]
                )
        else:
            video_sheet.append(
                [
                    result.username,
                    result.profile_url,
                    "",
                    "",
                    "",
                    "",
                    result.error_message or result.status,
                    result.scraped_at,
                ]
            )

    account_sheet = workbook.create_sheet("账号信息")
    account_sheet.append(account_output_headers())
    for result in result_list:
        account_sheet.append(
            [
                result.username,
                result.profile_url,
                result.followers,
                result.likes,
                result.status,
                result.error_message,
                result.scraped_at,
            ]
        )

    for sheet in workbook.worksheets:
        _style_header(sheet)
        _autosize(sheet, max_width=48)
    workbook.save(path)


def _cell(row: tuple, index: int | None) -> str:
    if index is None or index >= len(row) or row[index] is None:
        return ""
    return str(row[index]).strip()


def _style_header(sheet) -> None:
    fill = PatternFill("solid", fgColor="1F2937")
    for cell in sheet[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = fill


def _autosize(sheet, max_width: int = 32) -> None:
    for column_cells in sheet.columns:
        letter = get_column_letter(column_cells[0].column)
        width = min(
            max(len(str(cell.value or "")) for cell in column_cells) + 2,
            max_width,
        )
        sheet.column_dimensions[letter].width = max(width, 12)
