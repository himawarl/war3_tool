from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPoint, QRect, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from war3_tool.tools.image_finder.service import (
    DEFAULT_STEP_COLOR_CHECK,
    DEFAULT_STEP_COLOR_DOMINANCE,
    DEFAULT_STEP_COLOR_SCOPE,
    DEFAULT_STEP_INTERVAL_MS,
    DEFAULT_STEP_LOOP_COUNT,
    DEFAULT_STEP_MATCH_MODE,
    DEFAULT_STEP_MAX_SCALE,
    DEFAULT_STEP_MIN_COLOR_RATIO,
    DEFAULT_STEP_MIN_SCALE,
    DEFAULT_STEP_SCALE_STEP,
    DEFAULT_STEP_THRESHOLD,
    MATCH_MODE_COLOR,
    MATCH_MODE_GRAY,
    ImageFindStepConfig,
    ImageMatch,
    WindowTarget,
    activate_window,
    capture_screen,
    capture_window_client_candidates,
    crop_match,
    draw_match_preview,
    ensure_template_image_dir,
    find_template,
    load_image_find_step,
    next_template_image_name,
    offset_match,
    qimage_bytes,
    read_image,
    sanitize_template_name,
    save_image_find_step,
    unique_template_image_path,
    window_at_point,
    window_from_handle,
)
from war3_tool.ui.image_picker import ImagePicker


@dataclass(slots=True)
class FindResult:
    match: ImageMatch
    preview_png: bytes
    crop_png: bytes | None
    target_name: str
    global_center: tuple[int, int] | None
    elapsed_ms: int
    iteration: int


@dataclass(slots=True)
class _SourceCandidate:
    image: np.ndarray
    origin: tuple[int, int]
    target_name: str
    search_rect: tuple[int, int, int, int]


class _ImageRegionCanvas(QLabel):
    selected = Signal(tuple)

    def __init__(self, pixmap: QPixmap) -> None:
        super().__init__()
        self._source_pixmap = pixmap
        self._scaled_pixmap = QPixmap()
        self._image_rect = QRect()
        self._start: QPoint | None = None
        self._current: QPoint | None = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(900, 620)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        super().resizeEvent(event)
        self._rescale()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        super().showEvent(event)
        self._rescale()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() != Qt.MouseButton.LeftButton or not self._image_rect.contains(
            event.position().toPoint()
        ):
            return
        self._start = event.position().toPoint()
        self._current = self._start
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if self._start is None:
            return
        self._current = event.position().toPoint()
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() != Qt.MouseButton.LeftButton or self._start is None:
            return
        self._current = event.position().toPoint()
        rect = QRect(self._start, self._current).normalized().intersected(self._image_rect)
        self._start = None
        self._current = None
        self.update()
        if rect.width() < 4 or rect.height() < 4:
            return
        self.selected.emit(self._display_rect_to_image_rect(rect))

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        super().paintEvent(event)
        if self._start is None or self._current is None:
            return
        rect = QRect(self._start, self._current).normalized().intersected(self._image_rect)
        if rect.isNull():
            return
        painter = QPainter(self)
        painter.setPen(QColor("#ef4444"))
        painter.fillRect(rect, QColor(239, 68, 68, 35))
        painter.drawRect(rect)
        painter.end()

    def _rescale(self) -> None:
        if self._source_pixmap.isNull():
            return
        self._scaled_pixmap = self._source_pixmap.scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (self.width() - self._scaled_pixmap.width()) // 2)
        y = max(0, (self.height() - self._scaled_pixmap.height()) // 2)
        self._image_rect = QRect(x, y, self._scaled_pixmap.width(), self._scaled_pixmap.height())
        self.setPixmap(self._scaled_pixmap)

    def _display_rect_to_image_rect(self, rect: QRect) -> tuple[int, int, int, int]:
        scale_x = self._source_pixmap.width() / max(1, self._image_rect.width())
        scale_y = self._source_pixmap.height() / max(1, self._image_rect.height())
        x = round((rect.x() - self._image_rect.x()) * scale_x)
        y = round((rect.y() - self._image_rect.y()) * scale_y)
        width = round(rect.width() * scale_x)
        height = round(rect.height() * scale_y)
        return (x, y, max(1, width), max(1, height))


class _ImageRegionDialog(QDialog):
    def __init__(self, pixmap: QPixmap, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("框选离线窗口范围")
        self._selected_rect: tuple[int, int, int, int] | None = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("在图片里框选目标窗口范围。松开鼠标后自动确认。"))
        self._canvas = _ImageRegionCanvas(pixmap)
        self._canvas.selected.connect(self._accept_rect)
        layout.addWidget(self._canvas, 1)
        self.resize(980, 720)

    def selected_rect(self) -> tuple[int, int, int, int] | None:
        return self._selected_rect

    def _accept_rect(self, rect: tuple[int, int, int, int]) -> None:
        self._selected_rect = rect
        self.accept()


class _ColorPickCanvas(QLabel):
    selected = Signal(str)

    def __init__(self, pixmap: QPixmap) -> None:
        super().__init__()
        self._source_pixmap = pixmap
        self._source_image = pixmap.toImage()
        self._scaled_pixmap = QPixmap()
        self._image_rect = QRect()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(640, 460)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        super().resizeEvent(event)
        self._rescale()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        super().showEvent(event)
        self._rescale()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() != Qt.MouseButton.LeftButton:
            return
        point = event.position().toPoint()
        if not self._image_rect.contains(point):
            return
        image_point = self._display_point_to_image_point(point)
        color = self._source_image.pixelColor(image_point)
        self.selected.emit(f"#{color.red():02x}{color.green():02x}{color.blue():02x}")

    def _rescale(self) -> None:
        if self._source_pixmap.isNull():
            return
        self._scaled_pixmap = self._source_pixmap.scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (self.width() - self._scaled_pixmap.width()) // 2)
        y = max(0, (self.height() - self._scaled_pixmap.height()) // 2)
        self._image_rect = QRect(x, y, self._scaled_pixmap.width(), self._scaled_pixmap.height())
        self.setPixmap(self._scaled_pixmap)

    def _display_point_to_image_point(self, point: QPoint) -> QPoint:
        scale_x = self._source_pixmap.width() / max(1, self._image_rect.width())
        scale_y = self._source_pixmap.height() / max(1, self._image_rect.height())
        x = round((point.x() - self._image_rect.x()) * scale_x)
        y = round((point.y() - self._image_rect.y()) * scale_y)
        return QPoint(
            max(0, min(self._source_pixmap.width() - 1, x)),
            max(0, min(self._source_pixmap.height() - 1, y)),
        )


class _ColorPickDialog(QDialog):
    def __init__(self, pixmap: QPixmap, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("取色")
        self._color_value = ""
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("在图片里点击要判断的真实颜色。"))
        self._canvas = _ColorPickCanvas(pixmap)
        self._canvas.selected.connect(self._accept_color)
        layout.addWidget(self._canvas, 1)
        self.resize(760, 560)

    def color_value(self) -> str:
        return self._color_value

    def _accept_color(self, color_value: str) -> None:
        self._color_value = color_value
        self.accept()


class _RangeSelectorOverlay(QWidget):
    selected = Signal(tuple)
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._start: QPoint | None = None
        self._current: QPoint | None = None

    def start(self, geometry: QRect | None = None) -> None:
        if geometry is None:
            screen = QApplication.primaryScreen()
            geometry = screen.virtualGeometry() if screen is not None else QRect(0, 0, 1920, 1080)
        self.setGeometry(geometry)
        self._start = None
        self._current = None
        self.show()
        self.raise_()
        self.activateWindow()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._start = event.position().toPoint()
        self._current = self._start
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if self._start is None:
            return
        self._current = event.position().toPoint()
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() != Qt.MouseButton.LeftButton or self._start is None:
            return
        self._current = event.position().toPoint()
        rect = self._selected_rect()
        self.hide()
        if rect.width() >= 4 and rect.height() >= 4:
            global_rect = QRect(
                rect.x() + self.geometry().x(),
                rect.y() + self.geometry().y(),
                rect.width(),
                rect.height(),
            )
            self.selected.emit(
                (global_rect.x(), global_rect.y(), global_rect.width(), global_rect.height())
            )
        else:
            self.cancelled.emit()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            self.cancelled.emit()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt override name.
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 80))
        rect = self._selected_rect()
        if not rect.isNull():
            painter.setPen(QColor("#ef4444"))
            painter.drawRect(rect)
            painter.fillRect(rect, QColor(239, 68, 68, 35))
        painter.end()

    def _selected_rect(self) -> QRect:
        if self._start is None or self._current is None:
            return QRect()
        return QRect(self._start, self._current).normalized()


class _WindowPickerOverlay(QWidget):
    selected = Signal(object)
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self._target: WindowTarget | None = None
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(40)
        self._poll_timer.timeout.connect(self._poll_cursor)
        self._left_was_down = False
        self._esc_was_down = False

    def start(self) -> None:
        screen = QApplication.primaryScreen()
        geometry = screen.virtualGeometry() if screen is not None else QRect(0, 0, 1920, 1080)
        self.setGeometry(geometry)
        self._target = None
        self._left_was_down = _windows_key_down(0x01)
        self._esc_was_down = _windows_key_down(0x1B)
        self.show()
        self.raise_()
        self.activateWindow()
        self.grabKeyboard()
        self._poll_timer.start()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        self._update_target(event.position().toPoint())

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() == Qt.MouseButton.LeftButton:
            self._update_target(event.position().toPoint())
            if self._target is not None:
                target = self._target
                self._stop()
                self.selected.emit(target)
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._stop()
            self.cancelled.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.key() == Qt.Key.Key_Escape:
            self._stop()
            self.cancelled.emit()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt override name.
        if self._target is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        left, top, right, bottom = self._target.rect
        rect = QRect(
            left - self.geometry().x(),
            top - self.geometry().y(),
            max(1, right - left),
            max(1, bottom - top),
        )
        painter.setPen(QColor("#ef4444"))
        painter.drawRect(rect.adjusted(1, 1, -2, -2))
        painter.fillRect(rect.adjusted(2, 2, -3, -3), QColor(239, 68, 68, 22))
        label_rect = QRect(rect.x(), max(0, rect.y() - 28), max(260, rect.width()), 24)
        painter.fillRect(label_rect, QColor(15, 23, 42, 210))
        painter.setPen(QColor("#fecaca"))
        painter.drawText(
            label_rect.adjusted(8, 0, -8, 0),
            Qt.AlignmentFlag.AlignVCenter,
            "左键确认窗口，Esc 取消",
        )
        painter.end()

    def _update_target(self, local_point: QPoint) -> None:
        global_point = (
            self.geometry().x() + local_point.x(),
            self.geometry().y() + local_point.y(),
        )
        target = window_at_point(global_point, exclude_hwnds={int(self.winId())})
        if target != self._target:
            self._target = target
            self.update()

    def _poll_cursor(self) -> None:
        point = _windows_cursor_position()
        if point is not None:
            self._update_target(
                QPoint(point[0] - self.geometry().x(), point[1] - self.geometry().y())
            )
        esc_down = _windows_key_down(0x1B)
        if esc_down and not self._esc_was_down:
            self._esc_was_down = esc_down
            self._stop()
            self.cancelled.emit()
            return
        self._esc_was_down = esc_down
        left_down = _windows_key_down(0x01)
        if left_down and not self._left_was_down and self._target is not None:
            target = self._target
            self._left_was_down = left_down
            self._stop()
            self.selected.emit(target)
            return
        self._left_was_down = left_down

    def _stop(self) -> None:
        self._poll_timer.stop()
        try:
            self.releaseKeyboard()
        except RuntimeError:
            pass
        self.hide()


class _ImageFindThread(QThread):
    result = Signal(object)
    failed = Signal(str)
    completed = Signal()

    def __init__(
        self,
        *,
        template: np.ndarray,
        hwnd: int | None,
        region: tuple[int, int, int, int] | None,
        offline_image: np.ndarray | None,
        offline_region: tuple[int, int, int, int] | None,
        threshold: float,
        loop_count: int,
        interval_ms: int,
        min_scale: float,
        max_scale: float,
        scale_step: float,
        match_mode: str,
        color_check: str,
        color_scope: str,
        color_region: str,
        min_color_ratio: float,
        color_dominance: float,
        stop_event: threading.Event,
    ) -> None:
        super().__init__()
        self._template = template
        self._hwnd = hwnd
        self._region = region
        self._offline_image = offline_image
        self._offline_region = offline_region
        self._threshold = threshold
        self._loop_count = loop_count
        self._interval_ms = interval_ms
        self._min_scale = min_scale
        self._max_scale = max_scale
        self._scale_step = scale_step
        self._match_mode = match_mode
        self._color_check = color_check
        self._color_scope = color_scope
        self._color_region = color_region
        self._min_color_ratio = min_color_ratio
        self._color_dominance = color_dominance
        self._stop_event = stop_event

    def run(self) -> None:
        try:
            if self._hwnd is not None:
                time.sleep(0.15)
            iterations = max(1, self._loop_count)
            for iteration in range(1, iterations + 1):
                if self._stop_event.is_set():
                    break
                result = self._find_once(self._template, iteration)
                self.result.emit(result)
                if iteration < iterations:
                    self._sleep_interval()
        except Exception as exc:  # noqa: BLE001 - UI thread needs the message.
            self.failed.emit(str(exc))
        else:
            self.completed.emit()

    def _find_once(self, template: np.ndarray, iteration: int) -> FindResult:
        started_at = time.monotonic()
        best: tuple[_SourceCandidate, ImageMatch] | None = None
        for candidate in self._capture_sources():
            search_rect = _clamp_rect(candidate.search_rect, candidate.image)
            x, y, width, height = search_rect
            search_image = candidate.image[y : y + height, x : x + width]
            match_local = find_template(
                search_image,
                template,
                threshold=self._threshold,
                min_scale=self._min_scale,
                max_scale=self._max_scale,
                scale_step=self._scale_step,
                match_mode=self._match_mode,
                color_check=self._color_check,
                color_scope=self._color_scope,
                color_region=self._color_region,
                min_color_ratio=self._min_color_ratio,
                color_dominance=self._color_dominance,
            )
            match = offset_match(match_local, (x, y))
            candidate = _SourceCandidate(
                image=candidate.image,
                origin=candidate.origin,
                target_name=candidate.target_name,
                search_rect=search_rect,
            )
            if best is None or match.confidence > best[1].confidence:
                best = (candidate, match)
        if best is None:
            raise ValueError("没有可用截图。")
        source_candidate, match = best
        preview = draw_match_preview(
            source_candidate.image,
            match,
            search_rect=source_candidate.search_rect,
        )
        crop = crop_match(source_candidate.image, match)
        global_center = (
            (
                source_candidate.origin[0] + match.center[0],
                source_candidate.origin[1] + match.center[1],
            )
            if match.center is not None
            else None
        )
        elapsed_ms = round((time.monotonic() - started_at) * 1000)
        return FindResult(
            match=match,
            preview_png=qimage_bytes(preview),
            crop_png=qimage_bytes(crop) if crop is not None else None,
            target_name=source_candidate.target_name,
            global_center=global_center,
            elapsed_ms=elapsed_ms,
            iteration=iteration,
        )

    def _capture_sources(self) -> list[_SourceCandidate]:
        if self._offline_image is not None:
            image = self._offline_image
            origin = (0, 0)
            target_name = "离线图片"
            if self._offline_region is not None:
                x, y, width, height = _clamp_rect(self._offline_region, image)
                image = image[y : y + height, x : x + width].copy()
                origin = (x, y)
                target_name = "离线图片窗口范围"
            return [
                _SourceCandidate(
                    image=image,
                    origin=origin,
                    target_name=target_name,
                    search_rect=self._region or (0, 0, image.shape[1], image.shape[0]),
                )
            ]
        if self._hwnd is None:
            if self._region is not None:
                image = capture_screen(self._region)
                width = image.shape[1]
                height = image.shape[0]
                return [
                    _SourceCandidate(
                        image=image,
                        origin=(self._region[0], self._region[1]),
                        target_name="屏幕",
                        search_rect=(0, 0, width, height),
                    )
                ]
            image = capture_screen()
            return [
                _SourceCandidate(
                    image=image,
                    origin=(0, 0),
                    target_name="屏幕",
                    search_rect=(0, 0, image.shape[1], image.shape[0]),
                )
            ]

        target = window_from_handle(self._hwnd)
        target_name = target.display_name if target is not None else f"hwnd {self._hwnd}"
        candidates: list[_SourceCandidate] = []
        for method, image, window_region in capture_window_client_candidates(self._hwnd):
            if self._region is not None:
                x, y, width, height = _clamp_rect(self._region, image)
                cropped = image[y : y + height, x : x + width].copy()
                candidates.append(
                    _SourceCandidate(
                        image=cropped,
                        origin=(window_region[0] + x, window_region[1] + y),
                        target_name=f"{target_name} [{method}]",
                        search_rect=(0, 0, cropped.shape[1], cropped.shape[0]),
                    )
                )
                continue
            candidates.append(
                _SourceCandidate(
                    image=image,
                    origin=(window_region[0], window_region[1]),
                    target_name=f"{target_name} [{method}]",
                    search_rect=(0, 0, image.shape[1], image.shape[0]),
                )
            )
        return candidates

    def _sleep_interval(self) -> None:
        deadline = time.monotonic() + max(0, self._interval_ms) / 1000
        while time.monotonic() < deadline:
            if self._stop_event.is_set():
                return
            time.sleep(0.03)


class ImageFinderPanel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPanel")
        self.setMinimumSize(1400, 900)
        self._window_hwnd: int | None = None
        self._thread: _ImageFindThread | None = None
        self._stop_event = threading.Event()
        self._selector = _RangeSelectorOverlay()
        self._window_picker = _WindowPickerOverlay()
        self._hidden_for_find = False
        self._template_dir = ensure_template_image_dir()
        self._last_template_name: str | None = None
        self._last_template_day: date | None = None

        self._template_picker = ImagePicker(
            empty_text="选择或粘贴模板图片",
            button_text="选择文件",
            dialog_title="选择模板图片",
            preview_size=(100, 100),
            start_dir=self._template_dir,
        )
        self._source_mode = QComboBox()
        self._source_mode.addItem("屏幕", None)
        self._source_mode.addItem("窗口", "window")
        self._source_mode.addItem("离线图片", "offline")
        self._source_mode.setMaximumWidth(76)
        self._pick_window_button = QPushButton("查找窗口")
        self._copy_window_rect_button = QPushButton("复制坐标")
        self._window_label = QLabel("未选择窗口")
        self._window_label.setMinimumWidth(0)
        self._offline_image_path: Path | None = None
        self._offline_source_image: np.ndarray | None = None
        self._offline_window_region = QLineEdit()
        self._offline_window_region.setPlaceholderText("截图内窗口范围 x,y,w,h")
        self._offline_window_region.setMaximumWidth(180)
        self._choose_offline_image_button = QPushButton("选择截图")
        self._select_offline_region_button = QPushButton("框选窗口")
        self._copy_offline_region_button = QPushButton("复制离线范围")
        self._offline_image_label = QLabel("未选择离线图片")
        self._region = QLineEdit()
        self._region.setPlaceholderText("x,y,w,h；留空表示完整范围")
        self._region.setMaximumWidth(180)
        self._select_region_button = QPushButton("框选范围")
        self._clear_region_button = QPushButton("清空范围")
        self._threshold = QDoubleSpinBox()
        self._loop_count = QSpinBox()
        self._interval_ms = QSpinBox()
        self._min_scale = QDoubleSpinBox()
        self._max_scale = QDoubleSpinBox()
        self._scale_step = QDoubleSpinBox()
        self._match_mode = QComboBox()
        self._color_value = QLineEdit()
        self._pick_color_button = QPushButton("取色")
        self._clear_color_button = QPushButton("清空")
        self._color_swatch = QLabel()
        self._color_row_label = QLabel("颜色判断")
        self._color_row_host = QWidget()
        self._color_options_label = QLabel("颜色配置")
        self._color_options_host = QWidget()
        self._color_scope = QComboBox()
        self._color_region = QLineEdit()
        self._min_color_ratio = QDoubleSpinBox()
        self._color_dominance = QDoubleSpinBox()
        self._save_step_button = QPushButton("保存步骤")
        self._load_step_button = QPushButton("加载步骤")
        self._find_once_button = QPushButton("找一次")
        self._start_loop_button = QPushButton("循环找图")
        self._stop_button = QPushButton("停止")
        self._status = QLabel("请选择模板图片")
        self._preview = QLabel("匹配预览")
        self._crop_preview = QLabel("找到的图片")
        self._log = QLabel("")
        self._result_log = QListWidget()
        self._result_log.setMinimumHeight(180)
        self._result_log.setMaximumHeight(240)

        self._build_layout()
        self._connect_signals()
        self._sync_source_controls()

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        title = QLabel("图片识别")
        title.setObjectName("panelTitle")
        description = QLabel("选择模板图片，在屏幕或指定窗口客户区内找图；结果会用红框标出。")
        description.setObjectName("panelDescription")
        description.setWordWrap(True)

        form_host = QWidget()
        form = QFormLayout(form_host)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(6)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        source_row = QHBoxLayout()
        source_row.setSpacing(6)
        source_row.addWidget(self._source_mode)
        source_row.addWidget(self._pick_window_button)
        source_row.addWidget(self._copy_window_rect_button)
        source_row.addWidget(self._window_label, 1)
        form.addRow("查找目标", source_row)
        offline_row = QHBoxLayout()
        offline_row.setSpacing(6)
        offline_row.addWidget(self._choose_offline_image_button)
        offline_row.addWidget(self._offline_window_region)
        offline_row.addWidget(self._select_offline_region_button)
        offline_row.addWidget(self._copy_offline_region_button)
        offline_row.addWidget(self._offline_image_label, 1)
        form.addRow("离线图片", offline_row)
        region_row = QHBoxLayout()
        region_row.setSpacing(6)
        region_row.addWidget(self._region)
        region_row.addWidget(self._select_region_button)
        region_row.addWidget(self._clear_region_button)
        region_row.addStretch(1)
        form.addRow("取图范围", region_row)

        self._threshold.setRange(0.01, 1.0)
        self._threshold.setSingleStep(0.01)
        self._threshold.setDecimals(2)
        self._threshold.setValue(DEFAULT_STEP_THRESHOLD)
        self._match_mode.addItem("灰度", MATCH_MODE_GRAY)
        self._match_mode.addItem("颜色", MATCH_MODE_COLOR)
        self._match_mode.setCurrentIndex(0 if DEFAULT_STEP_MATCH_MODE == MATCH_MODE_GRAY else 1)
        self._loop_count.setRange(1, 10000)
        self._loop_count.setValue(DEFAULT_STEP_LOOP_COUNT)
        self._interval_ms.setRange(0, 60_000)
        self._interval_ms.setValue(DEFAULT_STEP_INTERVAL_MS)
        self._interval_ms.setSuffix(" ms")
        for spin_box in (self._threshold, self._loop_count, self._interval_ms):
            spin_box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            spin_box.setMaximumWidth(120)

        timing_row = QHBoxLayout()
        timing_row.setSpacing(8)
        timing_row.addWidget(QLabel("相似度"))
        timing_row.addWidget(self._threshold)
        timing_row.addWidget(QLabel("循环"))
        timing_row.addWidget(self._loop_count)
        timing_row.addWidget(QLabel("间隔"))
        timing_row.addWidget(self._interval_ms)
        timing_row.addWidget(QLabel("模式"))
        timing_row.addWidget(self._match_mode)
        timing_row.addStretch(1)
        form.addRow("参数", timing_row)

        scale_row = QHBoxLayout()
        scale_row.setSpacing(0)
        self._min_scale.setRange(0.2, 3.0)
        self._max_scale.setRange(0.2, 3.0)
        self._scale_step.setRange(0.01, 0.5)
        self._min_scale.setSingleStep(0.05)
        self._max_scale.setSingleStep(0.05)
        self._scale_step.setSingleStep(0.01)
        self._min_scale.setValue(DEFAULT_STEP_MIN_SCALE)
        self._max_scale.setValue(DEFAULT_STEP_MAX_SCALE)
        self._scale_step.setValue(DEFAULT_STEP_SCALE_STEP)
        for spin_box in (self._min_scale, self._max_scale, self._scale_step):
            spin_box.setDecimals(2)
            spin_box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            spin_box.setMaximumWidth(110)
        for label_text, spin_box in (
            ("最小", self._min_scale),
            ("最大", self._max_scale),
            ("步长", self._scale_step),
        ):
            label = QLabel(label_text)
            label.setContentsMargins(0, 0, 4, 0)
            spin_box.setContentsMargins(0, 0, 8, 0)
            scale_row.addWidget(label)
            scale_row.addWidget(spin_box)
        scale_row.addStretch(1)
        form.addRow("缩放", scale_row)

        self._color_scope.addItem("匹配图", DEFAULT_STEP_COLOR_SCOPE)
        self._color_scope.addItem("取图范围", "search")
        self._color_value.setPlaceholderText("未取色")
        self._color_value.setMaximumWidth(95)
        self._color_swatch.setFixedSize(28, 22)
        self._set_color_value(DEFAULT_STEP_COLOR_CHECK)
        self._color_region.setPlaceholderText("颜色范围 x,y,w,h；留空完整")
        self._color_region.setMaximumWidth(180)
        self._min_color_ratio.setRange(0.0, 1.0)
        self._min_color_ratio.setSingleStep(0.01)
        self._min_color_ratio.setDecimals(2)
        self._min_color_ratio.setValue(DEFAULT_STEP_MIN_COLOR_RATIO)
        self._color_dominance.setRange(0.0, 20.0)
        self._color_dominance.setSingleStep(0.1)
        self._color_dominance.setDecimals(2)
        self._color_dominance.setValue(DEFAULT_STEP_COLOR_DOMINANCE)
        for spin_box in (self._min_color_ratio, self._color_dominance):
            spin_box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            spin_box.setMaximumWidth(90)
        color_row = QHBoxLayout(self._color_row_host)
        color_row.setContentsMargins(0, 0, 0, 0)
        color_row.setSpacing(8)
        color_row.addWidget(QLabel("颜色"))
        color_row.addWidget(self._color_swatch)
        color_row.addWidget(self._color_value)
        color_row.addWidget(self._pick_color_button)
        color_row.addWidget(self._clear_color_button)
        color_row.addStretch(1)
        form.addRow(self._color_row_label, self._color_row_host)

        color_options_row = QHBoxLayout(self._color_options_host)
        color_options_row.setContentsMargins(0, 0, 0, 0)
        color_options_row.setSpacing(8)
        color_options_row.addWidget(QLabel("统计"))
        color_options_row.addWidget(self._color_scope)
        color_options_row.addWidget(QLabel("区域"))
        color_options_row.addWidget(self._color_region)
        color_options_row.addWidget(QLabel("比例"))
        color_options_row.addWidget(self._min_color_ratio)
        color_options_row.addWidget(QLabel("优势"))
        color_options_row.addWidget(self._color_dominance)
        color_options_row.addStretch(1)
        form.addRow(self._color_options_label, self._color_options_host)

        button_row = QHBoxLayout()
        button_row.addWidget(self._load_step_button)
        button_row.addWidget(self._save_step_button)
        button_row.addWidget(self._find_once_button)
        button_row.addWidget(self._start_loop_button)
        button_row.addWidget(self._stop_button)
        button_row.addStretch(1)

        controls = QWidget()
        controls_layout = QVBoxLayout(controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.addWidget(form_host)
        controls_layout.addLayout(button_row)
        controls_layout.addWidget(self._status)
        controls_layout.addWidget(self._log)
        controls_layout.addWidget(self._result_log)
        controls_layout.addStretch(1)

        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setMinimumSize(780, 560)
        self._preview.setStyleSheet("border: 1px solid #334155;")
        self._crop_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._crop_preview.setMinimumSize(330, 180)
        self._crop_preview.setStyleSheet("border: 1px solid #334155;")
        preview_host = QWidget()
        preview_layout = QVBoxLayout(preview_host)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.addWidget(QLabel("预览"))
        preview_layout.addWidget(self._preview, 1)
        preview_layout.addWidget(QLabel("找到的图片截图"))
        preview_layout.addWidget(self._crop_preview)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(preview_host)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(controls)
        splitter.addWidget(scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([300, 1170])

        root.addWidget(title)
        root.addWidget(description)
        template_row = QHBoxLayout()
        template_row.setSpacing(8)
        template_row.addWidget(QLabel("模板图片"))
        template_row.addWidget(self._template_picker)
        template_row.addStretch(1)
        root.addLayout(template_row)
        root.addWidget(splitter, 1)
        self._stop_button.setEnabled(False)

    def _connect_signals(self) -> None:
        self._pick_window_button.clicked.connect(self._start_pick_window)
        self._copy_window_rect_button.clicked.connect(self._copy_window_rect)
        self._choose_offline_image_button.clicked.connect(self._choose_offline_image)
        self._select_offline_region_button.clicked.connect(self._select_offline_window_region)
        self._copy_offline_region_button.clicked.connect(self._copy_offline_window_region)
        self._offline_window_region.textChanged.connect(self._sync_source_controls)
        self._load_step_button.clicked.connect(self._load_step)
        self._save_step_button.clicked.connect(self._save_step)
        self._source_mode.currentIndexChanged.connect(self._sync_source_controls)
        self._select_region_button.clicked.connect(self._select_region)
        self._clear_region_button.clicked.connect(lambda: self._region.clear())
        self._find_once_button.clicked.connect(lambda: self._start_find(loop_count=1))
        self._start_loop_button.clicked.connect(lambda: self._start_find())
        self._stop_button.clicked.connect(self._stop_find)
        self._pick_color_button.clicked.connect(self._pick_color_from_template)
        self._clear_color_button.clicked.connect(lambda: self._set_color_value(""))
        self._color_value.textChanged.connect(self._sync_color_swatch)
        self._match_mode.currentIndexChanged.connect(self._sync_color_controls)
        self._selector.selected.connect(self._set_selected_region)
        self._selector.cancelled.connect(self._on_region_cancelled)
        self._window_picker.selected.connect(self._set_selected_window)
        self._window_picker.cancelled.connect(self._on_window_pick_cancelled)
        self._result_log.itemClicked.connect(self._show_logged_result)
        self._result_log.currentItemChanged.connect(self._show_current_logged_result)
        self._template_picker.image_pasted.connect(self._save_pasted_template_image)
        self._template_picker.file_selected.connect(self._remember_template_file_name)

    def _load_step(self) -> None:
        step_dir = Path.cwd() / "asserts" / "image_steps"
        path_text, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "加载图片识别步骤",
            str(step_dir),
            "TOML (*.toml);;All Files (*)",
        )
        if not path_text:
            return
        step_path = Path(path_text)
        try:
            config = load_image_find_step(step_path)
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "加载失败", f"无法读取步骤 TOML: {exc}")
            return
        template_path = self._resolve_step_template_path(config.template, step_path)
        if template_path is None:
            QMessageBox.warning(
                self,
                "模板图片不存在",
                f"没有找到模板图片: {config.template}",
            )
            return
        self._apply_step_config(config, template_path)
        self._status.setText(f"步骤已加载: {step_path.name}")

    def _apply_step_config(self, config: ImageFindStepConfig, template_path: Path) -> None:
        self._template_picker.set_image_path(template_path)
        self._region.setText(config.region)
        self._threshold.setValue(float(config.threshold))
        self._loop_count.setValue(int(config.loop_count))
        self._interval_ms.setValue(int(config.interval_ms))
        self._min_scale.setValue(float(config.min_scale))
        self._max_scale.setValue(float(config.max_scale))
        self._scale_step.setValue(float(config.scale_step))
        index = self._match_mode.findData(config.match_mode)
        if index >= 0:
            self._match_mode.setCurrentIndex(index)
        self._set_color_value(config.color_check)
        scope_index = self._color_scope.findData(config.color_scope)
        if scope_index >= 0:
            self._color_scope.setCurrentIndex(scope_index)
        self._color_region.setText(config.color_region)
        self._min_color_ratio.setValue(float(config.min_color_ratio))
        self._color_dominance.setValue(float(config.color_dominance))

    def _resolve_step_template_path(self, template: str, step_path: Path) -> Path | None:
        template_path = Path(template)
        candidates = []
        if template_path.is_absolute():
            candidates.append(template_path)
        else:
            candidates.extend(
                [
                    self._template_dir / template_path.name,
                    step_path.parent / template_path,
                    Path.cwd() / template_path,
                ]
            )
        for candidate in candidates:
            if candidate.exists():
                return candidate
        return None

    def _save_step(self) -> None:
        template_path = self._template_picker.image_path()
        if template_path is None:
            QMessageBox.warning(self, "无法保存步骤", "请先选择或粘贴模板图片。")
            return
        step_dir = Path.cwd() / "asserts" / "image_steps"
        default_path = step_dir / f"{sanitize_template_name(template_path.stem)}.toml"
        target_path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "保存图片识别步骤",
            str(default_path),
            "TOML (*.toml);;All Files (*)",
        )
        if not target_path:
            return
        path = Path(target_path)
        if path.suffix.lower() != ".toml":
            path = path.with_suffix(".toml")
        config = ImageFindStepConfig(
            template=template_path.name,
            region=self._region.text().strip(),
            threshold=self._threshold.value(),
            loop_count=self._loop_count.value(),
            interval_ms=self._interval_ms.value(),
            min_scale=self._min_scale.value(),
            max_scale=self._max_scale.value(),
            scale_step=self._scale_step.value(),
            match_mode=str(self._match_mode.currentData() or DEFAULT_STEP_MATCH_MODE),
            color_check=self._color_value.text().strip(),
            color_scope=str(self._color_scope.currentData() or DEFAULT_STEP_COLOR_SCOPE),
            color_region=self._color_region.text().strip(),
            min_color_ratio=self._min_color_ratio.value(),
            color_dominance=self._color_dominance.value(),
        )
        save_image_find_step(path, config)
        self._status.setText(f"步骤已保存: {path.name}")

    def _pick_color_from_template(self) -> None:
        pixmap = self._template_picker.pixmap()
        if pixmap.isNull():
            QMessageBox.warning(self, "无法取色", "请先选择或粘贴模板图片。")
            return
        dialog = _ColorPickDialog(pixmap, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._set_color_value(dialog.color_value())

    def _set_color_value(self, color_value: str) -> None:
        self._color_value.setText(color_value.strip())
        self._sync_color_swatch()

    def _sync_color_swatch(self) -> None:
        color_value = self._color_value.text().strip()
        color = QColor(color_value) if color_value else QColor("#111827")
        if not color.isValid():
            color = QColor("#111827")
        border = "#f59e0b" if color_value else "#334155"
        self._color_swatch.setStyleSheet(
            f"background: {color.name()}; border: 1px solid {border}; border-radius: 3px;"
        )
        self._sync_color_controls()

    def _sync_color_controls(self) -> None:
        is_color_mode = self._match_mode.currentData() == MATCH_MODE_COLOR
        has_color = bool(self._color_value.text().strip())
        self._color_row_label.setVisible(is_color_mode)
        self._color_row_host.setVisible(is_color_mode)
        self._color_options_label.setVisible(is_color_mode and has_color)
        self._color_options_host.setVisible(is_color_mode and has_color)

    def _save_pasted_template_image(self, pixmap: QPixmap) -> None:
        default_name = next_template_image_name(
            self._template_dir,
            previous_name=self._template_previous_name_for_today(),
        )
        name, accepted = QInputDialog.getText(
            self,
            "保存模板图片",
            f"图片名称（保存到 {self._template_dir}）",
            text=default_name,
        )
        if not accepted:
            self._template_picker.clear()
            self._status.setText("已取消保存粘贴的模板图片")
            return
        target = unique_template_image_path(self._template_dir, name)
        if not pixmap.save(str(target), "PNG"):
            QMessageBox.warning(self, "保存失败", f"无法保存模板图片: {target}")
            return
        self._last_template_name = target.stem
        self._last_template_day = date.today()
        self._template_picker.set_image_path(target)
        self._status.setText(f"模板图片已保存: {target.name}")

    def _remember_template_file_name(self, path: str) -> None:
        self._last_template_name = sanitize_template_name(Path(path).stem)
        self._last_template_day = date.today()

    def _template_previous_name_for_today(self) -> str | None:
        if self._last_template_day != date.today():
            return None
        return self._last_template_name

    def _sync_source_controls(self) -> None:
        window_enabled = self._source_mode.currentData() == "window"
        offline_enabled = self._source_mode.currentData() == "offline"
        self._pick_window_button.setEnabled(window_enabled)
        self._copy_window_rect_button.setEnabled(window_enabled and self._window_hwnd is not None)
        self._window_label.setEnabled(window_enabled)
        self._choose_offline_image_button.setEnabled(offline_enabled)
        self._offline_window_region.setEnabled(offline_enabled)
        self._select_offline_region_button.setEnabled(
            offline_enabled and self._offline_source_image is not None
        )
        self._copy_offline_region_button.setEnabled(
            offline_enabled and bool(self._offline_window_region.text().strip())
        )
        self._offline_image_label.setEnabled(offline_enabled)

    def _start_pick_window(self) -> None:
        self._source_mode.setCurrentIndex(self._source_mode.findData("window"))
        self._pick_window_button.setEnabled(False)
        self._status.setText("移动到目标窗口，红框高亮后点击左键确认；Esc 取消。")
        window = self.window()
        if window is not None:
            window.hide()
        QTimer.singleShot(120, self._window_picker.start)

    def _set_selected_window(self, target: WindowTarget) -> None:
        window = self.window()
        if window is not None:
            window.show()
            window.raise_()
            window.activateWindow()
        self._pick_window_button.setEnabled(self._source_mode.currentData() == "window")
        self._window_hwnd = target.hwnd
        self._window_label.setText(f"0x{target.hwnd:X}  {target.display_name}")
        self._sync_source_controls()
        self._status.setText("已选择目标窗口句柄。")

    def _copy_window_rect(self) -> None:
        target = self._selected_window()
        if target is None:
            QMessageBox.warning(self, "无法复制坐标", "请先选择窗口。")
            return
        window_rect = _format_rect(target.window_screen_rect)
        client_rect = _format_rect(target.client_screen_rect)
        text = "\n".join(
            [
                f"hwnd=0x{target.hwnd:X}",
                f"window={window_rect}",
                f"client={client_rect}",
                f"--source-region {client_rect}",
            ]
        )
        QApplication.clipboard().setText(text)
        self._status.setText(f"窗口客户区坐标已复制: {client_rect}")

    def _choose_offline_image(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "选择离线桌面截图",
            str(Path.cwd()),
            "Images (*.png *.jpg *.jpeg *.bmp *.webp);;All Files (*)",
        )
        if not path:
            return
        try:
            image = read_image(path)
        except Exception as exc:  # noqa: BLE001 - show read failures in UI.
            QMessageBox.warning(self, "无法读取离线图片", str(exc))
            return
        self._source_mode.setCurrentIndex(self._source_mode.findData("offline"))
        self._offline_image_path = Path(path)
        self._offline_source_image = image
        self._offline_image_label.setText(
            f"{self._offline_image_path.name}  {image.shape[1]}x{image.shape[0]}"
        )
        self._set_label_png(self._preview, qimage_bytes(image))
        self._sync_source_controls()
        self._status.setText("已选择离线图片，请框选截图里的目标窗口范围。")

    def _select_offline_window_region(self) -> None:
        if self._offline_image_path is None:
            QMessageBox.warning(self, "无法框选", "请先选择离线桌面截图。")
            return
        pixmap = (
            _pixmap_from_bgr(self._offline_source_image)
            if self._offline_source_image is not None
            else QPixmap()
        )
        if pixmap.isNull():
            QMessageBox.warning(self, "无法框选", "离线图片无法预览。")
            return
        dialog = _ImageRegionDialog(pixmap, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        rect = dialog.selected_rect()
        if rect is None:
            return
        self._offline_window_region.setText(_format_rect(rect))
        self._copy_offline_window_region()

    def _copy_offline_window_region(self) -> None:
        region = self._offline_window_region.text().strip()
        if not region:
            QMessageBox.warning(self, "无法复制离线范围", "请先框选或填写截图内窗口范围。")
            return
        QApplication.clipboard().setText(f"--source-region {region}")
        self._status.setText(f"离线窗口范围已复制: {region}")

    def _on_window_pick_cancelled(self) -> None:
        window = self.window()
        if window is not None:
            window.show()
            window.raise_()
            window.activateWindow()
        self._pick_window_button.setEnabled(self._source_mode.currentData() == "window")
        self._status.setText("已取消窗口选择。")

    def _select_region(self) -> None:
        geometry: QRect | None = None
        if self._source_mode.currentData() == "offline":
            self._select_offline_template_region()
            return
        if self._source_mode.currentData() == "window":
            target = self._selected_window()
            if target is None:
                QMessageBox.warning(self, "无法框选", "请先点击“查找窗口”获取目标窗口。")
                return
            x, y, width, height = target.client_screen_rect
            geometry = QRect(x, y, width, height)
            self._status.setText("请在目标窗口内按住鼠标左键拖出范围，Esc 取消")
            window = self.window()
            if window is not None:
                window.hide()
            QTimer.singleShot(120, lambda: self._selector.start(geometry))
            return
        self._status.setText("按住鼠标左键拖出范围，Esc 取消")
        self._selector.start()

    def _select_offline_template_region(self) -> None:
        if self._offline_source_image is None:
            QMessageBox.warning(self, "无法框选", "请先选择离线桌面截图。")
            return
        try:
            window_region = self._parsed_offline_window_region()
        except ValueError as exc:
            QMessageBox.warning(self, "离线范围错误", str(exc))
            return
        image = self._offline_source_image
        if window_region is not None:
            x, y, width, height = window_region
            image = image[y : y + height, x : x + width].copy()
        pixmap = _pixmap_from_bgr(image)
        if pixmap.isNull():
            QMessageBox.warning(self, "无法框选", "离线图片无法预览。")
            return
        dialog = _ImageRegionDialog(pixmap, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        rect = dialog.selected_rect()
        if rect is None:
            return
        self._region.setText(_format_region_ratio(rect, (image.shape[1], image.shape[0])))
        self._status.setText("已设置离线窗口内部的百分比取图范围。")

    def _set_selected_region(self, screen_rect: tuple[int, int, int, int]) -> None:
        window = self.window()
        if window is not None and not window.isVisible():
            window.show()
            window.raise_()
            window.activateWindow()
        if self._source_mode.currentData() == "window":
            target = self._selected_window()
            if target is None:
                self._status.setText("没有可用窗口，范围按屏幕坐标保存")
                self._region.setText(_format_rect(screen_rect))
                return
            client_rect = _screen_rect_to_client(screen_rect, target)
            self._region.setText(_format_region_ratio(client_rect, target.client_size))
            self._status.setText("已设置窗口客户区百分比范围")
            return
        self._region.setText(_format_rect(screen_rect))
        self._status.setText("已设置屏幕范围")

    def _on_region_cancelled(self) -> None:
        window = self.window()
        if window is not None and not window.isVisible():
            window.show()
            window.raise_()
            window.activateWindow()
        self._status.setText("已取消框选")

    def _start_find(self, loop_count: int | None = None) -> None:
        template = _pixmap_to_bgr(self._template_picker.pixmap())
        if template is None:
            QMessageBox.warning(self, "无法查找", "请选择或粘贴模板图片。")
            return
        hwnd = self._selected_hwnd()
        region: tuple[int, int, int, int] | None = None
        offline_image: np.ndarray | None = None
        offline_region: tuple[int, int, int, int] | None = None
        source_mode = self._source_mode.currentData()
        if source_mode == "offline":
            if self._offline_source_image is None:
                QMessageBox.warning(self, "无法查找", "请先选择离线桌面截图。")
                return
            offline_image = self._offline_source_image
            try:
                offline_region = self._parsed_offline_window_region()
                frame_size = (
                    (offline_region[2], offline_region[3])
                    if offline_region is not None
                    else (offline_image.shape[1], offline_image.shape[0])
                )
                region = self._parsed_region(frame_size)
            except ValueError as exc:
                QMessageBox.warning(self, "离线范围错误", str(exc))
                return
            hwnd = None
        elif source_mode == "window" and hwnd is None:
            QMessageBox.warning(self, "无法查找", "请选择窗口。")
            return
        elif source_mode == "window" and hwnd is not None:
            target = self._selected_window()
            if target is not None:
                try:
                    region = self._parsed_region(target.client_size)
                except ValueError as exc:
                    QMessageBox.warning(self, "取图范围错误", str(exc))
                    return
        else:
            try:
                region = self._parsed_region()
            except ValueError as exc:
                QMessageBox.warning(self, "取图范围错误", str(exc))
                return
        self._hide_for_window_find(hwnd)
        self._stop_event.clear()
        self._thread = _ImageFindThread(
            template=template,
            hwnd=hwnd,
            region=region,
            offline_image=offline_image,
            offline_region=offline_region,
            threshold=self._threshold.value(),
            loop_count=loop_count or self._loop_count.value(),
            interval_ms=self._interval_ms.value(),
            min_scale=min(self._min_scale.value(), self._max_scale.value()),
            max_scale=max(self._min_scale.value(), self._max_scale.value()),
            scale_step=self._scale_step.value(),
            match_mode=str(self._match_mode.currentData() or DEFAULT_STEP_MATCH_MODE),
            color_check=self._color_value.text().strip(),
            color_scope=str(self._color_scope.currentData() or DEFAULT_STEP_COLOR_SCOPE),
            color_region=self._color_region.text().strip(),
            min_color_ratio=self._min_color_ratio.value(),
            color_dominance=self._color_dominance.value(),
            stop_event=self._stop_event,
        )
        self._thread.result.connect(self._show_result)
        self._thread.failed.connect(self._on_failed)
        self._thread.completed.connect(self._on_completed)
        self._thread.finished.connect(self._on_finished)
        self._set_running(True)
        self._status.setText("正在查找...")
        self._result_log.clear()
        self._thread.start()

    def _stop_find(self) -> None:
        self._stop_event.set()
        self._status.setText("正在停止...")

    def _show_result(self, result: FindResult) -> None:
        self._display_result(result)
        self._append_result_item(result)

    def _display_result(self, result: FindResult) -> None:
        self._set_label_png(self._preview, result.preview_png)
        if result.crop_png:
            self._set_label_png(self._crop_preview, result.crop_png)
        else:
            self._crop_preview.setText("没有匹配截图")
        match = result.match
        center = result.global_center or match.center
        status = "找到" if match.found else "未达到相似度"
        color_text = ""
        if not match.color_pass or match.color_ratio > 0:
            color_text = (
                f", color={match.color_ratio:.3f}, "
                f"dominance={match.color_dominance:.2f}"
            )
        self._status.setText(
            f"{status}: {match.confidence:.3f}, scale={match.scale:.2f}, "
            f"center={center}{color_text}, 第 {result.iteration} 次, {result.elapsed_ms} ms"
        )
        self._log.setText(f"目标: {result.target_name}")

    def _append_result_item(self, result: FindResult) -> None:
        match = result.match
        center = result.global_center or match.center
        status = "找到" if match.found else "未达到"
        item = QListWidgetItem(
            f"{result.iteration}. {status}  conf={match.confidence:.3f}  "
            f"scale={match.scale:.2f}  color={match.color_ratio:.2f}  "
            f"center={center}  {result.elapsed_ms}ms"
        )
        item.setData(Qt.ItemDataRole.UserRole, result)
        item.setToolTip(result.target_name)
        self._result_log.addItem(item)
        self._result_log.setCurrentItem(item)

    def _show_logged_result(self, item: QListWidgetItem) -> None:
        result = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(result, FindResult):
            self._display_result(result)

    def _show_current_logged_result(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if current is not None:
            self._show_logged_result(current)

    def _on_failed(self, message: str) -> None:
        self._restore_after_window_find()
        self._status.setText(f"失败: {message}")
        QMessageBox.warning(self, "图片识别失败", message)

    def _on_completed(self) -> None:
        if not self._stop_event.is_set():
            self._status.setText(f"{self._status.text()}；查找完成")

    def _on_finished(self) -> None:
        self._restore_after_window_find()
        self._set_running(False)
        self._thread = None

    def _hide_for_window_find(self, hwnd: int | None) -> None:
        self._hidden_for_find = False
        if self._source_mode.currentData() != "window" or hwnd is None:
            return
        window = self.window()
        if window is not None and window.isVisible():
            self._hidden_for_find = True
            window.hide()
        activate_window(hwnd)

    def _restore_after_window_find(self) -> None:
        if not self._hidden_for_find:
            return
        self._hidden_for_find = False
        window = self.window()
        if window is not None:
            window.show()
            window.raise_()
            window.activateWindow()

    def _set_running(self, running: bool) -> None:
        self._find_once_button.setEnabled(not running)
        self._start_loop_button.setEnabled(not running)
        self._stop_button.setEnabled(running)

    def _selected_hwnd(self) -> int | None:
        if self._source_mode.currentData() != "window":
            return None
        return self._window_hwnd

    def _selected_window(self) -> WindowTarget | None:
        hwnd = self._selected_hwnd()
        if hwnd is None:
            return None
        return window_from_handle(hwnd)

    def _parsed_offline_window_region(self) -> tuple[int, int, int, int] | None:
        text = self._offline_window_region.text().strip()
        if not text:
            return None
        if self._offline_source_image is None:
            raise ValueError("请先选择离线图片。")
        parts = [part.strip() for part in text.split(",")]
        if len(parts) != 4:
            raise ValueError("离线窗口范围必须是 x,y,w,h")
        try:
            values = [int(part) for part in parts]
        except ValueError as exc:
            raise ValueError("离线窗口范围只能填写整数，例如 300,120,1280,720") from exc
        return _clamp_rect(
            (values[0], values[1], max(1, values[2]), max(1, values[3])),
            self._offline_source_image,
        )

    def _parsed_region(
        self,
        frame_size: tuple[int, int] | None = None,
    ) -> tuple[int, int, int, int] | None:
        text = self._region.text().strip()
        if not text:
            return None
        parts = [part.strip() for part in text.split(",")]
        if len(parts) != 4:
            raise ValueError("取图范围必须是 x,y,w,h")
        if any(part.endswith("%") for part in parts):
            if frame_size is None:
                raise ValueError("百分比取图范围只能用于窗口模式")
            try:
                values = [float(part.rstrip("%").strip()) / 100 for part in parts]
            except ValueError as exc:
                raise ValueError("百分比取图范围只能填写数字，比如 10%,20%,40%,30%") from exc
            return _region_ratio_to_rect(tuple(values), frame_size)
        try:
            values = [int(part) for part in parts]
        except ValueError as exc:
            raise ValueError("取图范围只能填写整数，比如 100,200,600,400") from exc
        return (values[0], values[1], max(1, values[2]), max(1, values[3]))

    def _set_label_png(self, label: QLabel, png: bytes) -> None:
        pixmap = QPixmap()
        pixmap.loadFromData(png, "PNG")
        scaled = pixmap.scaled(
            label.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        label.setPixmap(scaled)


def _screen_rect_to_client(
    screen_rect: tuple[int, int, int, int],
    target: WindowTarget,
) -> tuple[int, int, int, int]:
    screen_x, screen_y, width, height = screen_rect
    client_x = screen_x - target.client_origin[0]
    client_y = screen_y - target.client_origin[1]
    max_width, max_height = target.client_size
    left = max(0, min(max_width - 1, client_x))
    top = max(0, min(max_height - 1, client_y))
    right = max(1, min(max_width, client_x + width))
    bottom = max(1, min(max_height, client_y + height))
    return (left, top, max(1, right - left), max(1, bottom - top))


def _clamp_rect(rect: tuple[int, int, int, int], image: np.ndarray) -> tuple[int, int, int, int]:
    x, y, width, height = rect
    left = max(0, min(image.shape[1] - 1, x))
    top = max(0, min(image.shape[0] - 1, y))
    right = max(1, min(image.shape[1], x + width))
    bottom = max(1, min(image.shape[0], y + height))
    return (left, top, max(1, right - left), max(1, bottom - top))


def _format_rect(rect: tuple[int, int, int, int]) -> str:
    return ",".join(str(int(value)) for value in rect)


def _format_region_ratio(
    rect: tuple[int, int, int, int],
    frame_size: tuple[int, int],
) -> str:
    x, y, width, height = rect
    frame_width, frame_height = frame_size
    frame_width = max(1, int(frame_width))
    frame_height = max(1, int(frame_height))
    values = (
        x / frame_width,
        y / frame_height,
        width / frame_width,
        height / frame_height,
    )
    return ",".join(f"{value * 100:.2f}%" for value in values)


def _region_ratio_to_rect(
    ratio: tuple[float, float, float, float],
    frame_size: tuple[int, int],
) -> tuple[int, int, int, int]:
    frame_width, frame_height = frame_size
    frame_width = max(1, int(frame_width))
    frame_height = max(1, int(frame_height))
    left = round(max(0.0, min(1.0, ratio[0])) * frame_width)
    top = round(max(0.0, min(1.0, ratio[1])) * frame_height)
    right = round(max(0.0, min(1.0, ratio[0] + ratio[2])) * frame_width)
    bottom = round(max(0.0, min(1.0, ratio[1] + ratio[3])) * frame_height)
    left = max(0, min(frame_width - 1, left))
    top = max(0, min(frame_height - 1, top))
    right = max(left + 1, min(frame_width, right))
    bottom = max(top + 1, min(frame_height, bottom))
    return (left, top, right - left, bottom - top)


def _windows_cursor_position() -> tuple[int, int] | None:
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
    except Exception:
        return None
    point = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        return None
    return (int(point.x), int(point.y))


def _windows_key_down(virtual_key: int) -> bool:
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
    except Exception:
        return False
    return bool(user32.GetAsyncKeyState(int(virtual_key)) & 0x8000)


def _pixmap_to_bgr(pixmap: QPixmap) -> np.ndarray | None:
    if pixmap.isNull():
        return None
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    width = image.width()
    height = image.height()
    buffer = image.bits()
    array = np.frombuffer(buffer, dtype=np.uint8).reshape((height, width, 4))
    return array[:, :, [2, 1, 0]].copy()


def _pixmap_from_bgr(image: np.ndarray) -> QPixmap:
    pixmap = QPixmap()
    pixmap.loadFromData(qimage_bytes(image), "PNG")
    return pixmap


def create_panel() -> QWidget:
    return ImageFinderPanel()
