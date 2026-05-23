from __future__ import annotations

import shutil
import threading
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from NodeGraphQt import BaseNode, NodeGraph
from PySide6.QtCore import QEvent, QSettings, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QColor, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from war3_tool.tools.visual_script_recorder.service import (
    DEFAULT_CROP_SIZE,
    DEFAULT_THRESHOLD,
    DEFAULT_TIMEOUT_MS,
    EDGE_DONE,
    EDGE_FALSE,
    EDGE_NEXT,
    EDGE_NOT_FOUND,
    EDGE_SUCCESS,
    EDGE_TIMEOUT,
    MATCH_ORB,
    MATCH_TEMPLATE,
    MATCH_TEMPLATE_ORB,
    NODE_ACTION,
    NODE_END,
    NODE_START,
    NODE_SWITCH,
    PARAM_BOOL,
    PARAM_NUMBER,
    PARAM_STRING,
    TIMEOUT_NEXT,
    TIMEOUT_RETRY_STEP,
    TIMEOUT_STOP,
    OptionalDependencyError,
    PlaybackStoppedError,
    RecordedAction,
    RecorderSession,
    RuntimeParameter,
    RuntimeParameterPreset,
    VisualAnchor,
    VisualScript,
    WorkflowSubflow,
    action_label,
    action_node_id,
    anchor_display_name,
    build_linear_workflow,
    capture_for_anchor,
    capture_screen,
    copy_project_assets,
    crop_around_point,
    has_admin_privileges,
    load_anchor_image,
    load_script,
    match_anchor_with_parent,
    playback_script,
    resolve_anchor_image_path,
    save_script,
    validate_visual_script,
)

START_RECORDING_HOTKEY = "<ctrl>+<alt>+r"
STOP_RECORDING_HOTKEY = "<ctrl>+<end>"
CAPTURE_CURSOR_HOTKEY = "<ctrl>+<alt>+c"
START_RECORDING_HOTKEY_LABEL = "Ctrl+Alt+R"
STOP_RECORDING_HOTKEY_LABEL = "Ctrl+End"
CAPTURE_CURSOR_HOTKEY_LABEL = "Ctrl+Alt+C"
EMERGENCY_STOP_KEY = "esc"
OVERWRITE_SETTING_KEY = "visual_script_recorder/overwrite_recording"
WORK_DIR_SETTING_KEY = "visual_script_recorder/work_dir"
SCRIPT_FILE_SUFFIX = ".war3vrec.json"


class _WorkflowActionNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Action"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output(EDGE_SUCCESS)
        self.add_output(EDGE_TIMEOUT)
        self.create_property("action_index", 0)
        self.create_property("action_indices", "")


class _WorkflowConditionNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Condition"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output("true")
        self.add_output("false")
        self.create_property("node_kind", "condition")
        self.create_property("source_type", "parameter")
        self.create_property("source_name", "")
        self.create_property("operator", "truthy")
        self.create_property("value", "")


class _WorkflowSwitchNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Switch"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output("case_1")
        self.add_output("case_2")
        self.add_output("case_3")
        self.add_output("default")
        self.create_property("node_kind", NODE_SWITCH)
        self.create_property("source_type", "parameter")
        self.create_property("source_name", "")
        self.create_property("case_1_value", "")
        self.create_property("case_2_value", "")
        self.create_property("case_3_value", "")


class _WorkflowStartNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Start"

    def __init__(self) -> None:
        super().__init__()
        self.add_output("next")
        self.create_property("node_kind", "start")


class _WorkflowEndNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "End"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.create_property("node_kind", "end")


class _WorkflowWaitNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Wait"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output("next")
        self.create_property("node_kind", "wait")
        self.create_property("wait_ms", DEFAULT_TIMEOUT_MS)


class _WorkflowImageConditionNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Image Condition"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output("found")
        self.add_output("not_found")
        self.add_output("timeout")
        self.create_property("node_kind", "image_condition")
        self.create_property("anchor_id", "")
        self.create_property("timeout_ms", DEFAULT_TIMEOUT_MS)
        self.create_property("retry_ms", 100)


class _WorkflowLoopNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Loop"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output("true")
        self.add_output("done")
        self.create_property("node_kind", "loop")
        self.create_property("source_type", "variable")
        self.create_property("source_name", "")
        self.create_property("operator", "truthy")
        self.create_property("value", "")


class _WorkflowMergeNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Merge"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in_1")
        self.add_input("in_2")
        self.add_output("next")
        self.create_property("node_kind", "merge")


class _WorkflowSubflowNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Subflow"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output("success")
        self.create_property("node_kind", "subflow")
        self.create_property("subflow_id", "")
        self.create_property("input_mapping", "")
        self.create_property("output_mapping", "")


class _WorkflowSetVariableNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Set Variable"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output("next")
        self.create_property("node_kind", "set_variable")
        self.create_property("variable_name", "")
        self.create_property("source_type", "literal")
        self.create_property("source_name", "")
        self.create_property("value", "")


WORKFLOW_NODE_TYPES = {
    "switch": ("war3.visual_workflow._WorkflowSwitchNode", "Switch"),
    "start": ("war3.visual_workflow._WorkflowStartNode", "开始"),
    "end": ("war3.visual_workflow._WorkflowEndNode", "结束"),
    "action": ("war3.visual_workflow._WorkflowActionNode", "动作步骤"),
    "condition": ("war3.visual_workflow._WorkflowConditionNode", "条件分支"),
    "image_condition": ("war3.visual_workflow._WorkflowImageConditionNode", "图片判断"),
    "wait": ("war3.visual_workflow._WorkflowWaitNode", "等待"),
    "loop": ("war3.visual_workflow._WorkflowLoopNode", "循环"),
    "merge": ("war3.visual_workflow._WorkflowMergeNode", "合流"),
    "subflow": ("war3.visual_workflow._WorkflowSubflowNode", "Subflow"),
    "set_variable": ("war3.visual_workflow._WorkflowSetVariableNode", "Set Variable"),
}

WORKFLOW_NODE_PROPERTIES = (
    "action_indices",
    "anchor_id",
    "timeout_ms",
    "retry_ms",
    "source_type",
    "source_name",
    "operator",
    "value",
    "case_1_value",
    "case_2_value",
    "case_3_value",
    "wait_ms",
    "subflow_id",
    "input_mapping",
    "output_mapping",
    "variable_name",
)


class _PlaybackThread(QThread):
    log = Signal(str)
    marker = Signal(dict)
    failed = Signal(str)
    completed = Signal()

    def __init__(
        self,
        script: VisualScript,
        project_dir: Path,
        stop_event: threading.Event,
        runtime_parameters: dict[str, object] | None = None,
    ) -> None:
        super().__init__()
        self._script = script
        self._project_dir = project_dir
        self._stop_event = stop_event
        self._runtime_parameters = runtime_parameters

    def run(self) -> None:
        try:
            playback_script(
                self._script,
                project_dir=self._project_dir,
                stop_event=self._stop_event,
                on_log=self.log.emit,
                on_event=self.marker.emit,
                runtime_parameters=self._runtime_parameters,
            )
        except PlaybackStoppedError:
            self.log.emit("回放已停止。")
        except Exception as exc:  # noqa: BLE001 - surface runtime playback failures to UI.
            self.failed.emit(str(exc))
        else:
            self.completed.emit()


class _WorkflowDebugThread(QThread):
    log = Signal(str)
    event = Signal(dict)
    failed = Signal(str)
    completed = Signal()

    def __init__(
        self,
        script: VisualScript,
        project_dir: Path,
        stop_event: threading.Event,
        runtime_parameters: dict[str, object] | None = None,
    ) -> None:
        super().__init__()
        self._script = script
        self._project_dir = project_dir
        self._stop_event = stop_event
        self._runtime_parameters = runtime_parameters

    def run(self) -> None:
        try:
            playback_script(
                self._script,
                project_dir=self._project_dir,
                screen_provider=capture_screen,
                stop_event=self._stop_event,
                on_log=self.log.emit,
                on_event=self.event.emit,
                dry_run=True,
                runtime_parameters=self._runtime_parameters,
            )
        except PlaybackStoppedError:
            self.log.emit("调试已停止。")
        except Exception as exc:  # noqa: BLE001 - surface debug failures to UI.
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
        self.setFixedSize(117, 32)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)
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


class _LogWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("录制器日志")
        self.resize(760, 420)
        self._text = QPlainTextEdit()
        self._text.setReadOnly(True)
        self._text.setPlaceholderText("录制、识别和回放日志")
        self._clear_button = QPushButton("清空")
        layout = QVBoxLayout(self)
        layout.addWidget(self._text, 1)
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(self._clear_button)
        layout.addLayout(button_row)
        self._clear_button.clicked.connect(self._text.clear)

    def append(self, message: str) -> None:
        self._text.appendPlainText(message)

    def set_lines(self, lines: list[str]) -> None:
        self._text.setPlainText("\n".join(lines))

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override name.
        event.ignore()
        self.hide()


class _SaveRecordingDialog(QDialog):
    def __init__(
        self,
        work_dir: Path,
        default_stem: str,
        overwrite_default: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("保存录制脚本")
        self._work_dir = work_dir
        self._default_stem = default_stem
        self._name = QLineEdit()
        self._name.setPlaceholderText(default_stem)
        self._overwrite = QCheckBox("覆盖已有脚本")
        self._overwrite.setChecked(overwrite_default)
        self._target_label = QLabel()
        self._target_label.setWordWrap(True)
        save_button = QPushButton("保存")
        cancel_button = QPushButton("取消")

        form = QFormLayout()
        form.addRow("脚本名", self._name)
        form.addRow("", self._overwrite)
        form.addRow("保存到", self._target_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel_button)
        buttons.addWidget(save_button)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)

        self._name.textChanged.connect(self._refresh_target)
        save_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)
        self._refresh_target()

    def target_path(self) -> Path:
        return self._work_dir / _script_filename(self._name.text(), self._default_stem)

    def overwrite_existing(self) -> bool:
        return self._overwrite.isChecked()

    def accept(self) -> None:  # noqa: D102 - Qt override.
        target = self.target_path()
        if target.exists() and not self.overwrite_existing():
            QMessageBox.warning(
                self,
                "脚本已存在",
                "这个脚本名已经存在，请更换脚本名，或勾选覆盖已有脚本。",
            )
            self._name.setFocus()
            self._name.selectAll()
            return
        super().accept()

    def _refresh_target(self) -> None:
        self._target_label.setText(str(self.target_path()))


class _PreviewImageDialog(QDialog):
    def __init__(self, title: str, pixmap: QPixmap, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(960, 720)

        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(False)

        label = QLabel()
        label.setPixmap(pixmap)
        label.resize(pixmap.size())
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(label)

        layout.addWidget(scroll)


class _ImagePreviewWidget(QWidget):
    def __init__(self, empty_text: str, dialog_title: str) -> None:
        super().__init__()
        self._dialog_title = dialog_title
        self._pixmap = QPixmap()
        self._text_label = QLabel(empty_text)
        self._text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label = QLabel()
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._image_label.setScaledContents(False)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(False)
        self._scroll.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._scroll.setWidget(self._image_label)
        self._image_label.installEventFilter(self)
        self._scroll.viewport().installEventFilter(self)
        self._text_label.installEventFilter(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._text_label)
        layout.addWidget(self._scroll)

        self._scroll.hide()
        self.setMinimumSize(160, 120)

    def set_preview_text(self, text: str) -> None:
        self._pixmap = QPixmap()
        self._image_label.clear()
        self._text_label.setText(text)
        self._text_label.show()
        self._scroll.hide()

    def set_preview_pixmap(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self._image_label.setPixmap(pixmap)
        self._image_label.resize(pixmap.size())
        self._text_label.hide()
        self._scroll.show()

    def _open_dialog(self) -> None:
        dialog = _PreviewImageDialog(self._dialog_title, self._pixmap, self)
        dialog.exec()

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 - Qt override name.
        if (
            watched in {self._image_label, self._scroll.viewport(), self._text_label}
            and event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and not self._pixmap.isNull()
        ):
            self._open_dialog()
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() == Qt.MouseButton.LeftButton and not self._pixmap.isNull():
            self._open_dialog()
            event.accept()
            return
        super().mousePressEvent(event)


class _RecognitionOverlay(QWidget):
    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._markers: list[dict[str, Any]] = []
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_markers(self, markers: list[dict[str, Any]], *, timeout_ms: int = 1400) -> None:
        self._markers = list(markers)
        if not self._markers:
            self.hide()
            return
        screen = QApplication.primaryScreen()
        geometry = screen.virtualGeometry() if screen is not None else self.geometry()
        self.setGeometry(geometry)
        self.show()
        self.raise_()
        self.update()
        self._hide_timer.start(timeout_ms)

    def clear_markers(self) -> None:
        self._markers.clear()
        self.hide()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for marker in self._markers:
            if marker.get("fallback"):
                color = QColor("#f59e0b")
            else:
                color = QColor("#22c55e" if marker.get("ok") else "#ef4444")
            painter.setPen(QPen(color, 3))
            bbox = marker.get("bbox")
            click_point = marker.get("click_point")
            if bbox:
                painter.drawRect(*bbox)
            if click_point:
                x, y = click_point
                painter.drawEllipse(x - 8, y - 8, 16, 16)
                painter.drawLine(x - 12, y, x + 12, y)
                painter.drawLine(x, y - 12, x, y + 12)
            label = marker.get("anchor_name") or marker.get("label") or ""
            confidence = marker.get("confidence")
            if isinstance(confidence, (int, float)):
                label = f"{label} {confidence:.2f}".strip()
            if label:
                text_x = bbox[0] if bbox else click_point[0] if click_point else 24
                text_y = max(24, (bbox[1] if bbox else click_point[1] if click_point else 24) - 10)
                painter.drawText(text_x, text_y, label)
        painter.end()
        super().paintEvent(event)


class _RuntimeParameterDialog(QDialog):
    def __init__(
        self,
        parameters: list[RuntimeParameter],
        presets: list[RuntimeParameterPreset] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("运行参数")
        self._parameters = parameters
        self._presets = presets or []
        self._editors: dict[str, QWidget] = {}

        layout = QVBoxLayout(self)
        self._preset_selector = QComboBox()
        self._preset_selector.addItem("Manual", "")
        for preset in self._presets:
            self._preset_selector.addItem(preset.name, preset.id)
        layout.addWidget(QLabel("Preset"))
        layout.addWidget(self._preset_selector)
        form = QFormLayout()
        for parameter in parameters:
            editor = self._create_editor(parameter)
            self._editors[parameter.id] = editor
            form.addRow(parameter.name, editor)
        layout.addLayout(form)
        self._preset_selector.currentIndexChanged.connect(self._apply_selected_preset)

        button_row = QHBoxLayout()
        ok_button = QPushButton("开始回放")
        cancel_button = QPushButton("取消")
        ok_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)
        button_row.addStretch(1)
        button_row.addWidget(cancel_button)
        button_row.addWidget(ok_button)
        layout.addLayout(button_row)

    def values(self) -> dict[str, Any]:
        values = {}
        for parameter in self._parameters:
            editor = self._editors[parameter.id]
            if parameter.type == PARAM_BOOL and isinstance(editor, QCheckBox):
                values[parameter.id] = editor.isChecked()
            elif parameter.type == PARAM_NUMBER and isinstance(editor, QDoubleSpinBox):
                values[parameter.id] = editor.value()
            elif isinstance(editor, QComboBox):
                values[parameter.id] = editor.currentText()
            elif isinstance(editor, QLineEdit):
                values[parameter.id] = editor.text()
        return values

    def _create_editor(self, parameter: RuntimeParameter) -> QWidget:
        if parameter.type == PARAM_BOOL:
            editor = QCheckBox()
            editor.setChecked(bool(parameter.default))
            return editor
        if parameter.type == PARAM_NUMBER:
            editor = QDoubleSpinBox()
            editor.setRange(-1_000_000, 1_000_000)
            editor.setDecimals(2)
            editor.setValue(float(parameter.default or 0))
            return editor
        if parameter.options:
            editor = QComboBox()
            editor.addItems(parameter.options)
            default_text = str(parameter.default or "")
            index = editor.findText(default_text)
            editor.setCurrentIndex(max(0, index))
            return editor
        editor = QLineEdit(str(parameter.default or ""))
        return editor

    def _apply_selected_preset(self) -> None:
        preset_id = self._preset_selector.currentData()
        if not preset_id:
            return
        preset = next((item for item in self._presets if item.id == preset_id), None)
        if preset is None:
            return
        for parameter in self._parameters:
            if parameter.id not in preset.values:
                continue
            editor = self._editors[parameter.id]
            value = preset.values[parameter.id]
            if parameter.type == PARAM_BOOL and isinstance(editor, QCheckBox):
                editor.setChecked(bool(value))
            elif parameter.type == PARAM_NUMBER and isinstance(editor, QDoubleSpinBox):
                editor.setValue(float(value or 0))
            elif isinstance(editor, QComboBox):
                index = editor.findText(str(value))
                editor.setCurrentIndex(max(0, index))
            elif isinstance(editor, QLineEdit):
                editor.setText(str(value))


class _ParameterManagerDialog(QDialog):
    def __init__(self, script: VisualScript, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Parameters")
        self.resize(760, 560)
        self._script = script
        self._current_preset_editors: dict[str, QWidget] = {}

        self._tabs = QTabWidget()
        self._parameter_list = QListWidget()
        self._parameter_id = QLineEdit()
        self._parameter_name = QLineEdit()
        self._parameter_type = QComboBox()
        self._parameter_type.addItems([PARAM_BOOL, PARAM_STRING, PARAM_NUMBER])
        self._parameter_default = QLineEdit()
        self._parameter_options = QLineEdit()
        self._parameter_description = QLineEdit()
        self._parameter_add = QPushButton("Add Parameter")
        self._parameter_apply = QPushButton("Apply Parameter")
        self._parameter_delete = QPushButton("Delete Parameter")

        self._preset_list = QListWidget()
        self._preset_name = QLineEdit()
        self._preset_form_host = QWidget()
        self._preset_form_layout = QFormLayout(self._preset_form_host)
        self._preset_add = QPushButton("Add Preset")
        self._preset_apply = QPushButton("Apply Preset")
        self._preset_delete = QPushButton("Delete Preset")
        self._close_button = QPushButton("Close")

        root_layout = QVBoxLayout(self)
        root_layout.addWidget(self._tabs)
        root_layout.addWidget(self._close_button)

        self._build_parameter_tab()
        self._build_preset_tab()
        self._connect_signals()
        self._refresh_parameters()
        self._refresh_presets()

    def _build_parameter_tab(self) -> None:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.addWidget(self._parameter_list, 1)
        form_col = QVBoxLayout()
        form = QFormLayout()
        form.addRow("Id", self._parameter_id)
        form.addRow("Name", self._parameter_name)
        form.addRow("Type", self._parameter_type)
        form.addRow("Default", self._parameter_default)
        form.addRow("Options", self._parameter_options)
        form.addRow("Description", self._parameter_description)
        form_col.addLayout(form)
        buttons = QHBoxLayout()
        buttons.addWidget(self._parameter_add)
        buttons.addWidget(self._parameter_apply)
        buttons.addWidget(self._parameter_delete)
        form_col.addLayout(buttons)
        form_col.addStretch(1)
        layout.addLayout(form_col, 1)
        self._tabs.addTab(page, "Parameters")

    def _build_preset_tab(self) -> None:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.addWidget(self._preset_list, 1)
        form_col = QVBoxLayout()
        form = QFormLayout()
        form.addRow("Name", self._preset_name)
        form_col.addLayout(form)
        form_col.addWidget(self._preset_form_host)
        buttons = QHBoxLayout()
        buttons.addWidget(self._preset_add)
        buttons.addWidget(self._preset_apply)
        buttons.addWidget(self._preset_delete)
        form_col.addLayout(buttons)
        form_col.addStretch(1)
        layout.addLayout(form_col, 1)
        self._tabs.addTab(page, "Presets")

    def _connect_signals(self) -> None:
        self._parameter_list.currentRowChanged.connect(self._load_parameter)
        self._preset_list.currentRowChanged.connect(self._load_preset)
        self._parameter_add.clicked.connect(self._add_parameter)
        self._parameter_apply.clicked.connect(self._apply_parameter)
        self._parameter_delete.clicked.connect(self._delete_parameter)
        self._preset_add.clicked.connect(self._add_preset)
        self._preset_apply.clicked.connect(self._apply_preset)
        self._preset_delete.clicked.connect(self._delete_preset)
        self._close_button.clicked.connect(self.accept)

    def _refresh_parameters(self) -> None:
        self._parameter_list.blockSignals(True)
        self._parameter_list.clear()
        for parameter in self._script.parameters:
            self._parameter_list.addItem(f"{parameter.name} ({parameter.id})")
        self._parameter_list.blockSignals(False)
        if self._script.parameters:
            self._parameter_list.setCurrentRow(0)
        else:
            self._load_parameter(-1)
        self._rebuild_preset_form()

    def _refresh_presets(self) -> None:
        self._preset_list.blockSignals(True)
        self._preset_list.clear()
        for preset in self._script.parameter_presets:
            self._preset_list.addItem(preset.name)
        self._preset_list.blockSignals(False)
        if self._script.parameter_presets:
            self._preset_list.setCurrentRow(0)
        else:
            self._load_preset(-1)

    def _load_parameter(self, row: int) -> None:
        if row < 0 or row >= len(self._script.parameters):
            self._parameter_id.clear()
            self._parameter_name.clear()
            self._parameter_type.setCurrentText(PARAM_BOOL)
            self._parameter_default.clear()
            self._parameter_options.clear()
            self._parameter_description.clear()
            return
        parameter = self._script.parameters[row]
        self._parameter_id.setText(parameter.id)
        self._parameter_name.setText(parameter.name)
        self._parameter_type.setCurrentText(parameter.type)
        self._parameter_default.setText(str(parameter.default))
        self._parameter_options.setText(",".join(parameter.options))
        self._parameter_description.setText(parameter.description)

    def _load_preset(self, row: int) -> None:
        self._rebuild_preset_form()
        if row < 0 or row >= len(self._script.parameter_presets):
            self._preset_name.clear()
            return
        preset = self._script.parameter_presets[row]
        self._preset_name.setText(preset.name)
        for parameter in self._script.parameters:
            if parameter.id not in self._current_preset_editors:
                continue
            value = preset.values.get(parameter.id, parameter.default)
            editor = self._current_preset_editors[parameter.id]
            if parameter.type == PARAM_BOOL and isinstance(editor, QCheckBox):
                editor.setChecked(bool(value))
            elif parameter.type == PARAM_NUMBER and isinstance(editor, QDoubleSpinBox):
                editor.setValue(float(value or 0))
            elif isinstance(editor, QLineEdit):
                editor.setText(str(value or ""))

    def _rebuild_preset_form(self) -> None:
        while self._preset_form_layout.rowCount():
            self._preset_form_layout.removeRow(0)
        self._current_preset_editors = {}
        for parameter in self._script.parameters:
            if parameter.type == PARAM_BOOL:
                editor = QCheckBox()
                editor.setChecked(bool(parameter.default))
            elif parameter.type == PARAM_NUMBER:
                editor = QDoubleSpinBox()
                editor.setRange(-1_000_000, 1_000_000)
                editor.setDecimals(2)
                editor.setValue(float(parameter.default or 0))
            else:
                editor = QLineEdit(str(parameter.default or ""))
            self._current_preset_editors[parameter.id] = editor
            self._preset_form_layout.addRow(parameter.name, editor)

    def _add_parameter(self) -> None:
        index = len(self._script.parameters) + 1
        parameter = RuntimeParameter(
            id=f"param_{index}",
            name=f"Parameter {index}",
            type=PARAM_BOOL,
            default=False,
        )
        self._script.parameters.append(parameter)
        self._refresh_parameters()
        self._parameter_list.setCurrentRow(len(self._script.parameters) - 1)

    def _apply_parameter(self) -> None:
        row = self._parameter_list.currentRow()
        if row < 0 or row >= len(self._script.parameters):
            return
        parameter = self._script.parameters[row]
        parameter.id = self._parameter_id.text().strip() or parameter.id
        parameter.name = self._parameter_name.text().strip() or parameter.name
        parameter.type = self._parameter_type.currentText()
        parameter.default = self._parse_parameter_default(
            parameter.type,
            self._parameter_default.text(),
        )
        parameter.options = [
            item.strip() for item in self._parameter_options.text().split(",") if item.strip()
        ]
        parameter.description = self._parameter_description.text().strip()
        self._refresh_parameters()
        self._refresh_presets()

    def _delete_parameter(self) -> None:
        row = self._parameter_list.currentRow()
        if row < 0 or row >= len(self._script.parameters):
            return
        parameter_id = self._script.parameters[row].id
        del self._script.parameters[row]
        for preset in self._script.parameter_presets:
            preset.values.pop(parameter_id, None)
        self._refresh_parameters()
        self._refresh_presets()

    def _add_preset(self) -> None:
        index = len(self._script.parameter_presets) + 1
        values = {parameter.id: parameter.default for parameter in self._script.parameters}
        preset = RuntimeParameterPreset(
            id=f"preset_{index}",
            name=f"Preset {index}",
            values=values,
        )
        self._script.parameter_presets.append(preset)
        self._refresh_presets()
        self._preset_list.setCurrentRow(len(self._script.parameter_presets) - 1)

    def _apply_preset(self) -> None:
        row = self._preset_list.currentRow()
        if row < 0 or row >= len(self._script.parameter_presets):
            return
        preset = self._script.parameter_presets[row]
        preset.name = self._preset_name.text().strip() or preset.name
        values: dict[str, Any] = {}
        for parameter in self._script.parameters:
            editor = self._current_preset_editors.get(parameter.id)
            if parameter.type == PARAM_BOOL and isinstance(editor, QCheckBox):
                values[parameter.id] = editor.isChecked()
            elif parameter.type == PARAM_NUMBER and isinstance(editor, QDoubleSpinBox):
                values[parameter.id] = editor.value()
            elif isinstance(editor, QLineEdit):
                values[parameter.id] = editor.text()
        preset.values = values
        self._refresh_presets()

    def _delete_preset(self) -> None:
        row = self._preset_list.currentRow()
        if row < 0 or row >= len(self._script.parameter_presets):
            return
        del self._script.parameter_presets[row]
        self._refresh_presets()

    def _parse_parameter_default(self, parameter_type: str, value: str) -> Any:
        if parameter_type == PARAM_BOOL:
            return value.strip().lower() in {"1", "true", "yes", "on"}
        if parameter_type == PARAM_NUMBER:
            try:
                return float(value) if "." in value else int(value)
            except ValueError:
                return 0
        return value


def _comma_items(value: str) -> list[str]:
    return [item.strip() for item in value.replace("\n", ",").split(",") if item.strip()]


class _SubflowManagerDialog(QDialog):
    def __init__(self, script: VisualScript, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Subflows")
        self.resize(560, 420)
        self._script = script
        self._list = QListWidget()
        self._name = QLineEdit()
        self._inputs = QLineEdit()
        self._outputs = QLineEdit()
        self._add = QPushButton("Add")
        self._apply = QPushButton("Apply")
        self._delete = QPushButton("Delete")
        self._close = QPushButton("Close")

        layout = QHBoxLayout(self)
        layout.addWidget(self._list, 1)
        right = QVBoxLayout()
        form = QFormLayout()
        form.addRow("Name", self._name)
        form.addRow("Inputs", self._inputs)
        form.addRow("Outputs", self._outputs)
        right.addLayout(form)
        buttons = QHBoxLayout()
        buttons.addWidget(self._add)
        buttons.addWidget(self._apply)
        buttons.addWidget(self._delete)
        right.addLayout(buttons)
        right.addStretch(1)
        right.addWidget(self._close)
        layout.addLayout(right, 1)

        self._list.currentRowChanged.connect(self._load_row)
        self._add.clicked.connect(self._add_subflow)
        self._apply.clicked.connect(self._apply_subflow)
        self._delete.clicked.connect(self._delete_subflow)
        self._close.clicked.connect(self.accept)
        self._refresh()

    def _refresh(self) -> None:
        self._list.blockSignals(True)
        self._list.clear()
        for subflow in self._script.subflows:
            self._list.addItem(subflow.name)
        self._list.blockSignals(False)
        if self._script.subflows:
            self._list.setCurrentRow(0)
        else:
            self._name.clear()
            self._inputs.clear()
            self._outputs.clear()

    def _load_row(self, row: int) -> None:
        if row < 0 or row >= len(self._script.subflows):
            self._name.clear()
            self._inputs.clear()
            self._outputs.clear()
            return
        subflow = self._script.subflows[row]
        self._name.setText(subflow.name)
        self._inputs.setText(", ".join(subflow.inputs))
        self._outputs.setText(", ".join(subflow.outputs))

    def _add_subflow(self) -> None:
        index = len(self._script.subflows) + 1
        self._script.subflows.append(
            WorkflowSubflow(
                id=f"subflow_{index}",
                name=f"Subflow {index}",
                workflow={
                    "entry": "start_subflow",
                    "nodes": [
                        {
                            "id": "start_subflow",
                            "node_kind": NODE_START,
                            "name": "Start",
                            "x": 0,
                            "y": 0,
                        },
                        {
                            "id": "end_subflow",
                            "node_kind": NODE_END,
                            "name": "End",
                            "x": 260,
                            "y": 0,
                        },
                    ],
                    "edges": [
                        {
                            "source": "start_subflow",
                            "target": "end_subflow",
                            "kind": "next",
                        }
                    ],
                },
            )
        )
        self._refresh()
        self._list.setCurrentRow(len(self._script.subflows) - 1)

    def _apply_subflow(self) -> None:
        row = self._list.currentRow()
        if row < 0 or row >= len(self._script.subflows):
            return
        self._script.subflows[row].name = (
            self._name.text().strip() or self._script.subflows[row].name
        )
        self._script.subflows[row].inputs = _comma_items(self._inputs.text())
        self._script.subflows[row].outputs = _comma_items(self._outputs.text())
        self._refresh()

    def _delete_subflow(self) -> None:
        row = self._list.currentRow()
        if row < 0 or row >= len(self._script.subflows):
            return
        del self._script.subflows[row]
        self._refresh()


class WorkflowEditorWindow(QWidget):
    def __init__(
        self,
        script: VisualScript,
        project_dir: Path,
        on_saved: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("toolPanel")
        self.setWindowTitle("流程图编辑")
        self.resize(1280, 780)
        self._script = script
        self._project_dir = project_dir
        self._on_saved = on_saved
        self._panning = False
        self._last_pan_pos = None
        self._active_workflow_target = "main"
        self._selected_graph_node = None
        self._debug_stop = threading.Event()
        self._debug_thread: _WorkflowDebugThread | None = None
        self._graph_nodes_by_workflow: dict[str, dict[str, BaseNode]] = {}
        self._node_debug_colors: dict[int, tuple[tuple[int, int, int], Any]] = {}

        self._step_selector = QComboBox()
        self._step_detail = QPlainTextEdit()
        self._anchor_selector = QComboBox()
        self._anchor_preview = _ImagePreviewWidget("未选择图片资源", "图片资源预览")
        self._anchor_detail = QPlainTextEdit()
        self._workflow_target_selector = QComboBox()
        self._debug_status = QLabel("调试未运行")

        self._workflow_graph = NodeGraph()
        for node_class in (
            _WorkflowActionNode,
            _WorkflowConditionNode,
            _WorkflowSwitchNode,
            _WorkflowStartNode,
            _WorkflowEndNode,
            _WorkflowWaitNode,
            _WorkflowImageConditionNode,
            _WorkflowLoopNode,
            _WorkflowMergeNode,
            _WorkflowSubflowNode,
            _WorkflowSetVariableNode,
        ):
            self._workflow_graph.register_node(node_class)
        self._workflow_graph_widget = self._workflow_graph.widget
        self._workflow_graph.viewer().viewport().installEventFilter(self)

        self._generate_button = QPushButton("重新生成")
        self._save_button = QPushButton("保存流程")
        self._apply_timeout_edges_button = QPushButton("应用超时连线")
        self._delete_selection_button = QPushButton("删除选中")
        self._parameters_button = QPushButton("参数")
        self._subflows_button = QPushButton("子流程")
        self._validate_button = QPushButton("校验")
        self._debug_run_button = QPushButton("调试运行")
        self._debug_stop_button = QPushButton("停止调试")
        self._node_name = QLineEdit()
        self._node_action_selector = QComboBox()
        self._node_anchor_selector = QComboBox()
        self._node_source_type = QComboBox()
        self._node_source_type.addItems(["parameter", "variable", "literal"])
        self._node_source_name = QComboBox()
        self._node_source_name.setEditable(True)
        self._node_operator = QComboBox()
        self._node_operator.addItems(
            [
                "truthy",
                "falsy",
                "equals",
                "not_equals",
                "contains",
                "not_contains",
                "greater_than",
                "less_than",
                "greater_or_equal",
                "less_or_equal",
            ]
        )
        self._node_value = QLineEdit()
        self._node_case_1_value = QLineEdit()
        self._node_case_2_value = QLineEdit()
        self._node_case_3_value = QLineEdit()
        self._node_wait_ms = QSpinBox()
        self._node_wait_ms.setRange(0, 600_000)
        self._node_timeout_ms = QSpinBox()
        self._node_timeout_ms.setRange(0, 600_000)
        self._node_retry_ms = QSpinBox()
        self._node_retry_ms.setRange(0, 60_000)
        self._node_subflow_selector = QComboBox()
        self._node_input_mapping = QLineEdit()
        self._node_output_mapping = QLineEdit()
        self._node_variable_name = QLineEdit()
        self._apply_node_button = QPushButton("应用节点")
        self._copy_button = QPushButton("复制")
        self._paste_button = QPushButton("粘贴")
        self._auto_layout_button = QPushButton("自动排版")
        self._subflow_from_selection_button = QPushButton("生成子流程")
        self._copied_nodes: list[dict[str, Any]] = []

        self._build_layout()
        self._connect_signals()
        self._refresh_resources()
        self._refresh_workflow_targets()
        if not self._script.workflow.get("nodes"):
            self._script.workflow = build_linear_workflow(self._script)
        self._render_workflow()
        self._debug_stop_button.setEnabled(False)
        self._debug_status.setMinimumWidth(120)
        QShortcut(QKeySequence("Delete"), self, activated=self._delete_graph_selection)
        QShortcut(QKeySequence("Ctrl+C"), self, activated=self._copy_selected_nodes)
        QShortcut(QKeySequence("Ctrl+V"), self, activated=self._paste_nodes)

    def _build_layout(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        title_row = QHBoxLayout()
        title = QLabel("流程图")
        title.setObjectName("panelTitle")
        title_row.addWidget(title)
        title_row.addWidget(QLabel("当前流程"))
        title_row.addWidget(self._workflow_target_selector)
        title_row.addStretch(1)
        title_row.addWidget(self._debug_status)
        title_row.addWidget(self._debug_run_button)
        title_row.addWidget(self._debug_stop_button)
        title_row.addWidget(self._parameters_button)
        title_row.addWidget(self._subflows_button)
        title_row.addWidget(self._subflow_from_selection_button)
        title_row.addWidget(self._copy_button)
        title_row.addWidget(self._paste_button)
        title_row.addWidget(self._auto_layout_button)
        title_row.addWidget(self._validate_button)
        title_row.addWidget(self._generate_button)
        title_row.addWidget(self._save_button)
        title_row.addWidget(self._apply_timeout_edges_button)
        title_row.addWidget(self._delete_selection_button)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._resource_panel())
        splitter.addWidget(self._workflow_graph_widget)
        splitter.addWidget(self._toolbox_panel())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([260, 840, 300])

        layout.addLayout(title_row)
        layout.addWidget(splitter, 1)

    def _resource_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self._step_detail.setReadOnly(True)
        self._step_detail.setMaximumHeight(140)
        self._anchor_detail.setReadOnly(True)
        self._anchor_detail.setMaximumHeight(120)
        self._anchor_preview.setMinimumSize(160, 120)

        layout.addWidget(QLabel("步骤"))
        layout.addWidget(self._step_selector)
        layout.addWidget(self._step_detail)
        layout.addWidget(QLabel("图片资源"))
        layout.addWidget(self._anchor_selector)
        layout.addWidget(self._anchor_preview)
        layout.addWidget(self._anchor_detail)
        layout.addStretch(1)
        return panel

    def _toolbox_panel(self) -> QWidget:
        panel = QWidget()
        outer_layout = QVBoxLayout(panel)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(QLabel("节点工具箱"))
        tools = [
            ("开始", "start"),
            ("结束", "end"),
            ("动作步骤", "action"),
            ("图片判断", "image_condition"),
            ("条件分支", "condition"),
            ("多路分支", "switch"),
            ("等待", "wait"),
            ("循环", "loop"),
            ("合流", "merge"),
            ("子流程", "subflow"),
            ("设变量", "set_variable"),
        ]
        tool_grid = QGridLayout()
        tool_grid.setContentsMargins(0, 0, 0, 0)
        tool_grid.setHorizontalSpacing(6)
        tool_grid.setVerticalSpacing(6)
        for index, (label, node_kind) in enumerate(tools):
            button = QPushButton(label)
            button.setMinimumHeight(14)
            button.clicked.connect(lambda _checked=False, kind=node_kind: self._add_tool_node(kind))
            tool_grid.addWidget(button, index // 2, index % 2)
        layout.addLayout(tool_grid)
        layout.addSpacing(12)
        layout.addWidget(QLabel("节点属性"))
        properties_form = QFormLayout()
        properties_form.addRow("名称", self._node_name)
        properties_form.addRow("动作", self._node_action_selector)
        properties_form.addRow("锚点", self._node_anchor_selector)
        properties_form.addRow("来源", self._node_source_type)
        properties_form.addRow("来源名", self._node_source_name)
        properties_form.addRow("操作符", self._node_operator)
        properties_form.addRow("值", self._node_value)
        properties_form.addRow("分支1值", self._node_case_1_value)
        properties_form.addRow("分支2值", self._node_case_2_value)
        properties_form.addRow("分支3值", self._node_case_3_value)
        properties_form.addRow("等待", self._node_wait_ms)
        properties_form.addRow("超时", self._node_timeout_ms)
        properties_form.addRow("重试", self._node_retry_ms)
        properties_form.addRow("子流程", self._node_subflow_selector)
        properties_form.addRow("输入映射", self._node_input_mapping)
        properties_form.addRow("输出映射", self._node_output_mapping)
        properties_form.addRow("变量名", self._node_variable_name)
        layout.addLayout(properties_form)
        layout.addWidget(self._apply_node_button)
        layout.addStretch(1)
        scroll.setWidget(inner)
        outer_layout.addWidget(scroll)
        return panel

    def _connect_signals(self) -> None:
        self._generate_button.clicked.connect(self._regenerate_workflow)
        self._save_button.clicked.connect(self._save_workflow)
        self._apply_timeout_edges_button.clicked.connect(self._apply_timeout_edges)
        self._delete_selection_button.clicked.connect(self._delete_graph_selection)
        self._parameters_button.clicked.connect(self._open_parameter_manager)
        self._subflows_button.clicked.connect(self._open_subflow_manager)
        self._validate_button.clicked.connect(self._validate_workflow)
        self._debug_run_button.clicked.connect(self._start_debug_run)
        self._debug_stop_button.clicked.connect(self._stop_debug_run)
        self._copy_button.clicked.connect(self._copy_selected_nodes)
        self._paste_button.clicked.connect(self._paste_nodes)
        self._auto_layout_button.clicked.connect(self._auto_layout_workflow)
        self._subflow_from_selection_button.clicked.connect(self._create_subflow_from_selection)
        self._workflow_target_selector.currentIndexChanged.connect(self._change_workflow_target)
        self._step_selector.currentIndexChanged.connect(self._refresh_step_detail)
        self._anchor_selector.currentIndexChanged.connect(self._refresh_anchor_detail)
        self._apply_node_button.clicked.connect(self._apply_selected_node_properties)
        self._workflow_graph.node_selected.connect(self._on_node_selected)
        self._workflow_graph.node_selection_changed.connect(self._on_node_selection_changed)

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 - Qt override name.
        viewport = self._workflow_graph.viewer().viewport()
        if watched is viewport:
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    self._panning = True
                    self._last_pan_pos = event.position()
                    event.accept()
                    return True
            if event.type() == QEvent.Type.MouseMove and self._panning:
                current_pos = event.position()
                delta = current_pos - self._last_pan_pos
                self._last_pan_pos = current_pos
                viewer = self._workflow_graph.viewer()
                viewer._set_viewer_pan(-delta.x(), -delta.y())
                event.accept()
                return True
            if event.type() == QEvent.Type.MouseButtonRelease and self._panning:
                self._panning = False
                self._last_pan_pos = None
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def _refresh_workflow_targets(self) -> None:
        self._workflow_target_selector.blockSignals(True)
        current = self._workflow_target_selector.currentData() or "main"
        self._workflow_target_selector.clear()
        self._workflow_target_selector.addItem("主流程", "main")
        for subflow in self._script.subflows:
            self._workflow_target_selector.addItem(subflow.name, subflow.id)
        index = self._workflow_target_selector.findData(current)
        self._workflow_target_selector.setCurrentIndex(max(0, index))
        self._workflow_target_selector.blockSignals(False)
        self._sync_node_editor_choices()

    def _current_workflow_data(self) -> dict[str, Any]:
        target_id = self._workflow_target_selector.currentData() or "main"
        if target_id == "main":
            return self._script.workflow
        subflow = next((item for item in self._script.subflows if item.id == target_id), None)
        return subflow.workflow if subflow is not None else {"entry": "", "nodes": [], "edges": []}

    def _set_current_workflow_data(self, workflow: dict[str, Any]) -> None:
        target_id = self._workflow_target_selector.currentData() or "main"
        if target_id == "main":
            self._script.workflow = workflow
            return
        subflow = next((item for item in self._script.subflows if item.id == target_id), None)
        if subflow is not None:
            subflow.workflow = workflow

    def _persist_current_workflow(self) -> None:
        self._set_current_workflow_data(self._workflow_from_graph())

    def _sync_node_editor_choices(self) -> None:
        self._node_action_selector.clear()
        for index, action in enumerate(self._script.actions):
            self._node_action_selector.addItem(
                action_label(action, self._script.anchors, index),
                index,
            )
        self._node_anchor_selector.clear()
        for anchor in self._script.anchors:
            self._node_anchor_selector.addItem(anchor.name or anchor.id, anchor.id)
        self._node_subflow_selector.clear()
        for subflow in self._script.subflows:
            self._node_subflow_selector.addItem(subflow.name, subflow.id)
        self._node_source_name.clear()
        for parameter in self._script.parameters:
            self._node_source_name.addItem(parameter.id)
        for variable_name in self._script.variables:
            if self._node_source_name.findText(variable_name) < 0:
                self._node_source_name.addItem(variable_name)

    def _refresh_resources(self) -> None:
        self._step_selector.blockSignals(True)
        self._step_selector.clear()
        for index, action in enumerate(self._script.actions):
            self._step_selector.addItem(action_label(action, self._script.anchors, index), index)
        self._step_selector.blockSignals(False)
        self._anchor_selector.blockSignals(True)
        self._anchor_selector.clear()
        for anchor in self._script.anchors:
            self._anchor_selector.addItem(anchor.name or anchor.id, anchor.id)
        self._anchor_selector.blockSignals(False)
        self._refresh_step_detail()
        self._refresh_anchor_detail()
        self._sync_node_editor_choices()

    def _refresh_step_detail(self) -> None:
        index = self._step_selector.currentData()
        if index is None or index < 0 or index >= len(self._script.actions):
            self._step_detail.setPlainText("没有可用步骤")
            return
        action = self._script.actions[index]
        lines = [
            f"步骤: {index + 1}",
            f"类型: {action.type}",
            f"锚点: {action.anchor_id or ''}",
            f"按键: {action.key or '+'.join(action.keys)}",
            f"延迟: {action.delay_ms} ms",
            f"超时: {action.timeout_ms} ms",
            f"超时策略: {action.timeout_policy}",
        ]
        if action.timeout_target_index is not None:
            lines.append(f"目标步骤: {action.timeout_target_index + 1}")
        self._step_detail.setPlainText("\n".join(lines))

    def _refresh_anchor_detail(self) -> None:
        anchor_id = self._anchor_selector.currentData()
        anchor = next((item for item in self._script.anchors if item.id == anchor_id), None)
        if anchor is None:
            self._anchor_preview.set_preview_text("没有图片资源")
            self._anchor_detail.setPlainText("")
            return
        path = resolve_anchor_image_path(anchor, self._project_dir)
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            self._anchor_preview.set_preview_text("图片不可用")
        else:
            self._anchor_preview.set_preview_pixmap(pixmap)
        self._anchor_detail.setPlainText(
            "\n".join(
                [
                    f"名称: {anchor.name}",
                    f"路径: {anchor.image_path}",
                    f"识别: {anchor.match_method}",
                    f"阈值: {anchor.threshold:.2f}",
                    f"父锚点: {anchor.parent_anchor_id or ''}",
                    f"窗口: {anchor.window_process or ''} {anchor.window_title or ''}".strip(),
                ]
            )
        )

    def _regenerate_workflow(self) -> None:
        target_id = self._workflow_target_selector.currentData() or "main"
        if target_id == "main":
            self._script.workflow = build_linear_workflow(self._script)
        else:
            self._set_current_workflow_data(
                {
                    "entry": "start_subflow",
                    "nodes": [
                        {
                            "id": "start_subflow",
                            "node_kind": NODE_START,
                            "name": "Start",
                            "x": 0,
                            "y": 0,
                        },
                        {
                            "id": "end_subflow",
                            "node_kind": NODE_END,
                            "name": "End",
                            "x": 260,
                            "y": 0,
                        },
                    ],
                    "edges": [
                        {
                            "source": "start_subflow",
                            "target": "end_subflow",
                            "kind": "next",
                        }
                    ],
                }
            )
        self._render_workflow()

    def _add_tool_node(self, node_kind: str) -> None:
        type_name, label = WORKFLOW_NODE_TYPES[node_kind]
        name = label
        properties: dict[str, object] = {"node_kind": node_kind}
        if node_kind == "action":
            action_index = self._step_selector.currentData()
            if action_index is None:
                return
            properties["action_index"] = int(action_index)
            name = action_label(
                self._script.actions[action_index],
                self._script.anchors,
                action_index,
            )
        elif node_kind == "image_condition":
            anchor_id = self._anchor_selector.currentData() or ""
            properties["anchor_id"] = str(anchor_id)
            anchor_name = (
                anchor_display_name(str(anchor_id), self._script.anchors)
                if anchor_id
                else "图片判断"
            )
            name = f"图片判断: {anchor_name}"
        elif node_kind == "switch":
            properties["source_type"] = "parameter"
            properties["source_name"] = (
                self._script.parameters[0].id if self._script.parameters else ""
            )
            name = "多路分支"
        if node_kind == "subflow":
            subflow_id = self._script.subflows[0].id if self._script.subflows else ""
            properties["subflow_id"] = subflow_id
            properties["input_mapping"] = ""
            properties["output_mapping"] = ""
            if subflow_id:
                name = f"Subflow: {self._script.subflows[0].name}"
        elif node_kind == "set_variable":
            properties["variable_name"] = "variable_name"
            properties["value"] = ""
        node = self._workflow_graph.create_node(
            type_name,
            name=name,
            pos=(160, 120),
        )
        for key, value in properties.items():
            if node.has_property(key):
                node.set_property(key, value)

    def _render_workflow(self) -> None:
        self._clear_debug_highlights()
        self._workflow_graph.clear_session()
        workflow_id = self._workflow_target_selector.currentData() or "main"
        workflow = self._current_workflow_data() or build_linear_workflow(self._script)
        created_nodes = {}
        for index, node_data in enumerate(workflow.get("nodes", [])):
            node_kind = str(node_data.get("node_kind") or "action")
            if "action_index" in node_data:
                node_kind = "action"
            type_name, fallback_name = WORKFLOW_NODE_TYPES.get(
                node_kind,
                WORKFLOW_NODE_TYPES["condition"],
            )
            if node_kind == "action":
                action_index = int(node_data.get("action_index", 0))
                if action_index < 0 or action_index >= len(self._script.actions):
                    continue
                node_id = str(node_data.get("id") or action_node_id(action_index))
                name = str(
                    node_data.get("name")
                    or action_label(
                        self._script.actions[action_index],
                        self._script.anchors,
                        action_index,
                    )
                )
            else:
                action_index = None
                node_id = str(node_data.get("id") or f"{node_kind}_{index + 1}")
                name = str(node_data.get("name") or fallback_name)
            node = self._workflow_graph.create_node(
                type_name,
                name=name,
                pos=(
                    float(node_data.get("x", index * 220)),
                    float(node_data.get("y", 0)),
                ),
            )
            if action_index is not None and node.has_property("action_index"):
                node.set_property("action_index", action_index)
            if node.has_property("node_kind"):
                node.set_property("node_kind", node_kind)
            for property_name in WORKFLOW_NODE_PROPERTIES:
                if node.has_property(property_name) and property_name in node_data:
                    value = node_data.get(property_name)
                    if property_name == "action_indices" and isinstance(value, list):
                        value = ",".join(str(item) for item in value)
                    node.set_property(property_name, value)
            created_nodes[node_id] = node
        for edge in workflow.get("edges", []):
            source = created_nodes.get(edge.get("source"))
            target = created_nodes.get(edge.get("target"))
            if source is None or target is None:
                continue
            output_name = edge.get("kind") or EDGE_SUCCESS
            output = source.outputs().get(output_name)
            input_port = target.inputs().get("in") or next(iter(target.inputs().values()), None)
            if output is not None and input_port is not None:
                output.connect_to(input_port)
        self._graph_nodes_by_workflow[workflow_id] = created_nodes
        self._selected_graph_node = None
        self._load_selected_node(None)

    def _workflow_from_graph(self) -> dict:
        entry_id = ""
        node_id_by_graph_id = {}
        nodes = []
        used_node_ids = set()
        for node in self._workflow_graph.all_nodes():
            if node.has_property("action_index"):
                action_index = int(node.get_property("action_index"))
                base_node_id = action_node_id(action_index)
                node_id = (
                    base_node_id
                    if base_node_id not in used_node_ids
                    else f"{base_node_id}_{node.id}"
                )
                node_payload = {
                    "id": node_id,
                    "action_index": action_index,
                    "name": node.name(),
                    "x": node.x_pos(),
                    "y": node.y_pos(),
                }
            elif node.has_property("node_kind"):
                node_kind = str(node.get_property("node_kind"))
                node_id = f"{node_kind}_{node.id}"
                node_payload = {
                    "id": node_id,
                    "node_kind": node_kind,
                    "name": node.name(),
                    "x": node.x_pos(),
                    "y": node.y_pos(),
                }
                if node.has_property("anchor_id"):
                    node_payload["anchor_id"] = node.get_property("anchor_id")
            else:
                continue
            if (
                not entry_id
                and node.has_property("node_kind")
                and node.get_property("node_kind") == "start"
            ):
                entry_id = node_id
            for property_name in WORKFLOW_NODE_PROPERTIES:
                if node.has_property(property_name):
                    node_payload[property_name] = node.get_property(property_name)
            used_node_ids.add(node_id)
            node_id_by_graph_id[node.id] = node_id
            nodes.append(node_payload)
        edges = []
        for node in self._workflow_graph.all_nodes():
            source_id = node_id_by_graph_id.get(node.id)
            if source_id is None:
                continue
            for kind, output in node.outputs().items():
                for connected_port in output.connected_ports():
                    target_node = connected_port.node()
                    target_id = node_id_by_graph_id.get(target_node.id)
                    if target_id is None:
                        continue
                    edges.append({"source": source_id, "target": target_id, "kind": kind})
        return {"entry": entry_id, "nodes": nodes, "edges": edges}

    def _save_workflow(self) -> None:
        self._persist_current_workflow()
        issues = validate_visual_script(self._script)
        if issues:
            QMessageBox.warning(self, "流程校验失败", "\n".join(issues[:20]))
            return
        if self._on_saved is not None:
            self._on_saved()

    def _apply_timeout_edges(self) -> None:
        workflow = self._workflow_from_graph()
        action_indexes = {
            node["id"]: int(node["action_index"])
            for node in workflow.get("nodes", [])
            if "id" in node and "action_index" in node
        }
        for action in self._script.actions:
            action.timeout_policy = TIMEOUT_NEXT
            action.timeout_target_index = None
        for edge in workflow.get("edges", []):
            if edge.get("kind") != EDGE_TIMEOUT:
                continue
            source_index = action_indexes.get(edge.get("source"))
            target_index = action_indexes.get(edge.get("target"))
            if source_index is None or target_index is None:
                continue
            if 0 <= source_index < len(self._script.actions):
                self._script.actions[source_index].timeout_policy = TIMEOUT_RETRY_STEP
                self._script.actions[source_index].timeout_target_index = target_index
        self._set_current_workflow_data(workflow)
        if self._on_saved is not None:
            self._on_saved()

    def _delete_graph_selection(self) -> None:
        for port_a, port_b in self._workflow_graph.selected_pipes():
            port_a.disconnect_from(port_b)
        selected_nodes = self._workflow_graph.selected_nodes()
        if selected_nodes:
            self._workflow_graph.delete_nodes(selected_nodes)
        self._selected_graph_node = None
        self._load_selected_node(None)

    def _node_payload_from_graph_node(self, node: BaseNode) -> dict[str, Any]:
        if node.has_property("action_index"):
            payload: dict[str, Any] = {
                "node_kind": "action",
                "name": node.name(),
                "action_index": int(node.get_property("action_index")),
                "x": node.x_pos(),
                "y": node.y_pos(),
            }
        else:
            node_kind = str(node.get_property("node_kind") or "condition")
            payload = {
                "node_kind": node_kind,
                "name": node.name(),
                "x": node.x_pos(),
                "y": node.y_pos(),
            }
        for property_name in WORKFLOW_NODE_PROPERTIES:
            if node.has_property(property_name):
                payload[property_name] = node.get_property(property_name)
        return payload

    def _create_graph_node_from_payload(
        self,
        payload: dict[str, Any],
        *,
        offset: tuple[int, int] = (0, 0),
    ) -> BaseNode | None:
        node_kind = str(payload.get("node_kind") or "action")
        type_name, fallback_name = WORKFLOW_NODE_TYPES.get(node_kind, WORKFLOW_NODE_TYPES["action"])
        name = str(payload.get("name") or fallback_name)
        x_pos = float(payload.get("x", 160)) + offset[0]
        y_pos = float(payload.get("y", 120)) + offset[1]
        node = self._workflow_graph.create_node(type_name, name=name, pos=(x_pos, y_pos))
        if node.has_property("node_kind"):
            node.set_property("node_kind", node_kind)
        if node.has_property("action_index") and "action_index" in payload:
            node.set_property("action_index", int(payload.get("action_index") or 0))
        for property_name in WORKFLOW_NODE_PROPERTIES:
            if node.has_property(property_name) and property_name in payload:
                node.set_property(property_name, payload.get(property_name))
        return node

    def _copy_selected_nodes(self) -> None:
        selected_nodes = self._workflow_graph.selected_nodes()
        if not selected_nodes:
            return
        self._copied_nodes = [self._node_payload_from_graph_node(node) for node in selected_nodes]

    def _paste_nodes(self) -> None:
        if not self._copied_nodes:
            return
        for payload in self._copied_nodes:
            copied = dict(payload)
            copied["name"] = f"{copied.get('name') or 'Node'} Copy"
            self._create_graph_node_from_payload(copied, offset=(40, 40))

    def _auto_layout_workflow(self) -> None:
        nodes = list(self._workflow_graph.all_nodes())
        nodes.sort(
            key=lambda node: (
                0
                if node.has_property("node_kind") and node.get_property("node_kind") == NODE_START
                else 1,
                node.y_pos(),
                node.x_pos(),
            )
        )
        for index, node in enumerate(nodes):
            x_pos = 40 + (index % 4) * 260
            y_pos = 40 + (index // 4) * 160
            try:
                node.set_pos(x_pos, y_pos)
            except TypeError:
                node.set_pos((x_pos, y_pos))

    def _create_subflow_from_selection(self) -> None:
        selected_actions = [
            node
            for node in self._workflow_graph.selected_nodes()
            if node.has_property("action_index")
        ]
        if not selected_actions:
            current_action = self._step_selector.currentData()
            if current_action is None:
                return
            selected_indexes = [int(current_action)]
        else:
            selected_actions.sort(key=lambda node: (node.y_pos(), node.x_pos()))
            selected_indexes = [int(node.get_property("action_index")) for node in selected_actions]
        subflow_index = len(self._script.subflows) + 1
        subflow_id = f"subflow_{uuid.uuid4().hex[:8]}"
        start_id = f"{subflow_id}_start"
        end_id = f"{subflow_id}_end"
        nodes: list[dict[str, Any]] = [
            {"id": start_id, "node_kind": NODE_START, "name": "Start", "x": 0, "y": 0}
        ]
        edges: list[dict[str, str]] = []
        previous_id = start_id
        for order, action_index in enumerate(selected_indexes, start=1):
            action_id = f"{subflow_id}_action_{order}"
            action = self._script.actions[action_index]
            nodes.append(
                {
                    "id": action_id,
                    "node_kind": NODE_ACTION,
                    "action_index": action_index,
                    "name": action_label(action, self._script.anchors, action_index),
                    "x": order * 240,
                    "y": 0,
                }
            )
            edges.append(
                {
                    "source": previous_id,
                    "target": action_id,
                    "kind": EDGE_NEXT if previous_id == start_id else EDGE_SUCCESS,
                }
            )
            previous_id = action_id
        nodes.append(
            {
                "id": end_id,
                "node_kind": NODE_END,
                "name": "End",
                "x": (len(selected_indexes) + 1) * 240,
                "y": 0,
            }
        )
        edges.append({"source": previous_id, "target": end_id, "kind": EDGE_SUCCESS})
        subflow = WorkflowSubflow(
            id=subflow_id,
            name=f"Subflow {subflow_index}",
            workflow={"entry": start_id, "nodes": nodes, "edges": edges},
        )
        self._script.subflows.append(subflow)
        self._refresh_workflow_targets()
        payload = {
            "node_kind": "subflow",
            "name": f"Subflow: {subflow.name}",
            "subflow_id": subflow.id,
            "input_mapping": "",
            "output_mapping": "",
            "x": 180,
            "y": 160,
        }
        self._create_graph_node_from_payload(payload, offset=(0, 0))
        self._sync_node_editor_choices()

    def _open_parameter_manager(self) -> None:
        dialog = _ParameterManagerDialog(self._script, self)
        dialog.exec()
        self._refresh_resources()
        self._refresh_workflow_targets()
        self._load_selected_node(self._selected_graph_node)

    def _open_subflow_manager(self) -> None:
        dialog = _SubflowManagerDialog(self._script, self)
        dialog.exec()
        self._refresh_workflow_targets()
        if self._workflow_target_selector.findData("main") >= 0:
            current = self._workflow_target_selector.currentData()
            if current != "main" and self._workflow_target_selector.findData(current) < 0:
                self._workflow_target_selector.setCurrentIndex(0)
        self._render_workflow()

    def _validate_workflow(self) -> None:
        self._persist_current_workflow()
        issues = validate_visual_script(self._script)
        if issues:
            QMessageBox.warning(self, "流程校验失败", "\n".join(issues[:20]))
            return
        QMessageBox.information(self, "流程校验", "当前主流程和子流程校验通过。")

    def _change_workflow_target(self) -> None:
        if self._workflow_graph.all_nodes():
            self._persist_current_workflow()
        self._render_workflow()

    def _start_debug_run(self) -> None:
        if self._debug_thread is not None and self._debug_thread.isRunning():
            return
        self._persist_current_workflow()
        issues = validate_visual_script(self._script)
        if issues:
            QMessageBox.warning(self, "流程校验失败", "\n".join(issues[:20]))
            return
        runtime_parameters = {}
        if self._script.parameters:
            dialog = _RuntimeParameterDialog(
                self._script.parameters,
                self._script.parameter_presets,
                self,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            runtime_parameters = dialog.values()
        self._clear_debug_highlights()
        self._debug_stop.clear()
        self._debug_thread = _WorkflowDebugThread(
            self._script,
            self._project_dir,
            self._debug_stop,
            runtime_parameters,
        )
        self._debug_thread.log.connect(self._update_debug_status)
        self._debug_thread.event.connect(self._handle_debug_event)
        self._debug_thread.failed.connect(self._on_debug_failed)
        self._debug_thread.completed.connect(self._on_debug_completed)
        self._debug_thread.finished.connect(self._on_debug_finished)
        self._debug_status.setText("调试运行中")
        self._debug_run_button.setEnabled(False)
        self._debug_stop_button.setEnabled(True)
        self._debug_thread.start()

    def _stop_debug_run(self) -> None:
        self._debug_stop.set()
        self._debug_status.setText("正在停止调试")

    def _handle_debug_event(self, event: dict[str, Any]) -> None:
        if event.get("kind") == "workflow_node":
            self._highlight_workflow_node(event)
            status = event.get("status") or event.get("event") or ""
            node_name = event.get("node_name") or event.get("node_id") or ""
            self._debug_status.setText(
                f"{event.get('workflow_name')}: {node_name} {status}".strip()
            )
            return
        if event.get("kind") == "anchor_match":
            self._show_anchor_markers([event], timeout_ms=1000 if event.get("ok") else 1800)

    def _highlight_workflow_node(self, event: dict[str, Any]) -> None:
        workflow_id = str(event.get("workflow_id") or "")
        node_id = str(event.get("node_id") or "")
        node = self._graph_nodes_by_workflow.get(workflow_id, {}).get(node_id)
        if node is None:
            return
        key = id(node)
        if key not in self._node_debug_colors:
            base_color = tuple(node.color())
            border_color = node.get_property("border_color")
            self._node_debug_colors[key] = (base_color, border_color)
        event_type = event.get("event")
        status = str(event.get("status") or "")
        if event_type == "enter":
            node.set_color(59, 130, 246)
            node.set_property("border_color", (147, 197, 253, 255))
        else:
            if status in {"error", EDGE_TIMEOUT, "timeout", EDGE_FALSE, EDGE_DONE, EDGE_NOT_FOUND}:
                node.set_color(220, 38, 38)
                node.set_property("border_color", (248, 113, 113, 255))
            else:
                node.set_color(22, 163, 74)
                node.set_property("border_color", (74, 222, 128, 255))
        node.set_selected(True)

    def _clear_debug_highlights(self) -> None:
        for nodes in self._graph_nodes_by_workflow.values():
            for node in nodes.values():
                stored = self._node_debug_colors.get(id(node))
                if stored is None:
                    continue
                color, border_color = stored
                node.set_color(*color)
                if border_color is not None:
                    node.set_property("border_color", border_color)
        self._node_debug_colors.clear()

    def _on_debug_failed(self, message: str) -> None:
        self._debug_status.setText("调试失败")
        QMessageBox.warning(self, "调试失败", message)

    def _on_debug_completed(self) -> None:
        self._debug_status.setText("调试完成")

    def _on_debug_finished(self) -> None:
        self._debug_run_button.setEnabled(True)
        self._debug_stop_button.setEnabled(False)
        self._debug_thread = None

    def _update_debug_status(self, message: str) -> None:
        self._debug_status.setText(message[:80])

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override name.
        if self._debug_thread is not None and self._debug_thread.isRunning():
            self._debug_stop.set()
            self._debug_thread.wait(1000)
        super().closeEvent(event)

    def _on_node_selected(self, node: BaseNode) -> None:
        self._selected_graph_node = node
        self._load_selected_node(node)

    def _on_node_selection_changed(
        self,
        selected_nodes: list[BaseNode],
        _deselected: list[BaseNode],
    ) -> None:
        node = selected_nodes[0] if selected_nodes else None
        self._selected_graph_node = node
        self._load_selected_node(node)

    def _load_selected_node(self, node: BaseNode | None) -> None:
        self._sync_node_editor_choices()
        if node is None:
            self._node_name.clear()
            self._node_value.clear()
            self._node_case_1_value.clear()
            self._node_case_2_value.clear()
            self._node_case_3_value.clear()
            self._node_input_mapping.clear()
            self._node_output_mapping.clear()
            self._node_variable_name.clear()
            self._node_wait_ms.setValue(DEFAULT_TIMEOUT_MS)
            self._node_timeout_ms.setValue(DEFAULT_TIMEOUT_MS)
            self._node_retry_ms.setValue(100)
            return
        self._node_name.setText(node.name())
        if node.has_property("action_index"):
            index = self._node_action_selector.findData(int(node.get_property("action_index")))
            self._node_action_selector.setCurrentIndex(max(0, index))
        if node.has_property("anchor_id"):
            index = self._node_anchor_selector.findData(node.get_property("anchor_id"))
            self._node_anchor_selector.setCurrentIndex(max(0, index))
        if node.has_property("source_type"):
            self._node_source_type.setCurrentText(str(node.get_property("source_type")))
        if node.has_property("source_name"):
            text = str(node.get_property("source_name") or "")
            index = self._node_source_name.findText(text)
            if index < 0:
                self._node_source_name.addItem(text)
                index = self._node_source_name.findText(text)
            self._node_source_name.setCurrentIndex(max(0, index))
        if node.has_property("operator"):
            self._node_operator.setCurrentText(str(node.get_property("operator") or "truthy"))
        if node.has_property("value"):
            self._node_value.setText(str(node.get_property("value") or ""))
        if node.has_property("case_1_value"):
            self._node_case_1_value.setText(str(node.get_property("case_1_value") or ""))
        if node.has_property("case_2_value"):
            self._node_case_2_value.setText(str(node.get_property("case_2_value") or ""))
        if node.has_property("case_3_value"):
            self._node_case_3_value.setText(str(node.get_property("case_3_value") or ""))
        if node.has_property("wait_ms"):
            self._node_wait_ms.setValue(int(node.get_property("wait_ms") or 0))
        if node.has_property("timeout_ms"):
            self._node_timeout_ms.setValue(int(node.get_property("timeout_ms") or 0))
        if node.has_property("retry_ms"):
            self._node_retry_ms.setValue(int(node.get_property("retry_ms") or 0))
        if node.has_property("subflow_id"):
            index = self._node_subflow_selector.findData(node.get_property("subflow_id"))
            self._node_subflow_selector.setCurrentIndex(max(0, index))
        if node.has_property("input_mapping"):
            self._node_input_mapping.setText(str(node.get_property("input_mapping") or ""))
        if node.has_property("output_mapping"):
            self._node_output_mapping.setText(str(node.get_property("output_mapping") or ""))
        if node.has_property("variable_name"):
            self._node_variable_name.setText(str(node.get_property("variable_name") or ""))

    def _apply_selected_node_properties(self) -> None:
        node = self._selected_graph_node
        if node is None:
            return
        node.set_name(self._node_name.text().strip() or node.name())
        if node.has_property("action_index"):
            node.set_property("action_index", int(self._node_action_selector.currentData() or 0))
        if node.has_property("anchor_id"):
            node.set_property("anchor_id", str(self._node_anchor_selector.currentData() or ""))
        if node.has_property("source_type"):
            node.set_property("source_type", self._node_source_type.currentText())
        if node.has_property("source_name"):
            node.set_property("source_name", self._node_source_name.currentText())
        if node.has_property("operator"):
            node.set_property("operator", self._node_operator.currentText())
        if node.has_property("value"):
            node.set_property("value", self._node_value.text())
        if node.has_property("case_1_value"):
            node.set_property("case_1_value", self._node_case_1_value.text().strip())
        if node.has_property("case_2_value"):
            node.set_property("case_2_value", self._node_case_2_value.text().strip())
        if node.has_property("case_3_value"):
            node.set_property("case_3_value", self._node_case_3_value.text().strip())
        if node.has_property("wait_ms"):
            node.set_property("wait_ms", self._node_wait_ms.value())
        if node.has_property("timeout_ms"):
            node.set_property("timeout_ms", self._node_timeout_ms.value())
        if node.has_property("retry_ms"):
            node.set_property("retry_ms", self._node_retry_ms.value())
        if node.has_property("subflow_id"):
            node.set_property("subflow_id", str(self._node_subflow_selector.currentData() or ""))
        if node.has_property("input_mapping"):
            node.set_property("input_mapping", self._node_input_mapping.text().strip())
        if node.has_property("output_mapping"):
            node.set_property("output_mapping", self._node_output_mapping.text().strip())
        if node.has_property("variable_name"):
            node.set_property("variable_name", self._node_variable_name.text().strip())


class VisualScriptRecorderPanel(QWidget):
    hotkey_start_requested = Signal()
    hotkey_stop_requested = Signal()
    hotkey_capture_requested = Signal()
    recording_changed = Signal(object)
    recorder_log = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPanel")
        self._settings = QSettings("war3_tool", "War3 Tool")
        self._project_dir = self._configured_project_dir()
        self._script = VisualScript()
        self._current_script_path: Path | None = None
        self._recorder: RecorderSession | None = None
        self._hotkey_listener = None
        self._recording_control = _RecordingControlWindow()
        self._recording_control.stop_requested.connect(self.hotkey_stop_requested.emit)
        self._playback_stop = threading.Event()
        self._playback_thread: _PlaybackThread | None = None
        self._workflow_window: WorkflowEditorWindow | None = None
        self._recognition_overlay = _RecognitionOverlay()

        self._crop_size = QSpinBox()
        self._project_dir_input = QLineEdit()
        self._project_dir_button = QPushButton("选择目录")
        self._start_button = QPushButton("开始录制")
        self._stop_button = QPushButton("停止录制")
        self._workflow_button = QPushButton("流程图")
        self._export_button = QPushButton("导出脚本")
        self._open_button = QPushButton("打开脚本")
        self._log_button = QPushButton("日志")
        self._test_button = QPushButton("测试识别")
        self._play_button = QPushButton("本地回放")
        self._stop_playback_button = QPushButton("停止回放")
        self._coordinate_fallback = QCheckBox("坐标兜底")

        self._anchor_list = QListWidget()
        self._action_table = QTableWidget(0, 5)
        self._preview = _ImagePreviewWidget("未选择锚点", "锚点预览")
        self._name = QLineEdit()
        self._threshold = QDoubleSpinBox()
        self._method = QComboBox()
        self._apply_button = QPushButton("应用修改")
        self._replace_button = QPushButton("替换图片")
        self._crop_button = QPushButton("按尺寸裁剪")
        self._action_delay = QSpinBox()
        self._action_timeout = QSpinBox()
        self._timeout_policy = QComboBox()
        self._timeout_target = QSpinBox()
        self._apply_action_button = QPushButton("更新动作")
        self._delete_action_button = QPushButton("删除动作")
        self._delete_fallback_button = QPushButton("删除兜底坐标")
        self._status = QLabel()
        self._log_window = _LogWindow()
        self._log_lines: list[str] = []
        self._loading_anchor_fields = False

        self._build_layout()
        self._connect_signals()
        self._install_global_hotkeys()
        self._refresh()

    def _build_layout(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        title = QLabel("脚本录制器")
        title.setObjectName("panelTitle")
        description = QLabel("录制点击时自动生成图片锚点，回放时通过图片识别定位目标。")
        description.setObjectName("panelDescription")
        description.setWordWrap(True)

        self._crop_size.setRange(32, 256)
        self._crop_size.setSingleStep(16)
        self._crop_size.setValue(DEFAULT_CROP_SIZE)
        self._coordinate_fallback.setChecked(
            bool(self._script.settings.get("allow_coordinate_fallback", True))
        )
        self._project_dir_input.setText(str(self._project_dir))
        self._project_dir_input.setPlaceholderText(str(self._default_project_dir()))

        project_row = QHBoxLayout()
        project_row.addWidget(QLabel("工作目录"))
        project_row.addWidget(self._project_dir_input, 1)
        project_row.addWidget(self._project_dir_button)

        control_row = QHBoxLayout()
        control_row.addWidget(QLabel("锚点尺寸"))
        control_row.addWidget(self._crop_size)
        control_row.addWidget(self._coordinate_fallback)
        for button in (
            self._start_button,
            self._stop_button,
            self._workflow_button,
            self._test_button,
            self._play_button,
            self._stop_playback_button,
            self._open_button,
            self._export_button,
            self._log_button,
        ):
            control_row.addWidget(button)
        control_row.addStretch(1)

        content_row = QHBoxLayout()
        left_panel = QVBoxLayout()
        right_panel = QVBoxLayout()

        self._action_table.setHorizontalHeaderLabels(["#", "类型", "锚点/按键", "延迟", "超时"])
        self._action_table.setAlternatingRowColors(True)
        self._action_table.setMinimumHeight(260)
        self._action_delay.setRange(0, 600_000)
        self._action_timeout.setRange(100, 600_000)
        self._action_delay.setSuffix(" ms")
        self._action_timeout.setSuffix(" ms")
        self._timeout_policy.addItem("超时后执行下一步", TIMEOUT_NEXT)
        self._timeout_policy.addItem("超时后停止", TIMEOUT_STOP)
        self._timeout_policy.addItem("超时后跳到指定步骤", TIMEOUT_RETRY_STEP)
        self._timeout_target.setRange(1, 1)
        action_form = QFormLayout()
        action_form.addRow("动作延迟", self._action_delay)
        action_form.addRow("识别超时", self._action_timeout)
        action_form.addRow("超时策略", self._timeout_policy)
        action_form.addRow("目标步骤", self._timeout_target)
        action_buttons = QHBoxLayout()
        action_buttons.addWidget(self._apply_action_button)
        action_buttons.addWidget(self._delete_fallback_button)
        action_buttons.addWidget(self._delete_action_button)
        action_buttons.addStretch(1)

        self._threshold.setRange(0.01, 1.0)
        self._threshold.setSingleStep(0.01)
        self._threshold.setDecimals(2)
        self._method.addItems([MATCH_TEMPLATE_ORB, MATCH_TEMPLATE, MATCH_ORB])
        anchor_form = QFormLayout()
        anchor_form.addRow("锚点别名", self._name)
        anchor_form.addRow("阈值", self._threshold)
        anchor_form.addRow("识别方式", self._method)
        anchor_buttons = QHBoxLayout()
        anchor_buttons.addWidget(self._apply_button)
        anchor_buttons.addWidget(self._replace_button)
        anchor_buttons.addWidget(self._crop_button)
        anchor_buttons.addStretch(1)

        left_panel.addWidget(QLabel("锚点"))
        left_panel.addWidget(self._anchor_list, 1)
        left_panel.addWidget(self._preview)
        left_panel.addLayout(anchor_form)
        left_panel.addLayout(anchor_buttons)

        right_panel.addWidget(QLabel("动作"))
        right_panel.addWidget(self._action_table, 2)
        right_panel.addLayout(action_form)
        right_panel.addLayout(action_buttons)

        content_row.addLayout(left_panel, 1)
        content_row.addLayout(right_panel, 2)

        self._preview.setMinimumSize(160, 120)
        self._stop_button.setEnabled(False)
        self._stop_playback_button.setEnabled(False)

        layout.addWidget(title)
        layout.addWidget(description)
        layout.addLayout(project_row)
        layout.addLayout(control_row)
        layout.addWidget(self._status)
        layout.addLayout(content_row, 1)

    def _connect_signals(self) -> None:
        self._project_dir_button.clicked.connect(self._choose_project_dir)
        self._start_button.clicked.connect(self._start_recording)
        self._stop_button.clicked.connect(self._stop_recording)
        self._workflow_button.clicked.connect(self._open_workflow_editor)
        self._export_button.clicked.connect(self._export_script)
        self._open_button.clicked.connect(self._open_script)
        self._log_button.clicked.connect(self._open_log_window)
        self._test_button.clicked.connect(self._test_selected_anchor)
        self._play_button.clicked.connect(self._start_playback)
        self._stop_playback_button.clicked.connect(self._stop_playback)
        self._apply_button.clicked.connect(self._apply_anchor_edits)
        self._name.editingFinished.connect(self._apply_anchor_name_edit)
        self._replace_button.clicked.connect(self._replace_anchor_image)
        self._crop_button.clicked.connect(self._crop_anchor_image)
        self._apply_action_button.clicked.connect(self._apply_action_edits)
        self._delete_action_button.clicked.connect(self._delete_selected_action)
        self._delete_fallback_button.clicked.connect(self._delete_action_fallback)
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
        if not has_admin_privileges():
            message = "请用管理员权限启动本工具后再进行录制。"
            self._append_log(message)
            QMessageBox.warning(self, "需要管理员权限", message)
            return
        self._project_dir = self._selected_project_dir()
        self._project_dir.mkdir(parents=True, exist_ok=True)
        self._settings.setValue(WORK_DIR_SETTING_KEY, str(self._project_dir))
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
        self.window().hide()

    def _stop_recording(self) -> None:
        if self._recorder is None:
            return
        self._script = self._recorder.stop()
        self._recorder = None
        self._start_button.setEnabled(True)
        self._stop_button.setEnabled(False)
        self._recording_control.hide()
        self._show_window()
        self._save_recording_with_dialog()
        self._refresh()

    def _capture_cursor_now(self) -> None:
        if self._recorder is None:
            return
        try:
            self._recorder.capture_current_cursor()
        except Exception as exc:  # noqa: BLE001 - surface capture failures to the user.
            self._append_log(f"快捷键捕获失败: {exc}")

    def _open_workflow_editor(self) -> None:
        if not self._script.workflow.get("nodes"):
            self._script.workflow = build_linear_workflow(self._script)
        self._workflow_window = WorkflowEditorWindow(
            self._script,
            self._project_dir,
            on_saved=self._on_workflow_saved,
        )
        self._workflow_window.showMaximized()
        self._workflow_window.raise_()
        self._workflow_window.activateWindow()

    def _on_workflow_saved(self) -> None:
        self._script.settings["workflow_edited"] = True
        self._refresh_actions()
        self._append_log("已保存流程图。")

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
        self._project_dir_input.setText(str(self._project_dir))
        self._settings.setValue(WORK_DIR_SETTING_KEY, str(self._project_dir))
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
        self._project_dir_input.setText(str(self._project_dir))
        self._settings.setValue(WORK_DIR_SETTING_KEY, str(self._project_dir))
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
            screen = capture_for_anchor(anchor)
            match = match_anchor_with_parent(
                screen.image,
                anchor,
                {item.id: item for item in self._script.anchors},
                project_dir=self._project_dir,
            )
        except Exception as exc:  # noqa: BLE001 - recognition failures should be visible.
            self._show_window()
            QMessageBox.warning(self, "测试失败", str(exc))
            return
        self._show_anchor_markers(
            [
                {
                    "ok": match.found,
                    "anchor_name": anchor.name,
                    "confidence": match.confidence,
                    "bbox": (
                        (
                            match.bbox[0] + screen.origin[0],
                            match.bbox[1] + screen.origin[1],
                            match.bbox[2],
                            match.bbox[3],
                        )
                        if match.bbox
                        else None
                    ),
                    "click_point": (
                        (
                            match.click_point[0] + screen.origin[0],
                            match.click_point[1] + screen.origin[1],
                        )
                        if match.click_point
                        else None
                    ),
                }
            ]
        )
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
        if not self._script.actions and not self._script.workflow.get("nodes"):
            QMessageBox.information(self, "没有动作", "当前脚本没有可回放的动作。")
            return
        issues = validate_visual_script(self._script)
        if issues:
            QMessageBox.warning(self, "流程校验失败", "\n".join(issues[:20]))
            return
        runtime_parameters = self._resolve_runtime_parameters_for_playback()
        if runtime_parameters is None:
            return
        self._script.settings["allow_coordinate_fallback"] = self._coordinate_fallback.isChecked()
        self._playback_stop.clear()
        self._playback_thread = _PlaybackThread(
            self._script,
            self._project_dir,
            self._playback_stop,
            runtime_parameters,
        )
        self._playback_thread.log.connect(self._append_log)
        self._playback_thread.marker.connect(self._handle_playback_marker)
        self._playback_thread.failed.connect(self._on_playback_failed)
        self._playback_thread.completed.connect(lambda: self._append_log("回放完成。"))
        self._playback_thread.finished.connect(self._on_playback_finished)
        self._play_button.setEnabled(False)
        self._stop_playback_button.setEnabled(True)
        self._hide_window_for_operation()
        self._playback_thread.start()

    def _resolve_runtime_parameters_for_playback(self) -> dict[str, Any] | None:
        if not self._script.parameters:
            return {}
        dialog = _RuntimeParameterDialog(
            self._script.parameters,
            self._script.parameter_presets,
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.values()

    def _stop_playback(self) -> None:
        self._playback_stop.set()
        self._append_log("正在停止回放...")

    def _handle_playback_marker(self, event: dict[str, Any]) -> None:
        if event.get("kind") != "anchor_match":
            return
        self._show_anchor_markers([event], timeout_ms=1000 if event.get("ok") else 1800)

    def _show_anchor_markers(
        self,
        markers: list[dict[str, Any]],
        *,
        timeout_ms: int = 1400,
    ) -> None:
        self._recognition_overlay.show_markers(markers, timeout_ms=timeout_ms)

    def _apply_anchor_edits(self) -> None:
        anchor = self._selected_anchor()
        if anchor is None:
            return
        self._apply_anchor_name_edit()
        anchor.threshold = self._threshold.value()
        anchor.match_method = self._method.currentText()
        self._append_log(f"已更新锚点: {anchor.name}")
        self._refresh()

    def _apply_anchor_name_edit(self) -> None:
        if self._loading_anchor_fields:
            return
        anchor = self._selected_anchor()
        if anchor is None:
            return
        new_name = self._name.text().strip()
        if not new_name or new_name == anchor.name:
            return
        anchor.name = new_name
        self._append_log(f"已更新锚点别名: {anchor.name}")
        self._refresh_anchor_list_preserving_selection()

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
        action.timeout_policy = self._timeout_policy.currentData()
        action.timeout_target_index = (
            self._timeout_target.value() - 1
            if action.timeout_policy == TIMEOUT_RETRY_STEP
            else None
        )
        self._append_log("已更新动作。")
        self._refresh_actions()

    def _delete_selected_action(self) -> None:
        row = self._action_table.currentRow()
        if row < 0 or row >= len(self._script.actions):
            return
        del self._script.actions[row]
        self._script.workflow = build_linear_workflow(self._script)
        self._script.settings["workflow_edited"] = False
        self._append_log("已删除动作。")
        self._refresh()

    def _delete_action_fallback(self) -> None:
        action = self._selected_action()
        if action is None:
            return
        action.fallback_screen_point = None
        action.fallback_window_ratio = None
        action.fallback_window_title = ""
        action.fallback_window_class = ""
        action.fallback_window_process = ""
        self._append_log("已删除当前动作的兜底坐标。")
        self._refresh_actions()

    @Slot(object)
    def _on_recording_changed(self, script: VisualScript) -> None:
        self._script = script
        self._refresh()

    @Slot(str)
    def _on_playback_failed(self, message: str) -> None:
        self._recognition_overlay.clear_markers()
        self._show_window()
        QMessageBox.warning(self, "回放失败", message)
        self._append_log(f"回放失败: {message}")

    @Slot()
    def _on_playback_finished(self) -> None:
        self._recognition_overlay.clear_markers()
        self._show_window()
        self._play_button.setEnabled(True)
        self._stop_playback_button.setEnabled(False)
        self._playback_thread = None

    def _refresh(self) -> None:
        self._coordinate_fallback.setChecked(
            bool(self._script.settings.get("allow_coordinate_fallback", True))
        )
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
            if anchor.parent_anchor_id:
                label = f"{label}  parent"
            if anchor.window_process or anchor.window_title:
                label = f"{label}  window"
            self._anchor_list.addItem(label)
        self._anchor_list.blockSignals(False)
        if self._script.anchors:
            self._anchor_list.setCurrentRow(max(0, min(selected, len(self._script.anchors) - 1)))
        self._refresh_actions()
        self._select_anchor(self._anchor_list.currentRow())

    def _refresh_anchor_list_preserving_selection(self) -> None:
        selected = self._anchor_list.currentRow()
        self._anchor_list.blockSignals(True)
        self._anchor_list.clear()
        for anchor in self._script.anchors:
            label = f"{anchor.name}  ({anchor.match_method}, {anchor.threshold:.2f})"
            if anchor.parent_anchor_id:
                label = f"{label}  parent"
            if anchor.window_process or anchor.window_title:
                label = f"{label}  window"
            self._anchor_list.addItem(label)
        self._anchor_list.blockSignals(False)
        if self._script.anchors:
            self._anchor_list.setCurrentRow(max(0, min(selected, len(self._script.anchors) - 1)))
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        self._action_table.setColumnCount(8)
        self._action_table.setHorizontalHeaderLabels(
            ["#", "类型", "锚点/按键", "延迟", "超时", "超时策略", "目标步骤"]
        )
        self._action_table.setHorizontalHeaderItem(7, QTableWidgetItem("兜底"))
        self._action_table.setRowCount(len(self._script.actions))
        anchor_lookup = {anchor.id: anchor for anchor in self._script.anchors}
        for row, action in enumerate(self._script.actions):
            target = (
                anchor_lookup[action.anchor_id].name
                if action.anchor_id in anchor_lookup
                else action.anchor_id
                or action.key
                or "+".join(action.keys)
                or str(action.amount or "")
            )
            timeout_target = (
                str(action.timeout_target_index + 1)
                if action.timeout_target_index is not None
                else ""
            )
            fallback_label = ""
            if action.fallback_window_ratio is not None:
                fallback_label = "窗口"
            elif action.fallback_screen_point is not None:
                fallback_label = "桌面"
            values = [
                str(row + 1),
                action.type,
                target,
                str(action.delay_ms),
                str(action.timeout_ms),
                action.timeout_policy,
                timeout_target,
                fallback_label,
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
            self._action_timeout.setValue(DEFAULT_TIMEOUT_MS)
            self._timeout_policy.setCurrentIndex(0)
            self._timeout_target.setRange(1, max(1, len(self._script.actions)))
            self._timeout_target.setValue(1)
            return
        self._action_delay.setValue(action.delay_ms)
        self._action_timeout.setValue(action.timeout_ms)
        index = self._timeout_policy.findData(action.timeout_policy)
        self._timeout_policy.setCurrentIndex(max(0, index))
        self._timeout_target.setRange(1, max(1, len(self._script.actions)))
        self._timeout_target.setValue((action.timeout_target_index or 0) + 1)

    def _select_anchor(self, row: int) -> None:
        self._loading_anchor_fields = True
        anchor = self._anchor_by_row(row)
        if anchor is None:
            self._preview.set_preview_text("未选择锚点")
            self._name.clear()
            self._threshold.setValue(DEFAULT_THRESHOLD)
            self._loading_anchor_fields = False
            return
        self._name.setText(anchor.name)
        self._threshold.setValue(anchor.threshold)
        self._method.setCurrentText(anchor.match_method)
        image_path = resolve_anchor_image_path(anchor, self._project_dir)
        pixmap = QPixmap(str(image_path))
        if pixmap.isNull():
            self._preview.set_preview_text("图片无法预览")
            self._loading_anchor_fields = False
            return
        self._preview.set_preview_pixmap(pixmap)
        self._loading_anchor_fields = False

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
        self._log_lines.append(message)
        self._log_window.append(message)

    def _open_log_window(self) -> None:
        self._log_window.set_lines(self._log_lines)
        self._log_window.show()
        self._log_window.raise_()
        self._log_window.activateWindow()

    def _default_project_dir(self) -> Path:
        return Path.cwd() / "asserts" / "scripts"

    def _legacy_default_project_dir(self) -> Path:
        return Path.cwd() / "assert" / "scripts"

    def _configured_project_dir(self) -> Path:
        raw_value = self._settings.value(WORK_DIR_SETTING_KEY, "")
        if not raw_value:
            return self._default_project_dir()
        path = Path(str(raw_value)).expanduser()
        absolute_path = path if path.is_absolute() else Path.cwd() / path
        if absolute_path == self._legacy_default_project_dir():
            return self._default_project_dir()
        return path

    def _selected_project_dir(self) -> Path:
        raw_value = self._project_dir_input.text().strip()
        path = Path(raw_value).expanduser() if raw_value else self._default_project_dir()
        if not path.is_absolute():
            path = Path.cwd() / path
        self._project_dir_input.setText(str(path))
        return path

    def _choose_project_dir(self) -> None:
        current_dir = self._selected_project_dir()
        path = QFileDialog.getExistingDirectory(self, "选择工作目录", str(current_dir))
        if not path:
            return
        self._project_dir = Path(path)
        self._project_dir_input.setText(str(self._project_dir))
        self._settings.setValue(WORK_DIR_SETTING_KEY, str(self._project_dir))

    def _save_recording_with_dialog(self) -> bool:
        self._project_dir = self._selected_project_dir()
        self._project_dir.mkdir(parents=True, exist_ok=True)
        default_stem = _timestamp_script_stem()
        dialog = _SaveRecordingDialog(
            self._project_dir,
            default_stem,
            _settings_bool(self._settings.value(OVERWRITE_SETTING_KEY, False)),
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._append_log("录制已停止，脚本尚未保存。")
            return False
        target = dialog.target_path()
        try:
            save_script(self._script, target)
            self._script = load_script(target)
        except Exception as exc:  # noqa: BLE001 - save failures should be visible.
            QMessageBox.warning(self, "保存失败", str(exc))
            self._append_log(f"保存失败: {exc}")
            return False
        self._settings.setValue(OVERWRITE_SETTING_KEY, dialog.overwrite_existing())
        self._settings.setValue(WORK_DIR_SETTING_KEY, str(self._project_dir))
        self._current_script_path = target
        self._append_script_summary("已保存并加载", target)
        return True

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
        self._recognition_overlay.close()
        super().closeEvent(event)

    def _ignored_recording_regions(self) -> list[tuple[int, int, int, int]]:
        if not self._recording_control.isVisible():
            return []
        return [self._recording_control.region()]


def _timestamp_script_stem() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _script_filename(raw_value: str, fallback_stem: str) -> str:
    name = Path(raw_value.strip()).name if raw_value.strip() else fallback_stem
    invalid_chars = '<>:"/\\|?*'
    name = "".join("_" if char in invalid_chars else char for char in name).strip()
    if not name:
        name = fallback_stem
    if not name.endswith(SCRIPT_FILE_SUFFIX):
        name = f"{name}{SCRIPT_FILE_SUFFIX}"
    return name


def _settings_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "on"}
    return bool(value)


def create_panel() -> QWidget:
    return VisualScriptRecorderPanel()
