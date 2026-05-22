from __future__ import annotations

import shutil
import threading
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from war3_tool.tools.visual_script_recorder.service import (
    DEFAULT_CROP_SIZE,
    DEFAULT_THRESHOLD,
    MATCH_ORB,
    MATCH_TEMPLATE,
    MATCH_TEMPLATE_ORB,
    OptionalDependencyError,
    PlaybackStoppedError,
    RecordedAction,
    RecorderSession,
    VisualAnchor,
    VisualScript,
    capture_screen,
    copy_project_assets,
    crop_around_point,
    load_anchor_image,
    load_script,
    match_anchor,
    playback_script,
    resolve_anchor_image_path,
    save_script,
)

START_RECORDING_HOTKEY = "<ctrl>+<alt>+r"
STOP_RECORDING_HOTKEY = "<ctrl>+<end>"
CAPTURE_CURSOR_HOTKEY = "<ctrl>+<alt>+c"
START_RECORDING_HOTKEY_LABEL = "Ctrl+Alt+R"
STOP_RECORDING_HOTKEY_LABEL = "Ctrl+End"
CAPTURE_CURSOR_HOTKEY_LABEL = "Ctrl+Alt+C"
EMERGENCY_STOP_KEY = "esc"


class _PlaybackThread(QThread):
    log = Signal(str)
    failed = Signal(str)
    completed = Signal()

    def __init__(
        self,
        script: VisualScript,
        project_dir: Path,
        stop_event: threading.Event,
    ) -> None:
        super().__init__()
        self._script = script
        self._project_dir = project_dir
        self._stop_event = stop_event

    def run(self) -> None:
        try:
            playback_script(
                self._script,
                project_dir=self._project_dir,
                stop_event=self._stop_event,
                on_log=self.log.emit,
            )
        except PlaybackStoppedError:
            self.log.emit("回放已停止。")
        except Exception as exc:  # noqa: BLE001 - surface runtime playback failures to UI.
            self.failed.emit(str(exc))
        else:
            self.completed.emit()


class _RecordingControlWindow(QWidget):
    stop_requested = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setObjectName("recordingControlWindow")
        self.setWindowTitle("录制控制")
        self.setFixedSize(176, 64)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        self._stop_button = QPushButton("停止录制")
        self._stop_button.clicked.connect(self.stop_requested.emit)
        layout.addWidget(self._stop_button)

    def show_bottom_left(self) -> None:
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else self.geometry()
        margin = 12
        self.move(available.left() + margin, available.bottom() - self.height() - margin + 1)
        self.show()
        self.raise_()

    def region(self) -> tuple[int, int, int, int]:
        geometry = self.frameGeometry()
        return (geometry.left(), geometry.top(), geometry.width(), geometry.height())


class VisualScriptRecorderPanel(QWidget):
    hotkey_start_requested = Signal()
    hotkey_stop_requested = Signal()
    hotkey_capture_requested = Signal()
    recording_changed = Signal(object)
    recorder_log = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPanel")
        self._project_dir = self._default_project_dir()
        self._script = VisualScript()
        self._current_script_path: Path | None = None
        self._recorder: RecorderSession | None = None
        self._hotkey_listener = None
        self._recording_control = _RecordingControlWindow()
        self._recording_control.stop_requested.connect(self.hotkey_stop_requested.emit)
        self._playback_stop = threading.Event()
        self._playback_thread: _PlaybackThread | None = None

        self._crop_size = QSpinBox()
        self._hide_main_window = QCheckBox("录制时隐藏主窗口")
        self._start_button = QPushButton("开始录制")
        self._stop_button = QPushButton("停止录制")
        self._export_button = QPushButton("导出脚本")
        self._open_button = QPushButton("打开脚本")
        self._test_button = QPushButton("测试识别")
        self._play_button = QPushButton("本地回放")
        self._stop_playback_button = QPushButton("停止回放")

        self._anchor_list = QListWidget()
        self._action_table = QTableWidget(0, 5)
        self._preview = QLabel("未选择锚点")
        self._name = QLineEdit()
        self._threshold = QDoubleSpinBox()
        self._method = QComboBox()
        self._apply_button = QPushButton("应用修改")
        self._replace_button = QPushButton("替换图片")
        self._crop_button = QPushButton("按尺寸裁剪")
        self._action_delay = QSpinBox()
        self._action_timeout = QSpinBox()
        self._apply_action_button = QPushButton("更新动作")
        self._delete_action_button = QPushButton("删除动作")
        self._status = QLabel()
        self._log = QPlainTextEdit()

        self._build_layout()
        self._connect_signals()
        self._install_global_hotkeys()
        self._refresh()

    def _build_layout(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        title = QLabel("图片脚本录制器")
        title.setObjectName("panelTitle")
        description = QLabel("录制点击时自动生成图片锚点，回放时通过图片识别定位目标。")
        description.setObjectName("panelDescription")
        description.setWordWrap(True)
        hotkey_hint = QLabel(
            f"快捷键：{START_RECORDING_HOTKEY_LABEL} 开始录制，"
            f"{CAPTURE_CURSOR_HOTKEY_LABEL} 捕获鼠标当前位置，"
            f"{STOP_RECORDING_HOTKEY_LABEL} 停止录制并显示窗口；Esc 作为备用停止键。"
        )
        hotkey_hint.setObjectName("panelDescription")

        self._crop_size.setRange(32, 256)
        self._crop_size.setSingleStep(16)
        self._crop_size.setValue(DEFAULT_CROP_SIZE)
        self._hide_main_window.setChecked(False)

        control_row = QHBoxLayout()
        control_row.addWidget(QLabel("锚点尺寸"))
        control_row.addWidget(self._crop_size)
        control_row.addWidget(self._hide_main_window)
        for button in (
            self._start_button,
            self._stop_button,
            self._test_button,
            self._play_button,
            self._stop_playback_button,
            self._open_button,
            self._export_button,
        ):
            control_row.addWidget(button)
        control_row.addStretch(1)

        content_row = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("锚点"))
        left.addWidget(self._anchor_list, 1)
        left.addWidget(self._preview)

        form = QFormLayout()
        self._threshold.setRange(0.01, 1.0)
        self._threshold.setSingleStep(0.01)
        self._threshold.setDecimals(2)
        self._method.addItems([MATCH_TEMPLATE_ORB, MATCH_TEMPLATE, MATCH_ORB])
        form.addRow("名称", self._name)
        form.addRow("阈值", self._threshold)
        form.addRow("识别方式", self._method)

        edit_buttons = QHBoxLayout()
        edit_buttons.addWidget(self._apply_button)
        edit_buttons.addWidget(self._replace_button)
        edit_buttons.addWidget(self._crop_button)
        edit_buttons.addStretch(1)

        right = QVBoxLayout()
        self._action_table.setHorizontalHeaderLabels(["#", "类型", "锚点/按键", "延迟", "超时"])
        self._action_table.setAlternatingRowColors(True)
        self._action_table.setMinimumHeight(220)
        self._action_delay.setRange(0, 600_000)
        self._action_timeout.setRange(100, 600_000)
        self._action_delay.setSuffix(" ms")
        self._action_timeout.setSuffix(" ms")
        action_form = QFormLayout()
        action_form.addRow("动作延迟", self._action_delay)
        action_form.addRow("识别超时", self._action_timeout)
        action_buttons = QHBoxLayout()
        action_buttons.addWidget(self._apply_action_button)
        action_buttons.addWidget(self._delete_action_button)
        action_buttons.addStretch(1)
        right.addWidget(QLabel("动作时间线"))
        right.addWidget(self._action_table, 2)
        right.addLayout(action_form)
        right.addLayout(action_buttons)
        right.addLayout(form)
        right.addLayout(edit_buttons)

        content_row.addLayout(left, 1)
        content_row.addLayout(right, 2)

        self._preview.setMinimumSize(160, 120)
        self._preview.setScaledContents(False)
        self._log.setReadOnly(True)
        self._log.setPlaceholderText("录制和识别日志")
        self._stop_button.setEnabled(False)
        self._stop_playback_button.setEnabled(False)

        layout.addWidget(title)
        layout.addWidget(description)
        layout.addWidget(hotkey_hint)
        layout.addLayout(control_row)
        layout.addWidget(self._status)
        layout.addLayout(content_row, 1)
        layout.addWidget(self._log, 1)

    def _connect_signals(self) -> None:
        self._start_button.clicked.connect(self._start_recording)
        self._stop_button.clicked.connect(self._stop_recording)
        self._export_button.clicked.connect(self._export_script)
        self._open_button.clicked.connect(self._open_script)
        self._test_button.clicked.connect(self._test_selected_anchor)
        self._play_button.clicked.connect(self._start_playback)
        self._stop_playback_button.clicked.connect(self._stop_playback)
        self._apply_button.clicked.connect(self._apply_anchor_edits)
        self._replace_button.clicked.connect(self._replace_anchor_image)
        self._crop_button.clicked.connect(self._crop_anchor_image)
        self._apply_action_button.clicked.connect(self._apply_action_edits)
        self._delete_action_button.clicked.connect(self._delete_selected_action)
        self._anchor_list.currentRowChanged.connect(self._select_anchor)
        self._action_table.currentCellChanged.connect(self._select_action)
        self.hotkey_start_requested.connect(self._start_recording)
        self.hotkey_stop_requested.connect(self._stop_recording)
        self.hotkey_capture_requested.connect(self._capture_cursor_now)
        self.recording_changed.connect(self._on_recording_changed)
        self.recorder_log.connect(self._append_log)

    def _install_global_hotkeys(self) -> None:
        try:
            from pynput import keyboard
        except ImportError as exc:
            self._append_log(f"全局快捷键不可用，缺少 pynput: {exc}")
            return
        self._hotkey_listener = keyboard.GlobalHotKeys(
            {
                START_RECORDING_HOTKEY: self.hotkey_start_requested.emit,
                CAPTURE_CURSOR_HOTKEY: self.hotkey_capture_requested.emit,
                STOP_RECORDING_HOTKEY: self.hotkey_stop_requested.emit,
            }
        )
        self._hotkey_listener.start()
        self._append_log(
            f"快捷键已启用: {START_RECORDING_HOTKEY_LABEL} 开始，"
            f"{CAPTURE_CURSOR_HOTKEY_LABEL} 捕获，{STOP_RECORDING_HOTKEY_LABEL} 停止。"
        )

    def _start_recording(self) -> None:
        if self._recorder is not None:
            return
        self._project_dir = self._default_project_dir()
        self._current_script_path = None
        self._script = VisualScript()
        self._recorder = RecorderSession(
            self._project_dir,
            crop_size=self._crop_size.value(),
            on_change=self.recording_changed.emit,
            on_log=self.recorder_log.emit,
            emergency_stop_key=EMERGENCY_STOP_KEY,
            emergency_stop_combo={"ctrl", "end"},
            on_stop_requested=self.hotkey_stop_requested.emit,
            ignored_regions=self._ignored_recording_regions,
        )
        self._start_button.setEnabled(False)
        self._stop_button.setEnabled(True)
        self._append_log("录制将在 800ms 后开始，请切换到目标窗口。")
        QTimer.singleShot(800, self._start_recorder_now)

    def _start_recorder_now(self) -> None:
        if self._recorder is None:
            return
        try:
            self._recorder.start()
        except OptionalDependencyError as exc:
            self._append_log(str(exc))
            QMessageBox.warning(self, "缺少依赖", str(exc))
            self._start_button.setEnabled(True)
            self._stop_button.setEnabled(False)
            self._recorder = None
            return
        self._append_log(
            f"录制已开始。点击目标会自动捕获；"
            f"如果目标点击没有日志，移动鼠标到目标后按 {CAPTURE_CURSOR_HOTKEY_LABEL} 捕获。"
        )
        self._recording_control.show_bottom_left()
        if self._hide_main_window.isChecked():
            self.window().hide()
        else:
            self.window().showMinimized()

    def _stop_recording(self) -> None:
        if self._recorder is None:
            return
        self._script = self._recorder.stop()
        self._recorder = None
        self._start_button.setEnabled(True)
        self._stop_button.setEnabled(False)
        self._recording_control.hide()
        self._autosave_and_reload_recording()
        self._show_window()
        self._refresh()

    def _capture_cursor_now(self) -> None:
        if self._recorder is None:
            return
        try:
            self._recorder.capture_current_cursor()
        except Exception as exc:  # noqa: BLE001 - surface capture failures to the user.
            self._append_log(f"快捷键捕获失败: {exc}")

    def _export_script(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "导出图片脚本",
            str(self._project_dir / "visual_script.war3vrec.json"),
            "Visual recordings (*.war3vrec.json);;JSON (*.json)",
        )
        if not path:
            return
        target = Path(path)
        target_project_dir = target.parent
        try:
            copy_project_assets(self._script, self._project_dir, target_project_dir)
            save_script(self._script, target)
        except Exception as exc:  # noqa: BLE001 - show filesystem errors to the user.
            QMessageBox.critical(self, "导出失败", str(exc))
            return
        self._project_dir = target_project_dir
        self._append_log(f"已导出: {target}")
        self._refresh()

    def _open_script(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "打开图片脚本",
            "",
            "Visual recordings (*.war3vrec.json);;JSON (*.json)",
        )
        if not path:
            return
        try:
            self._script = load_script(path)
        except Exception as exc:  # noqa: BLE001 - show parse errors to the user.
            QMessageBox.critical(self, "打开失败", str(exc))
            return
        self._current_script_path = Path(path)
        self._project_dir = Path(path).parent
        self._append_script_summary("已打开", Path(path))
        if not self._script.anchors and not self._script.actions:
            QMessageBox.information(self, "空脚本", "这个脚本里没有锚点或动作。")
        self._refresh()

    def _test_selected_anchor(self) -> None:
        anchor = self._selected_anchor()
        if anchor is None:
            QMessageBox.information(self, "没有锚点", "请先选择一个锚点。")
            return
        self._hide_window_for_operation()
        try:
            screen = capture_screen()
            match = match_anchor(screen.image, anchor, project_dir=self._project_dir)
        except Exception as exc:  # noqa: BLE001 - recognition failures should be visible.
            self._show_window()
            QMessageBox.warning(self, "测试失败", str(exc))
            return
        self._show_window()
        point = None
        if match.click_point is not None:
            point = (
                match.click_point[0] + screen.origin[0],
                match.click_point[1] + screen.origin[1],
            )
        self._append_log(
            f"识别结果: found={match.found}, confidence={match.confidence:.3f}, "
            f"method={match.method}, point={point}"
        )

    def _start_playback(self) -> None:
        if self._playback_thread is not None and self._playback_thread.isRunning():
            return
        if not self._script.actions:
            QMessageBox.information(self, "没有动作", "当前脚本没有可回放的动作。")
            return
        self._playback_stop.clear()
        self._playback_thread = _PlaybackThread(
            self._script,
            self._project_dir,
            self._playback_stop,
        )
        self._playback_thread.log.connect(self._append_log)
        self._playback_thread.failed.connect(self._on_playback_failed)
        self._playback_thread.completed.connect(lambda: self._append_log("回放完成。"))
        self._playback_thread.finished.connect(self._on_playback_finished)
        self._play_button.setEnabled(False)
        self._stop_playback_button.setEnabled(True)
        self._hide_window_for_operation()
        self._playback_thread.start()

    def _stop_playback(self) -> None:
        self._playback_stop.set()
        self._append_log("正在停止回放...")

    def _apply_anchor_edits(self) -> None:
        anchor = self._selected_anchor()
        if anchor is None:
            return
        anchor.name = self._name.text().strip() or anchor.name
        anchor.threshold = self._threshold.value()
        anchor.match_method = self._method.currentText()
        self._append_log(f"已更新锚点: {anchor.name}")
        self._refresh()

    def _replace_anchor_image(self) -> None:
        anchor = self._selected_anchor()
        if anchor is None:
            return
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "替换锚点图片",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp);;All files (*.*)",
        )
        if not path:
            return
        target_dir = self._project_dir / "anchors"
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / Path(path).name
        shutil.copyfile(path, target)
        anchor.image_path = f"anchors/{target.name}"
        self._append_log(f"已替换锚点图片: {anchor.name}")
        self._refresh()

    def _crop_anchor_image(self) -> None:
        anchor = self._selected_anchor()
        if anchor is None:
            return
        try:
            import cv2

            image_path = resolve_anchor_image_path(anchor, self._project_dir)
            image = load_anchor_image(anchor, self._project_dir)
            height, width = image.shape[:2]
            click_point = (
                round(width * anchor.click_offset_ratio[0]),
                round(height * anchor.click_offset_ratio[1]),
            )
            crop_size = (self._crop_size.value(), self._crop_size.value())
            crop, offset_ratio = crop_around_point(image, click_point, crop_size)
            if not cv2.imwrite(str(image_path), crop):
                raise OSError(f"无法写入图片: {image_path}")
            anchor.crop_size = (int(crop.shape[1]), int(crop.shape[0]))
            anchor.click_offset_ratio = offset_ratio
        except Exception as exc:  # noqa: BLE001 - show image editing failures to the user.
            QMessageBox.warning(self, "裁剪失败", str(exc))
            return
        self._append_log(f"已裁剪锚点: {anchor.name}")
        self._refresh()

    def _apply_action_edits(self) -> None:
        action = self._selected_action()
        if action is None:
            return
        action.delay_ms = self._action_delay.value()
        action.timeout_ms = self._action_timeout.value()
        self._append_log("已更新动作。")
        self._refresh_actions()

    def _delete_selected_action(self) -> None:
        row = self._action_table.currentRow()
        if row < 0 or row >= len(self._script.actions):
            return
        del self._script.actions[row]
        self._append_log("已删除动作。")
        self._refresh_actions()

    @Slot(object)
    def _on_recording_changed(self, script: VisualScript) -> None:
        self._script = script
        self._refresh()

    @Slot(str)
    def _on_playback_failed(self, message: str) -> None:
        self._show_window()
        QMessageBox.warning(self, "回放失败", message)
        self._append_log(f"回放失败: {message}")

    @Slot()
    def _on_playback_finished(self) -> None:
        self._show_window()
        self._play_button.setEnabled(True)
        self._stop_playback_button.setEnabled(False)
        self._playback_thread = None

    def _refresh(self) -> None:
        self._status.setText(
            f"当前脚本：{len(self._script.anchors)} 个锚点，"
            f"{len(self._script.actions)} 个动作"
            + (f" | {self._current_script_path}" if self._current_script_path else "")
        )
        selected = self._anchor_list.currentRow()
        self._anchor_list.blockSignals(True)
        self._anchor_list.clear()
        for anchor in self._script.anchors:
            label = f"{anchor.name}  ({anchor.match_method}, {anchor.threshold:.2f})"
            self._anchor_list.addItem(label)
        self._anchor_list.blockSignals(False)
        if self._script.anchors:
            self._anchor_list.setCurrentRow(max(0, min(selected, len(self._script.anchors) - 1)))
        self._refresh_actions()
        self._select_anchor(self._anchor_list.currentRow())

    def _refresh_actions(self) -> None:
        self._action_table.setRowCount(len(self._script.actions))
        for row, action in enumerate(self._script.actions):
            target = (
                action.anchor_id
                or action.key
                or "+".join(action.keys)
                or str(action.amount or "")
            )
            values = [
                str(row + 1),
                action.type,
                target,
                str(action.delay_ms),
                str(action.timeout_ms),
            ]
            for col, value in enumerate(values):
                self._action_table.setItem(row, col, QTableWidgetItem(value))
        self._action_table.resizeColumnsToContents()

    def _select_action(
        self,
        current_row: int,
        _current_column: int,
        _previous_row: int,
        _previous_column: int,
    ) -> None:
        action = self._action_by_row(current_row)
        if action is None:
            self._action_delay.setValue(0)
            self._action_timeout.setValue(5000)
            return
        self._action_delay.setValue(action.delay_ms)
        self._action_timeout.setValue(action.timeout_ms)

    def _select_anchor(self, row: int) -> None:
        anchor = self._anchor_by_row(row)
        if anchor is None:
            self._preview.setText("未选择锚点")
            self._name.clear()
            self._threshold.setValue(DEFAULT_THRESHOLD)
            return
        self._name.setText(anchor.name)
        self._threshold.setValue(anchor.threshold)
        self._method.setCurrentText(anchor.match_method)
        image_path = resolve_anchor_image_path(anchor, self._project_dir)
        pixmap = QPixmap(str(image_path))
        if pixmap.isNull():
            self._preview.setText("图片无法预览")
            return
        self._preview.setPixmap(pixmap.scaled(220, 160))

    def _selected_anchor(self) -> VisualAnchor | None:
        return self._anchor_by_row(self._anchor_list.currentRow())

    def _selected_action(self) -> RecordedAction | None:
        return self._action_by_row(self._action_table.currentRow())

    def _anchor_by_row(self, row: int) -> VisualAnchor | None:
        if row < 0 or row >= len(self._script.anchors):
            return None
        return self._script.anchors[row]

    def _action_by_row(self, row: int) -> RecordedAction | None:
        if row < 0 or row >= len(self._script.actions):
            return None
        return self._script.actions[row]

    @Slot(str)
    def _append_log(self, message: str) -> None:
        self._log.appendPlainText(message)

    def _default_project_dir(self) -> Path:
        return Path.home() / ".war3_tool" / "visual_recordings" / uuid.uuid4().hex[:12]

    def _autosave_and_reload_recording(self) -> None:
        path = self._project_dir / "visual_script.war3vrec.json"
        try:
            save_script(self._script, path)
            self._script = load_script(path)
        except Exception as exc:  # noqa: BLE001 - autosave failures should be visible.
            QMessageBox.warning(self, "自动保存失败", str(exc))
            self._append_log(f"自动保存失败: {exc}")
            return
        self._current_script_path = path
        self._append_script_summary("已自动保存并加载", path)
        if not self._script.anchors and not self._script.actions:
            QMessageBox.information(
                self,
                "没有录制到动作",
                "脚本已保存，但没有录制到目标动作。请确认日志中是否出现 Raw click "
                "(hook/poll/llhook)。如果只有停止浮窗点击，目标程序可能阻止了普通输入捕获；"
                "可以尝试以管理员权限运行本工具，或使用 Ctrl+Alt+C 捕获鼠标当前位置。",
            )

    def _append_script_summary(self, prefix: str, path: Path) -> None:
        self._append_log(
            f"{prefix}: {path} | 锚点 {len(self._script.anchors)} 个，"
            f"动作 {len(self._script.actions)} 个"
        )

    def _show_window(self) -> None:
        window = self.window()
        window.showNormal()
        window.raise_()
        window.activateWindow()

    def _hide_window_for_operation(self) -> None:
        self.window().hide()
        QApplication.processEvents()
        QThread.msleep(150)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override name.
        if self._recorder is not None:
            self._script = self._recorder.stop()
            self._recorder = None
            self._autosave_and_reload_recording()
        if self._playback_thread is not None and self._playback_thread.isRunning():
            self._playback_stop.set()
            self._playback_thread.wait(1000)
        if self._hotkey_listener is not None:
            self._hotkey_listener.stop()
            self._hotkey_listener = None
        self._recording_control.close()
        super().closeEvent(event)

    def _ignored_recording_regions(self) -> list[tuple[int, int, int, int]]:
        if not self._recording_control.isVisible():
            return []
        return [self._recording_control.region()]


def create_panel() -> QWidget:
    return VisualScriptRecorderPanel()
