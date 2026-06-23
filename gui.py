from __future__ import annotations

import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from PyQt6.QtCore import QObject, QDate, QThread, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDateEdit,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from excel_io import create_template, read_template, write_results
from scraper import TikTokScraper
from utils import (
    APP_DIR,
    BROWSER_PROFILE_DIR,
    DateFilter,
    InputProfile,
    ProfileResult,
    date_to_end_timestamp,
    date_to_start_timestamp,
)


APP_ICON_PATH = APP_DIR / "app_icon.ico"


class LoginWorker(QObject):
    log = pyqtSignal(str)
    finished = pyqtSignal()

    def run(self) -> None:
        try:
            TikTokScraper(log=self.log.emit).open_login_browser()
        except Exception as exc:
            self.log.emit(f"登录浏览器启动失败：{exc}")
        finally:
            self.finished.emit()


class CheckLoginWorker(QObject):
    finished = pyqtSignal(bool, str)

    def run(self) -> None:
        ok, message = TikTokScraper().check_login_status()
        self.finished.emit(ok, message)


class ScrapeWorker(QObject):
    log = pyqtSignal(str)
    progress = pyqtSignal(int, int, object)
    error = pyqtSignal(str)
    finished = pyqtSignal(list)

    def __init__(self, profiles: list[InputProfile], date_filter: DateFilter) -> None:
        super().__init__()
        self.profiles = profiles
        self.date_filter = date_filter
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        try:
            scraper = TikTokScraper(log=self.log.emit)
            results = scraper.scrape_many(
                self.profiles,
                stop_requested=lambda: self._stop,
                progress=lambda done, total, result: self.progress.emit(done, total, result),
                date_filter=self.date_filter,
            )
            self.finished.emit(results)
        except Exception as exc:
            self.error.emit(str(exc))
            self.finished.emit([])


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("TikTok 播放量采集工具")
        if APP_ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(APP_ICON_PATH)))
        self.resize(1260, 880)
        self.profiles: list[InputProfile] = []
        self.results: list[ProfileResult] = []
        self.input_path: Path | None = None
        self.output_path: Path = APP_DIR / "tiktok_results.xlsx"
        self.scrape_worker: ScrapeWorker | None = None
        self.scrape_thread: QThread | None = None
        self._build_ui()
        self._apply_style()
        self._set_status(False, "未检测")

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(16)

        title = QLabel("TikTok 博主作品数据采集")
        title.setObjectName("Title")
        subtitle = QLabel("使用 Playwright 专用浏览器 profile 登录，并监听 TikTok 页面自然产生的 item_list 数据。")
        subtitle.setObjectName("Subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        login_card = QFrame()
        login_card.setObjectName("Panel")
        login_layout = QGridLayout(login_card)
        self.login_status = QLabel()
        self.login_hint = QLabel("请在弹出的浏览器中手动登录 TikTok。程序不会保存账号密码，只保存浏览器登录状态。")
        self.login_hint.setWordWrap(True)
        self.open_login_btn = QPushButton("打开登录浏览器")
        self.check_login_btn = QPushButton("检测登录状态")
        self.open_login_btn.clicked.connect(self.open_login_browser)
        self.check_login_btn.clicked.connect(self.check_login_status)
        login_layout.addWidget(QLabel("TikTok 登录状态"), 0, 0)
        login_layout.addWidget(self.login_status, 0, 1)
        login_layout.addWidget(self.open_login_btn, 0, 2)
        login_layout.addWidget(self.check_login_btn, 0, 3)
        login_layout.addWidget(self.login_hint, 1, 0, 1, 4)
        root.addWidget(login_card)

        filter_card = QFrame()
        filter_card.setObjectName("Panel")
        filter_layout = QGridLayout(filter_card)
        self.enable_date_filter = QCheckBox("启用发布时间筛选")
        self.start_date = QDateEdit()
        self.end_date = QDateEdit()
        for editor in (self.start_date, self.end_date):
            editor.setCalendarPopup(True)
            editor.setDisplayFormat("yyyy-MM-dd")
        today = date.today()
        self.start_date.setDate(QDate(today.year, today.month, today.day).addDays(-30))
        self.end_date.setDate(QDate(today.year, today.month, today.day))
        self.max_scroll_pages = QSpinBox()
        self.max_scroll_pages.setRange(1, 200)
        self.max_scroll_pages.setValue(20)
        week_btn = QPushButton("近7天")
        month_btn = QPushButton("近30天")
        all_btn = QPushButton("全部")
        week_btn.clicked.connect(lambda: self.set_quick_range(7))
        month_btn.clicked.connect(lambda: self.set_quick_range(30))
        all_btn.clicked.connect(self.disable_date_filter)
        filter_layout.addWidget(self.enable_date_filter, 0, 0)
        filter_layout.addWidget(QLabel("开始日期"), 0, 1)
        filter_layout.addWidget(self.start_date, 0, 2)
        filter_layout.addWidget(QLabel("结束日期"), 0, 3)
        filter_layout.addWidget(self.end_date, 0, 4)
        filter_layout.addWidget(QLabel("最大滚动页数"), 1, 0)
        filter_layout.addWidget(self.max_scroll_pages, 1, 1)
        filter_layout.addWidget(week_btn, 1, 2)
        filter_layout.addWidget(month_btn, 1, 3)
        filter_layout.addWidget(all_btn, 1, 4)
        root.addWidget(filter_card)

        button_row = QHBoxLayout()
        self.template_btn = QPushButton("生成 Excel 模板")
        self.import_btn = QPushButton("导入 Excel 模板")
        self.start_btn = QPushButton("开始采集")
        self.start_btn.setObjectName("Primary")
        self.stop_btn = QPushButton("停止采集")
        self.stop_btn.setEnabled(False)
        self.template_btn.clicked.connect(self.create_template)
        self.import_btn.clicked.connect(self.import_template)
        self.start_btn.clicked.connect(self.start_scrape)
        self.stop_btn.clicked.connect(self.stop_scrape)
        for button in [self.template_btn, self.import_btn, self.start_btn, self.stop_btn]:
            button_row.addWidget(button)
        button_row.addStretch(1)
        root.addLayout(button_row)

        self.progress = QProgressBar()
        self.progress.setValue(0)
        root.addWidget(self.progress)

        body = QHBoxLayout()
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["用户名", "状态", "错误信息"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setPlaceholderText("实时日志会显示在这里...")
        body.addWidget(self.table, 3)
        body.addWidget(self.log_box, 2)
        root.addLayout(body, 1)

        self.path_label = QLabel(f"输出文件固定保存到软件同目录：{self.output_path}")
        self.path_label.setObjectName("Subtitle")
        root.addWidget(self.path_label)
        self.setCentralWidget(central)

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QWidget { font-family: "Microsoft YaHei", "Segoe UI"; font-size: 14px; color: #172033; background: #F6F7FB; }
            #Title { font-size: 28px; font-weight: 800; color: #101828; }
            #Subtitle { color: #667085; }
            #Panel { background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 8px; }
            QPushButton { background: #FFFFFF; border: 1px solid #D0D5DD; border-radius: 7px; padding: 9px 14px; font-weight: 600; }
            QPushButton:hover { background: #F9FAFB; border-color: #98A2B3; }
            QPushButton:pressed { background: #EEF2F6; }
            QPushButton:disabled { color: #98A2B3; background: #F2F4F7; }
            QPushButton#Primary { background: #111827; color: #FFFFFF; border-color: #111827; }
            QTextEdit, QTableWidget, QDateEdit, QSpinBox { background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 8px; padding: 4px; }
            QHeaderView::section { background: #F2F4F7; border: 0; padding: 8px; font-weight: 700; }
            QProgressBar { background: #EAECF0; border: 0; border-radius: 6px; height: 12px; }
            QProgressBar::chunk { background: #12B76A; border-radius: 6px; }
            """
        )

    def set_quick_range(self, days: int) -> None:
        today = date.today()
        start = today - timedelta(days=days - 1)
        self.start_date.setDate(QDate(start.year, start.month, start.day))
        self.end_date.setDate(QDate(today.year, today.month, today.day))
        self.enable_date_filter.setChecked(True)

    def disable_date_filter(self) -> None:
        self.enable_date_filter.setChecked(False)

    def build_date_filter(self) -> DateFilter:
        if not self.enable_date_filter.isChecked():
            return DateFilter(enabled=False)
        start = self.start_date.date().toPyDate()
        end = self.end_date.date().toPyDate()
        if start > end:
            start, end = end, start
        return DateFilter(
            enabled=True,
            start_ts=date_to_start_timestamp(start),
            end_ts=date_to_end_timestamp(end),
            max_scroll_pages=self.max_scroll_pages.value(),
        )

    def append_log(self, message: str) -> None:
        self.log_box.append(message)

    def _set_status(self, ok: bool, message: str) -> None:
        color = "#027A48" if ok else "#B42318"
        self.login_status.setText(f"<b style='color:{color}'>{message}</b>")

    def create_template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "保存 Excel 模板", str(APP_DIR / "tiktok_template.xlsx"), "Excel 文件 (*.xlsx)")
        if not path:
            return
        create_template(path)
        self.append_log(f"Excel 模板已生成：{path}")

    def import_template(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入 Excel 模板", str(APP_DIR), "Excel 文件 (*.xlsx)")
        if not path:
            return
        self.profiles = read_template(path)
        self.input_path = Path(path)
        self.append_log(f"已导入 {len(self.profiles)} 个博主：{path}")
        QMessageBox.information(self, "导入完成", f"已导入 {len(self.profiles)} 个博主。")

    def open_login_browser(self) -> None:
        self.open_login_btn.setEnabled(False)
        self.login_thread = QThread()
        self.login_worker = LoginWorker()
        self.login_worker.moveToThread(self.login_thread)
        self.login_thread.started.connect(self.login_worker.run)
        self.login_worker.log.connect(self.append_log)
        self.login_worker.finished.connect(self.login_thread.quit)
        self.login_worker.finished.connect(lambda: self.open_login_btn.setEnabled(True))
        self.login_thread.start()

    def check_login_status(self) -> None:
        self.check_login_btn.setEnabled(False)
        self.check_thread = QThread()
        self.check_worker = CheckLoginWorker()
        self.check_worker.moveToThread(self.check_thread)
        self.check_thread.started.connect(self.check_worker.run)
        self.check_worker.finished.connect(self.on_login_checked)
        self.check_worker.finished.connect(self.check_thread.quit)
        self.check_thread.start()

    def on_login_checked(self, ok: bool, message: str) -> None:
        self._set_status(ok, message)
        self.append_log(message)
        self.check_login_btn.setEnabled(True)

    def start_scrape(self) -> None:
        if not self.profiles:
            QMessageBox.warning(self, "缺少模板", "请先导入 Excel 模板。")
            return
        date_filter = self.build_date_filter()
        if date_filter.enabled:
            self.append_log(
                f"已启用发布时间筛选，最大滚动 {date_filter.max_scroll_pages} 页。"
            )
        BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        self.results = []
        self.table.setRowCount(0)
        self.progress.setMaximum(len(self.profiles))
        self.progress.setValue(0)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.scrape_thread = QThread()
        self.scrape_worker = ScrapeWorker(self.profiles, date_filter)
        self.scrape_worker.moveToThread(self.scrape_thread)
        self.scrape_thread.started.connect(self.scrape_worker.run)
        self.scrape_worker.log.connect(self.append_log)
        self.scrape_worker.progress.connect(self.on_scrape_progress)
        self.scrape_worker.error.connect(self.on_scrape_error)
        self.scrape_worker.finished.connect(self.on_scrape_finished)
        self.scrape_worker.finished.connect(self.scrape_thread.quit)
        self.scrape_thread.start()

    def stop_scrape(self) -> None:
        if self.scrape_worker:
            self.scrape_worker.stop()
            self.append_log("正在请求停止采集，当前页面完成后会退出。")
        self.stop_btn.setEnabled(False)

    def on_scrape_progress(self, done: int, total: int, result: ProfileResult) -> None:
        self.progress.setValue(done)
        self.results.append(result)
        row = self.table.rowCount()
        self.table.insertRow(row)
        values = [result.username, result.status, result.error_message]
        for column, value in enumerate(values):
            self.table.setItem(row, column, QTableWidgetItem(value))

    def on_scrape_error(self, message: str) -> None:
        self.append_log(f"采集线程异常：{message}")

    def on_scrape_finished(self, results: list[ProfileResult]) -> None:
        if results:
            self.results = results
        try:
            write_results(self.output_path, self.results)
        except PermissionError:
            self.append_log("结果导出失败：请先关闭已经打开的 tiktok_results.xlsx。")
            QMessageBox.warning(self, "导出失败", "请先关闭已经打开的 tiktok_results.xlsx，然后重新采集。")
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            return
        except Exception as exc:
            self.append_log(f"结果导出失败：{exc}")
            QMessageBox.warning(self, "导出失败", f"结果导出失败：{exc}")
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            return

        self.append_log(f"结果已导出：{self.output_path}")
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        reply = QMessageBox.question(
            self,
            "采集完成",
            f"已经爬完，结果已保存到：\n{self.output_path}\n\n是否打开导出文件所在文件夹？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            subprocess.Popen(["explorer", f"/select,{self.output_path}"])


def run_app() -> int:
    _set_windows_app_user_model_id()
    app = QApplication(sys.argv)
    if APP_ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(APP_ICON_PATH)))
    window = MainWindow()
    window.show()
    return app.exec()


def _set_windows_app_user_model_id() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SuperCap54.TikTokPlayCount.Tool")
    except Exception:
        pass
