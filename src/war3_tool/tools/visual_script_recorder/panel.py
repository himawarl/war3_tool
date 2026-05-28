from __future__ import annotations

import copy
import json
import shutil
import threading
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from NodeGraphQt import BaseNode, NodeGraph
from NodeGraphQt.constants import PipeLayoutEnum
from NodeGraphQt.qgraphics.pipe import PipeItem
from NodeGraphQt.qgraphics.port import PortItem
from PySide6.QtCore import (
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QSettings,
    QSize,
    Qt,
    QThread,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QIcon,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPixmap,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMenuBar,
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
    CLICK_ANCHOR,
    DEFAULT_CROP_SIZE,
    DEFAULT_THRESHOLD,
    DEFAULT_TIMEOUT_MS,
    EDGE_DONE,
    EDGE_FALSE,
    EDGE_FOUND,
    EDGE_NEXT,
    EDGE_NOT_FOUND,
    EDGE_SUCCESS,
    EDGE_TIMEOUT,
    EDGE_TRUE,
    HOTKEY,
    KEY_DOWN,
    KEY_UP,
    KEYPRESS,
    MATCH_METHODS,
    MATCH_OPENCV_TEMPLATE,
    MOVE_ANCHOR,
    NODE_ACTION,
    NODE_ACTIVATE_WINDOW,
    NODE_CONDITION,
    NODE_END,
    NODE_LOOP,
    NODE_MERGE,
    NODE_SET_VARIABLE,
    NODE_START,
    NODE_SUBFLOW,
    NODE_SWITCH,
    PARAM_BOOL,
    PARAM_IMAGE,
    PARAM_NUMBER,
    PARAM_STRING,
    PRESS_KEY,
    TIMEOUT_NEXT,
    TIMEOUT_RETRY_STEP,
    TIMEOUT_STOP,
    WORKFLOW_WINDOW_KEYS,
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
    search_region_ratio_from_rect,
    validate_visual_script,
    workflow_for_template_import,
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
LAST_SCRIPT_SETTING_KEY = "visual_script_recorder/last_script_path"
SCRIPT_FILE_SUFFIX = ".war3vrec.json"
KEYBOARD_ACTION_TYPES = {PRESS_KEY, KEYPRESS, KEY_DOWN, KEY_UP, HOTKEY}
AUTO_LAYOUT_MAX_COLUMNS = 5
WORKFLOW_INPUT_COLOR = (34, 211, 238)
WORKFLOW_OUTPUT_COLOR = (16, 185, 129)
WORKFLOW_PIPE_COLORS = {
    EDGE_SUCCESS: (34, 197, 94, 255),
    EDGE_NEXT: (59, 130, 246, 255),
    EDGE_DONE: (59, 130, 246, 255),
    EDGE_TRUE: (34, 197, 94, 255),
    EDGE_FALSE: (245, 158, 11, 255),
    EDGE_TIMEOUT: (239, 68, 68, 255),
    EDGE_FOUND: (34, 197, 94, 255),
    EDGE_NOT_FOUND: (245, 158, 11, 255),
}


def _add_workflow_input(node: BaseNode, name: str) -> None:
    node.add_input(name, multi_input=True, color=WORKFLOW_INPUT_COLOR)


def _add_workflow_output(node: BaseNode, name: str) -> None:
    node.add_output(name, multi_output=True, color=WORKFLOW_OUTPUT_COLOR)


def _ensure_node_inputs_multi(node: BaseNode) -> None:
    for port in node.inputs().values():
        port.model.multi_connection = True
        port.view.multi_connection = True


def _scene_port_center(port) -> QPointF:
    rect = port.boundingRect()
    position = port.scenePos()
    return QPointF(
        position.x() + rect.width() / 2,
        position.y() + rect.height() / 2,
    )


def _node_edge_point(port, toward: QPointF) -> QPointF:
    node_rect = port.node.sceneBoundingRect()
    if node_rect.isNull() or node_rect.width() <= 0 or node_rect.height() <= 0:
        return _scene_port_center(port)
    center = node_rect.center()
    dx = toward.x() - center.x()
    dy = toward.y() - center.y()
    if abs(dx) < 0.001 and abs(dy) < 0.001:
        return center
    half_width = max(1.0, node_rect.width() / 2)
    half_height = max(1.0, node_rect.height() / 2)
    scale_x = half_width / abs(dx) if abs(dx) >= 0.001 else float("inf")
    scale_y = half_height / abs(dy) if abs(dy) >= 0.001 else float("inf")
    scale = min(scale_x, scale_y)
    return QPointF(center.x() + dx * scale, center.y() + dy * scale)


def _workflow_pipe_color(output_port) -> tuple[int, int, int, int]:
    if output_port is None:
        return (214, 121, 32, 255)
    port_name = str(getattr(output_port, "name", "") or "")
    return WORKFLOW_PIPE_COLORS.get(port_name, (214, 121, 32, 255))


def _style_workflow_pipe(self) -> None:
    if self.output_port is None:
        return
    color = _workflow_pipe_color(self.output_port)
    if self.color != color:
        self.color = color
    self.set_pipe_styling(color=color, width=2, style=self.style)


def _draw_workflow_pipe_path(self, start_port, end_port=None, cursor_pos=None) -> None:
    if not start_port:
        return
    if self.input_port and self.output_port:
        is_visible = all(
            (
                self._input_port.isVisible(),
                self._output_port.isVisible(),
                self._input_port.node.isVisible(),
                self._output_port.node.isVisible(),
            )
        )
        self.setVisible(is_visible)
        if not is_visible:
            return
        start_port = self.output_port
        end_port = self.input_port
        _style_workflow_pipe(self)
        self.setZValue(4)
    if cursor_pos is not None:
        end_point = cursor_pos
        start_point = _node_edge_point(start_port, end_point)
    elif end_port is not None:
        end_center = end_port.node.sceneBoundingRect().center()
        start_point = _node_edge_point(start_port, end_center)
        end_point = _node_edge_point(end_port, start_point)
    else:
        return
    path = QPainterPath(start_point)
    path.lineTo(end_point)
    self.setPath(path)
    self._draw_direction_pointer()
    self._dir_pointer.setRotation(self._dir_pointer.rotation() + 180)
    self._dir_pointer.setZValue(1)


def _paint_workflow_pipe(self, painter, option, widget) -> None:
    PipeItem._war3_original_paint(self, painter, option, widget)
    if not (self.input_port and self.output_port):
        return
    path = self.path()
    if path.isEmpty():
        return
    output_color = QColor(*_workflow_pipe_color(self.output_port))
    input_color = QColor(*WORKFLOW_INPUT_COLOR)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(QColor("#0f172a"), 2))
    painter.setBrush(output_color)
    start = path.pointAtPercent(0.0)
    end = path.pointAtPercent(1.0)
    painter.drawEllipse(start, 7.0, 7.0)
    painter.setBrush(input_color)
    painter.drawEllipse(end, 7.0, 7.0)
    painter.setPen(output_color)
    label = str(getattr(self.output_port, "name", "") or "")
    if label:
        painter.drawText(start + QPointF(8, -6), label)
    painter.setPen(input_color)
    painter.drawText(end + QPointF(8, -6), "in")
    painter.restore()


def _shape_workflow_pipe(self):
    path = self.path()
    if path.isEmpty():
        return PipeItem._war3_original_shape(self)
    stroker = QPainterPathStroker()
    stroker.setWidth(18.0)
    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return stroker.createStroke(path)


def _paint_workflow_port(self, painter, option, widget) -> None:
    if not self.connected_pipes or self.hovered:
        PortItem._war3_original_paint(self, painter, option, widget)
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = self.boundingRect()
    center = rect.center()
    painter.setPen(QPen(QColor("#1f2937"), 1))
    painter.setBrush(QColor("#334155"))
    painter.drawEllipse(center, 3.0, 3.0)
    painter.restore()


def _install_workflow_pipe_router() -> None:
    if not hasattr(PipeItem, "_war3_original_paint"):
        PipeItem._war3_original_paint = PipeItem.paint
    if not hasattr(PipeItem, "_war3_original_shape"):
        PipeItem._war3_original_shape = PipeItem.shape
    if not hasattr(PortItem, "_war3_original_paint"):
        PortItem._war3_original_paint = PortItem.paint
    PipeItem.draw_path = _draw_workflow_pipe_path
    PipeItem.paint = _paint_workflow_pipe
    PipeItem.shape = _shape_workflow_pipe
    PortItem.paint = _paint_workflow_port
    PipeItem._war3_dynamic_router = True


_install_workflow_pipe_router()


class _WorkflowActionNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Action"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in")
        _add_workflow_output(self, EDGE_SUCCESS)
        _add_workflow_output(self, EDGE_TIMEOUT)
        self.create_property("action_index", 0)
        self.create_property("action_indices", "")


class _WorkflowConditionNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Condition"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in")
        _add_workflow_output(self, "true")
        _add_workflow_output(self, "false")
        self.create_property("node_kind", "condition")
        self.create_property("source_type", "parameter")
        self.create_property("source_name", "")
        self.create_property("operator", "truthy")
        self.create_property("value", "")
        self.create_property("conditions", "")
        self.create_property("condition_expression", "")


class _WorkflowSwitchNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Switch"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in")
        _add_workflow_output(self, "case_1")
        _add_workflow_output(self, "case_2")
        _add_workflow_output(self, "case_3")
        _add_workflow_output(self, "default")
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
        _add_workflow_output(self, "next")
        self.create_property("node_kind", "start")


class _WorkflowEndNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "End"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in")
        self.create_property("node_kind", "end")


class _WorkflowWaitNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Wait"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in")
        _add_workflow_output(self, "next")
        self.create_property("node_kind", "wait")
        self.create_property("wait_ms", DEFAULT_TIMEOUT_MS)


class _WorkflowImageConditionNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Image Condition"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in")
        _add_workflow_output(self, "found")
        _add_workflow_output(self, "not_found")
        self.create_property("node_kind", "image_condition")
        self.create_property("anchor_id", "")
        self.create_property("timeout_ms", DEFAULT_TIMEOUT_MS)
        self.create_property("retry_ms", 100)


class _WorkflowActivateWindowNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Activate Window"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in")
        _add_workflow_output(self, "next")
        self.create_property("node_kind", NODE_ACTIVATE_WINDOW)
        self.create_property("anchor_id", "")
        self.create_property("timeout_ms", DEFAULT_TIMEOUT_MS)
        self.create_property("retry_ms", 100)


class _WorkflowLoopNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Loop"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in")
        _add_workflow_output(self, "done")
        self.create_property("node_kind", "loop")
        self.create_property("loop_count", 1)
        self.create_property("loop_body_id", "")


class _WorkflowMergeNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Merge"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in_1")
        _add_workflow_input(self, "in_2")
        _add_workflow_output(self, "next")
        self.create_property("node_kind", "merge")
        self.create_property("input_count", 2)


class _WorkflowSubflowNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Subflow"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in")
        _add_workflow_output(self, "success")
        self.create_property("node_kind", "subflow")
        self.create_property("subflow_id", "")
        self.create_property("input_mapping", "")
        self.create_property("output_mapping", "")


class _WorkflowSetVariableNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Set Variable"

    def __init__(self) -> None:
        super().__init__()
        _add_workflow_input(self, "in")
        _add_workflow_output(self, "next")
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
    "activate_window": ("war3.visual_workflow._WorkflowActivateWindowNode", "窗口置前"),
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
    "conditions",
    "condition_expression",
    "case_1_value",
    "case_2_value",
    "case_3_value",
    "wait_ms",
    "subflow_id",
    "input_mapping",
    "output_mapping",
    "variable_name",
    "input_count",
    "loop_count",
    "loop_body_id",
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
        dry_run: bool = False,
    ) -> None:
        super().__init__()
        self._script = script
        self._project_dir = project_dir
        self._stop_event = stop_event
        self._runtime_parameters = runtime_parameters
        self._dry_run = dry_run

    def run(self) -> None:
        try:
            playback_script(
                self._script,
                project_dir=self._project_dir,
                screen_provider=capture_screen,
                stop_event=self._stop_event,
                on_log=self.log.emit,
                on_event=self.event.emit,
                dry_run=self._dry_run,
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
    clear_requested = Signal()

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
        self._clear_button.clicked.connect(self._clear_log)

    def append(self, message: str) -> None:
        self._append_line(message)

    def set_lines(self, lines: list[str]) -> None:
        self._text.clear()
        for line in lines:
            self._append_line(line)

    def _append_line(self, message: str) -> None:
        cursor = self._text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if self._text.toPlainText():
            cursor.insertBlock()
        text_format = QTextCharFormat()
        if _is_failure_log_line(message):
            text_format.setForeground(QColor("#ff5c5c"))
        elif _is_fallback_log_line(message):
            text_format.setForeground(QColor("#58a6ff"))
        else:
            text_format.setForeground(self._text.palette().color(self._text.foregroundRole()))
        cursor.insertText(message, text_format)
        self._text.setTextCursor(cursor)
        self._text.ensureCursorVisible()

    def _clear_log(self) -> None:
        self._text.clear()
        self.clear_requested.emit()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override name.
        event.ignore()
        self.hide()


def _is_failure_log_line(message: str) -> bool:
    text = message.lower()
    success_markers = (
        " -> found",
        " -> ok",
        "image check found",
        "post-check matched",
        "click sent",
        "found anchor",
    )
    if any(marker in text for marker in success_markers):
        return False
    return any(
        keyword in text
        for keyword in (
            "失败",
            "错误",
            "异常",
            "超时",
            "崩溃",
            "不可用",
            "failed",
            "failure",
            "error",
            "exception",
            "timeout",
            "crashed",
            "unmatched",
        )
    )


def _is_fallback_log_line(message: str) -> bool:
    text = message.lower()
    return any(
        keyword in text
        for keyword in (
            "兜底",
            "坐标",
            "coordinate fallback",
            "fallback click",
            "fallback at",
        )
    )


def _is_success_log_line(message: str) -> bool:
    text = message.lower()
    return any(
        keyword in text
        for keyword in (
            " -> ok",
            " -> found",
            "debug completed",
            "image check found",
            "post-check matched",
            "click sent",
            "found anchor",
            "exit ",
        )
    )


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
    action_requested = Signal(str)

    def __init__(
        self,
        title: str,
        pixmap: QPixmap,
        parent: QWidget | None = None,
        actions: list[tuple[str, str]] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(960, 720)
        self._supports_paste = True

        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)

        label = QLabel()
        label.setPixmap(pixmap)
        label.resize(pixmap.size())
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll.setWidget(label)

        layout.addWidget(scroll)
        if actions:
            button_row = QHBoxLayout()
            button_row.addStretch(1)
            for label_text, action_id in actions:
                button = QPushButton(label_text)
                button.clicked.connect(
                    lambda _checked=False, action=action_id: self._request_action(action)
                )
                button_row.addWidget(button)
            layout.addLayout(button_row)

    def _request_action(self, action_id: str) -> None:
        self.action_requested.emit(action_id)
        self.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if _is_image_paste_event(event):
            self._request_action("paste_replace")
            return
        super().keyPressEvent(event)


class _CropSelectionLabel(QLabel):
    def __init__(self, pixmap: QPixmap) -> None:
        super().__init__()
        self.setPixmap(pixmap)
        self.resize(pixmap.size())
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMouseTracking(True)
        self._origin = QPoint()
        self._current = QPoint()
        self._selecting = False
        self._selection = QRect()

    def selected_rect(self) -> QRect:
        return self._selection.normalized().intersected(self._image_rect())

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = self._bounded_point(event.position().toPoint())
            self._current = self._origin
            self._selection = QRect(self._origin, self._current)
            self._selecting = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if self._selecting:
            self._current = self._bounded_point(event.position().toPoint())
            self._selection = QRect(self._origin, self._current)
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() == Qt.MouseButton.LeftButton and self._selecting:
            self._current = self._bounded_point(event.position().toPoint())
            self._selection = QRect(self._origin, self._current)
            self._selecting = False
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        super().paintEvent(event)
        rect = self.selected_rect()
        if rect.width() <= 1 or rect.height() <= 1:
            return
        painter = QPainter(self)
        painter.setPen(QPen(QColor("#ff5c5c"), 2))
        painter.drawRect(rect)
        painter.end()

    def _image_rect(self) -> QRect:
        pixmap = self.pixmap()
        if pixmap is None:
            return QRect()
        return QRect(0, 0, pixmap.width(), pixmap.height())

    def _bounded_point(self, point: QPoint) -> QPoint:
        image_rect = self._image_rect()
        return QPoint(
            max(image_rect.left(), min(point.x(), image_rect.right())),
            max(image_rect.top(), min(point.y(), image_rect.bottom())),
        )


class _CropImageDialog(QDialog):
    def __init__(self, title: str, pixmap: QPixmap, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(960, 720)
        self._selection_label = _CropSelectionLabel(pixmap)

        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll.setWidget(self._selection_label)
        layout.addWidget(scroll, 1)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        cancel_button = QPushButton("取消")
        ok_button = QPushButton("确定裁剪")
        cancel_button.clicked.connect(self.reject)
        ok_button.clicked.connect(self.accept)
        button_row.addWidget(cancel_button)
        button_row.addWidget(ok_button)
        layout.addLayout(button_row)

    def selected_rect(self) -> QRect:
        return self._selection_label.selected_rect()

    def accept(self) -> None:  # noqa: D102 - Qt override.
        rect = self.selected_rect()
        if rect.width() <= 1 or rect.height() <= 1:
            QMessageBox.warning(self, "裁剪失败", "请先用鼠标框选裁剪区域。")
            return
        super().accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if _is_image_paste_event(event):
            self.reject()
            return
        super().keyPressEvent(event)


class _ClickPointSelectionLabel(QLabel):
    def __init__(self, pixmap: QPixmap, click_offset_ratio: tuple[float, float]) -> None:
        super().__init__()
        self.setPixmap(pixmap)
        self.resize(pixmap.size())
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMouseTracking(True)
        self._point = self._point_from_ratio(click_offset_ratio)

    def selected_ratio(self) -> tuple[float, float]:
        pixmap = self.pixmap()
        if pixmap is None or pixmap.width() <= 0 or pixmap.height() <= 0:
            return (0.5, 0.5)
        return (
            _unit(self._point.x() / max(1, pixmap.width())),
            _unit(self._point.y() / max(1, pixmap.height())),
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() == Qt.MouseButton.LeftButton:
            self._point = self._bounded_point(event.position().toPoint())
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("#ff5c5c"), 2))
        x = self._point.x()
        y = self._point.y()
        painter.drawLine(x - 12, y, x + 12, y)
        painter.drawLine(x, y - 12, x, y + 12)
        painter.drawEllipse(QPoint(x, y), 7, 7)
        painter.end()

    def _point_from_ratio(self, ratio: tuple[float, float]) -> QPoint:
        pixmap = self.pixmap()
        if pixmap is None:
            return QPoint()
        x = round(pixmap.width() * _unit(float(ratio[0])))
        y = round(pixmap.height() * _unit(float(ratio[1])))
        return self._bounded_point(QPoint(x, y))

    def _image_rect(self) -> QRect:
        pixmap = self.pixmap()
        if pixmap is None:
            return QRect()
        return QRect(0, 0, pixmap.width(), pixmap.height())

    def _bounded_point(self, point: QPoint) -> QPoint:
        image_rect = self._image_rect()
        return QPoint(
            max(image_rect.left(), min(point.x(), image_rect.right())),
            max(image_rect.top(), min(point.y(), image_rect.bottom())),
        )


class _ClickPointDialog(QDialog):
    def __init__(
        self,
        title: str,
        pixmap: QPixmap,
        click_offset_ratio: tuple[float, float],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(960, 720)
        self._selection_label = _ClickPointSelectionLabel(pixmap, click_offset_ratio)

        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll.setWidget(self._selection_label)
        layout.addWidget(scroll, 1)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        cancel_button = QPushButton("取消")
        ok_button = QPushButton("确定")
        cancel_button.clicked.connect(self.reject)
        ok_button.clicked.connect(self.accept)
        button_row.addWidget(cancel_button)
        button_row.addWidget(ok_button)
        layout.addLayout(button_row)

    def selected_ratio(self) -> tuple[float, float]:
        return self._selection_label.selected_ratio()


class _ImagePreviewWidget(QWidget):
    action_requested = Signal(str)

    def __init__(self, empty_text: str, dialog_title: str) -> None:
        super().__init__()
        self._dialog_title = dialog_title
        self._pixmap = QPixmap()
        self._actions: list[tuple[str, str]] = []
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._text_label = QLabel(empty_text)
        self._text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label = QLabel()
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label.setScaledContents(False)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(False)
        self._scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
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

    def set_actions(self, actions: list[tuple[str, str]]) -> None:
        self._actions = actions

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
        dialog = _PreviewImageDialog(
            self._dialog_title,
            self._pixmap,
            self,
            actions=self._actions,
        )
        dialog.action_requested.connect(self.action_requested.emit)
        dialog.exec()

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 - Qt override name.
        if (
            watched in {self._image_label, self._scroll.viewport(), self._text_label}
            and event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.setFocus()
            if self._pixmap.isNull():
                self.action_requested.emit("replace")
            else:
                self._open_dialog()
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            if self._pixmap.isNull():
                self.action_requested.emit("replace")
            else:
                self._open_dialog()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if _is_image_paste_event(event):
            self.action_requested.emit("paste_replace")
            event.accept()
            return
        super().keyPressEvent(event)


def _anchor_thumbnail(anchor: VisualAnchor | None, project_dir: Path) -> QPixmap:
    canvas = QPixmap(144, 88)
    canvas.fill(QColor("#111827"))
    painter = QPainter(canvas)
    painter.setPen(QPen(QColor("#334155"), 1))
    painter.drawRect(canvas.rect().adjusted(0, 0, -1, -1))
    if anchor is None:
        painter.setPen(QColor("#cbd5e1"))
        painter.drawText(canvas.rect(), Qt.AlignmentFlag.AlignCenter, "无 Parent")
        painter.end()
        return canvas
    pixmap = QPixmap()
    if anchor.image_path:
        pixmap = QPixmap(str(resolve_anchor_image_path(anchor, project_dir)))
    if pixmap.isNull():
        painter.setPen(QColor("#94a3b8"))
        painter.drawText(canvas.rect(), Qt.AlignmentFlag.AlignCenter, anchor.name or anchor.id)
        painter.end()
        return canvas
    scaled = pixmap.scaled(
        136,
        80,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    x_pos = (canvas.width() - scaled.width()) // 2
    y_pos = (canvas.height() - scaled.height()) // 2
    painter.drawPixmap(x_pos, y_pos, scaled)
    painter.end()
    return canvas


class _AnchorImagePickerDialog(QDialog):
    def __init__(
        self,
        title: str,
        anchors: list[VisualAnchor],
        project_dir: Path,
        *,
        current_anchor_id: str = "",
        allow_none: bool = False,
        action_buttons: list[tuple[str, str]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(720, 520)
        self._project_dir = project_dir
        self._selected_anchor_id = current_anchor_id
        self._requested_action = ""

        layout = QVBoxLayout(self)
        self._list = QListWidget()
        self._list.setViewMode(QListWidget.ViewMode.IconMode)
        self._list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._list.setMovement(QListWidget.Movement.Static)
        self._list.setSpacing(10)
        self._list.setIconSize(QSize(144, 88))
        self._list.setGridSize(QSize(170, 132))
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        layout.addWidget(self._list, 1)

        if allow_none:
            self._add_item(None, "", "无 Parent")
        for anchor in anchors:
            self._add_item(anchor, anchor.id, anchor.name or anchor.id)

        self._list.itemClicked.connect(self._select_item)
        self._list.itemDoubleClicked.connect(self._choose_item)
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        if action_buttons:
            for label, action_id in action_buttons:
                button = QPushButton(label)
                button.clicked.connect(
                    lambda _checked=False, requested=action_id: self._request_action(
                        requested
                    )
                )
                button_row.addWidget(button)
        cancel_button = QPushButton("取消")
        choose_button = QPushButton("选择")
        cancel_button.clicked.connect(self.reject)
        choose_button.clicked.connect(self._accept_current_item)
        button_row.addWidget(cancel_button)
        button_row.addWidget(choose_button)
        layout.addLayout(button_row)

    def selected_anchor_id(self) -> str:
        return self._selected_anchor_id

    def requested_action(self) -> str:
        return self._requested_action

    def _add_item(self, anchor: VisualAnchor | None, anchor_id: str, label: str) -> None:
        item = QListWidgetItem(QIcon(_anchor_thumbnail(anchor, self._project_dir)), label)
        item.setData(Qt.ItemDataRole.UserRole, anchor_id)
        self._list.addItem(item)
        if anchor_id == self._selected_anchor_id:
            item.setSelected(True)
            self._list.setCurrentItem(item)

    def _select_item(self, item: QListWidgetItem) -> None:
        self._selected_anchor_id = str(item.data(Qt.ItemDataRole.UserRole) or "")

    def _choose_item(self, item: QListWidgetItem) -> None:
        self._select_item(item)
        self.accept()

    def _accept_current_item(self) -> None:
        item = self._list.currentItem()
        if item is not None:
            self._select_item(item)
        self.accept()

    def _request_action(self, action_id: str) -> None:
        self._requested_action = action_id
        self.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if _is_image_paste_event(event):
            self._request_action("paste_new")
            event.accept()
            return
        super().keyPressEvent(event)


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
        transparent_input = getattr(Qt.WindowType, "WindowTransparentForInput", None)
        if transparent_input is not None:
            self.setWindowFlag(transparent_input, True)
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


class _RangeSelectorOverlay(QWidget):
    selected = Signal(tuple)
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._start: QPoint | None = None
        self._current: QPoint | None = None

    def start(self, geometry: QRect | None = None) -> None:
        screen = QApplication.primaryScreen()
        target = geometry or (screen.virtualGeometry() if screen is not None else QRect(0, 0, 1, 1))
        self.setGeometry(target)
        self._start = None
        self._current = None
        self.show()
        self.raise_()
        self.activateWindow()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(15, 23, 42, 70))
        if self._start is not None and self._current is not None:
            rect = QRect(self._start, self._current).normalized()
            painter.setPen(QPen(QColor("#ef4444"), 2))
            painter.drawRect(rect)
        painter.end()
        super().paintEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.position().toPoint()
            self._current = self._start
            self.update()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._cancel()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if self._start is not None:
            self._current = event.position().toPoint()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() == Qt.MouseButton.LeftButton and self._start is not None:
            rect = QRect(self._start, event.position().toPoint()).normalized()
            self.hide()
            if rect.width() >= 3 and rect.height() >= 3:
                global_top_left = self.mapToGlobal(rect.topLeft())
                self.selected.emit(
                    (
                        global_top_left.x(),
                        global_top_left.y(),
                        rect.width(),
                        rect.height(),
                    )
                )
            else:
                self.cancelled.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
            event.accept()
            return
        super().keyPressEvent(event)

    def _cancel(self) -> None:
        self.hide()
        self.cancelled.emit()


class _ImageParameterEditor(QWidget):
    def __init__(self, value: Any = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._line = QLineEdit(str(value or ""))
        self._browse_button = QPushButton("选择")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._line, 1)
        layout.addWidget(self._browse_button)
        self._browse_button.clicked.connect(self._choose_image)

    def value(self) -> str:
        return self._line.text().strip()

    def set_value(self, value: Any) -> None:
        self._line.setText(str(value or ""))

    def line_edit(self) -> QLineEdit:
        return self._line

    def _choose_image(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "选择图片",
            self._line.text().strip(),
            "Images (*.png *.jpg *.jpeg *.bmp *.webp);;All Files (*)",
        )
        if path:
            self._line.setText(path)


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
            elif parameter.type == PARAM_IMAGE and isinstance(editor, _ImageParameterEditor):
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
        if parameter.type == PARAM_IMAGE:
            return _ImageParameterEditor(parameter.default)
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
            elif parameter.type == PARAM_IMAGE and isinstance(editor, _ImageParameterEditor):
                editor.set_value(value)
            elif isinstance(editor, QComboBox):
                index = editor.findText(str(value))
                editor.setCurrentIndex(max(0, index))
            elif isinstance(editor, QLineEdit):
                editor.setText(str(value))


class _ParameterManagerDialog(QDialog):
    def __init__(self, script: VisualScript, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("参数")
        self.resize(760, 560)
        self._script = script
        self._current_preset_editors: dict[str, QWidget] = {}
        self._loading_parameter_fields = False
        self._loading_preset_fields = False
        self._loading_node_parameter_fields = False

        self._tabs = QTabWidget()
        self._parameter_list = QListWidget()
        self._parameter_id = QLineEdit()
        self._parameter_name = QLineEdit()
        self._parameter_type = QComboBox()
        self._parameter_type.addItems([PARAM_BOOL, PARAM_STRING, PARAM_NUMBER, PARAM_IMAGE])
        self._parameter_default = QLineEdit()
        self._parameter_default_browse = QPushButton("选择图片")
        self._parameter_default_row = QWidget()
        parameter_default_layout = QHBoxLayout(self._parameter_default_row)
        parameter_default_layout.setContentsMargins(0, 0, 0, 0)
        parameter_default_layout.addWidget(self._parameter_default, 1)
        parameter_default_layout.addWidget(self._parameter_default_browse)
        self._parameter_options = QLineEdit()
        self._parameter_description = QLineEdit()
        self._parameter_add = QPushButton("Add Parameter")
        self._parameter_apply = QPushButton("Apply Parameter")
        self._parameter_delete = QPushButton("Delete Parameter")
        self._parameter_apply.setVisible(False)

        self._node_parameter_list = QListWidget()
        self._node_parameter_name = QLineEdit()
        self._node_parameter_default = QLineEdit()
        self._node_parameter_add = QPushButton("Add Node Parameter")
        self._node_parameter_delete = QPushButton("Delete Node Parameter")

        self._preset_list = QListWidget()
        self._preset_name = QLineEdit()
        self._preset_form_host = QWidget()
        self._preset_form_layout = QFormLayout(self._preset_form_host)
        self._preset_add = QPushButton("Add Preset")
        self._preset_apply = QPushButton("Apply Preset")
        self._preset_delete = QPushButton("Delete Preset")
        self._preset_apply.setVisible(False)
        self._close_button = QPushButton("Close")

        root_layout = QVBoxLayout(self)
        root_layout.addWidget(self._tabs)
        root_layout.addWidget(self._close_button)

        self._build_parameter_tab()
        self._build_node_parameter_tab()
        self._build_preset_tab()
        self._connect_signals()
        self._refresh_parameters()
        self._refresh_node_parameters()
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
        form.addRow("Default", self._parameter_default_row)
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
        self._tabs.addTab(page, "全局参数")

    def _build_node_parameter_tab(self) -> None:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.addWidget(self._node_parameter_list, 1)
        form_col = QVBoxLayout()
        form = QFormLayout()
        form.addRow("Name", self._node_parameter_name)
        form.addRow("Initial Value", self._node_parameter_default)
        form_col.addLayout(form)
        buttons = QHBoxLayout()
        buttons.addWidget(self._node_parameter_add)
        buttons.addWidget(self._node_parameter_delete)
        form_col.addLayout(buttons)
        form_col.addStretch(1)
        layout.addLayout(form_col, 1)
        self._tabs.addTab(page, "节点参数")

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
        self._tabs.addTab(page, "预设")

    def _connect_signals(self) -> None:
        self._parameter_list.currentRowChanged.connect(self._load_parameter)
        self._node_parameter_list.currentRowChanged.connect(self._load_node_parameter)
        self._preset_list.currentRowChanged.connect(self._load_preset)
        self._parameter_add.clicked.connect(self._add_parameter)
        self._parameter_apply.clicked.connect(self._apply_parameter)
        self._parameter_delete.clicked.connect(self._delete_parameter)
        self._parameter_default_browse.clicked.connect(self._choose_parameter_default_image)
        self._node_parameter_add.clicked.connect(self._add_node_parameter)
        self._node_parameter_delete.clicked.connect(self._delete_node_parameter)
        self._preset_add.clicked.connect(self._add_preset)
        self._preset_apply.clicked.connect(self._apply_preset)
        self._preset_delete.clicked.connect(self._delete_preset)
        self._close_button.clicked.connect(self.accept)
        self._parameter_id.textChanged.connect(self._auto_apply_parameter)
        self._parameter_name.textChanged.connect(self._auto_apply_parameter)
        self._parameter_type.currentIndexChanged.connect(self._auto_apply_parameter)
        self._parameter_type.currentIndexChanged.connect(
            self._refresh_parameter_default_image_button
        )
        self._parameter_default.textChanged.connect(self._auto_apply_parameter)
        self._parameter_options.textChanged.connect(self._auto_apply_parameter)
        self._parameter_description.textChanged.connect(self._auto_apply_parameter)
        self._node_parameter_name.textChanged.connect(self._auto_apply_node_parameter)
        self._node_parameter_default.textChanged.connect(self._auto_apply_node_parameter)
        self._preset_name.textChanged.connect(self._auto_apply_preset)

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

    def _refresh_node_parameters(self) -> None:
        self._node_parameter_list.blockSignals(True)
        self._node_parameter_list.clear()
        for name, value in self._script.variables.items():
            display_value = self._format_node_parameter_value(value)
            self._node_parameter_list.addItem(f"{name} = {display_value}")
        self._node_parameter_list.blockSignals(False)
        if self._script.variables:
            self._node_parameter_list.setCurrentRow(0)
        else:
            self._load_node_parameter(-1)

    def _load_parameter(self, row: int) -> None:
        self._loading_parameter_fields = True
        try:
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
        finally:
            self._refresh_parameter_default_image_button()
            self._loading_parameter_fields = False

    def _refresh_parameter_default_image_button(self) -> None:
        self._parameter_default_browse.setVisible(
            self._parameter_type.currentText() == PARAM_IMAGE
        )

    def _choose_parameter_default_image(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "选择图片",
            self._parameter_default.text().strip(),
            "Images (*.png *.jpg *.jpeg *.bmp *.webp);;All Files (*)",
        )
        if path:
            self._parameter_default.setText(path)

    def _load_node_parameter(self, row: int) -> None:
        self._loading_node_parameter_fields = True
        try:
            items = list(self._script.variables.items())
            if row < 0 or row >= len(items):
                self._node_parameter_name.clear()
                self._node_parameter_default.clear()
                return
            name, value = items[row]
            self._node_parameter_name.setText(name)
            self._node_parameter_default.setText(self._format_node_parameter_value(value))
        finally:
            self._loading_node_parameter_fields = False

    def _load_preset(self, row: int) -> None:
        self._loading_preset_fields = True
        try:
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
                elif parameter.type == PARAM_IMAGE and isinstance(editor, _ImageParameterEditor):
                    editor.set_value(value)
                elif isinstance(editor, QComboBox):
                    index = editor.findText(str(value))
                    editor.setCurrentIndex(max(0, index))
                elif isinstance(editor, QLineEdit):
                    editor.setText(str(value or ""))
        finally:
            self._loading_preset_fields = False

    def _rebuild_preset_form(self) -> None:
        while self._preset_form_layout.rowCount():
            self._preset_form_layout.removeRow(0)
        self._current_preset_editors = {}
        for parameter in self._script.parameters:
            if parameter.type == PARAM_BOOL:
                editor = QCheckBox()
                editor.setChecked(bool(parameter.default))
                editor.stateChanged.connect(self._auto_apply_preset)
            elif parameter.type == PARAM_NUMBER:
                editor = QDoubleSpinBox()
                editor.setRange(-1_000_000, 1_000_000)
                editor.setDecimals(2)
                editor.setValue(float(parameter.default or 0))
                editor.valueChanged.connect(self._auto_apply_preset)
            elif parameter.type == PARAM_IMAGE:
                editor = _ImageParameterEditor(parameter.default)
                editor.line_edit().textChanged.connect(self._auto_apply_preset)
            elif parameter.options:
                editor = QComboBox()
                editor.addItems(parameter.options)
                index = editor.findText(str(parameter.default or ""))
                editor.setCurrentIndex(max(0, index))
                editor.currentIndexChanged.connect(self._auto_apply_preset)
            else:
                editor = QLineEdit(str(parameter.default or ""))
                editor.textChanged.connect(self._auto_apply_preset)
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
        old_id = parameter.id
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
        if old_id != parameter.id:
            for preset in self._script.parameter_presets:
                if old_id in preset.values and parameter.id not in preset.values:
                    preset.values[parameter.id] = preset.values.pop(old_id)
                else:
                    preset.values.pop(old_id, None)
        item = self._parameter_list.item(row)
        if item is not None:
            item.setText(f"{parameter.name} ({parameter.id})")
        self._rebuild_preset_form()
        self._load_preset(self._preset_list.currentRow())

    def _auto_apply_parameter(self) -> None:
        if self._loading_parameter_fields:
            return
        self._apply_parameter()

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

    def _add_node_parameter(self) -> None:
        index = len(self._script.variables) + 1
        name = f"node_param_{index}"
        while name in self._script.variables:
            index += 1
            name = f"node_param_{index}"
        self._script.variables[name] = ""
        self._refresh_node_parameters()
        self._node_parameter_list.setCurrentRow(len(self._script.variables) - 1)

    def _apply_node_parameter(self) -> None:
        row = self._node_parameter_list.currentRow()
        items = list(self._script.variables.items())
        if row < 0 or row >= len(items):
            return
        old_name, _old_value = items[row]
        new_name = self._node_parameter_name.text().strip() or old_name
        if new_name != old_name and new_name in self._script.variables:
            return
        new_value = self._parse_node_parameter_value(self._node_parameter_default.text())
        items[row] = (new_name, new_value)
        self._script.variables = dict(items)
        item = self._node_parameter_list.item(row)
        if item is not None:
            item.setText(f"{new_name} = {self._format_node_parameter_value(new_value)}")

    def _auto_apply_node_parameter(self) -> None:
        if self._loading_node_parameter_fields:
            return
        self._apply_node_parameter()

    def _delete_node_parameter(self) -> None:
        row = self._node_parameter_list.currentRow()
        items = list(self._script.variables.items())
        if row < 0 or row >= len(items):
            return
        del items[row]
        self._script.variables = dict(items)
        self._refresh_node_parameters()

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
            elif parameter.type == PARAM_IMAGE and isinstance(editor, _ImageParameterEditor):
                values[parameter.id] = editor.value()
            elif isinstance(editor, QComboBox):
                values[parameter.id] = editor.currentText()
            elif isinstance(editor, QLineEdit):
                values[parameter.id] = editor.text()
        preset.values = values
        item = self._preset_list.item(row)
        if item is not None:
            item.setText(preset.name)

    def _auto_apply_preset(self) -> None:
        if self._loading_preset_fields:
            return
        self._apply_preset()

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

    def _parse_node_parameter_value(self, value: str) -> Any:
        text = value.strip()
        lowered = text.lower()
        if lowered in {"true", "yes", "on"}:
            return True
        if lowered in {"false", "no", "off"}:
            return False
        if not text:
            return ""
        try:
            return float(text) if "." in text else int(text)
        except ValueError:
            return value

    def _format_node_parameter_value(self, value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)


def _comma_items(value: str) -> list[str]:
    return [item.strip() for item in value.replace("\n", ",").split(",") if item.strip()]


def _split_hotkey_keys(value: str) -> list[str]:
    return [
        item.strip()
        for chunk in value.replace(",", "+").split("+")
        for item in [chunk.strip()]
        if item
    ]


def _default_hotkey_from_actions(actions: list[RecordedAction]) -> str:
    keys: list[str] = []
    for action in actions:
        if action.type == HOTKEY:
            keys.extend(action.keys)
        elif action.key:
            keys.append(action.key)
    return "+".join(dict.fromkeys(keys))


def _shift_action_index(action_index: int, removed_indexes: set[int]) -> int:
    removed_before = sum(
        1 for removed_index in removed_indexes if removed_index < action_index
    )
    return action_index - removed_before


def _shift_action_index_after_insert(action_index: int, insert_index: int) -> int:
    if action_index >= insert_index:
        return action_index + 1
    return action_index


def _action_index_values(value: Any) -> list[int]:
    if isinstance(value, str):
        raw_items = [item.strip() for item in value.split(",") if item.strip()]
    elif isinstance(value, list | tuple):
        raw_items = list(value)
    else:
        return []
    indexes: list[int] = []
    for item in raw_items:
        try:
            indexes.append(int(item))
        except (TypeError, ValueError):
            continue
    return indexes


def _graph_port_name(port: Any) -> str:
    name = getattr(port, "name", None)
    if callable(name):
        return str(name() or "")
    if isinstance(name, str):
        return name
    return ""


def _merge_input_count_from_node_data(node_data: dict[str, Any]) -> int:
    count = _safe_int(node_data.get("input_count"), 2)
    for edge in node_data.get("_incoming_edges", []):
        port_name = str(edge.get("target_port") or "")
        if port_name.startswith("in_"):
            count = max(count, _safe_int(port_name.removeprefix("in_"), count))
    return max(2, min(20, count))


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clipboard_pixmap() -> QPixmap | None:
    clipboard = QApplication.clipboard()
    pixmap = clipboard.pixmap()
    if not pixmap.isNull():
        return pixmap
    image = clipboard.image()
    if image.isNull():
        return None
    pixmap = QPixmap.fromImage(image)
    return None if pixmap.isNull() else pixmap


def _is_image_paste_event(event: QEvent) -> bool:
    return (
        event.type() == QEvent.Type.KeyPress
        and event.matches(QKeySequence.StandardKey.Paste)
        and _clipboard_pixmap() is not None
    )


def _focus_accepts_text_paste(widget: QWidget | None) -> bool:
    while widget is not None:
        if isinstance(widget, (QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox)):
            return True
        if isinstance(widget, QComboBox) and widget.isEditable():
            return True
        widget = widget.parentWidget()
    return False


def _replace_anchor_image_from_file(
    anchor: VisualAnchor,
    project_dir: Path,
    parent: QWidget,
) -> bool:
    path, _filter = QFileDialog.getOpenFileName(
        parent,
        "替换锚点图片",
        "",
        "Images (*.png *.jpg *.jpeg *.bmp);;All files (*.*)",
    )
    if not path:
        return False
    target = _anchor_write_path(anchor, project_dir, Path(path).name)
    target.parent.mkdir(parents=True, exist_ok=True)
    if Path(path).resolve() != target.resolve():
        shutil.copyfile(path, target)
    anchor.image_path = _anchor_relative_path(target, project_dir)
    return True


def _replace_anchor_image_from_clipboard(
    anchor: VisualAnchor,
    project_dir: Path,
    parent: QWidget,
) -> bool:
    pixmap = _clipboard_pixmap()
    if pixmap is None:
        QMessageBox.warning(parent, "替换失败", "剪贴板里没有可用图片。")
        return False
    target = _anchor_write_path(anchor, project_dir, f"{anchor.id}_clipboard.png")
    target.parent.mkdir(parents=True, exist_ok=True)
    if not pixmap.save(str(target), "PNG"):
        QMessageBox.warning(parent, "替换失败", f"无法写入图片: {target}")
        return False
    anchor.image_path = _anchor_relative_path(target, project_dir)
    anchor.crop_size = (pixmap.width(), pixmap.height())
    anchor.click_offset_ratio = (0.5, 0.5)
    return True


def _crop_anchor_image_with_selection(
    anchor: VisualAnchor,
    project_dir: Path,
    parent: QWidget,
) -> bool:
    image_path = resolve_anchor_image_path(anchor, project_dir)
    pixmap = QPixmap(str(image_path))
    if pixmap.isNull():
        QMessageBox.warning(parent, "裁剪失败", "图片不可用。")
        return False
    dialog = _CropImageDialog("框选裁剪区域", pixmap, parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    rect = dialog.selected_rect()
    cropped = pixmap.copy(rect)
    if cropped.isNull() or not cropped.save(str(image_path)):
        QMessageBox.warning(parent, "裁剪失败", f"无法写入图片: {image_path}")
        return False
    old_click_x = pixmap.width() * anchor.click_offset_ratio[0]
    old_click_y = pixmap.height() * anchor.click_offset_ratio[1]
    anchor.crop_size = (rect.width(), rect.height())
    anchor.click_offset_ratio = (
        _unit((old_click_x - rect.left()) / max(1, rect.width())),
        _unit((old_click_y - rect.top()) / max(1, rect.height())),
    )
    return True


def _set_anchor_click_point_with_selection(
    anchor: VisualAnchor,
    project_dir: Path,
    parent: QWidget,
) -> bool:
    image_path = resolve_anchor_image_path(anchor, project_dir)
    pixmap = QPixmap(str(image_path))
    if pixmap.isNull():
        QMessageBox.warning(parent, "设置点击点失败", "图片不可用。")
        return False
    dialog = _ClickPointDialog("设置点击点", pixmap, anchor.click_offset_ratio, parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    anchor.crop_size = (pixmap.width(), pixmap.height())
    anchor.click_offset_ratio = dialog.selected_ratio()
    return True


def _anchor_write_path(anchor: VisualAnchor, project_dir: Path, fallback_name: str) -> Path:
    if anchor.image_path:
        return resolve_anchor_image_path(anchor, project_dir)
    target = project_dir / "anchors" / fallback_name
    anchor.image_path = _anchor_relative_path(target, project_dir)
    return target


def _anchor_relative_path(path: Path, project_dir: Path) -> str:
    try:
        return path.resolve().relative_to(project_dir.resolve()).as_posix()
    except ValueError:
        return str(path)


def _unit(value: float) -> float:
    return max(0.0, min(1.0, value))


def _parse_runtime_parameter_default(parameter_type: str, value: str) -> Any:
    if parameter_type == PARAM_BOOL:
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if parameter_type == PARAM_NUMBER:
        try:
            return float(value) if "." in value else int(value)
        except ValueError:
            return 0
    return value


def _expression_literal(value: str) -> str:
    text = value.strip()
    lowered = text.lower()
    if lowered in {"true", "false"}:
        return lowered.title()
    try:
        float(text)
    except ValueError:
        return repr(text)
    return text


def _expression_name(name: str) -> str:
    return name if name.isidentifier() else f"value({name!r})"


def _blank_workflow_data(*, main: bool = True) -> dict[str, Any]:
    start_id = "start_main" if main else "start_subflow"
    end_id = "end_main" if main else "end_subflow"
    return {
        "entry": start_id,
        "nodes": [
            {"id": start_id, "node_kind": NODE_START, "name": "Start", "x": 0, "y": 0},
            {"id": end_id, "node_kind": NODE_END, "name": "End", "x": 260, "y": 0},
        ],
        "edges": [{"source": start_id, "target": end_id, "kind": EDGE_NEXT}],
    }


def _offset_workflow_action_indices(workflow: dict[str, Any], offset: int) -> dict[str, Any]:
    shifted = copy.deepcopy(workflow)
    for node in shifted.get("nodes", []):
        if "action_index" in node:
            node["action_index"] = int(node.get("action_index") or 0) + offset
        if "action_indices" in node:
            node["action_indices"] = [
                index + offset for index in _action_index_values(node.get("action_indices"))
            ]
    return shifted


class _SubflowManagerDialog(QDialog):
    def __init__(
        self,
        script: VisualScript,
        project_dir: Path,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Subflows")
        self.resize(560, 420)
        self._script = script
        self._project_dir = project_dir
        self._list = QListWidget()
        self._name = QLineEdit()
        self._inputs = QLineEdit()
        self._outputs = QLineEdit()
        self._add = QPushButton("Add")
        self._load_script = QPushButton("加载脚本")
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
        buttons.addWidget(self._load_script)
        buttons.addWidget(self._apply)
        buttons.addWidget(self._delete)
        right.addLayout(buttons)
        right.addStretch(1)
        right.addWidget(self._close)
        layout.addLayout(right, 1)

        self._list.currentRowChanged.connect(self._load_row)
        self._add.clicked.connect(self._add_subflow)
        self._load_script.clicked.connect(self._load_script_as_subflow)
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

    def _load_script_as_subflow(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "加载脚本为子流程",
            str(self._project_dir),
            f"Visual Script (*{SCRIPT_FILE_SUFFIX});;JSON (*.json);;All files (*.*)",
        )
        if not path:
            return
        script_path = Path(path)
        try:
            loaded = load_script(script_path)
            copy_project_assets(loaded, script_path.parent, self._project_dir)
        except Exception as exc:  # noqa: BLE001 - show import errors to the user.
            QMessageBox.warning(self, "加载脚本失败", str(exc))
            return
        action_offset = len(self._script.actions)
        workflow = workflow_for_template_import(loaded)
        subflow = WorkflowSubflow(
            id=f"subflow_{uuid.uuid4().hex[:8]}",
            name=script_path.stem,
            workflow=_offset_workflow_action_indices(workflow, action_offset),
        )
        self._script.anchors.extend(loaded.anchors)
        self._script.actions.extend(loaded.actions)
        for parameter in loaded.parameters:
            if all(existing.id != parameter.id for existing in self._script.parameters):
                self._script.parameters.append(parameter)
        self._script.variables.update(loaded.variables)
        self._script.subflows.append(subflow)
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
        subflow = self._script.subflows[row]
        reply = QMessageBox.question(
            self,
            "删除子流程",
            f"确定删除子流程 {subflow.name} 吗？这会同时删除所有引用它的节点。",
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        del self._script.subflows[row]
        self._refresh()


class _KeyboardActionDialog(QDialog):
    def __init__(self, editor: Any, anchor_action_index: int) -> None:
        super().__init__(editor)
        self.setWindowTitle("键盘动作")
        self.resize(520, 420)
        self._editor = editor
        self._anchor_action_index = anchor_action_index
        self._applying_order = False
        self._list = QListWidget()
        self._list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self._list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self._add_button = QPushButton("新增")
        self._edit_button = QPushButton("编辑")
        self._hotkey_button = QPushButton("设置组合键")
        self._delete_button = QPushButton("删除")
        self._up_button = QPushButton("上移")
        self._down_button = QPushButton("下移")
        self._close_button = QPushButton("关闭")

        layout = QVBoxLayout(self)
        layout.addWidget(self._list, 1)
        button_row = QHBoxLayout()
        button_row.addWidget(self._add_button)
        button_row.addWidget(self._edit_button)
        button_row.addWidget(self._hotkey_button)
        button_row.addWidget(self._delete_button)
        button_row.addWidget(self._up_button)
        button_row.addWidget(self._down_button)
        button_row.addStretch(1)
        button_row.addWidget(self._close_button)
        layout.addLayout(button_row)

        self._list.itemDoubleClicked.connect(self._edit_selected)
        self._list.model().rowsMoved.connect(self._apply_list_order)
        self._add_button.clicked.connect(self._add_action)
        self._edit_button.clicked.connect(self._edit_selected)
        self._hotkey_button.clicked.connect(self._set_hotkey)
        self._delete_button.clicked.connect(self._delete_selected)
        self._up_button.clicked.connect(lambda: self._move_selected(-1))
        self._down_button.clicked.connect(lambda: self._move_selected(1))
        self._close_button.clicked.connect(self.accept)
        self._refresh()

    def _refresh(self) -> None:
        self._list.clear()
        indexes = self._editor._keyboard_action_indexes_after(self._anchor_action_index)
        for action_index in indexes:
            item = QListWidgetItem(
                self._editor._keyboard_action_label(action_index, include_delay=True)
            )
            item.setData(Qt.ItemDataRole.UserRole, action_index)
            self._list.addItem(item)
        if not indexes:
            item = QListWidgetItem("没有键盘动作")
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self._list.addItem(item)

    def _selected_action_index(self) -> int | None:
        item = self._list.currentItem()
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole)
        return value if isinstance(value, int) else None

    def _add_action(self) -> None:
        self._editor._add_keyboard_action_after_anchor(self._anchor_action_index)
        self._refresh()

    def _edit_selected(self, *_args: object) -> None:
        action_index = self._selected_action_index()
        if action_index is None:
            return
        self._editor._edit_keyboard_action(action_index)
        self._refresh()

    def _set_hotkey(self) -> None:
        self._editor._set_hotkey_after_anchor(self._anchor_action_index)
        self._refresh()

    def _delete_selected(self) -> None:
        action_index = self._selected_action_index()
        if action_index is None:
            return
        self._editor._delete_keyboard_action(action_index)
        self._refresh()

    def _move_selected(self, offset: int) -> None:
        row = self._list.currentRow()
        target_row = row + offset
        if row < 0 or target_row < 0 or target_row >= self._list.count():
            return
        item = self._list.item(row)
        if item is None or item.data(Qt.ItemDataRole.UserRole) is None:
            return
        self._applying_order = True
        moved = self._list.takeItem(row)
        self._list.insertItem(target_row, moved)
        self._list.setCurrentRow(target_row)
        self._applying_order = False
        self._apply_list_order()

    def _apply_list_order(self, *_args: object) -> None:
        if self._applying_order:
            return
        ordered_indexes: list[int] = []
        for row in range(self._list.count()):
            value = self._list.item(row).data(Qt.ItemDataRole.UserRole)
            if isinstance(value, int):
                ordered_indexes.append(value)
        if ordered_indexes:
            self._editor._reorder_keyboard_actions(
                self._anchor_action_index,
                ordered_indexes,
            )
            self._refresh()


class _WorkflowNodeConfigDialog(QDialog):
    SOURCE_TYPES = [
        ("上游/节点参数", "variable"),
        ("全局参数", "parameter"),
        ("固定值", "literal"),
    ]
    OPERATORS = [
        ("为真", "truthy"),
        ("为假", "falsy"),
        ("等于", "equals"),
        ("不等于", "not_equals"),
        ("包含", "contains"),
        ("不包含", "not_contains"),
        ("大于", "greater_than"),
        ("小于", "less_than"),
        ("大于等于", "greater_or_equal"),
        ("小于等于", "less_or_equal"),
    ]

    def __init__(
        self,
        node: BaseNode,
        script: VisualScript,
        anchors: list[VisualAnchor],
        project_dir: Path,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("节点设置")
        self.resize(520, 420)
        self._node = node
        self._script = script
        self._anchors = anchors
        self._project_dir = project_dir
        self._widgets: dict[str, QWidget] = {}
        self._source_name: QComboBox | None = None
        self._condition_table: QTableWidget | None = None
        self._condition_expression: QPlainTextEdit | None = None

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        name_edit = QLineEdit(node.name())
        self._widgets["name"] = name_edit
        form.addRow("名称", name_edit)

        self._build_fields(form, layout)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        cancel_button = QPushButton("取消")
        ok_button = QPushButton("确定")
        cancel_button.clicked.connect(self.reject)
        ok_button.clicked.connect(self.accept)
        button_row.addWidget(cancel_button)
        button_row.addWidget(ok_button)
        layout.addLayout(button_row)

        self._refresh_source_names()

    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = (form, layout)

    def values(self) -> dict[str, object]:
        values: dict[str, object] = {}
        for key, widget in self._widgets.items():
            if isinstance(widget, QComboBox):
                values[key] = widget.currentData()
                if values[key] is None:
                    values[key] = widget.currentText()
            elif isinstance(widget, QSpinBox):
                values[key] = widget.value()
            elif isinstance(widget, QLineEdit):
                values[key] = widget.text().strip()
        if self._condition_table is not None:
            conditions = self._condition_rows()
            values["conditions"] = json.dumps(conditions, ensure_ascii=False)
            values["condition_expression"] = (
                self._condition_expression.toPlainText().strip()
                if self._condition_expression is not None
                else ""
            )
        return values

    def _node_kind(self) -> str:
        if self._node.has_property("node_kind"):
            return str(self._node.get_property("node_kind") or "")
        if self._node.has_property("action_index"):
            return NODE_ACTION
        return ""

    def _add_action_row(self, form: QFormLayout) -> None:
        selector = QComboBox()
        for index, action in enumerate(self._script.actions):
            selector.addItem(action_label(action, self._script.anchors, index), index)
        current = int(self._node.get_property("action_index") or 0)
        selector.setCurrentIndex(max(0, selector.findData(current)))
        self._widgets["action_index"] = selector
        form.addRow("动作步骤", selector)

    def _add_anchor_row(self, form: QFormLayout) -> None:
        selector = QComboBox()
        for anchor in self._anchors:
            selector.addItem(anchor.name or anchor.id, anchor.id)
        current = str(self._node.get_property("anchor_id") or "")
        selector.setCurrentIndex(max(0, selector.findData(current)))
        self._widgets["anchor_id"] = selector
        form.addRow("图片/窗口锚点", selector)

    def _image_condition_anchor(self) -> VisualAnchor | None:
        anchor_id = str(self._node.get_property("anchor_id") or "")
        return next((anchor for anchor in self._script.anchors if anchor.id == anchor_id), None)

    def _add_image_condition_anchor_rows(self, form: QFormLayout) -> None:
        self._image_condition_image_button = QPushButton()
        self._image_condition_parent_button = QPushButton()
        for button in (
            self._image_condition_image_button,
            self._image_condition_parent_button,
        ):
            button.setMinimumHeight(96)
            button.setIconSize(QSize(144, 88))
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.installEventFilter(self)
        self._image_condition_image_button.clicked.connect(
            self._replace_image_condition_image
        )
        self._image_condition_parent_button.clicked.connect(
            self._choose_image_condition_parent
        )
        self._refresh_image_condition_buttons()
        form.addRow("判断图片", self._image_condition_image_button)
        form.addRow("Parent", self._image_condition_parent_button)

    def _refresh_image_condition_buttons(self) -> None:
        anchor = self._image_condition_anchor()
        image_button = getattr(self, "_image_condition_image_button", None)
        parent_button = getattr(self, "_image_condition_parent_button", None)
        if not isinstance(image_button, QPushButton) or not isinstance(
            parent_button,
            QPushButton,
        ):
            return
        if anchor is None:
            image_button.setText("上传判断图片")
            image_button.setIcon(QIcon())
            image_button.setEnabled(False)
            parent_button.setText("无 Parent")
            parent_button.setIcon(QIcon())
            parent_button.setEnabled(False)
            return
        image_button.setEnabled(True)
        image_button.setIcon(QIcon(_anchor_thumbnail(anchor, self._project_dir)))
        image_button.setText(anchor.name or "上传判断图片")
        parent_anchor = (
            next(
                (
                    item
                    for item in self._script.anchors
                    if item.id == anchor.parent_anchor_id
                ),
                None,
            )
            if anchor.parent_anchor_id
            else None
        )
        parent_button.setEnabled(True)
        parent_button.setIcon(QIcon(_anchor_thumbnail(parent_anchor, self._project_dir)))
        parent_button.setText(parent_anchor.name if parent_anchor else "无 Parent")

    def _replace_image_condition_image(self) -> None:
        anchor = self._image_condition_anchor()
        if anchor is None:
            return
        if _replace_anchor_image_from_file(anchor, self._project_dir, self):
            self._refresh_image_condition_buttons()

    def _paste_replace_image_condition_image(self) -> bool:
        anchor = self._image_condition_anchor()
        if anchor is None:
            return False
        if not _replace_anchor_image_from_clipboard(anchor, self._project_dir, self):
            return False
        self._refresh_image_condition_buttons()
        return True

    def _image_condition_parent_candidates(
        self,
        anchor: VisualAnchor,
    ) -> list[VisualAnchor]:
        parent_ids = {
            item.parent_anchor_id
            for item in self._script.anchors
            if item.parent_anchor_id
        }
        if anchor.parent_anchor_id:
            parent_ids.add(anchor.parent_anchor_id)
        click_anchor_ids = {
            action.anchor_id
            for action in self._script.actions
            if action.type == CLICK_ANCHOR and action.anchor_id
        }
        candidates: list[VisualAnchor] = []
        for item in self._script.anchors:
            if item.id == anchor.id or item.id in click_anchor_ids:
                continue
            if item.id in parent_ids or item.name.lower().startswith("parent"):
                candidates.append(item)
        return candidates

    def _create_image_condition_parent_anchor(self, source_anchor: VisualAnchor) -> VisualAnchor:
        index = 1
        existing_names = {anchor.name for anchor in self._script.anchors}
        while f"parent_{index}" in existing_names:
            index += 1
        anchor = VisualAnchor(
            id=uuid.uuid4().hex[:10],
            name=f"parent_{index}",
            image_path="",
            crop_size=source_anchor.crop_size,
            click_offset_ratio=(0.5, 0.5),
            match_method=source_anchor.match_method,
            threshold=source_anchor.threshold,
            window_title=source_anchor.window_title,
            window_class=source_anchor.window_class,
            window_process=source_anchor.window_process,
        )
        self._script.anchors.append(anchor)
        self._anchors.append(anchor)
        return anchor

    def _paste_replace_image_condition_parent(self) -> bool:
        anchor = self._image_condition_anchor()
        if anchor is None:
            return False
        parent_anchor = (
            next(
                (
                    item
                    for item in self._script.anchors
                    if item.id == anchor.parent_anchor_id
                ),
                None,
            )
            if anchor.parent_anchor_id
            else None
        )
        created_anchor: VisualAnchor | None = None
        if parent_anchor is None:
            parent_anchor = self._create_image_condition_parent_anchor(anchor)
            created_anchor = parent_anchor
            anchor.parent_anchor_id = parent_anchor.id
        if not _replace_anchor_image_from_clipboard(parent_anchor, self._project_dir, self):
            if created_anchor is not None:
                anchor.parent_anchor_id = None
                self._script.anchors = [
                    item for item in self._script.anchors if item.id != created_anchor.id
                ]
                self._anchors = [
                    item for item in self._anchors if item.id != created_anchor.id
                ]
            return False
        self._refresh_image_condition_buttons()
        return True

    def _choose_image_condition_parent(self) -> None:
        anchor = self._image_condition_anchor()
        if anchor is None:
            return
        candidates = self._image_condition_parent_candidates(anchor)
        dialog = _AnchorImagePickerDialog(
            "选择 Parent",
            candidates,
            self._project_dir,
            current_anchor_id=anchor.parent_anchor_id or "",
            allow_none=True,
            action_buttons=[
                ("粘贴新 Parent", "paste_new"),
                ("上传新 Parent", "upload_new"),
            ],
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        requested_action = dialog.requested_action()
        if requested_action == "paste_new":
            if self._paste_replace_image_condition_parent():
                self._refresh_image_condition_buttons()
            return
        if requested_action == "upload_new":
            parent_anchor = self._create_image_condition_parent_anchor(anchor)
            anchor.parent_anchor_id = parent_anchor.id
            if not _replace_anchor_image_from_file(parent_anchor, self._project_dir, self):
                anchor.parent_anchor_id = None
                self._script.anchors = [
                    item for item in self._script.anchors if item.id != parent_anchor.id
                ]
                self._anchors = [item for item in self._anchors if item.id != parent_anchor.id]
                return
            self._refresh_image_condition_buttons()
            return
        anchor.parent_anchor_id = dialog.selected_anchor_id() or None
        self._refresh_image_condition_buttons()

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 - Qt override name.
        if (
            watched is getattr(self, "_image_condition_image_button", None)
            and _is_image_paste_event(event)
        ):
            if self._paste_replace_image_condition_image():
                event.accept()
                return True
        if (
            watched is getattr(self, "_image_condition_parent_button", None)
            and _is_image_paste_event(event)
        ):
            if self._paste_replace_image_condition_parent():
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if (
            self._node_kind() == "image_condition"
            and _is_image_paste_event(event)
            and not _focus_accepts_text_paste(QApplication.focusWidget())
        ):
            if QApplication.focusWidget() is getattr(
                self,
                "_image_condition_parent_button",
                None,
            ):
                if self._paste_replace_image_condition_parent():
                    event.accept()
                    return
            if self._paste_replace_image_condition_image():
                event.accept()
                return
        super().keyPressEvent(event)

    def _add_source_rows(self, form: QFormLayout) -> None:
        source_type = QComboBox()
        for label, value in self.SOURCE_TYPES:
            source_type.addItem(label, value)
        current_type = str(self._node.get_property("source_type") or "parameter")
        source_type.setCurrentIndex(max(0, source_type.findData(current_type)))
        source_name = QComboBox()
        source_name.setEditable(True)
        source_name.setCurrentText(str(self._node.get_property("source_name") or ""))
        source_type.currentIndexChanged.connect(self._refresh_source_names)
        self._widgets["source_type"] = source_type
        self._widgets["source_name"] = source_name
        self._source_name = source_name
        form.addRow("判断来源", source_type)
        form.addRow("参数名/输入名", source_name)

    def _refresh_source_names(self) -> None:
        source_name = self._source_name
        if source_name is None:
            return
        current_text = source_name.currentText()
        source_name.blockSignals(True)
        source_name.clear()
        source_type_widget = self._widgets.get("source_type")
        source_type = (
            source_type_widget.currentData()
            if isinstance(source_type_widget, QComboBox)
            else "parameter"
        )
        if source_type == "parameter":
            for parameter in self._script.parameters:
                source_name.addItem(parameter.name or parameter.id, parameter.id)
        elif source_type == "variable":
            for variable_name in self._script.variables:
                source_name.addItem(variable_name, variable_name)
        source_name.setCurrentText(current_text)
        source_name.blockSignals(False)

    def _add_operator_row(self, form: QFormLayout) -> None:
        selector = QComboBox()
        for label, value in self.OPERATORS:
            selector.addItem(label, value)
        current = str(self._node.get_property("operator") or "truthy")
        selector.setCurrentIndex(max(0, selector.findData(current)))
        self._widgets["operator"] = selector
        form.addRow("判断方式", selector)

    def _add_condition_group(self, layout: QVBoxLayout) -> None:
        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(["连接", "来源", "参数名/输入名", "判断", "值"])
        table.setMinimumHeight(170)
        self._condition_table = table
        layout.addWidget(QLabel("条件"))
        layout.addWidget(table)

        button_row = QHBoxLayout()
        add_button = QPushButton("增加条件")
        delete_button = QPushButton("删除条件")
        add_button.clicked.connect(self._add_condition_row)
        delete_button.clicked.connect(self._delete_condition_row)
        button_row.addWidget(add_button)
        button_row.addWidget(delete_button)
        button_row.addStretch(1)
        layout.addLayout(button_row)

        expression = QPlainTextEdit()
        expression.setPlaceholderText("例如: 是否开启万界楼 and 等级 >= 3")
        expression.setMinimumHeight(82)
        self._condition_expression = expression
        layout.addWidget(QLabel("条件表达式"))
        layout.addWidget(expression)

        existing_rows = self._conditions_from_node()
        if not existing_rows:
            existing_rows = [
                {
                    "join": "and",
                    "source_type": str(self._node.get_property("source_type") or "parameter"),
                    "source_name": str(self._node.get_property("source_name") or ""),
                    "operator": str(self._node.get_property("operator") or "truthy"),
                    "value": str(self._node.get_property("value") or ""),
                }
            ]
        for row in existing_rows:
            self._add_condition_row(row)
        saved_expression = str(self._node.get_property("condition_expression") or "").strip()
        expression.setPlainText(saved_expression or self._build_condition_expression())
        table.cellChanged.connect(lambda _row, _col: self._sync_condition_expression())

    def _conditions_from_node(self) -> list[dict[str, str]]:
        raw_value = (
            self._node.get_property("conditions")
            if self._node.has_property("conditions")
            else ""
        )
        if isinstance(raw_value, list):
            return [dict(item) for item in raw_value if isinstance(item, dict)]
        if isinstance(raw_value, str) and raw_value.strip():
            try:
                parsed = json.loads(raw_value)
            except json.JSONDecodeError:
                return []
            if isinstance(parsed, list):
                return [dict(item) for item in parsed if isinstance(item, dict)]
        return []

    def _add_condition_row(self, data: dict[str, str] | None = None) -> None:
        table = self._condition_table
        if table is None:
            return
        table.blockSignals(True)
        row = table.rowCount()
        table.insertRow(row)
        data = data or {
            "join": "and",
            "source_type": "parameter",
            "source_name": "",
            "operator": "truthy",
            "value": "",
        }
        join_selector = QComboBox()
        join_selector.addItem("AND", "and")
        join_selector.addItem("OR", "or")
        join_selector.setCurrentIndex(max(0, join_selector.findData(data.get("join", "and"))))
        join_selector.setEnabled(row > 0)
        source_type = QComboBox()
        for label, value in self.SOURCE_TYPES:
            source_type.addItem(label, value)
        source_type.setCurrentIndex(
            max(0, source_type.findData(data.get("source_type", "parameter")))
        )
        source_name = QComboBox()
        source_name.setEditable(True)
        operator = QComboBox()
        for label, value in self.OPERATORS:
            operator.addItem(label, value)
        operator.setCurrentIndex(max(0, operator.findData(data.get("operator", "truthy"))))
        value_item = QTableWidgetItem(str(data.get("value") or ""))
        table.setCellWidget(row, 0, join_selector)
        table.setCellWidget(row, 1, source_type)
        table.setCellWidget(row, 2, source_name)
        table.setCellWidget(row, 3, operator)
        table.setItem(row, 4, value_item)
        self._refresh_condition_source_names(row, str(data.get("source_name") or ""))
        for widget in (join_selector, source_type, source_name, operator):
            if isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self._sync_condition_expression)
                widget.currentTextChanged.connect(self._sync_condition_expression)
        source_type.currentIndexChanged.connect(
            lambda _index, table_row=row: self._refresh_condition_source_names(table_row)
        )
        table.blockSignals(False)

    def _delete_condition_row(self) -> None:
        table = self._condition_table
        if table is None:
            return
        row = table.currentRow()
        if row < 0:
            row = table.rowCount() - 1
        if row < 0:
            return
        table.removeRow(row)
        if table.rowCount():
            first_join = table.cellWidget(0, 0)
            if isinstance(first_join, QComboBox):
                first_join.setEnabled(False)
        self._sync_condition_expression()

    def _refresh_condition_source_names(self, row: int, current_text: str = "") -> None:
        table = self._condition_table
        if table is None:
            return
        source_type = table.cellWidget(row, 1)
        source_name = table.cellWidget(row, 2)
        if not isinstance(source_type, QComboBox) or not isinstance(source_name, QComboBox):
            return
        current = current_text or source_name.currentText()
        source_name.blockSignals(True)
        source_name.clear()
        if source_type.currentData() == "parameter":
            for parameter in self._script.parameters:
                source_name.addItem(parameter.name or parameter.id, parameter.id)
        elif source_type.currentData() == "variable":
            for variable_name in self._script.variables:
                source_name.addItem(variable_name, variable_name)
        source_name.setCurrentText(current)
        source_name.blockSignals(False)

    def _condition_rows(self) -> list[dict[str, str]]:
        table = self._condition_table
        if table is None:
            return []
        rows: list[dict[str, str]] = []
        for row in range(table.rowCount()):
            join_selector = table.cellWidget(row, 0)
            source_type = table.cellWidget(row, 1)
            source_name = table.cellWidget(row, 2)
            operator = table.cellWidget(row, 3)
            value_item = table.item(row, 4)
            join_value = (
                join_selector.currentData() if isinstance(join_selector, QComboBox) else "and"
            )
            source_type_value = (
                source_type.currentData() if isinstance(source_type, QComboBox) else "parameter"
            )
            source_name_value = (
                source_name.currentText() if isinstance(source_name, QComboBox) else ""
            )
            operator_value = (
                operator.currentData() if isinstance(operator, QComboBox) else "truthy"
            )
            rows.append(
                {
                    "join": str(join_value),
                    "source_type": str(source_type_value),
                    "source_name": str(source_name_value),
                    "operator": str(operator_value),
                    "value": value_item.text().strip() if value_item is not None else "",
                }
            )
        return rows

    def _sync_condition_expression(self) -> None:
        if self._condition_expression is None:
            return
        self._condition_expression.setPlainText(self._build_condition_expression())

    def _build_condition_expression(self) -> str:
        parts: list[str] = []
        for index, condition in enumerate(self._condition_rows()):
            expression = self._single_condition_expression(condition)
            if not expression:
                continue
            if index > 0:
                parts.append(str(condition.get("join") or "and"))
            parts.append(expression)
        return " ".join(parts)

    def _single_condition_expression(self, condition: dict[str, str]) -> str:
        name = str(condition.get("source_name") or "").strip()
        operator = str(condition.get("operator") or "truthy")
        value = str(condition.get("value") or "").strip()
        if not name:
            return ""
        left = (
            _expression_name(name)
            if str(condition.get("source_type") or "") != "literal"
            else repr(name)
        )
        if operator == "truthy":
            return left
        if operator == "falsy":
            return f"not {left}"
        if operator == "equals":
            return f"{left} == {_expression_literal(value)}"
        if operator == "not_equals":
            return f"{left} != {_expression_literal(value)}"
        if operator == "contains":
            return f"{_expression_literal(value)} in {left}"
        if operator == "not_contains":
            return f"{_expression_literal(value)} not in {left}"
        operator_map = {
            "greater_than": ">",
            "less_than": "<",
            "greater_or_equal": ">=",
            "less_or_equal": "<=",
        }
        return f"{left} {operator_map.get(operator, '==')} {_expression_literal(value)}"

    def _add_line_row(self, form: QFormLayout, key: str, label: str) -> None:
        editor = QLineEdit(str(self._node.get_property(key) or ""))
        self._widgets[key] = editor
        form.addRow(label, editor)

    def _add_int_row(
        self,
        form: QFormLayout,
        key: str,
        label: str,
        minimum: int,
        maximum: int,
    ) -> None:
        editor = QSpinBox()
        editor.setRange(minimum, maximum)
        editor.setValue(int(self._node.get_property(key) or 0))
        self._widgets[key] = editor
        form.addRow(label, editor)

    def _add_subflow_row(self, form: QFormLayout) -> None:
        selector = QComboBox()
        for subflow in self._script.subflows:
            selector.addItem(subflow.name, subflow.id)
        current = str(self._node.get_property("subflow_id") or "")
        selector.setCurrentIndex(max(0, selector.findData(current)))
        self._widgets["subflow_id"] = selector
        form.addRow("子流程", selector)


class _WorkflowActionNodeConfigDialog(_WorkflowNodeConfigDialog):
    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = layout
        self._add_action_row(form)


class _WorkflowImageConditionNodeConfigDialog(_WorkflowNodeConfigDialog):
    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = layout
        self._add_image_condition_anchor_rows(form)
        self._add_int_row(form, "timeout_ms", "超时 ms", 0, 600_000)
        self._add_int_row(form, "retry_ms", "重试间隔 ms", 0, 60_000)


class _WorkflowActivateWindowNodeConfigDialog(_WorkflowNodeConfigDialog):
    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = layout
        self._add_anchor_row(form)
        self._add_int_row(form, "timeout_ms", "超时 ms", 0, 600_000)
        self._add_int_row(form, "retry_ms", "重试间隔 ms", 0, 60_000)


class _WorkflowConditionNodeConfigDialog(_WorkflowNodeConfigDialog):
    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = form
        self._add_condition_group(layout)


class _WorkflowLoopNodeConfigDialog(_WorkflowNodeConfigDialog):
    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = layout
        self._add_int_row(form, "loop_count", "循环次数", 0, 100_000)


class _WorkflowSwitchNodeConfigDialog(_WorkflowNodeConfigDialog):
    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = layout
        self._add_source_rows(form)
        self._add_line_row(form, "case_1_value", "分支 1 值")
        self._add_line_row(form, "case_2_value", "分支 2 值")
        self._add_line_row(form, "case_3_value", "分支 3 值")


class _WorkflowWaitNodeConfigDialog(_WorkflowNodeConfigDialog):
    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = layout
        self._add_int_row(form, "wait_ms", "等待时间 ms", 0, 600_000)


class _WorkflowSubflowNodeConfigDialog(_WorkflowNodeConfigDialog):
    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = layout
        self._add_subflow_row(form)
        self._add_line_row(form, "input_mapping", "输入映射")
        self._add_line_row(form, "output_mapping", "输出映射")


class _WorkflowSetVariableNodeConfigDialog(_WorkflowNodeConfigDialog):
    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = layout
        self._add_line_row(form, "variable_name", "写入节点参数")
        self._add_source_rows(form)
        self._add_line_row(form, "value", "固定值")


class _WorkflowStartNodeConfigDialog(_WorkflowNodeConfigDialog):
    pass


class _WorkflowEndNodeConfigDialog(_WorkflowNodeConfigDialog):
    pass


class _WorkflowMergeNodeConfigDialog(_WorkflowNodeConfigDialog):
    def _build_fields(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        _ = layout
        self._add_int_row(form, "input_count", "入口数量", 2, 20)


WORKFLOW_NODE_CONFIG_DIALOGS: dict[str, type[_WorkflowNodeConfigDialog]] = {
    NODE_ACTION: _WorkflowActionNodeConfigDialog,
    "action": _WorkflowActionNodeConfigDialog,
    "image_condition": _WorkflowImageConditionNodeConfigDialog,
    NODE_ACTIVATE_WINDOW: _WorkflowActivateWindowNodeConfigDialog,
    NODE_CONDITION: _WorkflowConditionNodeConfigDialog,
    NODE_LOOP: _WorkflowLoopNodeConfigDialog,
    NODE_SWITCH: _WorkflowSwitchNodeConfigDialog,
    "wait": _WorkflowWaitNodeConfigDialog,
    NODE_SUBFLOW: _WorkflowSubflowNodeConfigDialog,
    NODE_SET_VARIABLE: _WorkflowSetVariableNodeConfigDialog,
    NODE_START: _WorkflowStartNodeConfigDialog,
    NODE_END: _WorkflowEndNodeConfigDialog,
    "merge": _WorkflowMergeNodeConfigDialog,
}


def _workflow_node_config_dialog_class(
    node: BaseNode,
) -> type[_WorkflowNodeConfigDialog]:
    if node.has_property("action_index"):
        return _WorkflowActionNodeConfigDialog
    node_kind = (
        str(node.get_property("node_kind") or "")
        if node.has_property("node_kind")
        else ""
    )
    return WORKFLOW_NODE_CONFIG_DIALOGS.get(node_kind, _WorkflowNodeConfigDialog)


class WorkflowEditorWindow(QWidget):
    inline_record_failed = Signal(str)
    inline_stop_requested = Signal()
    inline_log = Signal(str)
    operation_started = Signal()

    def __init__(
        self,
        script: VisualScript,
        project_dir: Path,
        crop_size: int = DEFAULT_CROP_SIZE,
        on_saved: Callable[[], None] | None = None,
        on_save_requested: Callable[[], bool] | None = None,
        on_new_workflow: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("toolPanel")
        self.setWindowTitle("流程图编辑")
        self.resize(1280, 780)
        self._script = script
        self._project_dir = project_dir
        self._crop_size = crop_size
        self._on_saved = on_saved
        self._on_save_requested = on_save_requested
        self._on_new_workflow = on_new_workflow
        self._panning = False
        self._last_pan_pos = None
        self._active_workflow_target = "main"
        self._selected_graph_node = None
        self._debug_stop = threading.Event()
        self._debug_thread: _WorkflowDebugThread | None = None
        self._inline_recorder: RecorderSession | None = None
        self._inline_recording = False
        self._inline_record_start_index = 0
        self._inline_record_source_node: BaseNode | None = None
        self._loading_node_fields = False
        self._loading_anchor_relation_fields = False
        self._loading_flow_parameter_fields = False
        self._canvas_left_press_selection: set[str] = set()
        self._inline_recording_control = _RecordingControlWindow()
        self._inline_recording_control.stop_requested.connect(self.inline_stop_requested.emit)
        self._debug_control = _RecordingControlWindow()
        self._debug_control.stop_requested.connect(self._stop_debug_run)
        self._recognition_overlay = _RecognitionOverlay()
        self._range_selector = _RangeSelectorOverlay()
        self._expanded_subflow_nodes: dict[str, list[BaseNode]] = {}
        self._expanded_subflow_ids: dict[str, str] = {}
        self._expanded_visual_node_ids: set[str] = set()
        self._graph_nodes_by_workflow: dict[str, dict[str, BaseNode]] = {}
        self._node_debug_colors: dict[int, tuple[tuple[int, int, int], Any]] = {}
        self._selected_anchor_id = ""
        self._selected_parent_anchor_id = ""
        self._pending_search_region_anchor_id = ""
        self._pending_search_region_frame: tuple[tuple[int, int], tuple[int, int]] | None = None

        self._step_selector = QComboBox()
        self._step_detail = QPlainTextEdit()
        self._anchor_select_button = QPushButton("选择图片资源")
        self._anchor_preview = _ImagePreviewWidget("未选择图片资源", "图片资源预览")
        self._anchor_preview.set_actions(
            [("替换图片", "replace"), ("框选裁剪", "crop"), ("点击点", "click_point")]
        )
        self._anchor_detail = QPlainTextEdit()
        self._anchor_detail.setVisible(False)
        self._anchor_search_region_button = QPushButton("无取图范围")
        self._anchor_search_region_select_button = QPushButton("框选")
        self._anchor_search_region_clear_button = QPushButton("清空")
        self._anchor_parent_button = QPushButton("无 Parent")
        self._anchor_parent_choose_button = QPushButton("选择")
        self._anchor_parent_clear_button = QPushButton("清空")
        self._anchor_parent_threshold = QDoubleSpinBox()
        self._anchor_parent_threshold.setRange(0.01, 1.0)
        self._anchor_parent_threshold.setSingleStep(0.01)
        self._anchor_parent_threshold.setDecimals(2)
        self._anchor_parent_method = QComboBox()
        self._anchor_parent_method.addItems(list(MATCH_METHODS))
        self._anchor_parent_pad_left = QSpinBox()
        self._anchor_parent_pad_top = QSpinBox()
        self._anchor_parent_pad_right = QSpinBox()
        self._anchor_parent_pad_bottom = QSpinBox()
        for spin_box in (
            self._anchor_parent_pad_left,
            self._anchor_parent_pad_top,
            self._anchor_parent_pad_right,
            self._anchor_parent_pad_bottom,
        ):
            spin_box.setRange(0, 5000)
            spin_box.setSingleStep(10)
        self._anchor_after_list = QListWidget()
        self._anchor_add_after_button = QPushButton("添加 after")
        self._anchor_remove_after_button = QPushButton("删除 after")
        self._keyboard_action_list = QListWidget()
        self._anchor_replace_button = QPushButton("替换图片")
        self._anchor_crop_button = QPushButton("框选裁剪")
        self._anchor_click_point_button = QPushButton("点击点")
        self._workflow_target_selector = QComboBox()
        self._debug_status = QLabel("调试未运行")
        self._debug_log = QPlainTextEdit()
        self._debug_log.setReadOnly(True)
        self._debug_log.setPlaceholderText("流程调试日志")
        self._debug_log_clear_button = QPushButton("清空日志")

        self._workflow_graph = NodeGraph()
        self._workflow_graph.set_acyclic(False)
        self._workflow_graph.set_pipe_style(PipeLayoutEnum.STRAIGHT.value)
        for node_class in (
            _WorkflowActionNode,
            _WorkflowConditionNode,
            _WorkflowSwitchNode,
            _WorkflowStartNode,
            _WorkflowEndNode,
            _WorkflowWaitNode,
            _WorkflowImageConditionNode,
            _WorkflowActivateWindowNode,
            _WorkflowLoopNode,
            _WorkflowMergeNode,
            _WorkflowSubflowNode,
            _WorkflowSetVariableNode,
        ):
            self._workflow_graph.register_node(node_class)
        self._workflow_graph_widget = self._workflow_graph.widget
        self._workflow_graph.viewer().viewport().installEventFilter(self)
        for widget in (
            self._anchor_select_button,
            self._anchor_parent_button,
            self._anchor_parent_choose_button,
            self._anchor_parent_clear_button,
            self._anchor_parent_threshold,
            self._anchor_parent_method,
            self._anchor_parent_pad_left,
            self._anchor_parent_pad_top,
            self._anchor_parent_pad_right,
            self._anchor_parent_pad_bottom,
            self._anchor_after_list,
            self._anchor_add_after_button,
            self._anchor_remove_after_button,
            self._anchor_replace_button,
            self._anchor_crop_button,
            self._anchor_click_point_button,
        ):
            widget.installEventFilter(self)
            widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._new_workflow_button = QPushButton("新建流程")
        self._generate_button = QPushButton("重新生成")
        self._clear_workflow_button = QPushButton("清空流程")
        self._reload_workflow_button = QPushButton("重载流程")
        self._save_button = QPushButton("保存流程")
        self._apply_timeout_edges_button = QPushButton("应用超时连线")
        self._delete_selection_button = QPushButton("删除选中")
        self._parameters_button = QPushButton("参数")
        self._subflows_button = QPushButton("子流程")
        self._load_subflow_script_button = QPushButton("加载子流程")
        self._expand_subflow_button = QPushButton("进入子流程")
        self._collapse_subflow_button = QPushButton("返回主流程")
        self._validate_button = QPushButton("校验")
        self._debug_run_button = QPushButton("调试运行")
        self._debug_stop_button = QPushButton("停止调试")
        self._inline_record_button = QPushButton("录制小段")
        self._quick_verify_button = QPushButton("验证选中区域")
        self._node_name = QLineEdit()
        self._node_action_selector = QComboBox()
        self._node_action_name = QLineEdit()
        self._node_action_delay = QSpinBox()
        self._node_action_delay.setRange(0, 600_000)
        self._node_action_delay.setSuffix(" ms")
        self._node_anchor_selector = QComboBox()
        self._node_anchor_name = QLineEdit()
        self._node_anchor_threshold = QDoubleSpinBox()
        self._node_anchor_threshold.setRange(0.01, 1.0)
        self._node_anchor_threshold.setSingleStep(0.01)
        self._node_anchor_threshold.setDecimals(2)
        self._node_anchor_method = QComboBox()
        self._node_anchor_method.addItems(list(MATCH_METHODS))
        self._node_source_type = QComboBox()
        self._node_source_type.addItem("全局参数", "parameter")
        self._node_source_type.addItem("节点参数", "variable")
        self._node_source_type.addItem("固定值", "literal")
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
        self._node_input_count = QSpinBox()
        self._node_input_count.setRange(2, 20)
        self._node_loop_count = QSpinBox()
        self._node_loop_count.setRange(0, 100_000)
        self._node_subflow_selector = QComboBox()
        self._node_input_mapping = QLineEdit()
        self._node_output_mapping = QLineEdit()
        self._node_variable_name = QLineEdit()
        self._flow_parameter_list = QListWidget()
        self._flow_parameter_id = QLineEdit()
        self._flow_parameter_name = QLineEdit()
        self._flow_parameter_type = QComboBox()
        self._flow_parameter_type.addItems([PARAM_BOOL, PARAM_STRING, PARAM_NUMBER, PARAM_IMAGE])
        self._flow_parameter_default = QLineEdit()
        self._flow_parameter_default_browse = QPushButton("选择图片")
        self._flow_parameter_default_row = QWidget()
        flow_parameter_default_layout = QHBoxLayout(self._flow_parameter_default_row)
        flow_parameter_default_layout.setContentsMargins(0, 0, 0, 0)
        flow_parameter_default_layout.addWidget(self._flow_parameter_default, 1)
        flow_parameter_default_layout.addWidget(self._flow_parameter_default_browse)
        self._flow_parameter_options = QLineEdit()
        self._flow_parameter_description = QLineEdit()
        self._flow_parameter_add = QPushButton("新增参数")
        self._flow_parameter_delete = QPushButton("删除参数")
        self._apply_node_button = QPushButton("应用节点")
        self._copy_button = QPushButton("复制")
        self._paste_button = QPushButton("粘贴")
        self._auto_layout_button = QPushButton("自动排版")
        self._subflow_from_selection_button = QPushButton("生成子流程")
        self._undo_subflow_button = QPushButton("撤销子流程")
        self._undo_subflow_button.setEnabled(False)
        self._copied_nodes: list[dict[str, Any]] = []
        self._last_subflow_conversion_undo: dict[str, Any] | None = None

        self._build_layout()
        self._connect_signals()
        self.inline_record_failed.connect(self._fail_inline_segment_recording)
        self.inline_stop_requested.connect(self._stop_inline_segment_recording)
        self.inline_log.connect(self._update_debug_status)
        self._refresh_resources()
        self._refresh_workflow_targets()
        if not self._script.workflow.get("nodes") and not self._script.settings.get(
            "workflow_edited"
        ):
            self._script.workflow = build_linear_workflow(self._script)
        self._render_workflow()
        self._debug_stop_button.setEnabled(False)
        self._inline_record_button.setEnabled(True)
        self._quick_verify_button.setEnabled(True)
        self._debug_status.setMinimumWidth(120)
        QShortcut(QKeySequence("Delete"), self, activated=self._delete_graph_selection)
        QShortcut(QKeySequence("Ctrl+C"), self, activated=self._copy_selected_nodes)
        QShortcut(QKeySequence("Ctrl+V"), self, activated=self._paste_image_or_nodes)
        QShortcut(QKeySequence("Alt+Left"), self, activated=self._return_to_main_workflow)

    def _build_layout(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        title_row = QHBoxLayout()
        title_row.addWidget(self._new_workflow_button)
        title = QLabel("流程图")
        title.setObjectName("panelTitle")
        title_row.addWidget(title)
        title_row.addWidget(QLabel("当前流程"))
        title_row.addWidget(self._workflow_target_selector)
        title_row.addStretch(1)
        title_row.addWidget(self._debug_status)
        title_row.addWidget(self._debug_run_button)
        title_row.addWidget(self._debug_stop_button)
        title_row.addWidget(self._inline_record_button)
        title_row.addWidget(self._quick_verify_button)
        title_row.addWidget(self._parameters_button)
        title_row.addWidget(self._subflows_button)
        title_row.addWidget(self._load_subflow_script_button)
        title_row.addWidget(self._subflow_from_selection_button)
        title_row.addWidget(self._undo_subflow_button)
        title_row.addWidget(self._expand_subflow_button)
        title_row.addWidget(self._collapse_subflow_button)
        title_row.addWidget(self._copy_button)
        title_row.addWidget(self._paste_button)
        title_row.addWidget(self._auto_layout_button)
        title_row.addWidget(self._validate_button)
        title_row.addWidget(self._generate_button)
        title_row.addWidget(self._clear_workflow_button)
        title_row.addWidget(self._reload_workflow_button)
        title_row.addWidget(self._save_button)
        title_row.addWidget(self._apply_timeout_edges_button)
        title_row.addWidget(self._delete_selection_button)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self._resource_panel())
        center_panel = QWidget()
        center_layout = QVBoxLayout(center_panel)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(6)
        center_layout.addWidget(self._workflow_graph_widget, 1)
        debug_log_header = QHBoxLayout()
        debug_log_header.addWidget(QLabel("调试日志"))
        debug_log_header.addStretch(1)
        debug_log_header.addWidget(self._debug_log_clear_button)
        center_layout.addLayout(debug_log_header)
        self._debug_log.setMaximumHeight(160)
        center_layout.addWidget(self._debug_log)
        splitter.addWidget(center_panel)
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

        self._step_detail.setVisible(False)
        self._keyboard_action_list.setMaximumHeight(130)
        self._anchor_detail.setReadOnly(True)
        self._anchor_detail.setMaximumHeight(0)
        self._anchor_search_region_button.setMinimumHeight(34)
        self._anchor_search_region_select_button.setMaximumWidth(64)
        self._anchor_search_region_clear_button.setMaximumWidth(64)
        self._anchor_parent_button.setMinimumHeight(116)
        self._anchor_parent_button.setIconSize(QSize(144, 88))
        self._anchor_parent_choose_button.setMinimumHeight(24)
        self._anchor_parent_choose_button.setMaximumWidth(64)
        self._anchor_parent_clear_button.setMinimumHeight(24)
        self._anchor_parent_clear_button.setMaximumWidth(64)
        self._anchor_parent_threshold.setValue(DEFAULT_THRESHOLD)
        self._anchor_after_list.setViewMode(QListWidget.ViewMode.IconMode)
        self._anchor_after_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._anchor_after_list.setMovement(QListWidget.Movement.Static)
        self._anchor_after_list.setSpacing(8)
        self._anchor_after_list.setIconSize(QSize(144, 88))
        self._anchor_after_list.setGridSize(QSize(170, 132))
        self._anchor_after_list.setMinimumHeight(142)
        self._anchor_after_list.setMaximumHeight(180)
        self._anchor_preview.setMinimumSize(160, 120)

        layout.addWidget(QLabel("节点名称"))
        layout.addWidget(self._step_selector)
        layout.addWidget(QLabel("取图范围"))
        layout.addWidget(self._anchor_search_region_button)
        region_button_row = QHBoxLayout()
        region_button_row.addWidget(self._anchor_search_region_select_button)
        region_button_row.addWidget(self._anchor_search_region_clear_button)
        region_button_row.addStretch(1)
        layout.addLayout(region_button_row)
        layout.addWidget(QLabel("当前图片"))
        layout.addWidget(self._anchor_select_button)
        layout.addWidget(self._anchor_preview)
        anchor_buttons = QHBoxLayout()
        anchor_buttons.addWidget(self._anchor_replace_button)
        anchor_buttons.addWidget(self._anchor_crop_button)
        anchor_buttons.addWidget(self._anchor_click_point_button)
        layout.addLayout(anchor_buttons)
        layout.addWidget(QLabel("After"))
        layout.addWidget(self._anchor_after_list)
        after_buttons = QHBoxLayout()
        after_buttons.addWidget(self._anchor_add_after_button)
        after_buttons.addWidget(self._anchor_remove_after_button)
        layout.addLayout(after_buttons)
        layout.addWidget(QLabel("键盘动作"))
        layout.addWidget(self._keyboard_action_list)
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
            ("鼠标移动", "move_action"),
            ("图片判断", "image_condition"),
            ("窗口置前", "activate_window"),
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
        self._node_property_label = QLabel("节点属性")
        self._flow_parameter_label = QLabel("流程参数")
        layout.addWidget(self._node_property_label)
        properties_form = QFormLayout()
        self._node_property_form = properties_form
        properties_form.addRow("名称", self._node_name)
        properties_form.addRow("动作", self._node_action_selector)
        properties_form.addRow("动作名称", self._node_action_name)
        properties_form.addRow("延迟时间", self._node_action_delay)
        properties_form.addRow("锚点", self._node_anchor_selector)
        properties_form.addRow("锚点别名", self._node_anchor_name)
        properties_form.addRow("阈值", self._node_anchor_threshold)
        properties_form.addRow("识别方式", self._node_anchor_method)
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
        properties_form.addRow("入口数量", self._node_input_count)
        properties_form.addRow("循环次数", self._node_loop_count)
        properties_form.addRow("子流程", self._node_subflow_selector)
        properties_form.addRow("输入映射", self._node_input_mapping)
        properties_form.addRow("输出映射", self._node_output_mapping)
        properties_form.addRow("变量名", self._node_variable_name)
        layout.addLayout(properties_form)
        layout.addWidget(self._apply_node_button)
        self._node_property_widgets = [
            self._node_property_label,
            self._node_name,
            self._node_action_selector,
            self._node_action_name,
            self._node_action_delay,
            self._node_anchor_selector,
            self._node_anchor_name,
            self._node_anchor_threshold,
            self._node_anchor_method,
            self._node_source_type,
            self._node_source_name,
            self._node_operator,
            self._node_value,
            self._node_case_1_value,
            self._node_case_2_value,
            self._node_case_3_value,
            self._node_wait_ms,
            self._node_timeout_ms,
            self._node_retry_ms,
            self._node_input_count,
            self._node_loop_count,
            self._node_subflow_selector,
            self._node_input_mapping,
            self._node_output_mapping,
            self._node_variable_name,
            self._apply_node_button,
        ]
        layout.addWidget(self._flow_parameter_label)
        layout.addWidget(self._flow_parameter_list)
        self._flow_parameter_form = QFormLayout()
        self._flow_parameter_form.addRow("Id", self._flow_parameter_id)
        self._flow_parameter_form.addRow("Name", self._flow_parameter_name)
        self._flow_parameter_form.addRow("Type", self._flow_parameter_type)
        self._flow_parameter_form.addRow("Default", self._flow_parameter_default_row)
        self._flow_parameter_form.addRow("Options", self._flow_parameter_options)
        self._flow_parameter_form.addRow("Description", self._flow_parameter_description)
        layout.addLayout(self._flow_parameter_form)
        flow_parameter_buttons = QHBoxLayout()
        flow_parameter_buttons.addWidget(self._flow_parameter_add)
        flow_parameter_buttons.addWidget(self._flow_parameter_delete)
        layout.addLayout(flow_parameter_buttons)
        self._flow_parameter_widgets = [
            self._flow_parameter_label,
            self._flow_parameter_list,
            self._flow_parameter_id,
            self._flow_parameter_name,
            self._flow_parameter_type,
            self._flow_parameter_default_row,
            self._flow_parameter_default,
            self._flow_parameter_options,
            self._flow_parameter_description,
            self._flow_parameter_add,
            self._flow_parameter_delete,
        ]
        layout.addStretch(1)
        scroll.setWidget(inner)
        outer_layout.addWidget(scroll)
        return panel

    def _connect_signals(self) -> None:
        self._new_workflow_button.clicked.connect(self._new_workflow)
        self._generate_button.clicked.connect(self._regenerate_workflow)
        self._clear_workflow_button.clicked.connect(self._clear_workflow_graph)
        self._reload_workflow_button.clicked.connect(self._reload_workflow_graph)
        self._save_button.clicked.connect(self._save_workflow)
        self._apply_timeout_edges_button.clicked.connect(self._apply_timeout_edges)
        self._delete_selection_button.clicked.connect(self._delete_graph_selection)
        self._parameters_button.clicked.connect(self._open_parameter_manager)
        self._subflows_button.clicked.connect(self._add_empty_subflow_node)
        self._load_subflow_script_button.clicked.connect(self._load_script_as_subflow_node)
        self._expand_subflow_button.clicked.connect(self._enter_selected_subflow)
        self._collapse_subflow_button.clicked.connect(self._return_to_main_workflow)
        self._validate_button.clicked.connect(self._validate_workflow)
        self._debug_run_button.clicked.connect(self._start_debug_run)
        self._debug_stop_button.clicked.connect(self._stop_debug_run)
        self._debug_log_clear_button.clicked.connect(self._clear_debug_log)
        self._inline_record_button.clicked.connect(self._start_inline_segment_recording)
        self._quick_verify_button.clicked.connect(self._verify_selected_node)
        self._copy_button.clicked.connect(self._copy_selected_nodes)
        self._paste_button.clicked.connect(self._paste_nodes)
        self._auto_layout_button.clicked.connect(self._auto_layout_workflow)
        self._subflow_from_selection_button.clicked.connect(self._create_subflow_from_selection)
        self._undo_subflow_button.clicked.connect(self._undo_last_subflow_conversion)
        self._workflow_target_selector.currentIndexChanged.connect(self._change_workflow_target)
        self._step_selector.currentIndexChanged.connect(self._refresh_step_detail)
        self._flow_parameter_list.currentRowChanged.connect(self._load_flow_parameter)
        self._flow_parameter_add.clicked.connect(self._add_flow_parameter)
        self._flow_parameter_delete.clicked.connect(self._delete_flow_parameter)
        self._flow_parameter_default_browse.clicked.connect(
            self._choose_flow_parameter_default_image
        )
        self._flow_parameter_id.textChanged.connect(self._auto_apply_flow_parameter)
        self._flow_parameter_name.textChanged.connect(self._auto_apply_flow_parameter)
        self._flow_parameter_type.currentIndexChanged.connect(self._auto_apply_flow_parameter)
        self._flow_parameter_type.currentIndexChanged.connect(
            self._refresh_flow_parameter_default_image_button
        )
        self._flow_parameter_default.textChanged.connect(self._auto_apply_flow_parameter)
        self._flow_parameter_options.textChanged.connect(self._auto_apply_flow_parameter)
        self._flow_parameter_description.textChanged.connect(self._auto_apply_flow_parameter)
        self._anchor_select_button.clicked.connect(self._choose_anchor_resource)
        self._keyboard_action_list.itemDoubleClicked.connect(
            self._edit_keyboard_action_from_list
        )
        self._anchor_search_region_select_button.clicked.connect(
            self._select_anchor_search_region
        )
        self._anchor_search_region_clear_button.clicked.connect(self._clear_anchor_search_region)
        self._range_selector.selected.connect(self._set_selected_anchor_search_region)
        self._range_selector.cancelled.connect(self._cancel_anchor_search_region_selection)
        self._anchor_parent_choose_button.clicked.connect(self._choose_parent_anchor)
        self._anchor_parent_clear_button.clicked.connect(self._clear_selected_anchor_parent)
        self._anchor_parent_threshold.valueChanged.connect(
            self._apply_selected_parent_anchor_settings
        )
        self._anchor_parent_method.currentTextChanged.connect(
            self._apply_selected_parent_anchor_settings
        )
        for spin_box in (
            self._anchor_parent_pad_left,
            self._anchor_parent_pad_top,
            self._anchor_parent_pad_right,
            self._anchor_parent_pad_bottom,
        ):
            spin_box.valueChanged.connect(self._apply_selected_parent_search_padding)
        self._anchor_add_after_button.clicked.connect(self._add_selected_anchor_after)
        self._anchor_remove_after_button.clicked.connect(self._remove_selected_anchor_after)
        self._anchor_after_list.itemClicked.connect(self._replace_after_anchor_from_list)
        self._anchor_replace_button.clicked.connect(self._replace_selected_anchor_image)
        self._anchor_crop_button.clicked.connect(self._crop_selected_anchor_image)
        self._anchor_click_point_button.clicked.connect(self._set_selected_anchor_click_point)
        self._anchor_preview.action_requested.connect(self._handle_anchor_preview_action)
        self._apply_node_button.clicked.connect(self._apply_selected_node_properties)
        self._node_name.editingFinished.connect(self._auto_apply_node_properties)
        self._node_action_selector.currentIndexChanged.connect(self._auto_apply_node_properties)
        self._node_action_name.editingFinished.connect(self._auto_apply_node_properties)
        self._node_action_delay.valueChanged.connect(self._auto_apply_node_properties)
        self._node_anchor_selector.currentIndexChanged.connect(self._auto_apply_node_properties)
        self._node_anchor_name.editingFinished.connect(self._auto_apply_node_properties)
        self._node_anchor_threshold.valueChanged.connect(self._auto_apply_node_properties)
        self._node_anchor_method.currentTextChanged.connect(self._auto_apply_node_properties)
        self._node_source_type.currentIndexChanged.connect(self._auto_apply_node_properties)
        self._node_source_name.currentTextChanged.connect(self._auto_apply_node_properties)
        self._node_operator.currentIndexChanged.connect(self._auto_apply_node_properties)
        self._node_value.editingFinished.connect(self._auto_apply_node_properties)
        self._node_case_1_value.editingFinished.connect(self._auto_apply_node_properties)
        self._node_case_2_value.editingFinished.connect(self._auto_apply_node_properties)
        self._node_case_3_value.editingFinished.connect(self._auto_apply_node_properties)
        self._node_wait_ms.valueChanged.connect(self._auto_apply_node_properties)
        self._node_timeout_ms.valueChanged.connect(self._auto_apply_node_properties)
        self._node_retry_ms.valueChanged.connect(self._auto_apply_node_properties)
        self._node_input_count.valueChanged.connect(self._auto_apply_node_properties)
        self._node_loop_count.valueChanged.connect(self._auto_apply_node_properties)
        self._node_subflow_selector.currentIndexChanged.connect(self._auto_apply_node_properties)
        self._node_input_mapping.editingFinished.connect(self._auto_apply_node_properties)
        self._node_output_mapping.editingFinished.connect(self._auto_apply_node_properties)
        self._node_variable_name.editingFinished.connect(self._auto_apply_node_properties)
        self._workflow_graph.node_selected.connect(self._on_node_selected)
        self._workflow_graph.node_selection_changed.connect(self._on_node_selection_changed)

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 - Qt override name.
        if watched is self._anchor_parent_button:
            if (
                event.type() == QEvent.Type.MouseButtonDblClick
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._anchor_parent_button.setFocus()
                QTimer.singleShot(0, self._choose_parent_anchor)
                event.accept()
                return True
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._anchor_parent_button.setFocus()
        if watched is self._anchor_parent_button and _is_image_paste_event(event):
            if self._paste_replace_active_image():
                event.accept()
                return True
        if watched in {
            self._anchor_select_button,
            self._anchor_parent_button,
            self._anchor_parent_choose_button,
            self._anchor_parent_clear_button,
            self._anchor_after_list,
            self._anchor_add_after_button,
            self._anchor_remove_after_button,
            self._anchor_replace_button,
            self._anchor_crop_button,
            self._anchor_click_point_button,
        } and _is_image_paste_event(event):
            if self._paste_replace_active_image():
                event.accept()
                return True
        viewport = self._workflow_graph.viewer().viewport()
        if watched is viewport:
            if (
                event.type() == QEvent.Type.MouseButtonDblClick
                and event.button() == Qt.MouseButton.LeftButton
            ):
                QTimer.singleShot(0, self._open_selected_node_window)
                return False
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.RightButton
            ):
                global_pos = viewport.mapToGlobal(event.position().toPoint())
                QTimer.singleShot(0, lambda pos=global_pos: self._open_anchor_action_menu(pos))
                return False
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._canvas_left_press_selection = {
                    node.id for node in self._workflow_graph.selected_nodes()
                }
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
            if (
                event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
                and not self._panning
            ):
                before_selection = set(self._canvas_left_press_selection)
                self._canvas_left_press_selection = set()
                clicked_item = self._workflow_graph.viewer().itemAt(
                    event.position().toPoint()
                )
                QTimer.singleShot(
                    0,
                    lambda before=before_selection, has_item=clicked_item is not None: (
                        self._show_canvas_properties_if_no_selection(
                            before,
                            clicked_graph_item=has_item,
                        )
                    ),
                )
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
        if self._workflow_target_selector.findData(self._active_workflow_target) < 0:
            self._active_workflow_target = str(
                self._workflow_target_selector.currentData() or "main"
            )
        self._sync_node_editor_choices()

    def _current_workflow_data(self) -> dict[str, Any]:
        target_id = self._workflow_target_selector.currentData() or "main"
        return self._workflow_data_for_target(target_id)

    def _set_current_workflow_data(self, workflow: dict[str, Any]) -> None:
        self._set_workflow_data_for_target(self._active_workflow_target, workflow)

    def _workflow_data_for_target(self, target_id: str) -> dict[str, Any]:
        if target_id == "main":
            return self._script.workflow
        subflow = next((item for item in self._script.subflows if item.id == target_id), None)
        return subflow.workflow if subflow is not None else {"entry": "", "nodes": [], "edges": []}

    def _set_workflow_data_for_target(self, target_id: str, workflow: dict[str, Any]) -> None:
        if target_id == "main":
            self._script.workflow = workflow
            return
        subflow = next((item for item in self._script.subflows if item.id == target_id), None)
        if subflow is not None:
            subflow.workflow = workflow

    def _persist_current_workflow(self) -> None:
        self._persist_expanded_subflows()
        self._set_current_workflow_data(self._workflow_from_graph())

    def _script_copy_with_workflow(self, workflow: dict[str, Any]) -> VisualScript:
        script = copy.deepcopy(self._script)
        target_id = self._workflow_target_selector.currentData() or "main"
        if target_id == "main":
            script.workflow = workflow
        else:
            subflow = next((item for item in script.subflows if item.id == target_id), None)
            if subflow is not None:
                subflow.workflow = workflow
            script.workflow = {
                "entry": "start_debug_subflow",
                "nodes": [
                    {"id": "start_debug_subflow", "node_kind": NODE_START, "name": "Start"},
                    {
                        "id": "run_debug_subflow",
                        "node_kind": "subflow",
                        "subflow_id": target_id,
                        "name": "Debug Subflow",
                    },
                    {"id": "end_debug_subflow", "node_kind": NODE_END, "name": "End"},
                ],
                "edges": [
                    {
                        "source": "start_debug_subflow",
                        "target": "run_debug_subflow",
                        "kind": EDGE_NEXT,
                    },
                    {
                        "source": "run_debug_subflow",
                        "target": "end_debug_subflow",
                        "kind": EDGE_SUCCESS,
                    },
                ],
            }
        script.settings["workflow_edited"] = True
        return script

    def _sync_node_editor_choices(self) -> None:
        current_action = self._node_action_selector.currentData()
        current_anchor = self._node_anchor_selector.currentData()
        current_subflow = self._node_subflow_selector.currentData()
        current_source = self._node_source_name.currentText()
        self._node_action_selector.blockSignals(True)
        self._node_anchor_selector.blockSignals(True)
        self._node_subflow_selector.blockSignals(True)
        self._node_source_name.blockSignals(True)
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
        if current_action is not None:
            index = self._node_action_selector.findData(current_action)
            if index >= 0:
                self._node_action_selector.setCurrentIndex(index)
        if current_anchor is not None:
            index = self._node_anchor_selector.findData(current_anchor)
            if index >= 0:
                self._node_anchor_selector.setCurrentIndex(index)
        if current_subflow is not None:
            index = self._node_subflow_selector.findData(current_subflow)
            if index >= 0:
                self._node_subflow_selector.setCurrentIndex(index)
        if current_source:
            index = self._node_source_name.findText(current_source)
            if index >= 0:
                self._node_source_name.setCurrentIndex(index)
        self._node_action_selector.blockSignals(False)
        self._node_anchor_selector.blockSignals(False)
        self._node_subflow_selector.blockSignals(False)
        self._node_source_name.blockSignals(False)

    def _refresh_resources(self) -> None:
        self._step_selector.blockSignals(True)
        self._step_selector.clear()
        for index, action in enumerate(self._script.actions):
            self._step_selector.addItem(action_label(action, self._script.anchors, index), index)
        self._step_selector.blockSignals(False)
        self._ensure_selected_anchor()
        self._update_anchor_select_button()
        self._refresh_step_detail()
        self._refresh_anchor_detail()
        self._sync_node_editor_choices()

    def _ensure_selected_anchor(self) -> None:
        anchor_ids = {anchor.id for anchor in self._script.anchors}
        if self._selected_anchor_id in anchor_ids:
            return
        anchors = self._anchors_for_current_workflow()
        self._selected_anchor_id = anchors[0].id if anchors else ""

    def _update_anchor_select_button(self) -> None:
        anchor = self._anchor_by_id(self._selected_anchor_id)
        self._anchor_select_button.setText((anchor.name or anchor.id) if anchor else "选择图片资源")

    def _update_anchor_search_region_button(self, anchor: VisualAnchor | None) -> None:
        if anchor is None or anchor.search_region_ratio is None:
            self._anchor_search_region_button.setText("无取图范围")
            self._anchor_search_region_button.setToolTip("")
            self._anchor_search_region_clear_button.setEnabled(False)
            return
        text = _format_search_region_ratio(anchor.search_region_ratio)
        self._anchor_search_region_button.setText(text)
        self._anchor_search_region_button.setToolTip(text)
        self._anchor_search_region_clear_button.setEnabled(True)

    def _update_parent_anchor_button(self) -> None:
        anchor = self._anchor_by_id(self._selected_parent_anchor_id)
        self._anchor_parent_button.setText((anchor.name or anchor.id) if anchor else "无 Parent")
        self._anchor_parent_button.setIcon(QIcon(_anchor_thumbnail(anchor, self._project_dir)))
        has_parent = anchor is not None
        self._anchor_parent_threshold.setEnabled(has_parent)
        self._anchor_parent_method.setEnabled(has_parent)
        self._anchor_parent_threshold.blockSignals(True)
        self._anchor_parent_method.blockSignals(True)
        try:
            self._anchor_parent_threshold.setValue(
                anchor.threshold if anchor is not None else DEFAULT_THRESHOLD
            )
            self._anchor_parent_method.setCurrentText(
                anchor.match_method if anchor is not None else MATCH_OPENCV_TEMPLATE
            )
        finally:
            self._anchor_parent_threshold.blockSignals(False)
            self._anchor_parent_method.blockSignals(False)

    def _update_parent_search_padding_fields(self, anchor: VisualAnchor | None) -> None:
        has_parent = anchor is not None and bool(anchor.parent_anchor_id)
        padding = anchor.parent_search_padding if anchor is not None else None
        values = padding or (0, 0, 0, 0)
        spin_boxes = (
            self._anchor_parent_pad_left,
            self._anchor_parent_pad_top,
            self._anchor_parent_pad_right,
            self._anchor_parent_pad_bottom,
        )
        for spin_box, value in zip(spin_boxes, values, strict=True):
            spin_box.setEnabled(has_parent)
            spin_box.blockSignals(True)
            try:
                spin_box.setValue(int(value))
            finally:
                spin_box.blockSignals(False)

    def _refresh_step_detail(self) -> None:
        index = self._step_selector.currentData()
        if index is None or index < 0 or index >= len(self._script.actions):
            self._step_detail.setPlainText("没有可用步骤")
            self._refresh_keyboard_action_list("step")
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
        self._refresh_keyboard_action_list("step")

    def _choose_anchor_resource(self) -> None:
        anchors = self._anchors_for_current_workflow()
        if not anchors:
            QMessageBox.information(self, "图片资源", "当前流程没有可选择的图片资源。")
            return
        dialog = _AnchorImagePickerDialog(
            "选择图片资源",
            anchors,
            self._project_dir,
            current_anchor_id=self._selected_anchor_id,
            parent=self,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._select_anchor_resource(dialog.selected_anchor_id())

    def _choose_parent_anchor(self) -> None:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        anchors = self._parent_anchor_candidates(
            exclude_anchor_id=anchor.id,
            current_parent_id=anchor.parent_anchor_id or "",
        )
        dialog = _AnchorImagePickerDialog(
            "选择 Parent",
            anchors,
            self._project_dir,
            current_anchor_id=anchor.parent_anchor_id or "",
            allow_none=True,
            action_buttons=[
                ("粘贴新 Parent", "paste_new"),
                ("上传新 Parent", "upload_new"),
            ],
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        requested_action = dialog.requested_action()
        if requested_action == "paste_new":
            parent_anchor = self._create_parent_from_clipboard(anchor)
            if parent_anchor is None:
                return
            self._selected_parent_anchor_id = parent_anchor.id
            self._set_selected_anchor_parent(parent_anchor.id)
            self._refresh_anchor_detail()
            return
        if requested_action == "upload_new":
            parent_anchor = self._create_parent_from_file(anchor)
            if parent_anchor is None:
                return
            self._selected_parent_anchor_id = parent_anchor.id
            self._set_selected_anchor_parent(parent_anchor.id)
            self._refresh_anchor_detail()
            return
        self._selected_parent_anchor_id = dialog.selected_anchor_id()
        self._set_selected_anchor_parent(self._selected_parent_anchor_id)
        self._refresh_anchor_detail()

    def _active_image_anchor_for_paste(self) -> tuple[VisualAnchor | None, bool]:
        focus = QApplication.focusWidget()
        if focus in {self._anchor_parent_button, self._anchor_parent_choose_button}:
            anchor = self._selected_preview_anchor()
            if anchor is None:
                return None, False
            parent_anchor = self._anchor_by_id(anchor.parent_anchor_id or "")
            if parent_anchor is not None:
                return parent_anchor, False
            parent_anchor = self._create_parent_anchor_for(anchor)
            anchor.parent_anchor_id = parent_anchor.id
            self._selected_parent_anchor_id = parent_anchor.id
            return parent_anchor, True
        if (
            focus
            in {
                self._anchor_after_list,
                self._anchor_add_after_button,
                self._anchor_remove_after_button,
            }
            or self._anchor_after_list.isAncestorOf(focus)
        ):
            item = self._anchor_after_list.currentItem()
            if item is not None:
                return self._anchor_by_id(str(item.data(Qt.ItemDataRole.UserRole + 1) or "")), False
            anchor = self._selected_preview_anchor()
            if anchor is None:
                return None, False
            return self._create_after_anchor_for(anchor), True
        return self._selected_preview_anchor(), False

    def _focus_is_left_image_area(self) -> bool:
        focus = QApplication.focusWidget()
        if focus is None:
            return False
        image_widgets = {
            self._anchor_parent_button,
            self._anchor_parent_choose_button,
            self._anchor_select_button,
            self._anchor_after_list,
            self._anchor_replace_button,
            self._anchor_crop_button,
            self._anchor_click_point_button,
        }
        if focus in image_widgets:
            return True
        return self._anchor_preview is focus or self._anchor_preview.isAncestorOf(focus)

    def _paste_replace_active_image(self) -> bool:
        if _focus_accepts_text_paste(QApplication.focusWidget()):
            return False
        anchor, created_for_paste = self._active_image_anchor_for_paste()
        if anchor is None:
            return False
        if not _replace_anchor_image_from_clipboard(anchor, self._project_dir, self):
            if created_for_paste and anchor.name.startswith("after_"):
                self._remove_after_anchor_for_paste_failure(anchor.id)
            elif created_for_paste:
                for script_anchor in self._script.anchors:
                    if script_anchor.parent_anchor_id == anchor.id:
                        script_anchor.parent_anchor_id = None
                self._remove_anchor_resource(anchor.id)
            return False
        self._refresh_anchor_detail()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"已粘贴替换图片: {anchor.name}")
        return True

    def _paste_image_or_nodes(self) -> None:
        if _clipboard_pixmap() is not None and self._focus_is_left_image_area():
            if self._paste_replace_active_image():
                return
        self._paste_nodes()

    def _select_anchor_resource(self, anchor_id: str) -> None:
        if self._anchor_by_id(anchor_id) is None:
            return
        self._selected_anchor_id = anchor_id
        self._update_anchor_select_button()
        self._refresh_anchor_detail()

    def _select_anchor_search_region(self) -> None:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        try:
            frame = capture_for_anchor(anchor)
        except Exception as exc:  # noqa: BLE001 - selecting a range should show the failure.
            QMessageBox.warning(self, "无法框选", str(exc))
            return
        height, width = frame.image.shape[:2]
        self._pending_search_region_anchor_id = anchor.id
        self._pending_search_region_frame = (frame.origin, (width, height))
        geometry = QRect(frame.origin[0], frame.origin[1], width, height)
        window = self.window()
        if window is not None:
            window.hide()
        QTimer.singleShot(120, lambda: self._range_selector.start(geometry))

    def _set_selected_anchor_search_region(
        self,
        screen_rect: tuple[int, int, int, int],
    ) -> None:
        self._show_after_range_selection()
        anchor = self._anchor_by_id(self._pending_search_region_anchor_id)
        frame_info = self._pending_search_region_frame
        self._pending_search_region_anchor_id = ""
        self._pending_search_region_frame = None
        if anchor is None or frame_info is None:
            return
        origin, frame_size = frame_info
        local_rect = (
            screen_rect[0] - origin[0],
            screen_rect[1] - origin[1],
            screen_rect[2],
            screen_rect[3],
        )
        anchor.search_region_ratio = search_region_ratio_from_rect(local_rect, frame_size)
        anchor.parent_anchor_id = None
        anchor.parent_search_padding = None
        self._commit_anchor_relation_change("已更新取图范围")
        self._refresh_anchor_detail()

    def _clear_anchor_search_region(self) -> None:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        anchor.search_region_ratio = None
        self._commit_anchor_relation_change("已清空取图范围")
        self._refresh_anchor_detail()

    def _cancel_anchor_search_region_selection(self) -> None:
        self._pending_search_region_anchor_id = ""
        self._pending_search_region_frame = None
        self._show_after_range_selection()

    def _show_after_range_selection(self) -> None:
        window = self.window()
        if window is not None and not window.isVisible():
            window.show()
            window.raise_()
            window.activateWindow()

    def _anchor_by_id(self, anchor_id: str) -> VisualAnchor | None:
        return next((item for item in self._script.anchors if item.id == anchor_id), None)

    def _selected_node_uses_anchor_as_image_condition(self, anchor_id: str) -> bool:
        node = self._selected_graph_node
        if node is None or not node.has_property("node_kind"):
            return False
        return (
            str(node.get_property("node_kind") or "") == "image_condition"
            and str(node.get_property("anchor_id") or "") == anchor_id
        )

    def _click_anchor_ids(self) -> set[str]:
        return {
            action.anchor_id
            for action in self._script.actions
            if action.type == CLICK_ANCHOR and action.anchor_id
        }

    def _parent_anchor_candidates(
        self,
        *,
        exclude_anchor_id: str = "",
        current_parent_id: str = "",
    ) -> list[VisualAnchor]:
        parent_ids = {
            anchor.parent_anchor_id
            for anchor in self._script.anchors
            if anchor.parent_anchor_id
        }
        if current_parent_id:
            parent_ids.add(current_parent_id)
        click_anchor_ids = self._click_anchor_ids()
        candidates: list[VisualAnchor] = []
        for anchor in self._script.anchors:
            if anchor.id == exclude_anchor_id or anchor.id in click_anchor_ids:
                continue
            if anchor.id in parent_ids or anchor.name.lower().startswith("parent"):
                candidates.append(anchor)
        return candidates

    def _create_parent_anchor_for(self, source_anchor: VisualAnchor) -> VisualAnchor:
        index = 1
        existing_names = {anchor.name for anchor in self._script.anchors}
        while f"parent_{index}" in existing_names:
            index += 1
        anchor = VisualAnchor(
            id=uuid.uuid4().hex[:10],
            name=f"parent_{index}",
            image_path="",
            crop_size=source_anchor.crop_size,
            click_offset_ratio=(0.5, 0.5),
            match_method=source_anchor.match_method,
            threshold=source_anchor.threshold,
            window_title=source_anchor.window_title,
            window_class=source_anchor.window_class,
            window_process=source_anchor.window_process,
        )
        source_index = next(
            (
                index
                for index, item in enumerate(self._script.anchors)
                if item.id == source_anchor.id
            ),
            len(self._script.anchors) - 1,
        )
        self._script.anchors.insert(source_index, anchor)
        return anchor

    def _remove_anchor_resource(self, anchor_id: str) -> None:
        self._script.anchors = [anchor for anchor in self._script.anchors if anchor.id != anchor_id]

    def _create_parent_from_clipboard(self, source_anchor: VisualAnchor) -> VisualAnchor | None:
        parent_anchor = self._create_parent_anchor_for(source_anchor)
        if not _replace_anchor_image_from_clipboard(parent_anchor, self._project_dir, self):
            self._remove_anchor_resource(parent_anchor.id)
            return None
        return parent_anchor

    def _create_parent_from_file(self, source_anchor: VisualAnchor) -> VisualAnchor | None:
        parent_anchor = self._create_parent_anchor_for(source_anchor)
        if not _replace_anchor_image_from_file(parent_anchor, self._project_dir, self):
            self._remove_anchor_resource(parent_anchor.id)
            return None
        return parent_anchor

    def _create_after_anchor_for(self, source_anchor: VisualAnchor) -> VisualAnchor | None:
        action_index = self._click_action_index_for_anchor(source_anchor.id)
        if action_index is None:
            return None
        index = 1
        existing_names = {anchor.name for anchor in self._script.anchors}
        while f"after_{index}" in existing_names:
            index += 1
        after_anchor = VisualAnchor(
            id=uuid.uuid4().hex[:10],
            name=f"after_{index}",
            image_path="",
            crop_size=source_anchor.crop_size,
            click_offset_ratio=(0.5, 0.5),
            match_method=source_anchor.match_method,
            threshold=source_anchor.threshold,
            window_title=source_anchor.window_title,
            window_class=source_anchor.window_class,
            window_process=source_anchor.window_process,
        )
        source_index = next(
            (
                index
                for index, item in enumerate(self._script.anchors)
                if item.id == source_anchor.id
            ),
            len(self._script.anchors) - 1,
        )
        self._script.anchors.insert(source_index + 1, after_anchor)
        action = self._script.actions[action_index]
        check_index = len(action.post_checks) + 1
        action.post_checks.append(
            {
                "id": f"post_{check_index}",
                "name": after_anchor.name,
                "anchor_id": after_anchor.id,
                "edge": EDGE_SUCCESS,
            }
        )
        return after_anchor

    def _remove_after_anchor_for_paste_failure(self, after_anchor_id: str) -> None:
        self._remove_anchor_resource(after_anchor_id)
        for action in self._script.actions:
            action.post_checks = [
                post_check
                for post_check in action.post_checks
                if str(post_check.get("anchor_id") or "") != after_anchor_id
            ]
            for index, post_check in enumerate(action.post_checks, start=1):
                post_check["id"] = f"post_{index}"

    def _paste_replace_parent_for_selected_anchor(self) -> bool:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return False
        parent_anchor = self._anchor_by_id(anchor.parent_anchor_id or "")
        if parent_anchor is None:
            parent_anchor = self._create_parent_anchor_for(anchor)
            anchor.parent_anchor_id = parent_anchor.id
            self._selected_parent_anchor_id = parent_anchor.id
        if not _replace_anchor_image_from_clipboard(parent_anchor, self._project_dir, self):
            return False
        self._refresh_anchor_detail()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"已粘贴替换 Parent: {parent_anchor.name}")
        return True

    def _anchors_for_current_workflow(self) -> list[VisualAnchor]:
        workflow = (
            self._workflow_from_graph()
            if hasattr(self, "_workflow_graph") and self._workflow_graph.all_nodes()
            else self._current_workflow_data()
        )
        anchor_ids: set[str] = set()
        for node in workflow.get("nodes", []):
            node_anchor_id = str(node.get("anchor_id") or "")
            if node_anchor_id:
                anchor_ids.add(node_anchor_id)
            for action_index in self._node_action_indices(node):
                if not 0 <= action_index < len(self._script.actions):
                    continue
                action = self._script.actions[action_index]
                if action.anchor_id:
                    anchor_ids.add(action.anchor_id)
                    anchor = self._anchor_by_id(action.anchor_id)
                    if anchor is not None and anchor.parent_anchor_id:
                        anchor_ids.add(anchor.parent_anchor_id)
                for post_check in action.post_checks:
                    post_anchor_id = str(post_check.get("anchor_id") or "")
                    if post_anchor_id:
                        anchor_ids.add(post_anchor_id)
        if self._selected_anchor_id:
            anchor_ids.add(self._selected_anchor_id)
        anchors = [anchor for anchor in self._script.anchors if anchor.id in anchor_ids]
        return anchors or list(self._script.anchors)

    def _refresh_anchor_detail(self) -> None:
        anchor_id = self._selected_anchor_id
        anchor = next((item for item in self._script.anchors if item.id == anchor_id), None)
        if anchor is None:
            self._anchor_preview.set_preview_text("没有图片资源")
            self._anchor_detail.setPlainText("")
            self._refresh_keyboard_action_list("anchor")
            self._refresh_anchor_relation_fields(None, None)
            self._update_anchor_search_region_button(None)
            self._anchor_replace_button.setEnabled(False)
            self._anchor_crop_button.setEnabled(False)
            self._anchor_click_point_button.setEnabled(False)
            return
        self._anchor_replace_button.setEnabled(True)
        self._anchor_crop_button.setEnabled(True)
        self._anchor_click_point_button.setEnabled(True)
        if not anchor.image_path:
            self._anchor_preview.set_preview_text("点击图片区域替换图片")
        else:
            path = resolve_anchor_image_path(anchor, self._project_dir)
            pixmap = QPixmap(str(path))
            if pixmap.isNull():
                self._anchor_preview.set_preview_text("图片不可用，点击替换")
            else:
                self._anchor_preview.set_preview_pixmap(pixmap)
        detail_lines = [
            f"名称: {anchor.name}",
            f"路径: {anchor.image_path}",
            f"识别: {anchor.match_method}",
            f"阈值: {anchor.threshold:.2f}",
            f"取图范围: {_format_search_region_ratio(anchor.search_region_ratio)}",
            f"父锚点: {anchor.parent_anchor_id or ''}",
            f"Parent 扩展: {anchor.parent_search_padding or ''}",
            f"窗口: {anchor.window_process or ''} {anchor.window_title or ''}".strip(),
        ]
        self._anchor_detail.setPlainText("\n".join(detail_lines))
        self._refresh_anchor_relation_fields(anchor, self._click_action_index_for_anchor(anchor.id))
        self._refresh_keyboard_action_list("anchor")

    def _refresh_anchor_relation_fields(
        self,
        anchor: VisualAnchor | None,
        action_index: int | None,
    ) -> None:
        self._loading_anchor_relation_fields = True
        try:
            parent_enabled = anchor is not None
            after_enabled = anchor is not None and action_index is not None
            self._anchor_search_region_button.setEnabled(parent_enabled)
            self._anchor_search_region_select_button.setEnabled(parent_enabled)
            self._anchor_parent_button.setEnabled(parent_enabled)
            self._anchor_parent_choose_button.setEnabled(parent_enabled)
            self._anchor_parent_clear_button.setEnabled(
                parent_enabled and bool(anchor.parent_anchor_id if anchor is not None else "")
            )
            self._anchor_after_list.setEnabled(after_enabled)
            self._anchor_add_after_button.setEnabled(after_enabled)
            self._anchor_remove_after_button.setEnabled(after_enabled)
            self._anchor_after_list.clear()
            if anchor is None:
                self._selected_parent_anchor_id = ""
                self._update_anchor_search_region_button(None)
                self._update_parent_anchor_button()
                self._update_parent_search_padding_fields(None)
                return
            self._selected_parent_anchor_id = anchor.parent_anchor_id or ""
            self._update_anchor_search_region_button(anchor)
            self._update_parent_anchor_button()
            self._update_parent_search_padding_fields(anchor)
            if action_index is None:
                return
            action = self._script.actions[action_index]
            for post_index, post_check in enumerate(action.post_checks):
                post_anchor_id = str(post_check.get("anchor_id") or "")
                label = anchor_display_name(post_anchor_id, self._script.anchors)
                post_anchor = self._anchor_by_id(post_anchor_id)
                item = QListWidgetItem(
                    QIcon(_anchor_thumbnail(post_anchor, self._project_dir)),
                    f"{post_index + 1}. {post_check.get('name') or label}",
                )
                item.setData(Qt.ItemDataRole.UserRole, post_index)
                item.setData(Qt.ItemDataRole.UserRole + 1, post_anchor_id)
                self._anchor_after_list.addItem(item)
        finally:
            self._loading_anchor_relation_fields = False

    def _refresh_keyboard_action_list(self, source: str) -> None:
        self._keyboard_action_list.clear()
        entries = (
            self._keyboard_action_entries_for_current_step()
            if source == "step"
            else self._keyboard_action_entries_for_current_anchor()
        )
        if not entries:
            item = QListWidgetItem("没有键盘动作")
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self._keyboard_action_list.addItem(item)
            return
        for action_index, label in entries:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, action_index)
            self._keyboard_action_list.addItem(item)

    def _keyboard_action_entries_for_current_step(self) -> list[tuple[int, str]]:
        step_index = self._step_selector.currentData()
        if (
            step_index is not None
            and 0 <= step_index < len(self._script.actions)
            and self._keyboard_action_indexes_after(step_index)
        ):
            return [
                (index, self._keyboard_action_label(index))
                for index in self._keyboard_action_indexes_after(step_index)
            ]
        return []

    def _keyboard_action_entries_for_current_anchor(self) -> list[tuple[int, str]]:
        anchor_id = str(self._selected_anchor_id or "")
        if not anchor_id:
            return []
        entries: list[tuple[int, str]] = []
        for index, action in enumerate(self._script.actions):
            if action.anchor_id != anchor_id:
                continue
            for keyboard_index in self._keyboard_action_indexes_after(index):
                entries.append((keyboard_index, self._keyboard_action_label(keyboard_index)))
        return entries

    def _keyboard_action_label(self, action_index: int, *, include_delay: bool = False) -> str:
        action = self._script.actions[action_index]
        label = action_label(action, self._script.anchors, action_index)
        if include_delay:
            return f"{label}    延迟 {action.delay_ms} ms"
        return label

    def _edit_keyboard_action_from_list(self, item: QListWidgetItem) -> None:
        value = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(value, int):
            return
        self._edit_keyboard_action(value)

    def _set_selected_anchor_parent(self, parent_id: str) -> None:
        if self._loading_anchor_relation_fields:
            return
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        anchor.parent_anchor_id = parent_id or None
        if not parent_id:
            anchor.parent_search_padding = None
        self._commit_anchor_relation_change("已更新 parent")

    def _apply_selected_parent_anchor_settings(self) -> None:
        if self._loading_anchor_relation_fields:
            return
        parent_anchor = self._anchor_by_id(self._selected_parent_anchor_id)
        if parent_anchor is None:
            return
        changed = False
        threshold = self._anchor_parent_threshold.value()
        if parent_anchor.threshold != threshold:
            parent_anchor.threshold = threshold
            changed = True
        match_method = self._anchor_parent_method.currentText()
        if parent_anchor.match_method != match_method:
            parent_anchor.match_method = match_method
            changed = True
        if changed:
            self._commit_anchor_relation_change("已更新 Parent 识别参数")

    def _apply_selected_parent_search_padding(self) -> None:
        if self._loading_anchor_relation_fields:
            return
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        padding = (
            self._anchor_parent_pad_left.value(),
            self._anchor_parent_pad_top.value(),
            self._anchor_parent_pad_right.value(),
            self._anchor_parent_pad_bottom.value(),
        )
        next_padding = padding if any(value > 0 for value in padding) else None
        if anchor.parent_search_padding == next_padding:
            return
        anchor.parent_search_padding = next_padding
        self._commit_anchor_relation_change("已更新 Parent 搜索扩展")

    def _clear_selected_anchor_parent(self) -> None:
        self._set_selected_anchor_parent("")
        self._refresh_anchor_detail()

    def _add_selected_anchor_after(self) -> None:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        action_index = self._click_action_index_for_anchor(anchor.id)
        if action_index is None:
            return
        after_id = self._choose_relation_anchor("选择 after", current_anchor_id="")
        if not after_id:
            return
        action = self._script.actions[action_index]
        check_index = len(action.post_checks) + 1
        action.post_checks.append(
            {
                "id": f"post_{check_index}",
                "name": anchor_display_name(after_id, self._script.anchors),
                "anchor_id": after_id,
                "edge": EDGE_SUCCESS,
            }
        )
        self._commit_anchor_relation_change("已添加 after")

    def _choose_relation_anchor(self, title: str, *, current_anchor_id: str = "") -> str:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return ""
        anchors = [item for item in self._anchors_for_current_workflow() if item.id != anchor.id]
        dialog = _AnchorImagePickerDialog(
            title,
            anchors,
            self._project_dir,
            current_anchor_id=current_anchor_id,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return ""
        return dialog.selected_anchor_id()

    def _remove_selected_anchor_after(self) -> None:
        anchor = self._selected_preview_anchor()
        item = self._anchor_after_list.currentItem()
        if anchor is None or item is None:
            return
        action_index = self._click_action_index_for_anchor(anchor.id)
        post_index = item.data(Qt.ItemDataRole.UserRole)
        if action_index is None or not isinstance(post_index, int):
            return
        action = self._script.actions[action_index]
        if post_index < 0 or post_index >= len(action.post_checks):
            return
        del action.post_checks[post_index]
        for index, post_check in enumerate(action.post_checks, start=1):
            post_check["id"] = f"post_{index}"
        self._commit_anchor_relation_change("已删除 after")

    def _replace_after_anchor_from_list(self, item: QListWidgetItem) -> None:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        action_index = self._click_action_index_for_anchor(anchor.id)
        post_index = item.data(Qt.ItemDataRole.UserRole)
        anchor_id = str(item.data(Qt.ItemDataRole.UserRole + 1) or "")
        if action_index is None or not isinstance(post_index, int):
            return
        new_anchor_id = self._choose_relation_anchor("替换 after", current_anchor_id=anchor_id)
        if not new_anchor_id:
            return
        action = self._script.actions[action_index]
        if post_index < 0 or post_index >= len(action.post_checks):
            return
        action.post_checks[post_index]["anchor_id"] = new_anchor_id
        action.post_checks[post_index]["name"] = anchor_display_name(
            new_anchor_id,
            self._script.anchors,
        )
        self._commit_anchor_relation_change("已替换 after")

    def _commit_anchor_relation_change(self, message: str) -> None:
        self._refresh_anchor_detail()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(message)

    def _click_action_index_for_anchor(self, anchor_id: str) -> int | None:
        for index, action in enumerate(self._script.actions):
            if action.type == CLICK_ANCHOR and action.anchor_id == anchor_id:
                return index
        return None

    def _selected_preview_anchor(self) -> VisualAnchor | None:
        anchor_id = self._selected_anchor_id
        return next((item for item in self._script.anchors if item.id == anchor_id), None)

    def _paste_replace_workflow_anchor_image(
        self,
        anchor: VisualAnchor | None,
        *,
        status_prefix: str,
    ) -> bool:
        if anchor is None:
            return False
        if not _replace_anchor_image_from_clipboard(anchor, self._project_dir, self):
            return False
        self._refresh_anchor_detail()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"{status_prefix}: {anchor.name}")
        return True

    def _focused_relation_anchor_for_paste(self) -> VisualAnchor | None:
        focus = QApplication.focusWidget()
        if focus is self._anchor_parent_button:
            anchor = self._selected_preview_anchor()
            if anchor is None:
                return None
            parent_anchor = self._anchor_by_id(anchor.parent_anchor_id or "")
            if parent_anchor is not None:
                return parent_anchor
            parent_anchor = self._create_parent_anchor_for(anchor)
            anchor.parent_anchor_id = parent_anchor.id
            self._selected_parent_anchor_id = parent_anchor.id
            return parent_anchor
        if focus is self._anchor_after_list or self._anchor_after_list.isAncestorOf(focus):
            item = self._anchor_after_list.currentItem()
            if item is None:
                return None
            return self._anchor_by_id(str(item.data(Qt.ItemDataRole.UserRole + 1) or ""))
        return None

    def _paste_image_for_workflow_focus(self) -> bool:
        if _focus_accepts_text_paste(QApplication.focusWidget()):
            return False
        relation_anchor = self._focused_relation_anchor_for_paste()
        if relation_anchor is not None:
            return self._paste_replace_workflow_anchor_image(
                relation_anchor,
                status_prefix="已粘贴替换关系图片",
            )
        return self._paste_replace_workflow_anchor_image(
            self._selected_preview_anchor(),
            status_prefix="已粘贴替换锚点图片",
        )

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if _is_image_paste_event(event) and self._paste_replace_active_image():
            event.accept()
            return
        super().keyPressEvent(event)

    def _handle_anchor_preview_action(self, action_id: str) -> None:
        if action_id == "replace":
            self._replace_selected_anchor_image()
        elif action_id == "crop":
            self._crop_selected_anchor_image()
        elif action_id == "click_point":
            self._set_selected_anchor_click_point()
        elif action_id == "paste_replace":
            self._paste_replace_selected_anchor_image()

    def _replace_selected_anchor_image(self) -> None:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        if not _replace_anchor_image_from_file(anchor, self._project_dir, self):
            return
        self._refresh_anchor_detail()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"已替换锚点图片: {anchor.name}")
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
        if Path(path).resolve() != target.resolve():
            shutil.copyfile(path, target)
        anchor.image_path = f"anchors/{target.name}"
        self._refresh_anchor_detail()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"已替换锚点图片: {anchor.name}")

    def _paste_replace_selected_anchor_image(self) -> None:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        if not _replace_anchor_image_from_clipboard(anchor, self._project_dir, self):
            return
        self._refresh_anchor_detail()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"已粘贴替换锚点图片: {anchor.name}")

    def _crop_selected_anchor_image(self) -> None:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        if not _crop_anchor_image_with_selection(anchor, self._project_dir, self):
            return
        self._refresh_anchor_detail()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"已裁剪锚点: {anchor.name}")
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
            crop_size = (int(self._crop_size), int(self._crop_size))
            crop, offset_ratio = crop_around_point(image, click_point, crop_size)
            if not cv2.imwrite(str(image_path), crop):
                raise OSError(f"无法写入图片: {image_path}")
            anchor.crop_size = (int(crop.shape[1]), int(crop.shape[0]))
            anchor.click_offset_ratio = offset_ratio
        except Exception as exc:  # noqa: BLE001 - show image editing failures to the user.
            QMessageBox.warning(self, "裁剪失败", str(exc))
            return
        self._refresh_anchor_detail()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"已裁剪锚点: {anchor.name}")

    def _set_selected_anchor_click_point(self) -> None:
        anchor = self._selected_preview_anchor()
        if anchor is None:
            return
        if not _set_anchor_click_point_with_selection(anchor, self._project_dir, self):
            return
        self._refresh_anchor_detail()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"已设置点击点: {anchor.name}")

    def _blank_workflow(self) -> dict[str, Any]:
        target_id = str(self._workflow_target_selector.currentData() or "main")
        return _blank_workflow_data(main=target_id == "main")

    def _new_workflow(self) -> None:
        if self._on_new_workflow is not None:
            self._on_new_workflow()
            return
        self._set_current_workflow_data(self._blank_workflow())
        self._script.settings["workflow_edited"] = True
        self._render_workflow()
        self._debug_status.setText("已新建空流程")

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

    def _clear_workflow_graph(self) -> None:
        if self._workflow_graph.all_nodes():
            reply = QMessageBox.question(
                self,
                "清空流程",
                "确定清空当前流程图画布吗？清空后点保存流程才会写入脚本，点重载流程可以恢复。",
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self._clear_debug_highlights()
        self._workflow_graph.clear_session()
        self._expanded_subflow_nodes.clear()
        self._expanded_subflow_ids.clear()
        self._expanded_visual_node_ids.clear()
        workflow_id = self._workflow_target_selector.currentData() or "main"
        self._graph_nodes_by_workflow[workflow_id] = {}
        self._selected_graph_node = None
        self._load_selected_node(None)
        self._debug_status.setText("已清空流程图，保存后生效")

    def _reload_workflow_graph(self) -> None:
        self._render_workflow()
        self._debug_status.setText("已重载流程图")

    def _create_image_condition_anchor(self) -> VisualAnchor:
        index = 1
        existing_names = {anchor.name for anchor in self._script.anchors}
        while f"图片判断_{index}" in existing_names:
            index += 1
        return VisualAnchor(
            id=uuid.uuid4().hex[:10],
            name=f"图片判断_{index}",
            image_path="",
            crop_size=(self._crop_size, self._crop_size),
            click_offset_ratio=(0.5, 0.5),
            match_method=MATCH_OPENCV_TEMPLATE,
            threshold=0.75,
        )

    def _create_move_anchor(self) -> VisualAnchor:
        index = 1
        existing_names = {anchor.name for anchor in self._script.anchors}
        while f"move_{index}" in existing_names:
            index += 1
        return VisualAnchor(
            id=uuid.uuid4().hex[:10],
            name=f"move_{index}",
            image_path="",
            crop_size=(self._crop_size, self._crop_size),
            click_offset_ratio=(0.5, 0.5),
            match_method=MATCH_OPENCV_TEMPLATE,
            threshold=DEFAULT_THRESHOLD,
        )

    def _add_tool_node(self, node_kind: str) -> None:
        type_name, label = WORKFLOW_NODE_TYPES[
            "action" if node_kind == "move_action" else node_kind
        ]
        name = label
        properties: dict[str, object] = {"node_kind": node_kind}
        if node_kind == "move_action":
            anchor = self._create_move_anchor()
            self._script.anchors.append(anchor)
            action_index = len(self._script.actions)
            action = RecordedAction(
                type=MOVE_ANCHOR,
                name="鼠标移动",
                anchor_id=anchor.id,
                delay_ms=100,
                timeout_policy=TIMEOUT_STOP,
            )
            self._script.actions.append(action)
            properties["action_index"] = action_index
            name = action_label(action, self._script.anchors, action_index)
            self._refresh_resources()
            self._sync_node_editor_choices()
        elif node_kind == "action":
            action_index = self._step_selector.currentData()
            if action_index is None:
                return
            if self._is_attached_keyboard_action_index(int(action_index)):
                QMessageBox.information(
                    self,
                    "键盘动作",
                    "这个键盘动作属于前一个锚点节点，请在锚点节点的“键盘动作”窗口里编辑。",
                )
                return
            properties["action_index"] = int(action_index)
            group = self._action_group_for_anchor_action(int(action_index))
            if group:
                properties["action_indices"] = ",".join(str(index) for index in group)
            name = action_label(
                self._script.actions[action_index],
                self._script.anchors,
                action_index,
            )
        elif node_kind == "image_condition":
            anchor = self._create_image_condition_anchor()
            self._script.anchors.append(anchor)
            properties["anchor_id"] = anchor.id
            name = f"图片判断: {anchor.name}"
        elif node_kind == NODE_ACTIVATE_WINDOW:
            anchor_id = self._selected_anchor_id or ""
            properties["anchor_id"] = str(anchor_id)
            anchor_name = (
                anchor_display_name(str(anchor_id), self._script.anchors)
                if anchor_id
                else "窗口"
            )
            name = f"窗口置前: {anchor_name}"
        elif node_kind == "switch":
            properties["source_type"] = "parameter"
            properties["source_name"] = (
                self._script.parameters[0].id if self._script.parameters else ""
            )
            name = "多路分支"
        elif node_kind == NODE_LOOP:
            subflow = self._create_blank_subflow("Loop Body")
            self._script.subflows.append(subflow)
            properties["loop_body_id"] = subflow.id
            properties["loop_count"] = 1
            name = "循环"
        if node_kind == "subflow":
            subflow = (
                self._script.subflows[0]
                if self._script.subflows
                else self._create_blank_subflow()
            )
            if subflow not in self._script.subflows:
                self._script.subflows.append(subflow)
                self._refresh_workflow_targets()
                self._sync_node_editor_choices()
            subflow_id = subflow.id
            properties["subflow_id"] = subflow_id
            properties["input_mapping"] = ""
            properties["output_mapping"] = ""
            name = f"Subflow: {subflow.name}"
        elif node_kind == "set_variable":
            properties["variable_name"] = "variable_name"
            properties["value"] = ""
        node = self._workflow_graph.create_node(
            type_name,
            name=name,
            pos=(160, 120),
        )
        _ensure_node_inputs_multi(node)
        for key, value in properties.items():
            if node.has_property(key):
                node.set_property(key, value)
        node.set_selected(True)
        self._selected_graph_node = node
        self._load_selected_node(node)
        self._persist_current_workflow()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._open_node_config_dialog(node)

    def _workflow_for_display(self, workflow: dict[str, Any]) -> dict[str, Any]:
        owner_by_keyboard = self._attached_keyboard_owner_by_index()
        if not owner_by_keyboard:
            return workflow
        display_workflow = copy.deepcopy(workflow)
        hidden_node_ids: set[str] = set()
        owner_node_ids: set[str] = set()
        for node in display_workflow.get("nodes", []):
            action_indices = self._node_action_indices(node)
            if not action_indices:
                continue
            if all(index in owner_by_keyboard for index in action_indices):
                hidden_node_ids.add(str(node.get("id") or ""))
                continue
            owner_index = next(
                (
                    index
                    for index in action_indices
                    if self._action_group_for_anchor_action(index)
                ),
                None,
            )
            if owner_index is None:
                continue
            group = self._action_group_for_anchor_action(owner_index)
            if len(group) <= 1:
                continue
            node["action_index"] = owner_index
            node["action_indices"] = group
            node["name"] = action_label(
                self._script.actions[owner_index],
                self._script.anchors,
                owner_index,
            )
            owner_node_ids.add(str(node.get("id") or ""))
        if not hidden_node_ids:
            return display_workflow
        display_workflow["nodes"] = [
            node
            for node in display_workflow.get("nodes", [])
            if str(node.get("id") or "") not in hidden_node_ids
        ]
        display_workflow["edges"] = self._compress_hidden_workflow_edges(
            display_workflow.get("edges", []),
            hidden_node_ids,
        )
        if str(display_workflow.get("entry") or "") in hidden_node_ids:
            display_workflow["entry"] = next(iter(owner_node_ids), "")
        return display_workflow

    def _compress_hidden_workflow_edges(
        self,
        edges: list[dict[str, Any]],
        hidden_node_ids: set[str],
    ) -> list[dict[str, Any]]:
        outgoing: dict[str, list[dict[str, Any]]] = {}
        for edge in edges:
            outgoing.setdefault(str(edge.get("source") or ""), []).append(edge)
        compressed: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()
        for edge in edges:
            source_id = str(edge.get("source") or "")
            target_id = str(edge.get("target") or "")
            kind = str(edge.get("kind") or EDGE_SUCCESS)
            if source_id in hidden_node_ids:
                continue
            targets = self._visible_edge_targets(target_id, hidden_node_ids, outgoing)
            for visible_target in targets:
                if visible_target == source_id:
                    continue
                edge_key = (source_id, visible_target, kind)
                if edge_key in seen:
                    continue
                seen.add(edge_key)
                compressed.append(
                    {"source": source_id, "target": visible_target, "kind": kind}
                )
        return compressed

    def _visible_edge_targets(
        self,
        node_id: str,
        hidden_node_ids: set[str],
        outgoing: dict[str, list[dict[str, Any]]],
    ) -> list[str]:
        if node_id not in hidden_node_ids:
            return [node_id]
        targets: list[str] = []
        visited = {node_id}
        stack = [node_id]
        while stack:
            current = stack.pop()
            for edge in outgoing.get(current, []):
                target = str(edge.get("target") or "")
                if target in visited:
                    continue
                if target in hidden_node_ids:
                    visited.add(target)
                    stack.append(target)
                else:
                    targets.append(target)
        return targets

    def _render_workflow(self) -> None:
        self._clear_debug_highlights()
        self._workflow_graph.clear_session()
        self._expanded_subflow_nodes.clear()
        self._expanded_subflow_ids.clear()
        self._expanded_visual_node_ids.clear()
        workflow_id = self._workflow_target_selector.currentData() or "main"
        workflow = self._current_workflow_data() or build_linear_workflow(self._script)
        workflow = self._workflow_for_display(workflow)
        incoming_edges_by_target: dict[str, list[dict[str, Any]]] = {}
        for edge in workflow.get("edges", []):
            incoming_edges_by_target.setdefault(str(edge.get("target") or ""), []).append(edge)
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
            _ensure_node_inputs_multi(node)
            if node_kind == NODE_MERGE:
                merge_data = dict(node_data)
                merge_data["_incoming_edges"] = incoming_edges_by_target.get(node_id, [])
                self._ensure_merge_inputs(
                    node,
                    _merge_input_count_from_node_data(merge_data),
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
            if (
                output_name == EDGE_TIMEOUT
                and source.has_property("node_kind")
                and str(source.get_property("node_kind") or "") == "image_condition"
            ):
                output_name = EDGE_NOT_FOUND
            output = source.outputs().get(output_name)
            target_port_name = str(edge.get("target_port") or "")
            input_port = (
                target.inputs().get(target_port_name)
                if target_port_name
                else None
            )
            input_port = input_port or target.inputs().get("in") or next(
                iter(target.inputs().values()),
                None,
            )
            if output is not None and input_port is not None:
                output.connect_to(input_port)
        self._graph_nodes_by_workflow[workflow_id] = created_nodes
        self._selected_graph_node = None
        self._load_selected_node(None)

    def _show_canvas_properties_if_no_selection(
        self,
        before_selection: set[str] | None = None,
        *,
        clicked_graph_item: bool = False,
    ) -> None:
        selected_nodes = self._workflow_graph.selected_nodes()
        selected_ids = {node.id for node in selected_nodes}
        if clicked_graph_item and selected_nodes:
            return
        if selected_nodes and (before_selection is None or selected_ids != before_selection):
            return
        for node in selected_nodes:
            node.set_selected(False)
        self._selected_graph_node = None
        self._load_selected_node(None)

    def _workflow_from_graph(self) -> dict:
        workflow, _node_id_by_graph_id = self._workflow_from_graph_with_node_map()
        return workflow

    def _ensure_merge_inputs(self, node: BaseNode, input_count: int) -> None:
        input_count = max(2, min(20, int(input_count)))
        if node.has_property("input_count"):
            node.set_property("input_count", input_count)
        inputs = node.inputs()
        for index in range(1, input_count + 1):
            name = f"in_{index}"
            if name not in inputs:
                _add_workflow_input(node, name)
                inputs = node.inputs()

    def _workflow_from_graph_with_node_map(
        self,
        *,
        include_expanded: bool = False,
        only_nodes: set[str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        entry_id = ""
        node_id_by_graph_id = {}
        nodes = []
        used_node_ids = set()
        for node in self._workflow_graph.all_nodes():
            if only_nodes is not None and node.id not in only_nodes:
                continue
            if not include_expanded and node.id in self._expanded_visual_node_ids:
                continue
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
            if only_nodes is not None and node.id not in only_nodes:
                continue
            if not include_expanded and node.id in self._expanded_visual_node_ids:
                continue
            source_id = node_id_by_graph_id.get(node.id)
            if source_id is None:
                continue
            for kind, output in node.outputs().items():
                for connected_port in output.connected_ports():
                    target_node = connected_port.node()
                    if only_nodes is not None and target_node.id not in only_nodes:
                        continue
                    target_id = node_id_by_graph_id.get(target_node.id)
                    if target_id is None:
                        continue
                    if (
                        kind == EDGE_TIMEOUT
                        and node.has_property("node_kind")
                        and str(node.get_property("node_kind") or "") == "image_condition"
                    ):
                        kind = EDGE_NOT_FOUND
                    edge_payload = {"source": source_id, "target": target_id, "kind": kind}
                    source_port = _graph_port_name(output)
                    target_port = _graph_port_name(connected_port)
                    if source_port:
                        edge_payload["source_port"] = source_port
                    if target_port:
                        edge_payload["target_port"] = target_port
                    edges.append(edge_payload)
        workflow = {"entry": entry_id, "nodes": nodes, "edges": edges}
        current_workflow = self._current_workflow_data()
        if isinstance(current_workflow.get("parameters"), list):
            workflow["parameters"] = list(current_workflow.get("parameters", []))
        for key in WORKFLOW_WINDOW_KEYS:
            value = current_workflow.get(key)
            if value:
                workflow[key] = value
        return workflow, node_id_by_graph_id

    def _persist_expanded_subflows(self) -> None:
        for subflow_node_id, nodes in list(self._expanded_subflow_nodes.items()):
            subflow_id = self._expanded_subflow_ids.get(subflow_node_id)
            if not subflow_id:
                continue
            subflow = next((item for item in self._script.subflows if item.id == subflow_id), None)
            if subflow is None:
                continue
            workflow = self._region_workflow_from_graph_nodes(
                nodes,
                include_expanded=True,
            )
            if workflow is not None and workflow.get("nodes"):
                subflow.workflow = workflow

    def _selected_region_workflow(self) -> dict[str, Any] | None:
        selected_graph_nodes = self._workflow_graph.selected_nodes()
        if not selected_graph_nodes and self._selected_graph_node is not None:
            selected_graph_nodes = [self._selected_graph_node]
        return self._region_workflow_from_graph_nodes(
            selected_graph_nodes,
            include_expanded=True,
        )

    def _region_workflow_from_graph_nodes(
        self,
        selected_graph_nodes: list[BaseNode],
        *,
        include_expanded: bool,
    ) -> dict[str, Any] | None:
        if not selected_graph_nodes:
            return None
        workflow, node_id_by_graph_id = self._workflow_from_graph_with_node_map(
            include_expanded=include_expanded,
        )
        selected_ids = {
            node_id_by_graph_id[node.id]
            for node in selected_graph_nodes
            if node.id in node_id_by_graph_id
        }
        if not selected_ids:
            return None
        selected_nodes = [
            dict(node)
            for node in workflow.get("nodes", [])
            if str(node.get("id") or "") in selected_ids
            and str(node.get("node_kind") or "") not in {NODE_START, NODE_END}
        ]
        if not selected_nodes:
            return None
        selected_edges = [
            dict(edge)
            for edge in workflow.get("edges", [])
            if str(edge.get("source") or "") in selected_ids
            and str(edge.get("target") or "") in selected_ids
        ]
        incoming = {str(edge.get("target") or "") for edge in selected_edges}
        outgoing = {str(edge.get("source") or "") for edge in selected_edges}
        entry_node = min(
            (node for node in selected_nodes if str(node.get("id") or "") not in incoming),
            key=lambda node: (float(node.get("x", 0)), float(node.get("y", 0))),
            default=min(
                selected_nodes,
                key=lambda node: (float(node.get("x", 0)), float(node.get("y", 0))),
            ),
        )
        start_id = "start_selected_region"
        end_id = "end_selected_region"
        edges = [
            {"source": start_id, "target": str(entry_node["id"]), "kind": EDGE_NEXT},
            *selected_edges,
        ]
        terminal_nodes = [
            node for node in selected_nodes if str(node.get("id") or "") not in outgoing
        ]
        for node in terminal_nodes:
            edges.append({"source": str(node["id"]), "target": end_id, "kind": EDGE_SUCCESS})
        return {
            "entry": start_id,
            "nodes": [
                {"id": start_id, "node_kind": NODE_START, "name": "Start"},
                *selected_nodes,
                {"id": end_id, "node_kind": NODE_END, "name": "End"},
            ],
            "edges": edges,
        }

    def _save_workflow(self) -> None:
        workflow = self._workflow_from_graph()
        if not workflow.get("nodes"):
            self._set_current_workflow_data({"entry": "", "nodes": [], "edges": []})
            self._script.settings["workflow_edited"] = True
            if self._save_script_from_workflow_editor():
                self._debug_status.setText("已保存空流程图")
            return
        self._persist_current_workflow()
        issues = validate_visual_script(self._script)
        if issues:
            QMessageBox.warning(self, "流程校验失败", "\n".join(issues[:20]))
            return
        if self._save_script_from_workflow_editor():
            self._debug_status.setText("已保存流程图")

    def _save_script_from_workflow_editor(self) -> bool:
        if self._on_save_requested is not None:
            return self._on_save_requested()
        if self._on_saved is not None:
            self._on_saved()
            return True
        return False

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
        selected_subflow_ids = {
            str(node.get_property("subflow_id") or "")
            for node in selected_nodes
            if self._is_subflow_graph_node(node) and str(node.get_property("subflow_id") or "")
        }
        if selected_subflow_ids and not self._confirm_delete_subflows(selected_subflow_ids):
            return
        if selected_nodes:
            self._workflow_graph.delete_nodes(selected_nodes)
            deleted_ids = {node.id for node in selected_nodes}
            self._expanded_visual_node_ids -= deleted_ids
            for key, nodes in list(self._expanded_subflow_nodes.items()):
                remaining = [node for node in nodes if node.id not in deleted_ids]
                if remaining:
                    self._expanded_subflow_nodes[key] = remaining
                else:
                    self._expanded_subflow_nodes.pop(key, None)
                    self._expanded_subflow_ids.pop(key, None)
        self._selected_graph_node = None
        self._load_selected_node(None)
        if selected_subflow_ids:
            self._persist_current_workflow()
            self._delete_subflow_definitions(selected_subflow_ids, rerender=False)
            self._refresh_workflow_targets()
            self._sync_node_editor_choices()
            self._script.settings["workflow_edited"] = True
            if self._on_saved is not None:
                self._on_saved()
            self._debug_status.setText("已删除子流程")

    def _confirm_delete_subflows(self, subflow_ids: set[str]) -> bool:
        names = [
            subflow.name
            for subflow in self._script.subflows
            if subflow.id in subflow_ids
        ]
        name_text = "、".join(names) if names else f"{len(subflow_ids)} 个子流程"
        reply = QMessageBox.question(
            self,
            "删除子流程",
            f"确定删除子流程 {name_text} 吗？这会同时删除子流程定义和所有引用它的节点。",
        )
        return reply == QMessageBox.StandardButton.Yes

    def _delete_subflow_definitions(self, subflow_ids: set[str], *, rerender: bool) -> None:
        if not subflow_ids:
            return
        self._script.subflows = [
            subflow for subflow in self._script.subflows if subflow.id not in subflow_ids
        ]
        self._remove_subflow_nodes_from_workflow(self._script.workflow, subflow_ids)
        for subflow in self._script.subflows:
            self._remove_subflow_nodes_from_workflow(subflow.workflow, subflow_ids)
        if self._active_workflow_target in subflow_ids:
            self._active_workflow_target = "main"
            index = self._workflow_target_selector.findData("main")
            if index >= 0:
                self._workflow_target_selector.blockSignals(True)
                self._workflow_target_selector.setCurrentIndex(index)
                self._workflow_target_selector.blockSignals(False)
        if rerender:
            self._refresh_workflow_targets()
            self._render_workflow()

    def _remove_subflow_nodes_from_workflow(
        self,
        workflow: dict[str, Any],
        subflow_ids: set[str],
    ) -> None:
        removed_node_ids = {
            str(node.get("id") or "")
            for node in workflow.get("nodes", [])
            if str(node.get("node_kind") or "") == "subflow"
            and str(node.get("subflow_id") or "") in subflow_ids
        }
        if not removed_node_ids:
            return
        workflow["nodes"] = [
            node
            for node in workflow.get("nodes", [])
            if str(node.get("id") or "") not in removed_node_ids
        ]
        workflow["edges"] = [
            edge
            for edge in workflow.get("edges", [])
            if str(edge.get("source") or "") not in removed_node_ids
            and str(edge.get("target") or "") not in removed_node_ids
        ]
        if str(workflow.get("entry") or "") in removed_node_ids:
            workflow["entry"] = ""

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
        _ensure_node_inputs_multi(node)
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
        workflow, graph_id_to_node_id = self._workflow_from_graph_with_node_map()
        graph_node_by_workflow_id = {
            workflow_id: graph_node
            for graph_node in self._workflow_graph.all_nodes()
            if (workflow_id := graph_id_to_node_id.get(graph_node.id))
        }
        node_payloads = {
            str(node.get("id") or ""): node for node in workflow.get("nodes", [])
        }
        node_ids = [node_id for node_id in node_payloads if node_id in graph_node_by_workflow_id]
        if not node_ids:
            return
        edges = [
            edge
            for edge in workflow.get("edges", [])
            if str(edge.get("source") or "") in node_payloads
            and str(edge.get("target") or "") in node_payloads
        ]
        outgoing: dict[str, list[dict[str, Any]]] = {}
        incoming_count = {node_id: 0 for node_id in node_ids}
        for edge in edges:
            source = str(edge.get("source") or "")
            target = str(edge.get("target") or "")
            outgoing.setdefault(source, []).append(edge)
            incoming_count[target] = incoming_count.get(target, 0) + 1
        ranks = self._workflow_layout_ranks(node_ids, edges, incoming_count)
        lanes = self._workflow_layout_lanes(node_ids, outgoing, ranks)
        band_heights: dict[int, int] = {}
        for node_id in node_ids:
            rank = max(0, ranks.get(node_id, 0))
            band = rank // AUTO_LAYOUT_MAX_COLUMNS
            band_heights[band] = max(band_heights.get(band, 0), lanes.get(node_id, 0) + 1)
        band_offsets: dict[int, int] = {}
        next_offset = 0
        for band in sorted(band_heights):
            band_offsets[band] = next_offset
            next_offset += max(1, band_heights[band])
        occupied: set[tuple[int, int, int]] = set()
        for node_id in sorted(
            node_ids,
            key=lambda item: (
                ranks.get(item, 0),
                lanes.get(item, 0),
                self._workflow_layout_sort_key(node_payloads[item]),
            ),
        ):
            rank = max(0, ranks.get(node_id, 0))
            band = rank // AUTO_LAYOUT_MAX_COLUMNS
            column = rank % AUTO_LAYOUT_MAX_COLUMNS
            lane = lanes.get(node_id, 0)
            while (band, column, lane) in occupied:
                lane += 1
            occupied.add((band, column, lane))
            graph_node = graph_node_by_workflow_id[node_id]
            row = band_offsets.get(band, 0) + lane
            self._set_graph_node_pos(graph_node, 80 + column * 300, 80 + row * 170)
        self._persist_current_workflow()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText("已按流程方向自动排版")

    def _workflow_layout_ranks(
        self,
        node_ids: list[str],
        edges: list[dict[str, Any]],
        incoming_count: dict[str, int],
    ) -> dict[str, int]:
        ranks = {node_id: 0 for node_id in node_ids}
        queue = [
            node_id
            for node_id in node_ids
            if incoming_count.get(node_id, 0) == 0
            or str(self._workflow_node_payload(node_id).get("node_kind") or "") == NODE_START
        ]
        if not queue:
            queue = [node_ids[0]]
        seen: set[str] = set()
        while queue:
            current = queue.pop(0)
            if current in seen:
                continue
            seen.add(current)
            for edge in edges:
                if str(edge.get("source") or "") != current:
                    continue
                target = str(edge.get("target") or "")
                if target not in ranks:
                    continue
                ranks[target] = max(ranks[target], ranks[current] + 1)
                incoming_count[target] = max(0, incoming_count.get(target, 0) - 1)
                if incoming_count[target] == 0:
                    queue.append(target)
        for node_id in node_ids:
            if node_id not in seen:
                predecessors = [
                    str(edge.get("source") or "")
                    for edge in edges
                    if str(edge.get("target") or "") == node_id
                ]
                ranks[node_id] = (
                    max((ranks.get(source, 0) for source in predecessors), default=-1) + 1
                )
        return ranks

    def _workflow_layout_lanes(
        self,
        node_ids: list[str],
        outgoing: dict[str, list[dict[str, Any]]],
        ranks: dict[str, int],
    ) -> dict[str, int]:
        lanes = {node_id: 0 for node_id in node_ids}
        for source in sorted(node_ids, key=lambda item: (ranks.get(item, 0), item)):
            base_lane = lanes.get(source, 0)
            edges = sorted(
                outgoing.get(source, []),
                key=lambda edge: self._workflow_layout_edge_priority(
                    str(edge.get("kind") or EDGE_SUCCESS)
                ),
            )
            for branch_index, edge in enumerate(edges):
                target = str(edge.get("target") or "")
                if target not in lanes:
                    continue
                kind = str(edge.get("kind") or EDGE_SUCCESS)
                lanes[target] = max(
                    lanes[target],
                    base_lane + self._workflow_layout_branch_offset(kind, branch_index),
                )
        return lanes

    def _workflow_layout_branch_offset(self, kind: str, branch_index: int) -> int:
        if kind in {EDGE_NEXT, EDGE_SUCCESS, EDGE_FOUND, EDGE_TRUE, "case_1"}:
            return 0
        if kind in {EDGE_NOT_FOUND, EDGE_FALSE, EDGE_TIMEOUT, "case_2"}:
            return 1
        return max(1, branch_index)

    def _workflow_layout_edge_priority(self, kind: str) -> int:
        order = {
            EDGE_NEXT: 0,
            EDGE_SUCCESS: 1,
            EDGE_FOUND: 2,
            EDGE_TRUE: 3,
            "case_1": 4,
            EDGE_NOT_FOUND: 5,
            EDGE_FALSE: 6,
            EDGE_TIMEOUT: 7,
            "case_2": 8,
        }
        return order.get(kind, 20)

    def _workflow_layout_sort_key(self, node: dict[str, Any]) -> tuple[int, float, float, str]:
        action_index = node.get("action_index")
        if action_index is not None:
            return (int(action_index), float(node.get("y", 0)), float(node.get("x", 0)), "")
        return (
            10_000,
            float(node.get("y", 0)),
            float(node.get("x", 0)),
            str(node.get("id") or ""),
        )

    def _workflow_node_payload(self, node_id: str) -> dict[str, Any]:
        workflow = self._workflow_from_graph()
        return next(
            (node for node in workflow.get("nodes", []) if str(node.get("id") or "") == node_id),
            {},
        )

    def _set_graph_node_pos(self, node: BaseNode, x_pos: float, y_pos: float) -> None:
        try:
            node.set_pos(x_pos, y_pos)
        except TypeError:
            node.set_pos((x_pos, y_pos))

    def _create_subflow_from_selection(self) -> None:
        selected_nodes = [
            node
            for node in self._workflow_graph.selected_nodes()
            if node.id not in self._expanded_visual_node_ids
            and (
                node.has_property("action_index")
                or (
                    node.has_property("node_kind")
                    and str(node.get_property("node_kind") or "")
                    not in {NODE_START, NODE_END}
                )
            )
        ]
        if not selected_nodes:
            current_action = self._step_selector.currentData()
            if current_action is None:
                return
            self._create_subflow_from_action_index(int(current_action))
            return
        selected_nodes.sort(key=lambda node: (node.y_pos(), node.x_pos()))
        subflow_workflow = self._region_workflow_from_graph_nodes(
            selected_nodes,
            include_expanded=False,
        )
        if subflow_workflow is None:
            return
        self._capture_subflow_conversion_undo()
        incoming, outgoing = self._external_connections_for_nodes(selected_nodes)
        subflow_index = len(self._script.subflows) + 1
        subflow_id = f"subflow_{uuid.uuid4().hex[:8]}"
        subflow = WorkflowSubflow(
            id=subflow_id,
            name=f"Subflow {subflow_index}",
            workflow=subflow_workflow,
        )
        self._script.subflows.append(subflow)
        min_x = min(node.x_pos() for node in selected_nodes)
        min_y = min(node.y_pos() for node in selected_nodes)
        expanded_nodes_to_remove = [
            expanded_node
            for node in selected_nodes
            for expanded_node in self._expanded_subflow_nodes.pop(node.id, [])
        ]
        for node in selected_nodes:
            self._expanded_subflow_ids.pop(node.id, None)
        self._remove_expanded_nodes(expanded_nodes_to_remove)
        self._workflow_graph.delete_nodes(selected_nodes)
        subflow_node = self._create_graph_node_from_payload(
            {
                "node_kind": "subflow",
                "name": f"Subflow: {subflow.name}",
                "subflow_id": subflow.id,
                "input_mapping": "",
                "output_mapping": "",
                "x": min_x,
                "y": min_y,
            },
            offset=(0, 0),
        )
        if subflow_node is None:
            return
        self._connect_moved_subflow_node(subflow_node, incoming, outgoing)
        subflow_node.set_selected(True)
        self._selected_graph_node = subflow_node
        self._load_selected_node(subflow_node)
        self._refresh_workflow_targets()
        self._sync_node_editor_choices()
        self._persist_current_workflow()
        self._enter_subflow_node(subflow_node)
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText("已移动选中节点到子流程")

    def _create_subflow_from_action_index(self, action_index: int) -> None:
        self._capture_subflow_conversion_undo()
        subflow_index = len(self._script.subflows) + 1
        subflow_id = f"subflow_{uuid.uuid4().hex[:8]}"
        start_id = f"{subflow_id}_start"
        end_id = f"{subflow_id}_end"
        nodes: list[dict[str, Any]] = [
            {"id": start_id, "node_kind": NODE_START, "name": "Start", "x": 0, "y": 0}
        ]
        edges: list[dict[str, str]] = []
        previous_id = start_id
        action_id = f"{subflow_id}_action_1"
        action = self._script.actions[action_index]
        nodes.append(
            {
                "id": action_id,
                "node_kind": NODE_ACTION,
                "action_index": action_index,
                "name": action_label(action, self._script.anchors, action_index),
                "x": 240,
                "y": 0,
            }
        )
        edges.append({"source": previous_id, "target": action_id, "kind": EDGE_NEXT})
        previous_id = action_id
        nodes.append(
            {
                "id": end_id,
                "node_kind": NODE_END,
                "name": "End",
                "x": 480,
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
        subflow_node = self._create_graph_node_from_payload(payload, offset=(0, 0))
        if subflow_node is not None:
            subflow_node.set_selected(True)
            self._selected_graph_node = subflow_node
            self._load_selected_node(subflow_node)
        self._sync_node_editor_choices()
        self._persist_current_workflow()
        if subflow_node is not None:
            self._enter_subflow_node(subflow_node)
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText("已生成子流程")

    def _capture_subflow_conversion_undo(self) -> None:
        self._persist_expanded_subflows()
        target_id = self._workflow_target_selector.currentData() or "main"
        current_workflow = copy.deepcopy(self._workflow_from_graph())
        main_workflow = copy.deepcopy(
            current_workflow if target_id == "main" else self._script.workflow
        )
        subflows = copy.deepcopy(self._script.subflows)
        if target_id != "main":
            for subflow in subflows:
                if subflow.id == target_id:
                    subflow.workflow = copy.deepcopy(current_workflow)
                    break
        self._last_subflow_conversion_undo = {
            "target_id": target_id,
            "workflow": main_workflow,
            "subflows": subflows,
        }
        self._undo_subflow_button.setEnabled(True)

    def _undo_last_subflow_conversion(self) -> None:
        state = self._last_subflow_conversion_undo
        if state is None:
            return
        target_id = str(state.get("target_id") or "main")
        self._script.workflow = copy.deepcopy(state["workflow"])
        self._script.subflows = copy.deepcopy(state["subflows"])
        self._last_subflow_conversion_undo = None
        self._undo_subflow_button.setEnabled(False)
        self._refresh_workflow_targets()
        target_index = self._workflow_target_selector.findData(target_id)
        self._workflow_target_selector.blockSignals(True)
        self._workflow_target_selector.setCurrentIndex(max(0, target_index))
        self._workflow_target_selector.blockSignals(False)
        self._render_workflow()
        self._sync_node_editor_choices()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText("已撤销子流程生成")

    def _external_connections_for_nodes(
        self,
        selected_nodes: list[BaseNode],
    ) -> tuple[list[tuple[BaseNode, str]], list[tuple[str, BaseNode]]]:
        selected_ids = {node.id for node in selected_nodes}
        incoming: list[tuple[BaseNode, str]] = []
        outgoing: list[tuple[str, BaseNode]] = []
        seen_incoming: set[tuple[str, str, str]] = set()
        seen_outgoing: set[tuple[str, str, str]] = set()
        for source_node in self._workflow_graph.all_nodes():
            for kind, output in source_node.outputs().items():
                for connected_port in output.connected_ports():
                    target_node = connected_port.node()
                    if source_node.id not in selected_ids and target_node.id in selected_ids:
                        key = (source_node.id, kind, target_node.id)
                        if key not in seen_incoming:
                            incoming.append((source_node, kind))
                            seen_incoming.add(key)
                    elif source_node.id in selected_ids and target_node.id not in selected_ids:
                        key = (source_node.id, kind, target_node.id)
                        if key not in seen_outgoing:
                            outgoing.append((kind, target_node))
                            seen_outgoing.add(key)
        return incoming, outgoing

    def _connect_moved_subflow_node(
        self,
        subflow_node: BaseNode,
        incoming: list[tuple[BaseNode, str]],
        outgoing: list[tuple[str, BaseNode]],
    ) -> None:
        input_port = subflow_node.inputs().get("in") or next(
            iter(subflow_node.inputs().values()),
            None,
        )
        if input_port is not None:
            for source_node, kind in incoming:
                output = source_node.outputs().get(kind)
                if output is not None:
                    output.connect_to(input_port)
        success_output = subflow_node.outputs().get(EDGE_SUCCESS) or next(
            iter(subflow_node.outputs().values()),
            None,
        )
        if success_output is None:
            return
        connected_targets: set[str] = set()
        for _kind, target_node in outgoing:
            if target_node.id in connected_targets:
                continue
            target_input = target_node.inputs().get("in") or next(
                iter(target_node.inputs().values()),
                None,
            )
            if target_input is not None:
                success_output.connect_to(target_input)
                connected_targets.add(target_node.id)

    def _open_parameter_manager(self) -> None:
        dialog = _ParameterManagerDialog(self._script, self)
        dialog.exec()
        self._refresh_resources()
        self._refresh_workflow_targets()
        self._load_selected_node(self._selected_graph_node)
        if self._on_saved is not None:
            self._on_saved()

    def _create_blank_subflow(self, name: str | None = None) -> WorkflowSubflow:
        index = len(self._script.subflows) + 1
        return WorkflowSubflow(
            id=f"subflow_{uuid.uuid4().hex[:8]}",
            name=name or f"Subflow {index}",
            workflow=_blank_workflow_data(main=False),
        )

    def _add_empty_subflow_node(self) -> None:
        subflow = self._create_blank_subflow()
        self._script.subflows.append(subflow)
        node = self._create_subflow_graph_node(subflow, pos=(160, 120))
        self._after_subflow_node_created(node, subflow)

    def _load_script_as_subflow_node(self) -> None:
        subflow = self._import_script_as_subflow()
        if subflow is None:
            return
        node = self._create_subflow_graph_node(subflow, pos=(160, 120))
        self._after_subflow_node_created(node, subflow)

    def _import_script_as_subflow(self) -> WorkflowSubflow | None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "加载脚本为子流程",
            str(self._project_dir),
            f"Visual Script (*{SCRIPT_FILE_SUFFIX});;JSON (*.json);;All files (*.*)",
        )
        if not path:
            return None
        script_path = Path(path)
        try:
            loaded = load_script(script_path)
            copy_project_assets(loaded, script_path.parent, self._project_dir)
        except Exception as exc:  # noqa: BLE001 - show import errors to the user.
            QMessageBox.warning(self, "加载脚本失败", str(exc))
            return None
        action_offset = len(self._script.actions)
        workflow = workflow_for_template_import(loaded)
        subflow = WorkflowSubflow(
            id=f"subflow_{uuid.uuid4().hex[:8]}",
            name=script_path.stem,
            workflow=_offset_workflow_action_indices(workflow, action_offset),
        )
        self._script.anchors.extend(loaded.anchors)
        self._script.actions.extend(loaded.actions)
        for parameter in loaded.parameters:
            if all(existing.id != parameter.id for existing in self._script.parameters):
                self._script.parameters.append(parameter)
        self._script.variables.update(loaded.variables)
        self._script.subflows.append(subflow)
        return subflow

    def _create_subflow_graph_node(
        self,
        subflow: WorkflowSubflow,
        *,
        pos: tuple[int, int],
    ) -> BaseNode | None:
        return self._create_graph_node_from_payload(
            {
                "node_kind": NODE_SUBFLOW,
                "name": f"Subflow: {subflow.name}",
                "subflow_id": subflow.id,
                "input_mapping": "",
                "output_mapping": "",
                "x": pos[0],
                "y": pos[1],
            }
        )

    def _after_subflow_node_created(
        self,
        node: BaseNode | None,
        subflow: WorkflowSubflow,
    ) -> None:
        self._refresh_resources()
        self._refresh_workflow_targets()
        self._sync_node_editor_choices()
        if node is not None:
            node.set_selected(True)
            self._selected_graph_node = node
            self._load_selected_node(node)
        self._persist_current_workflow()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"已添加子流程: {subflow.name}")

    def _open_subflow_manager(self) -> None:
        before_ids = {subflow.id for subflow in self._script.subflows}
        dialog = _SubflowManagerDialog(self._script, self._project_dir, self)
        dialog.exec()
        after_ids = {subflow.id for subflow in self._script.subflows}
        deleted_ids = before_ids - after_ids
        if deleted_ids:
            self._delete_subflow_definitions(deleted_ids, rerender=False)
        self._refresh_workflow_targets()
        if self._workflow_target_selector.findData("main") >= 0:
            current = self._workflow_target_selector.currentData()
            if current != "main" and self._workflow_target_selector.findData(current) < 0:
                self._workflow_target_selector.setCurrentIndex(0)
        self._render_workflow()
        if self._on_saved is not None:
            self._on_saved()

    def _enter_selected_subflow_if_any(self) -> None:
        if self._selected_subflow_node() is not None:
            self._enter_selected_subflow()

    def _open_selected_node_window(self) -> None:
        node = self._selected_graph_node
        if node is None:
            selected_nodes = self._workflow_graph.selected_nodes()
            node = selected_nodes[0] if selected_nodes else None
        if node is None:
            return
        if self._is_enterable_workflow_node(node):
            self._enter_workflow_node(node)
            return
        self._open_node_config_dialog(node)

    def _enter_selected_subflow(self) -> None:
        subflow_node = self._selected_subflow_node()
        if subflow_node is None:
            QMessageBox.information(self, "无法进入", "请先选中一个子流程节点。")
            return
        self._enter_workflow_node(subflow_node)

    def _enter_subflow_node(self, subflow_node: BaseNode) -> None:
        self._enter_workflow_node(subflow_node)

    def _enter_workflow_node(self, subflow_node: BaseNode) -> None:
        subflow_id = self._workflow_node_target_id(subflow_node)
        if not subflow_id:
            return
        index = self._workflow_target_selector.findData(subflow_id)
        if index < 0:
            self._refresh_workflow_targets()
            index = self._workflow_target_selector.findData(subflow_id)
        if index < 0:
            QMessageBox.warning(self, "无法进入", "找不到这个子流程。")
            return
        if self._workflow_graph.all_nodes():
            self._persist_current_workflow()
        self._workflow_target_selector.setCurrentIndex(index)
        self._debug_status.setText("已进入子流程，按 Alt+Left 返回主流程")

    def _return_to_main_workflow(self) -> None:
        index = self._workflow_target_selector.findData("main")
        if index < 0:
            return
        if self._workflow_graph.all_nodes():
            self._persist_current_workflow()
        self._workflow_target_selector.setCurrentIndex(index)
        self._debug_status.setText("已返回主流程")

    def _expand_subflow_node(self, subflow_node: BaseNode) -> None:
        if subflow_node.id in self._expanded_subflow_nodes:
            return
        subflow_id = str(subflow_node.get_property("subflow_id") or "")
        subflow = next((item for item in self._script.subflows if item.id == subflow_id), None)
        if subflow is None:
            QMessageBox.warning(self, "无法展开", "找不到这个子流程。")
            return
        base_x = subflow_node.x_pos() + 240
        base_y = subflow_node.y_pos() + 120
        created_nodes: dict[str, BaseNode] = {}
        expanded_nodes: list[BaseNode] = []
        start_node_ids = {
            str(node_data.get("id") or "")
            for node_data in subflow.workflow.get("nodes", [])
            if str(node_data.get("node_kind") or "") == NODE_START
        }
        end_node_ids = {
            str(node_data.get("id") or "")
            for node_data in subflow.workflow.get("nodes", [])
            if str(node_data.get("node_kind") or "") == NODE_END
        }
        visual_index = 0
        for index, node_data in enumerate(subflow.workflow.get("nodes", [])):
            node_id = str(node_data.get("id") or f"node_{index}")
            if node_id in start_node_ids or node_id in end_node_ids:
                continue
            payload = dict(node_data)
            payload["name"] = f"{subflow.name}: {payload.get('name') or node_id}"
            node = self._create_graph_node_from_payload(
                payload,
                offset=(round(base_x + visual_index * 40), round(base_y)),
            )
            if node is None:
                continue
            node.set_color(75, 85, 99)
            created_nodes[node_id] = node
            expanded_nodes.append(node)
            self._expanded_visual_node_ids.add(node.id)
            visual_index += 1
        for edge in subflow.workflow.get("edges", []):
            source_id = str(edge.get("source") or "")
            target_id = str(edge.get("target") or "")
            source = created_nodes.get(source_id)
            target = created_nodes.get(target_id)
            if source_id in start_node_ids and target is not None:
                self._connect_graph_nodes(subflow_node, target, EDGE_SUCCESS)
                continue
            if target_id in end_node_ids and source is not None:
                edge_kind = str(edge.get("kind") or EDGE_SUCCESS)
                self._connect_graph_nodes(source, subflow_node, edge_kind)
                continue
            if source is None or target is None:
                continue
            self._connect_graph_nodes(source, target, str(edge.get("kind") or EDGE_NEXT))
        self._connect_subflow_visual_entry_exit(subflow_node, expanded_nodes)
        self._expanded_subflow_nodes[subflow_node.id] = expanded_nodes
        self._expanded_subflow_ids[subflow_node.id] = subflow.id
        self._debug_status.setText(f"已展开子流程: {subflow.name}")

    def _connect_subflow_visual_entry_exit(
        self,
        subflow_node: BaseNode,
        expanded_nodes: list[BaseNode],
    ) -> None:
        if not expanded_nodes:
            return
        expanded_ids = {node.id for node in expanded_nodes}
        incoming_ids: set[str] = set()
        outgoing_ids: set[str] = set()
        for node in expanded_nodes:
            for output in node.outputs().values():
                for connected_port in output.connected_ports():
                    target_node = connected_port.node()
                    if target_node.id in expanded_ids:
                        outgoing_ids.add(node.id)
                        incoming_ids.add(target_node.id)
        entry_nodes = [node for node in expanded_nodes if node.id not in incoming_ids]
        terminal_nodes = [node for node in expanded_nodes if node.id not in outgoing_ids]
        if not entry_nodes:
            entry_nodes = [min(expanded_nodes, key=lambda node: (node.x_pos(), node.y_pos()))]
        if not terminal_nodes:
            terminal_nodes = [max(expanded_nodes, key=lambda node: (node.x_pos(), node.y_pos()))]
        for node in entry_nodes:
            self._connect_graph_nodes(subflow_node, node, EDGE_SUCCESS)
        for node in terminal_nodes:
            self._connect_graph_nodes(node, subflow_node, EDGE_SUCCESS)

    def _connect_graph_nodes(self, source: BaseNode, target: BaseNode, kind: str) -> None:
        output = source.outputs().get(kind) or source.outputs().get(EDGE_SUCCESS)
        if output is None:
            output = source.outputs().get(EDGE_NEXT) or next(iter(source.outputs().values()), None)
        input_port = target.inputs().get("in") or next(iter(target.inputs().values()), None)
        if output is not None and input_port is not None:
            if any(port.node() is target for port in output.connected_ports()):
                return
            output.connect_to(input_port)

    def _collapse_selected_subflow(self) -> None:
        subflow_node = self._selected_subflow_node()
        if subflow_node is None:
            self._collapse_all_subflows()
            return
        nodes = self._expanded_subflow_nodes.pop(subflow_node.id, [])
        self._expanded_subflow_ids.pop(subflow_node.id, None)
        self._remove_expanded_nodes(nodes)
        self._debug_status.setText("已收起子流程")

    def _collapse_all_subflows(self) -> None:
        nodes = [node for group in self._expanded_subflow_nodes.values() for node in group]
        self._expanded_subflow_nodes.clear()
        self._expanded_subflow_ids.clear()
        self._remove_expanded_nodes(nodes)
        self._debug_status.setText("已收起所有子流程")

    def _remove_expanded_nodes(self, nodes: list[BaseNode]) -> None:
        if not nodes:
            return
        self._workflow_graph.delete_nodes(nodes)
        self._expanded_visual_node_ids -= {node.id for node in nodes}

    def _selected_subflow_node(self) -> BaseNode | None:
        candidates = list(self._workflow_graph.selected_nodes())
        if self._selected_graph_node is not None and self._selected_graph_node not in candidates:
            candidates.append(self._selected_graph_node)
        for node in candidates:
            if self._is_subflow_graph_node(node):
                self._selected_graph_node = node
                return node
        subflow_nodes = [
            node for node in self._workflow_graph.all_nodes() if self._is_subflow_graph_node(node)
        ]
        if len(subflow_nodes) == 1:
            self._selected_graph_node = subflow_nodes[0]
            self._load_selected_node(subflow_nodes[0])
            self._select_resources_for_node(subflow_nodes[0])
            return subflow_nodes[0]
        return None

    def _is_subflow_graph_node(self, node: BaseNode | None) -> bool:
        return self._is_enterable_workflow_node(node)

    def _is_enterable_workflow_node(self, node: BaseNode | None) -> bool:
        if node is None or not node.has_property("node_kind"):
            return False
        return str(node.get_property("node_kind") or "") in {NODE_SUBFLOW, NODE_LOOP}

    def _workflow_node_target_id(self, node: BaseNode | None) -> str:
        if node is None or not node.has_property("node_kind"):
            return ""
        node_kind = str(node.get_property("node_kind") or "")
        if node_kind == NODE_SUBFLOW:
            return str(node.get_property("subflow_id") or "")
        if node_kind != NODE_LOOP:
            return ""
        loop_body_id = str(node.get_property("loop_body_id") or "")
        if loop_body_id:
            return loop_body_id
        subflow = self._create_blank_subflow(f"{node.name()} Body")
        self._script.subflows.append(subflow)
        node.set_property("loop_body_id", subflow.id)
        self._refresh_workflow_targets()
        self._sync_node_editor_choices()
        self._persist_current_workflow()
        return subflow.id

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
        self._active_workflow_target = str(self._workflow_target_selector.currentData() or "main")
        self._render_workflow()

    def _start_debug_run(self) -> None:
        self._persist_current_workflow()
        self._start_workflow_run(
            self._current_workflow_data(),
            running_label="调试回放中",
            validation_title="流程校验失败",
        )

    def _start_workflow_run(
        self,
        workflow: dict[str, Any],
        *,
        running_label: str,
        validation_title: str,
    ) -> None:
        if self._debug_thread is not None and self._debug_thread.isRunning():
            return
        script = self._script_copy_with_workflow(workflow)
        issues = validate_visual_script(script)
        if issues:
            QMessageBox.warning(self, validation_title, "\n".join(issues[:20]))
            return
        runtime_parameters = {}
        if script.parameters:
            dialog = _RuntimeParameterDialog(
                script.parameters,
                script.parameter_presets,
                self,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            runtime_parameters = dialog.values()
        self._clear_debug_highlights()
        self._debug_stop.clear()
        self._debug_thread = _WorkflowDebugThread(
            script,
            self._project_dir,
            self._debug_stop,
            runtime_parameters,
            dry_run=False,
        )
        self._debug_log.clear()
        self._debug_thread.log.connect(self._update_debug_status)
        self._debug_thread.log.connect(self._append_debug_log)
        self._debug_thread.log.connect(self.inline_log.emit)
        self._debug_thread.event.connect(self._handle_debug_event)
        self._debug_thread.failed.connect(self._on_debug_failed)
        self._debug_thread.completed.connect(self._on_debug_completed)
        self._debug_thread.finished.connect(self._on_debug_finished)
        self._debug_status.setText(running_label)
        self._debug_run_button.setEnabled(False)
        self._debug_stop_button.setEnabled(True)
        self._quick_verify_button.setEnabled(False)
        self._inline_record_button.setEnabled(False)
        self.operation_started.emit()
        self.hide()
        QApplication.processEvents()
        self._debug_control.show_bottom_left()
        self._debug_status.setText(f"{running_label}，按 Esc 或 Ctrl+End 停止")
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

    def _show_anchor_markers(
        self,
        markers: list[dict[str, Any]],
        *,
        timeout_ms: int = 1400,
    ) -> None:
        self._recognition_overlay.show_markers(markers, timeout_ms=timeout_ms)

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
        self._debug_control.hide()
        self.showMaximized()
        self.raise_()
        self.activateWindow()
        QMessageBox.warning(self, "调试失败", message)

    def _on_debug_completed(self) -> None:
        self._debug_status.setText("调试完成")

    def _on_debug_finished(self) -> None:
        self._debug_control.hide()
        self.showMaximized()
        self.raise_()
        self.activateWindow()
        self._debug_run_button.setEnabled(True)
        self._debug_stop_button.setEnabled(False)
        self._quick_verify_button.setEnabled(True)
        self._inline_record_button.setEnabled(True)
        self._debug_thread = None

    def _update_debug_status(self, message: str) -> None:
        self._debug_status.setText(message[:80])

    def _clear_debug_log(self) -> None:
        self._debug_log.clear()

    def _append_debug_log(self, message: str) -> None:
        cursor = self._debug_log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if self._debug_log.toPlainText():
            cursor.insertBlock()
        text_format = QTextCharFormat()
        if _is_failure_log_line(message):
            text_format.setForeground(QColor("#ff5c5c"))
        elif _is_fallback_log_line(message):
            text_format.setForeground(QColor("#58a6ff"))
        elif _is_success_log_line(message):
            text_format.setForeground(QColor("#22c55e"))
        else:
            text_format.setForeground(
                self._debug_log.palette().color(self._debug_log.foregroundRole())
            )
        cursor.insertText(message, text_format)
        self._debug_log.setTextCursor(cursor)
        self._debug_log.ensureCursorVisible()

    def _verify_selected_node(self) -> None:
        self._persist_current_workflow()
        workflow = self._selected_region_workflow()
        if workflow is None:
            QMessageBox.information(
                self,
                "无法验证",
                "请先选中要验证的一个或多个流程图节点。",
            )
            return
        self._start_workflow_run(
            workflow,
            running_label="验证选中区域中",
            validation_title="选中区域校验失败",
        )

    def _anchor_for_selected_node(self) -> VisualAnchor | None:
        node = self._selected_graph_node
        if node is None:
            return None
        anchor_id = self._anchor_id_for_node(node)
        if not anchor_id:
            return None
        return next((item for item in self._script.anchors if item.id == anchor_id), None)

    def _start_inline_segment_recording(self) -> None:
        if self._inline_recording:
            return
        if self._debug_thread is not None and self._debug_thread.isRunning():
            QMessageBox.information(self, "调试运行中", "请先停止调试，再录制小段。")
            return
        if not has_admin_privileges():
            QMessageBox.warning(
                self,
                "需要管理员权限",
                "请用管理员权限启动本工具后再录制小段。",
            )
            return
        self._persist_current_workflow()
        self._project_dir.mkdir(parents=True, exist_ok=True)
        recorder = RecorderSession(
            self._project_dir,
            crop_size=self._crop_size,
            on_log=self.inline_log.emit,
            emergency_stop_key=EMERGENCY_STOP_KEY,
            emergency_stop_combo={"ctrl", "end"},
            on_stop_requested=self.inline_stop_requested.emit,
            ignored_regions=self._inline_ignored_recording_regions,
        )
        recorder.script = self._script
        self._inline_recorder = recorder
        self._inline_record_start_index = len(self._script.actions)
        self._inline_record_source_node = self._selected_graph_node
        self._inline_recording = True
        self._inline_record_button.setEnabled(False)
        self._debug_run_button.setEnabled(False)
        self._quick_verify_button.setEnabled(False)
        self._debug_status.setText("小段录制将在 600ms 后开始")
        self.operation_started.emit()
        self.hide()
        QApplication.processEvents()
        QTimer.singleShot(600, self._start_inline_segment_recorder_now)

    def _start_inline_segment_recorder_now(self) -> None:
        if not self._inline_recording:
            return
        recorder = self._inline_recorder
        if recorder is None:
            self.inline_record_failed.emit("录制器未初始化。")
            return
        try:
            recorder.start()
        except OptionalDependencyError as exc:
            self.inline_record_failed.emit(str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - surface startup failures to the editor.
            self.inline_record_failed.emit(str(exc))
            return
        self._inline_recording_control.show_bottom_left()
        self._debug_status.setText("小段录制中，点击浮窗停止")

    @Slot()
    def _stop_inline_segment_recording(self) -> None:
        if not self._inline_recording:
            return
        recorder = self._inline_recorder
        start_index = self._inline_record_start_index
        source_node = self._inline_record_source_node
        if recorder is not None:
            try:
                self._script = recorder.stop()
            except Exception as exc:  # noqa: BLE001 - stopping should still restore UI.
                self._restore_inline_recording_ui()
                QMessageBox.warning(self, "停止小段录制失败", str(exc))
                return
        end_index = len(self._script.actions)
        self._restore_inline_recording_ui()
        self.showMaximized()
        self.raise_()
        self.activateWindow()
        self._refresh_resources()
        created_nodes = self._create_action_nodes_for_range(start_index, end_index)
        previous = source_node
        for node in created_nodes:
            self._connect_inline_node(previous, node)
            previous = node
        if created_nodes:
            last_node = created_nodes[-1]
            last_node.set_selected(True)
            self._selected_graph_node = last_node
            self._load_selected_node(last_node)
            step_index = self._step_selector.findData(end_index - 1)
            self._step_selector.setCurrentIndex(max(0, step_index))
        self._script.settings["workflow_edited"] = True
        self._persist_current_workflow()
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText(f"已录制小段: {end_index - start_index} 个动作")

    @Slot(str)
    def _fail_inline_segment_recording(self, message: str) -> None:
        self._restore_inline_recording_ui()
        self.showMaximized()
        self.raise_()
        self.activateWindow()
        self._debug_status.setText("小段录制失败")
        QMessageBox.warning(self, "录制小段失败", message)

    def _restore_inline_recording_ui(self) -> None:
        self._inline_recording_control.hide()
        self._debug_control.hide()
        self._inline_recorder = None
        self._inline_recording = False
        self._inline_record_source_node = None
        self._inline_record_button.setEnabled(True)
        self._debug_run_button.setEnabled(True)
        self._quick_verify_button.setEnabled(True)

    def _create_action_nodes_for_range(self, start_index: int, end_index: int) -> list[BaseNode]:
        nodes: list[BaseNode] = []
        for action_index in range(start_index, end_index):
            node = self._create_action_node_for_index(action_index)
            if node is not None:
                nodes.append(node)
        return nodes

    def _create_action_node_for_index(self, action_index: int) -> BaseNode | None:
        if action_index < 0 or action_index >= len(self._script.actions):
            return None
        if self._is_attached_keyboard_action_index(action_index):
            return None
        type_name, _label = WORKFLOW_NODE_TYPES["action"]
        node = self._workflow_graph.create_node(
            type_name,
            name=action_label(
                self._script.actions[action_index],
                self._script.anchors,
                action_index,
            ),
            pos=(220, 160),
        )
        if node.has_property("action_index"):
            node.set_property("action_index", int(action_index))
        if node.has_property("action_indices"):
            group = self._action_group_for_anchor_action(action_index)
            node.set_property(
                "action_indices",
                ",".join(str(index) for index in group) if group else "",
            )
        return node

    def _connect_inline_node(self, source_node: BaseNode | None, target_node: BaseNode) -> None:
        if source_node is None or source_node is target_node:
            return
        input_port = target_node.inputs().get("in") or next(
            iter(target_node.inputs().values()),
            None,
        )
        if input_port is None:
            return
        for kind in (EDGE_SUCCESS, EDGE_NEXT):
            output = source_node.outputs().get(kind)
            if output is not None:
                output.connect_to(input_port)
                return

    def _inline_ignored_recording_regions(self) -> list[tuple[int, int, int, int]]:
        if not self._inline_recording_control.isVisible():
            return []
        return [self._inline_recording_control.region()]

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override name.
        if self._inline_recording:
            self._stop_inline_segment_recording()
        self._recognition_overlay.close()
        self._range_selector.close()
        self._debug_control.close()
        if self._debug_thread is not None and self._debug_thread.isRunning():
            self._debug_stop.set()
            self._debug_thread.wait(1000)
        super().closeEvent(event)

    def _on_node_selected(self, node: BaseNode) -> None:
        self._selected_graph_node = node
        self._load_selected_node(node)
        self._select_resources_for_node(node)

    def _on_node_selection_changed(
        self,
        selected_nodes: list[BaseNode],
        _deselected: list[BaseNode],
    ) -> None:
        node = selected_nodes[0] if selected_nodes else None
        self._selected_graph_node = node
        self._load_selected_node(node)
        self._select_resources_for_node(node)

    def _show_node_property_panel(self, show_node: bool) -> None:
        for widget in self._node_property_widgets:
            widget.setVisible(show_node)
            if hasattr(self, "_node_property_form"):
                label = self._node_property_form.labelForField(widget)
                if label is not None:
                    label.setVisible(show_node)
        for widget in self._flow_parameter_widgets:
            widget.setVisible(not show_node)
            if hasattr(self, "_flow_parameter_form"):
                label = self._flow_parameter_form.labelForField(widget)
                if label is not None:
                    label.setVisible(not show_node)

    def _set_node_field_visible(self, widget: QWidget, visible: bool) -> None:
        widget.setVisible(visible)
        label = self._node_property_form.labelForField(widget)
        if label is not None:
            label.setVisible(visible)

    def _show_node_fields_for_node(self, node: BaseNode) -> None:
        node_kind = (
            str(node.get_property("node_kind") or "")
            if node.has_property("node_kind")
            else ""
        )
        field_visibility = {
            self._node_action_selector: node.has_property("action_index"),
            self._node_action_name: node.has_property("action_index"),
            self._node_action_delay: node.has_property("action_index"),
            self._node_anchor_selector: (
                node.has_property("anchor_id") and node_kind != "image_condition"
            ),
            self._node_anchor_name: bool(self._anchor_id_for_node(node)),
            self._node_anchor_threshold: bool(self._anchor_id_for_node(node)),
            self._node_anchor_method: bool(self._anchor_id_for_node(node)),
            self._node_source_type: node.has_property("source_type"),
            self._node_source_name: node.has_property("source_name"),
            self._node_operator: node.has_property("operator"),
            self._node_value: node.has_property("value"),
            self._node_case_1_value: node.has_property("case_1_value"),
            self._node_case_2_value: node.has_property("case_2_value"),
            self._node_case_3_value: node.has_property("case_3_value"),
            self._node_wait_ms: node.has_property("wait_ms"),
            self._node_timeout_ms: node.has_property("timeout_ms"),
            self._node_retry_ms: node.has_property("retry_ms"),
            self._node_input_count: node.has_property("input_count"),
            self._node_loop_count: node.has_property("loop_count"),
            self._node_subflow_selector: node.has_property("subflow_id"),
            self._node_input_mapping: node.has_property("input_mapping"),
            self._node_output_mapping: node.has_property("output_mapping"),
            self._node_variable_name: node.has_property("variable_name"),
        }
        self._set_node_field_visible(self._node_name, True)
        for widget, visible in field_visibility.items():
            self._set_node_field_visible(widget, visible)

    def _refresh_flow_parameter_list(self) -> None:
        current_id = self._current_flow_parameter_id()
        self._flow_parameter_list.blockSignals(True)
        self._flow_parameter_list.clear()
        if not self._script.parameters:
            item = QListWidgetItem("没有全局参数")
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self._flow_parameter_list.addItem(item)
            self._flow_parameter_list.blockSignals(False)
            self._load_flow_parameter(-1)
            return
        for parameter in self._script.parameters:
            label = f"{parameter.name or parameter.id} ({parameter.id}) = {parameter.default}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, parameter.id)
            self._flow_parameter_list.addItem(item)
        row = 0
        if current_id:
            for index in range(self._flow_parameter_list.count()):
                item = self._flow_parameter_list.item(index)
                if item.data(Qt.ItemDataRole.UserRole) == current_id:
                    row = index
                    break
        self._flow_parameter_list.blockSignals(False)
        self._flow_parameter_list.setCurrentRow(row)
        self._load_flow_parameter(row)

    def _current_flow_parameter_id(self) -> str:
        item = self._flow_parameter_list.currentItem()
        return str(item.data(Qt.ItemDataRole.UserRole) or "") if item is not None else ""

    def _load_flow_parameter(self, row: int) -> None:
        self._loading_flow_parameter_fields = True
        try:
            enabled = 0 <= row < len(self._script.parameters)
            for widget in (
                self._flow_parameter_id,
                self._flow_parameter_name,
                self._flow_parameter_type,
                self._flow_parameter_default_row,
                self._flow_parameter_default,
                self._flow_parameter_options,
                self._flow_parameter_description,
                self._flow_parameter_delete,
            ):
                widget.setEnabled(enabled)
            if not enabled:
                self._flow_parameter_id.clear()
                self._flow_parameter_name.clear()
                self._flow_parameter_type.setCurrentText(PARAM_BOOL)
                self._flow_parameter_default.clear()
                self._flow_parameter_options.clear()
                self._flow_parameter_description.clear()
                return
            parameter = self._script.parameters[row]
            self._flow_parameter_id.setText(parameter.id)
            self._flow_parameter_name.setText(parameter.name)
            self._flow_parameter_type.setCurrentText(parameter.type)
            self._flow_parameter_default.setText(str(parameter.default))
            self._flow_parameter_options.setText(",".join(parameter.options))
            self._flow_parameter_description.setText(parameter.description)
        finally:
            self._refresh_flow_parameter_default_image_button()
            self._loading_flow_parameter_fields = False

    def _refresh_flow_parameter_default_image_button(self) -> None:
        self._flow_parameter_default_browse.setVisible(
            self._flow_parameter_type.currentText() == PARAM_IMAGE
        )

    def _choose_flow_parameter_default_image(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "选择图片",
            self._flow_parameter_default.text().strip(),
            "Images (*.png *.jpg *.jpeg *.bmp *.webp);;All Files (*)",
        )
        if path:
            self._flow_parameter_default.setText(path)

    def _add_flow_parameter(self) -> None:
        index = len(self._script.parameters) + 1
        parameter_id = f"param_{index}"
        while any(parameter.id == parameter_id for parameter in self._script.parameters):
            index += 1
            parameter_id = f"param_{index}"
        self._script.parameters.append(
            RuntimeParameter(
                id=parameter_id,
                name=f"Parameter {index}",
                type=PARAM_BOOL,
                default=False,
            )
        )
        self._refresh_flow_parameter_list()
        self._flow_parameter_list.setCurrentRow(len(self._script.parameters) - 1)
        self._commit_flow_parameter_change()

    def _delete_flow_parameter(self) -> None:
        row = self._flow_parameter_list.currentRow()
        if row < 0 or row >= len(self._script.parameters):
            return
        parameter_id = self._script.parameters[row].id
        del self._script.parameters[row]
        for preset in self._script.parameter_presets:
            preset.values.pop(parameter_id, None)
        self._refresh_flow_parameter_list()
        self._commit_flow_parameter_change()

    def _auto_apply_flow_parameter(self) -> None:
        if self._loading_flow_parameter_fields:
            return
        row = self._flow_parameter_list.currentRow()
        if row < 0 or row >= len(self._script.parameters):
            return
        parameter = self._script.parameters[row]
        old_id = parameter.id
        parameter.id = self._flow_parameter_id.text().strip() or parameter.id
        parameter.name = self._flow_parameter_name.text().strip() or parameter.name
        parameter.type = self._flow_parameter_type.currentText()
        parameter.default = _parse_runtime_parameter_default(
            parameter.type,
            self._flow_parameter_default.text(),
        )
        parameter.options = [
            item.strip()
            for item in self._flow_parameter_options.text().split(",")
            if item.strip()
        ]
        parameter.description = self._flow_parameter_description.text().strip()
        if old_id != parameter.id:
            for preset in self._script.parameter_presets:
                if old_id in preset.values and parameter.id not in preset.values:
                    preset.values[parameter.id] = preset.values.pop(old_id)
                else:
                    preset.values.pop(old_id, None)
        item = self._flow_parameter_list.item(row)
        if item is not None:
            item.setText(f"{parameter.name or parameter.id} ({parameter.id}) = {parameter.default}")
            item.setData(Qt.ItemDataRole.UserRole, parameter.id)
        self._sync_node_editor_choices()
        self._commit_flow_parameter_change()

    def _commit_flow_parameter_change(self) -> None:
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()

    def _select_resources_for_node(self, node: BaseNode | None) -> None:
        if node is None:
            return
        action_index = self._action_index_for_node(node)
        if action_index is not None:
            index = self._step_selector.findData(action_index)
            if index >= 0:
                self._step_selector.setCurrentIndex(index)
        else:
            self._step_selector.blockSignals(True)
            self._step_selector.clear()
            self._step_selector.addItem(node.name(), None)
            self._step_selector.blockSignals(False)
        anchor_id = self._anchor_id_for_node(node)
        if anchor_id:
            self._select_anchor_resource(anchor_id)

    def _action_index_for_node(self, node: BaseNode) -> int | None:
        if not node.has_property("action_index"):
            return None
        action_index = int(node.get_property("action_index") or 0)
        if 0 <= action_index < len(self._script.actions):
            return action_index
        return None

    def _anchor_id_for_node(self, node: BaseNode) -> str:
        action_index = self._action_index_for_node(node)
        if action_index is not None:
            return self._script.actions[action_index].anchor_id or ""
        if node.has_property("anchor_id"):
            return str(node.get_property("anchor_id") or "")
        return ""

    def _load_selected_node(self, node: BaseNode | None) -> None:
        self._loading_node_fields = True
        try:
            self._sync_node_editor_choices()
            if node is None:
                self._show_node_property_panel(False)
                self._refresh_flow_parameter_list()
                self._node_name.clear()
                self._node_value.clear()
                self._node_case_1_value.clear()
                self._node_case_2_value.clear()
                self._node_case_3_value.clear()
                self._node_input_mapping.clear()
                self._node_output_mapping.clear()
                self._node_variable_name.clear()
                self._node_action_name.clear()
                self._node_action_delay.setValue(0)
                self._node_anchor_name.clear()
                self._node_anchor_threshold.setValue(DEFAULT_THRESHOLD)
                self._node_anchor_method.setCurrentText(MATCH_OPENCV_TEMPLATE)
                self._node_wait_ms.setValue(DEFAULT_TIMEOUT_MS)
                self._node_timeout_ms.setValue(DEFAULT_TIMEOUT_MS)
                self._node_retry_ms.setValue(100)
                self._node_input_count.setValue(2)
                self._node_loop_count.setValue(1)
                return
            self._show_node_property_panel(True)
            self._show_node_fields_for_node(node)
            self._node_name.setText(node.name())
            if node.has_property("action_index"):
                action_index = int(node.get_property("action_index"))
                index = self._node_action_selector.findData(action_index)
                self._node_action_selector.setCurrentIndex(max(0, index))
                if 0 <= action_index < len(self._script.actions):
                    action = self._script.actions[action_index]
                    self._node_action_name.setText(action.name or node.name())
                    self._node_action_delay.setValue(action.delay_ms)
            if node.has_property("anchor_id"):
                index = self._node_anchor_selector.findData(node.get_property("anchor_id"))
                self._node_anchor_selector.setCurrentIndex(max(0, index))
            anchor = self._anchor_by_id(self._anchor_id_for_node(node))
            if anchor is not None:
                self._node_anchor_name.setText(anchor.name)
                self._node_anchor_threshold.setValue(anchor.threshold)
                self._node_anchor_method.setCurrentText(anchor.match_method)
            if node.has_property("source_type"):
                index = self._node_source_type.findData(str(node.get_property("source_type")))
                self._node_source_type.setCurrentIndex(max(0, index))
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
            if node.has_property("input_count"):
                self._node_input_count.setValue(int(node.get_property("input_count") or 2))
            if node.has_property("loop_count"):
                self._node_loop_count.setValue(int(node.get_property("loop_count") or 0))
            if node.has_property("subflow_id"):
                index = self._node_subflow_selector.findData(node.get_property("subflow_id"))
                self._node_subflow_selector.setCurrentIndex(max(0, index))
            if node.has_property("input_mapping"):
                self._node_input_mapping.setText(str(node.get_property("input_mapping") or ""))
            if node.has_property("output_mapping"):
                self._node_output_mapping.setText(str(node.get_property("output_mapping") or ""))
            if node.has_property("variable_name"):
                self._node_variable_name.setText(str(node.get_property("variable_name") or ""))
        finally:
            self._loading_node_fields = False

    def _apply_selected_node_properties(self) -> None:
        if self._loading_node_fields:
            return
        node = self._selected_graph_node
        if node is None:
            return
        changed = False
        old_name = node.name()
        new_name = self._node_name.text().strip() or node.name()
        node_name_changed = old_name != new_name
        if node_name_changed:
            node.set_name(new_name)
            changed = True
        if node.has_property("action_index"):
            action_index = int(self._node_action_selector.currentData() or 0)
            previous_action_index = int(node.get_property("action_index") or 0)
            changed |= self._set_node_property(
                node,
                "action_index",
                action_index,
            )
            if previous_action_index == action_index and 0 <= action_index < len(
                self._script.actions
            ):
                action = self._script.actions[action_index]
                action_name = self._node_action_name.text().strip()
                if node_name_changed and action_name in {"", action.name, old_name}:
                    action_name = new_name
                if action.name != action_name:
                    action.name = action_name
                    changed = True
                action_delay = self._node_action_delay.value()
                if action.delay_ms != action_delay:
                    action.delay_ms = action_delay
                    changed = True
        if (
            node.has_property("anchor_id")
            and str(node.get_property("node_kind") or "") != "image_condition"
        ):
            changed |= self._set_node_property(
                node,
                "anchor_id",
                str(self._node_anchor_selector.currentData() or ""),
            )
        anchor = self._anchor_by_id(self._anchor_id_for_node(node))
        if anchor is not None:
            anchor_name = self._node_anchor_name.text().strip()
            if anchor_name and anchor.name != anchor_name:
                anchor.name = anchor_name
                changed = True
            anchor_threshold = self._node_anchor_threshold.value()
            if anchor.threshold != anchor_threshold:
                anchor.threshold = anchor_threshold
                changed = True
            anchor_method = self._node_anchor_method.currentText()
            if anchor.match_method != anchor_method:
                anchor.match_method = anchor_method
                changed = True
        if node.has_property("source_type"):
            changed |= self._set_node_property(
                node,
                "source_type",
                self._node_source_type.currentData() or "parameter",
            )
        if node.has_property("source_name"):
            changed |= self._set_node_property(
                node,
                "source_name",
                self._node_source_name.currentText(),
            )
        if node.has_property("operator"):
            changed |= self._set_node_property(
                node,
                "operator",
                self._node_operator.currentText(),
            )
        if node.has_property("value"):
            changed |= self._set_node_property(node, "value", self._node_value.text())
        if node.has_property("case_1_value"):
            changed |= self._set_node_property(
                node,
                "case_1_value",
                self._node_case_1_value.text().strip(),
            )
        if node.has_property("case_2_value"):
            changed |= self._set_node_property(
                node,
                "case_2_value",
                self._node_case_2_value.text().strip(),
            )
        if node.has_property("case_3_value"):
            changed |= self._set_node_property(
                node,
                "case_3_value",
                self._node_case_3_value.text().strip(),
            )
        if node.has_property("wait_ms"):
            changed |= self._set_node_property(node, "wait_ms", self._node_wait_ms.value())
        if node.has_property("timeout_ms"):
            changed |= self._set_node_property(
                node,
                "timeout_ms",
                self._node_timeout_ms.value(),
            )
        if node.has_property("retry_ms"):
            changed |= self._set_node_property(node, "retry_ms", self._node_retry_ms.value())
        if node.has_property("input_count"):
            input_count = self._node_input_count.value()
            previous_input_count = int(node.get_property("input_count") or 2)
            if previous_input_count != input_count:
                self._ensure_merge_inputs(node, input_count)
                changed = True
        if node.has_property("loop_count"):
            changed |= self._set_node_property(node, "loop_count", self._node_loop_count.value())
        if node.has_property("subflow_id"):
            changed |= self._set_node_property(
                node,
                "subflow_id",
                str(self._node_subflow_selector.currentData() or ""),
            )
        if node.has_property("input_mapping"):
            changed |= self._set_node_property(
                node,
                "input_mapping",
                self._node_input_mapping.text().strip(),
            )
        if node.has_property("output_mapping"):
            changed |= self._set_node_property(
                node,
                "output_mapping",
                self._node_output_mapping.text().strip(),
            )
        if node.has_property("variable_name"):
            changed |= self._set_node_property(
                node,
                "variable_name",
                self._node_variable_name.text().strip(),
            )
        if not changed:
            return
        if node.id in self._expanded_visual_node_ids:
            self._persist_expanded_subflows()
        else:
            self._persist_current_workflow()
        self._script.settings["workflow_edited"] = True
        self._select_resources_for_node(node)
        self._sync_node_editor_choices()
        self._load_selected_node(node)
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText("节点属性已保存")

    def _auto_apply_node_properties(self) -> None:
        self._apply_selected_node_properties()

    def _open_node_config_dialog(self, node: BaseNode) -> None:
        dialog_class = _workflow_node_config_dialog_class(node)
        dialog = dialog_class(
            node,
            self._script,
            self._anchors_for_current_workflow(),
            self._project_dir,
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._apply_node_config_values(
            node,
            dialog.values(),
            force_save=(
                node.has_property("node_kind")
                and str(node.get_property("node_kind") or "") == "image_condition"
            ),
        )

    def _apply_node_config_values(
        self,
        node: BaseNode,
        values: dict[str, object],
        *,
        force_save: bool = False,
    ) -> None:
        changed = False
        name = str(values.get("name") or node.name()).strip() or node.name()
        if node.name() != name:
            node.set_name(name)
            changed = True
        for property_name, value in values.items():
            if property_name == "name" or not node.has_property(property_name):
                continue
            if property_name == "action_index":
                value = int(value or 0)
            if property_name == "input_count":
                value = max(2, min(20, int(value or 2)))
                self._ensure_merge_inputs(node, int(value))
            changed |= self._set_node_property(node, property_name, value)
        if node.has_property("action_index") and node.has_property("action_indices"):
            action_index = int(node.get_property("action_index") or 0)
            group = self._action_group_for_anchor_action(action_index)
            changed |= self._set_node_property(
                node,
                "action_indices",
                ",".join(str(index) for index in group) if group else "",
            )
        if not changed and not force_save:
            return
        if node.id in self._expanded_visual_node_ids:
            self._persist_expanded_subflows()
        else:
            self._persist_current_workflow()
        self._script.settings["workflow_edited"] = True
        self._selected_graph_node = node
        self._load_selected_node(node)
        self._select_resources_for_node(node)
        self._sync_node_editor_choices()
        if self._on_saved is not None:
            self._on_saved()
        self._debug_status.setText("节点设置已保存")

    def _set_node_property(self, node: BaseNode, name: str, value: object) -> bool:
        if node.get_property(name) == value:
            return False
        node.set_property(name, value)
        return True

    def _open_anchor_action_menu(self, global_pos: QPoint) -> None:
        node = self._selected_graph_node
        if node is None:
            return
        menu = QMenu(self)
        detail_action = menu.addAction("节点详情")
        detail_action.triggered.connect(
            lambda _checked=False, selected=node: self._open_node_config_dialog(selected)
        )
        action_index = self._action_index_for_node(node) if node is not None else None
        if action_index is not None:
            anchor_action = self._script.actions[action_index]
            if anchor_action.anchor_id:
                keyboard_action = menu.addAction("键盘动作")
                keyboard_action.triggered.connect(
                    lambda _checked=False, index=action_index: (
                        self._open_keyboard_action_dialog(index)
                    )
                )
        menu.exec(global_pos)

    def _open_keyboard_action_dialog(self, action_index: int) -> None:
        if action_index < 0 or action_index >= len(self._script.actions):
            return
        dialog = _KeyboardActionDialog(self, action_index)
        dialog.exec()
        self._refresh_resources()

    def _add_keyboard_action_after_anchor(self, action_index: int) -> None:
        if action_index < 0 or action_index >= len(self._script.actions):
            return
        keyboard_indexes = self._keyboard_action_indexes_after(action_index)
        insert_index = action_index + 1 + len(keyboard_indexes)
        value, ok = QInputDialog.getText(self, "添加键盘动作", "按键或组合键")
        if not ok:
            return
        keys = _split_hotkey_keys(value)
        if not keys:
            return
        action = (
            RecordedAction(
                type=HOTKEY,
                keys=keys,
                delay_ms=100,
            )
            if len(keys) > 1
            else RecordedAction(
                type=KEYPRESS,
                key=keys[0],
                delay_ms=100,
            )
        )
        self._script.actions.insert(insert_index, action)
        self._shift_workflow_action_indices_after_insert(insert_index)
        self._shift_graph_action_indices_after_insert(insert_index)
        self._refresh_actions_after_script_change()
        self._debug_status.setText("已添加键盘动作")

    def _refresh_actions_after_script_change(self) -> None:
        self._refresh_resources()
        self._refresh_action_node_names()
        self._refresh_graph_keyboard_groups()
        self._persist_current_workflow()
        self._script.settings["workflow_edited"] = True
        if self._on_saved is not None:
            self._on_saved()

    def _create_inserted_keyboard_node(
        self,
        insert_index: int,
        previous_action_index: int,
    ) -> None:
        self._shift_graph_action_indices_after_insert(insert_index)
        node = self._create_action_node_for_index(insert_index)
        if node is None:
            return
        previous_node = self._graph_node_for_action_index(previous_action_index)
        if previous_node is None:
            return
        try:
            node.set_pos(previous_node.x_pos() + 240, previous_node.y_pos() + 70)
        except TypeError:
            node.set_pos((previous_node.x_pos() + 240, previous_node.y_pos() + 70))
        output = previous_node.outputs().get(EDGE_SUCCESS) or previous_node.outputs().get(EDGE_NEXT)
        previous_targets = list(output.connected_ports()) if output is not None else []
        if output is not None:
            for target_port in previous_targets:
                output.disconnect_from(target_port)
        self._connect_graph_nodes(previous_node, node, EDGE_SUCCESS)
        for target_port in previous_targets:
            target_node = target_port.node()
            if target_node is not node:
                self._connect_graph_nodes(node, target_node, EDGE_SUCCESS)

    def _graph_node_for_action_index(self, action_index: int) -> BaseNode | None:
        for node in self._workflow_graph.all_nodes():
            if not node.has_property("action_index"):
                continue
            if int(node.get_property("action_index") or 0) == action_index:
                return node
        return None

    def _shift_graph_action_indices_after_insert(self, insert_index: int) -> None:
        for node in self._workflow_graph.all_nodes():
            if node.has_property("action_index"):
                action_index = int(node.get_property("action_index") or 0)
                shifted_index = _shift_action_index_after_insert(action_index, insert_index)
                if shifted_index != action_index:
                    node.set_property("action_index", shifted_index)
            if node.has_property("action_indices"):
                indexes = _action_index_values(node.get_property("action_indices"))
                if indexes:
                    shifted = [
                        _shift_action_index_after_insert(index, insert_index)
                        for index in indexes
                    ]
                    node.set_property("action_indices", ",".join(str(index) for index in shifted))

    def _keyboard_action_indexes_after(self, action_index: int) -> list[int]:
        indexes: list[int] = []
        for index in range(action_index + 1, len(self._script.actions)):
            action = self._script.actions[index]
            if action.type not in KEYBOARD_ACTION_TYPES:
                break
            indexes.append(index)
        return indexes

    def _node_action_indices(self, node: dict[str, Any]) -> list[int]:
        try:
            action_index = int(node.get("action_index", -1))
        except (TypeError, ValueError):
            action_index = -1
        if "action_indices" in node:
            indexes = _action_index_values(node.get("action_indices"))
            if action_index >= 0 and action_index not in indexes:
                indexes = [action_index, *indexes]
            return indexes
        if "action_index" not in node:
            return []
        return [action_index] if action_index >= 0 else []

    def _attached_keyboard_owner_by_index(self) -> dict[int, int]:
        owner_by_keyboard: dict[int, int] = {}
        owner_index: int | None = None
        previous_index: int | None = None
        for index, action in enumerate(self._script.actions):
            if action.type in KEYBOARD_ACTION_TYPES:
                if owner_index is not None and previous_index == index - 1:
                    owner_by_keyboard[index] = owner_index
                previous_index = index
                continue
            owner_index = index if action.anchor_id else None
            previous_index = index
        return owner_by_keyboard

    def _is_attached_keyboard_action_index(self, action_index: int) -> bool:
        return action_index in self._attached_keyboard_owner_by_index()

    def _action_group_for_anchor_action(self, action_index: int) -> list[int]:
        if action_index < 0 or action_index >= len(self._script.actions):
            return []
        action = self._script.actions[action_index]
        if not action.anchor_id or action.type in KEYBOARD_ACTION_TYPES:
            return []
        return [action_index, *self._keyboard_action_indexes_after(action_index)]

    def _edit_keyboard_action(self, action_index: int) -> None:
        if action_index < 0 or action_index >= len(self._script.actions):
            return
        action = self._script.actions[action_index]
        if action.type not in KEYBOARD_ACTION_TYPES:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("编辑键盘动作")
        key_input = QLineEdit("+".join(action.keys) if action.type == HOTKEY else action.key or "")
        delay_input = QSpinBox()
        delay_input.setRange(0, 600_000)
        delay_input.setValue(action.delay_ms)
        form = QFormLayout()
        form.addRow("按键/组合键", key_input)
        form.addRow("延迟 ms", delay_input)
        ok_button = QPushButton("保存")
        cancel_button = QPushButton("取消")
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(ok_button)
        button_row.addWidget(cancel_button)
        layout = QVBoxLayout(dialog)
        layout.addLayout(form)
        layout.addLayout(button_row)
        ok_button.clicked.connect(dialog.accept)
        cancel_button.clicked.connect(dialog.reject)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        keys = _split_hotkey_keys(key_input.text())
        if not keys:
            return
        if len(keys) > 1:
            action.type = HOTKEY
            action.keys = keys
            action.key = None
        else:
            if action.type == HOTKEY:
                action.type = KEYPRESS
            action.key = keys[0]
            action.keys = []
        action.delay_ms = delay_input.value()
        self._refresh_actions_after_script_change()
        self._debug_status.setText("已更新键盘动作")

    def _delete_keyboard_action(self, action_index: int) -> None:
        if action_index < 0 or action_index >= len(self._script.actions):
            return
        if action_index not in self._attached_keyboard_owner_by_index():
            return
        del self._script.actions[action_index]
        removed_indexes = {action_index}
        self._delete_action_nodes_and_shift_indices(removed_indexes)
        self._shift_workflow_action_indices_after_delete(removed_indexes)
        self._refresh_actions_after_script_change()
        self._debug_status.setText("已删除键盘动作")

    def _reorder_keyboard_actions(
        self,
        anchor_action_index: int,
        ordered_indexes: list[int],
    ) -> None:
        keyboard_indexes = self._keyboard_action_indexes_after(anchor_action_index)
        if sorted(ordered_indexes) != keyboard_indexes:
            return
        actions_by_index = {
            index: copy.deepcopy(self._script.actions[index])
            for index in keyboard_indexes
        }
        for target_index, source_index in zip(keyboard_indexes, ordered_indexes, strict=True):
            self._script.actions[target_index] = actions_by_index[source_index]
        self._refresh_actions_after_script_change()
        self._debug_status.setText("已调整键盘动作顺序")

    def _set_hotkey_after_anchor(self, action_index: int) -> None:
        keyboard_indexes = self._keyboard_action_indexes_after(action_index)
        if not keyboard_indexes:
            QMessageBox.information(self, "没有键盘动作", "这个锚点后面没有连续的键盘动作。")
            return
        default_value = _default_hotkey_from_actions(
            [self._script.actions[index] for index in keyboard_indexes]
        )
        value, ok = QInputDialog.getText(self, "设置组合键", "组合键", text=default_value)
        if not ok:
            return
        keys = _split_hotkey_keys(value)
        if not keys:
            return
        first_index = keyboard_indexes[0]
        first_action = self._script.actions[first_index]
        removed_indexes = keyboard_indexes[1:]
        self._script.actions[first_index] = RecordedAction(
            type=HOTKEY,
            keys=keys,
            delay_ms=first_action.delay_ms,
            timeout_ms=first_action.timeout_ms,
            retry_ms=first_action.retry_ms,
            timeout_policy=first_action.timeout_policy,
            timeout_target_index=first_action.timeout_target_index,
        )
        for index in reversed(removed_indexes):
            del self._script.actions[index]
        if removed_indexes:
            self._delete_action_nodes_and_shift_indices(set(removed_indexes))
            self._shift_workflow_action_indices_after_delete(set(removed_indexes))
        self._refresh_actions_after_script_change()
        self._debug_status.setText("已设置组合键")

    def _refresh_action_node_names(self) -> None:
        for node in self._workflow_graph.all_nodes():
            action_index = self._action_index_for_node(node)
            if action_index is None:
                continue
            node.set_name(
                action_label(
                    self._script.actions[action_index],
                    self._script.anchors,
                    action_index,
                )
            )

    def _refresh_graph_keyboard_groups(self) -> None:
        for node in self._workflow_graph.all_nodes():
            action_index = self._action_index_for_node(node)
            if action_index is None:
                continue
            group = self._action_group_for_anchor_action(action_index)
            if node.has_property("action_indices"):
                node.set_property(
                    "action_indices",
                    ",".join(str(index) for index in (group or [action_index])),
                )

    def _delete_action_nodes_and_shift_indices(self, removed_indexes: set[int]) -> None:
        nodes_to_delete: list[BaseNode] = []
        for node in self._workflow_graph.all_nodes():
            action_index = self._action_index_for_node(node)
            if action_index is None:
                continue
            if action_index in removed_indexes:
                nodes_to_delete.append(node)
                continue
            shifted_index = _shift_action_index(action_index, removed_indexes)
            if shifted_index != action_index and node.has_property("action_index"):
                node.set_property("action_index", shifted_index)
            if node.has_property("action_indices"):
                shifted = [
                    _shift_action_index(index, removed_indexes)
                    for index in _action_index_values(node.get_property("action_indices"))
                    if index not in removed_indexes
                ]
                node.set_property("action_indices", ",".join(str(index) for index in shifted))
        if nodes_to_delete:
            self._workflow_graph.delete_nodes(nodes_to_delete)

    def _shift_workflow_action_indices_after_delete(self, removed_indexes: set[int]) -> None:
        self._shift_workflow_action_indices(self._script.workflow, removed_indexes)
        for subflow in self._script.subflows:
            self._shift_workflow_action_indices(subflow.workflow, removed_indexes)

    def _shift_workflow_action_indices_after_insert(self, insert_index: int) -> None:
        self._shift_workflow_action_indices_for_insert(self._script.workflow, insert_index)
        for subflow in self._script.subflows:
            self._shift_workflow_action_indices_for_insert(subflow.workflow, insert_index)

    def _shift_workflow_action_indices_for_insert(
        self,
        workflow: dict[str, Any],
        insert_index: int,
    ) -> None:
        for node in workflow.get("nodes", []):
            if "action_index" in node:
                action_index = int(node.get("action_index") or 0)
                node["action_index"] = _shift_action_index_after_insert(
                    action_index,
                    insert_index,
                )
            if "action_indices" in node:
                node["action_indices"] = [
                    _shift_action_index_after_insert(index, insert_index)
                    for index in _action_index_values(node.get("action_indices"))
                ]

    def _shift_workflow_action_indices(
        self,
        workflow: dict[str, Any],
        removed_indexes: set[int],
    ) -> None:
        removed_node_ids: set[str] = set()
        for node in workflow.get("nodes", []):
            if "action_index" in node:
                action_index = int(node.get("action_index") or 0)
                if action_index in removed_indexes:
                    removed_node_ids.add(str(node.get("id") or ""))
                    continue
                node["action_index"] = _shift_action_index(action_index, removed_indexes)
            if "action_indices" in node:
                shifted = [
                    _shift_action_index(index, removed_indexes)
                    for index in _action_index_values(node.get("action_indices"))
                    if index not in removed_indexes
                ]
                if shifted:
                    node["action_indices"] = shifted
                else:
                    removed_node_ids.add(str(node.get("id") or ""))
        if not removed_node_ids:
            return
        workflow["nodes"] = [
            node
            for node in workflow.get("nodes", [])
            if str(node.get("id") or "") not in removed_node_ids
        ]
        workflow["edges"] = [
            edge
            for edge in workflow.get("edges", [])
            if str(edge.get("source") or "") not in removed_node_ids
            and str(edge.get("target") or "") not in removed_node_ids
        ]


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
        self._script_file_label = QLabel("未保存")
        self._project_dir_button = QPushButton("选择目录")
        self._start_button = QPushButton("开始录制")
        self._stop_button = QPushButton("停止录制")
        self._workflow_button = QPushButton("流程图")
        self._save_button = QPushButton("保存")
        self._export_button = QPushButton("另存为")
        self._open_button = QPushButton("打开脚本")
        self._menu_bar = QMenuBar()
        self._menu_bar.setNativeMenuBar(False)
        file_menu = self._menu_bar.addMenu("文件")
        self._open_action = QAction("打开", self)
        self._new_workflow_action = QAction("新建流程", self)
        self._open_workflow_action = QAction("打开流程", self)
        self._save_action = QAction("保存", self)
        self._save_action.setShortcut(QKeySequence.StandardKey.Save)
        self._save_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._save_as_action = QAction("另存为", self)
        self._save_as_action.setShortcut(QKeySequence.StandardKey.SaveAs)
        file_menu.addAction(self._open_action)
        file_menu.addAction(self._new_workflow_action)
        file_menu.addAction(self._open_workflow_action)
        file_menu.addAction(self._save_action)
        file_menu.addAction(self._save_as_action)
        self.addAction(self._save_action)
        self._log_button = QPushButton("日志")
        self._test_button = QPushButton("测试识别")
        self._play_button = QPushButton("本地回放")
        self._stop_playback_button = QPushButton("停止回放")
        self._coordinate_fallback = QCheckBox("坐标兜底")

        self._anchor_list = QListWidget()
        self._anchor_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._action_table = QTableWidget(0, 5)
        self._preview = _ImagePreviewWidget("未选择锚点", "锚点预览")
        self._preview.set_actions(
            [("替换图片", "replace"), ("框选裁剪", "crop"), ("点击点", "click_point")]
        )
        self._name = QLineEdit()
        self._threshold = QDoubleSpinBox()
        self._method = QComboBox()
        self._apply_button = QPushButton("应用修改")
        self._replace_button = QPushButton("替换图片")
        self._crop_button = QPushButton("框选裁剪")
        self._click_point_button = QPushButton("点击点")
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
        self._loading_action_fields = False

        self._build_layout()
        self._connect_signals()
        self._install_global_hotkeys()
        self._load_last_script()
        self._refresh()
        QShortcut(QKeySequence("Delete"), self._anchor_list, activated=self._delete_selected_anchor)
        for widget in (
            self._preview,
            self._replace_button,
            self._crop_button,
            self._click_point_button,
        ):
            widget.installEventFilter(self)
            widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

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
        self._project_dir_input.setMaximumWidth(360)
        self._project_dir_input.setMinimumWidth(220)

        project_row = QHBoxLayout()
        project_row.addWidget(QLabel("工作目录"))
        project_row.addWidget(self._project_dir_input, 0)
        project_row.addWidget(self._project_dir_button)
        project_row.addWidget(self._script_file_label, 1)
        project_row.addWidget(self._open_button)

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
        action_buttons.addWidget(self._delete_fallback_button)
        action_buttons.addWidget(self._delete_action_button)
        action_buttons.addStretch(1)

        self._threshold.setRange(0.01, 1.0)
        self._threshold.setSingleStep(0.01)
        self._threshold.setDecimals(2)
        self._method.addItems(list(MATCH_METHODS))
        anchor_form = QFormLayout()
        anchor_form.addRow("锚点别名", self._name)
        anchor_form.addRow("阈值", self._threshold)
        anchor_form.addRow("识别方式", self._method)
        anchor_buttons = QHBoxLayout()
        anchor_buttons.addWidget(self._replace_button)
        anchor_buttons.addWidget(self._crop_button)
        anchor_buttons.addWidget(self._click_point_button)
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

        layout.setMenuBar(self._menu_bar)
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
        self._open_action.triggered.connect(self._open_script)
        self._new_workflow_action.triggered.connect(self._new_workflow_script)
        self._open_workflow_action.triggered.connect(self._open_workflow_script)
        self._save_action.triggered.connect(self._save_script)
        self._save_as_action.triggered.connect(self._save_script_as)
        self._save_button.clicked.connect(self._save_script)
        self._export_button.clicked.connect(self._save_script_as)
        self._open_button.clicked.connect(self._open_script)
        self._log_button.clicked.connect(self._open_log_window)
        self._test_button.clicked.connect(self._test_selected_anchor)
        self._play_button.clicked.connect(self._start_playback)
        self._stop_playback_button.clicked.connect(self._stop_playback)
        self._coordinate_fallback.toggled.connect(self._update_coordinate_fallback)
        self._name.editingFinished.connect(self._apply_anchor_name_edit)
        self._threshold.valueChanged.connect(self._auto_apply_anchor_edits)
        self._method.currentTextChanged.connect(self._auto_apply_anchor_edits)
        self._replace_button.clicked.connect(self._replace_anchor_image)
        self._crop_button.clicked.connect(self._crop_anchor_image)
        self._click_point_button.clicked.connect(self._set_anchor_click_point)
        self._preview.action_requested.connect(self._handle_anchor_page_preview_action)
        self._action_delay.valueChanged.connect(self._auto_apply_action_edits)
        self._action_timeout.valueChanged.connect(self._auto_apply_action_edits)
        self._timeout_policy.currentIndexChanged.connect(self._auto_apply_action_edits)
        self._timeout_target.valueChanged.connect(self._auto_apply_action_edits)
        self._delete_action_button.clicked.connect(self._delete_selected_action)
        self._delete_fallback_button.clicked.connect(self._delete_action_fallback)
        self._anchor_list.currentRowChanged.connect(self._select_anchor)
        self._anchor_list.itemDoubleClicked.connect(self._anchor_list.editItem)
        self._anchor_list.itemChanged.connect(self._rename_anchor_from_list)
        self._anchor_list.customContextMenuRequested.connect(self._open_anchor_list_menu)
        self._action_table.currentCellChanged.connect(self._select_action)
        self._action_table.itemChanged.connect(self._apply_action_table_item)
        self.hotkey_start_requested.connect(self._start_recording)
        self.hotkey_stop_requested.connect(self._stop_recording)
        self.hotkey_capture_requested.connect(self._capture_cursor_now)
        self.recording_changed.connect(self._on_recording_changed)
        self.recorder_log.connect(self._append_log)
        self._log_window.clear_requested.connect(self._clear_logs)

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
        self._log_window.hide()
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
        if not self._script.workflow.get("nodes") and not self._script.settings.get(
            "workflow_edited"
        ):
            self._script.workflow = build_linear_workflow(self._script)
        self._workflow_window = WorkflowEditorWindow(
            self._script,
            self._project_dir,
            crop_size=self._crop_size.value(),
            on_saved=self._on_workflow_saved,
            on_save_requested=self._save_workflow_from_editor,
            on_new_workflow=self._new_workflow_script,
        )
        self._workflow_window.inline_log.connect(self._append_log)
        self._workflow_window.operation_started.connect(self._log_window.hide)
        self._workflow_window.showMaximized()
        self._workflow_window.raise_()
        self._workflow_window.activateWindow()

    def _new_workflow_script(self) -> None:
        if self._script.anchors or self._script.actions or self._script.workflow.get("nodes"):
            reply = QMessageBox.question(
                self,
                "新建流程",
                "确定新建一个全新的空流程吗？当前脚本不会被继续使用，未保存的修改请先保存。",
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self._script = VisualScript()
        self._script.workflow = _blank_workflow_data(main=True)
        self._script.settings["workflow_edited"] = True
        self._current_script_path = None
        self._refresh()
        if self._workflow_window is not None:
            self._workflow_window.close()
        self._open_workflow_editor()

    def _on_workflow_saved(self) -> None:
        self._script.settings["workflow_edited"] = True
        self._refresh_actions()
        self._append_log("已保存流程图。")
        self._autosave_script(log_success=False)

    def _save_workflow_from_editor(self) -> bool:
        self._script.settings["workflow_edited"] = True
        self._refresh_actions()
        saved = self._save_script()
        if saved:
            self._append_log("已保存流程图。")
            self._refresh()
        return saved

    def _save_script(self) -> bool:
        if self._current_script_path is None:
            return self._save_script_as()
        return self._save_script_to_path(self._current_script_path, log_prefix="已保存")

    def _save_script_as(self) -> bool:
        default_path = self._current_script_path or (
            self._project_dir / "visual_script.war3vrec.json"
        )
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "另存为图片脚本",
            str(default_path),
            "Visual recordings (*.war3vrec.json);;JSON (*.json)",
        )
        if not path:
            return False
        target = Path(path)
        if not self._save_script_to_path(target, copy_assets=True, log_prefix="已另存为"):
            return False
        self._project_dir = target.parent
        self._project_dir_input.setText(str(self._project_dir))
        self._remember_script_path(target)
        self._refresh()
        return True

    def _export_script(self) -> None:
        self._save_script_as()

    def _open_workflow_script(self) -> None:
        if not self._open_script():
            return
        if self._workflow_window is not None:
            self._workflow_window.close()
        self._open_workflow_editor()

    def _open_script(self) -> bool:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "打开图片脚本",
            str(self._last_script_dialog_path()),
            "Visual recordings (*.war3vrec.json);;JSON (*.json)",
        )
        if not path:
            return False
        try:
            self._script = load_script(path)
        except Exception as exc:  # noqa: BLE001 - show parse errors to the user.
            QMessageBox.critical(self, "打开失败", str(exc))
            return False
        self._current_script_path = Path(path)
        self._project_dir = Path(path).parent
        self._project_dir_input.setText(str(self._project_dir))
        self._remember_script_path(self._current_script_path)
        self._append_script_summary("已打开", Path(path))
        if not self._script.anchors and not self._script.actions:
            QMessageBox.information(self, "空脚本", "这个脚本里没有锚点或动作。")
        self._refresh()
        return True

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

    def _update_coordinate_fallback(self, enabled: bool) -> None:
        self._script.settings["allow_coordinate_fallback"] = bool(enabled)
        self._autosave_script()

    def _auto_apply_anchor_edits(self) -> None:
        self._apply_anchor_edits(log_change=False)

    def _apply_anchor_edits(self, *, log_change: bool = True) -> None:
        if self._loading_anchor_fields:
            return
        anchor = self._selected_anchor()
        if anchor is None:
            return
        threshold = self._threshold.value()
        match_method = self._method.currentText()
        changed = anchor.threshold != threshold or anchor.match_method != match_method
        if not changed:
            return
        anchor.threshold = threshold
        anchor.match_method = match_method
        if log_change:
            self._append_log(f"已更新锚点: {anchor.name}")
        self._autosave_script()
        self._refresh_anchor_list_preserving_selection()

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
        self._autosave_script()
        self._refresh_anchor_list_preserving_selection()

    def _rename_anchor_from_list(self, item: QListWidgetItem) -> None:
        if self._loading_anchor_fields:
            return
        row = self._anchor_list.row(item)
        anchor = self._anchor_by_row(row)
        if anchor is None:
            return
        new_name = item.text().strip()
        if not new_name:
            item.setText(anchor.name)
            return
        if new_name == anchor.name:
            return
        anchor.name = new_name
        self._name.setText(new_name)
        self._append_log(f"已更新锚点别名: {anchor.name}")
        self._autosave_script()
        self._refresh_anchor_list_preserving_selection()

    def _open_anchor_list_menu(self, pos: QPoint) -> None:
        item = self._anchor_list.itemAt(pos)
        if item is None:
            return
        row = self._anchor_list.row(item)
        self._anchor_list.setCurrentRow(row)
        anchor = self._anchor_by_row(row)
        if anchor is None:
            return
        action_index = self._click_action_index_for_anchor(anchor.id)
        menu = QMenu(self)
        parent_action = menu.addAction("插入 parent")
        parent_action.setEnabled(action_index is not None)
        parent_action.triggered.connect(
            lambda _checked=False, anchor_id=anchor.id: self._insert_parent_anchor(anchor_id)
        )
        after_action = menu.addAction("插入 after")
        after_action.setEnabled(action_index is not None)
        after_action.triggered.connect(
            lambda _checked=False, anchor_id=anchor.id: self._insert_after_anchor(anchor_id)
        )
        menu.exec(self._anchor_list.viewport().mapToGlobal(pos))

    def _insert_parent_anchor(self, anchor_id: str) -> None:
        action_index = self._click_action_index_for_anchor(anchor_id)
        if action_index is None:
            return
        anchor_index, click_anchor = self._anchor_index_and_item(anchor_id)
        if click_anchor is None:
            return
        parent_anchor = self._create_empty_related_anchor(
            name=f"parent_{len(self._script.anchors) + 1}",
            source_anchor=click_anchor,
        )
        click_anchor.parent_anchor_id = parent_anchor.id
        self._script.anchors.insert(anchor_index, parent_anchor)
        self._append_log(f"已插入 parent: {parent_anchor.name} -> {click_anchor.name}")
        self._autosave_script()
        self._refresh()
        self._select_anchor_by_id(parent_anchor.id)

    def _insert_after_anchor(self, anchor_id: str) -> None:
        action_index = self._click_action_index_for_anchor(anchor_id)
        if action_index is None:
            return
        anchor_index, source_anchor = self._anchor_index_and_item(anchor_id)
        if source_anchor is None:
            return
        after_anchor = self._create_empty_related_anchor(
            name=f"after_{len(self._script.anchors) + 1}",
            source_anchor=source_anchor,
        )
        action = self._script.actions[action_index]
        check_index = len(action.post_checks) + 1
        action.post_checks.append(
            {
                "id": f"post_{check_index}",
                "name": after_anchor.name,
                "anchor_id": after_anchor.id,
                "edge": EDGE_SUCCESS,
            }
        )
        self._script.anchors.insert(anchor_index + 1, after_anchor)
        self._append_log(f"已插入 after: {after_anchor.name} -> 动作 {action_index + 1}")
        self._autosave_script()
        self._refresh()
        self._select_anchor_by_id(after_anchor.id)

    def _create_empty_related_anchor(
        self,
        *,
        name: str,
        source_anchor: VisualAnchor,
    ) -> VisualAnchor:
        anchor_id = uuid.uuid4().hex[:10]
        return VisualAnchor(
            id=anchor_id,
            name=name,
            image_path="",
            crop_size=source_anchor.crop_size,
            click_offset_ratio=(0.5, 0.5),
            match_method=source_anchor.match_method,
            threshold=source_anchor.threshold,
            window_title=source_anchor.window_title,
            window_class=source_anchor.window_class,
            window_process=source_anchor.window_process,
        )

    def _click_action_index_for_anchor(self, anchor_id: str) -> int | None:
        for index, action in enumerate(self._script.actions):
            if action.type == CLICK_ANCHOR and action.anchor_id == anchor_id:
                return index
        return None

    def _delete_selected_anchor(self) -> None:
        row = self._anchor_list.currentRow()
        anchor = self._anchor_by_row(row)
        if anchor is None:
            return
        anchor_id = anchor.id
        removed_action_indexes = self._action_indexes_for_anchor_delete(anchor_id)
        self._delete_anchor_image_file(anchor)
        del self._script.anchors[row]
        self._remove_anchor_references(anchor_id)
        if removed_action_indexes:
            for index in sorted(removed_action_indexes, reverse=True):
                del self._script.actions[index]
            self._shift_timeout_targets_after_action_delete(removed_action_indexes)
            self._shift_workflows_after_action_delete(removed_action_indexes)
        self._append_log(f"已删除锚点: {anchor.name}")
        self._autosave_script()
        self._refresh()
        if self._script.anchors:
            self._anchor_list.setCurrentRow(min(row, len(self._script.anchors) - 1))

    def _action_indexes_for_anchor_delete(self, anchor_id: str) -> set[int]:
        removed_indexes: set[int] = set()
        for index, action in enumerate(self._script.actions):
            if action.anchor_id != anchor_id:
                continue
            removed_indexes.add(index)
            if action.type == CLICK_ANCHOR:
                removed_indexes.update(self._keyboard_action_indexes_after_main(index))
        return removed_indexes

    def _keyboard_action_indexes_after_main(self, action_index: int) -> list[int]:
        indexes: list[int] = []
        for index in range(action_index + 1, len(self._script.actions)):
            if self._script.actions[index].type not in KEYBOARD_ACTION_TYPES:
                break
            indexes.append(index)
        return indexes

    def _remove_anchor_references(self, anchor_id: str) -> None:
        for item in self._script.anchors:
            if item.parent_anchor_id == anchor_id:
                item.parent_anchor_id = None
        for action in self._script.actions:
            action.post_checks = [
                post_check
                for post_check in action.post_checks
                if str(post_check.get("anchor_id") or "") != anchor_id
            ]
            for index, post_check in enumerate(action.post_checks, start=1):
                post_check["id"] = f"post_{index}"

    def _delete_anchor_image_file(self, anchor: VisualAnchor) -> None:
        if not anchor.image_path:
            return
        try:
            resolve_anchor_image_path(anchor, self._project_dir).unlink(missing_ok=True)
        except OSError:
            return

    def _shift_timeout_targets_after_action_delete(self, removed_indexes: set[int]) -> None:
        for action in self._script.actions:
            target_index = action.timeout_target_index
            if target_index is None:
                continue
            if target_index in removed_indexes:
                action.timeout_target_index = None
                action.timeout_policy = TIMEOUT_NEXT
                continue
            action.timeout_target_index = _shift_action_index(target_index, removed_indexes)

    def _shift_workflows_after_action_delete(self, removed_indexes: set[int]) -> None:
        self._shift_workflow_after_action_delete(self._script.workflow, removed_indexes)
        for subflow in self._script.subflows:
            self._shift_workflow_after_action_delete(subflow.workflow, removed_indexes)

    def _shift_workflow_after_action_delete(
        self,
        workflow: dict[str, Any],
        removed_indexes: set[int],
    ) -> None:
        removed_node_ids: set[str] = set()
        for node in workflow.get("nodes", []):
            if "action_index" in node:
                action_index = int(node.get("action_index") or 0)
                if action_index in removed_indexes:
                    removed_node_ids.add(str(node.get("id") or ""))
                    continue
                node["action_index"] = _shift_action_index(action_index, removed_indexes)
            if "action_indices" in node:
                shifted = [
                    _shift_action_index(index, removed_indexes)
                    for index in _action_index_values(node.get("action_indices"))
                    if index not in removed_indexes
                ]
                if shifted:
                    node["action_indices"] = shifted
                else:
                    removed_node_ids.add(str(node.get("id") or ""))
        if not removed_node_ids:
            return
        workflow["nodes"] = [
            node
            for node in workflow.get("nodes", [])
            if str(node.get("id") or "") not in removed_node_ids
        ]
        workflow["edges"] = [
            edge
            for edge in workflow.get("edges", [])
            if str(edge.get("source") or "") not in removed_node_ids
            and str(edge.get("target") or "") not in removed_node_ids
        ]
        if str(workflow.get("entry") or "") in removed_node_ids:
            workflow["entry"] = ""

    def _anchor_index_and_item(self, anchor_id: str) -> tuple[int, VisualAnchor | None]:
        for index, anchor in enumerate(self._script.anchors):
            if anchor.id == anchor_id:
                return index, anchor
        return len(self._script.anchors), None

    def _select_anchor_by_id(self, anchor_id: str) -> None:
        for index, anchor in enumerate(self._script.anchors):
            if anchor.id == anchor_id:
                self._anchor_list.setCurrentRow(index)
                return

    def _handle_anchor_page_preview_action(self, action_id: str) -> None:
        if action_id == "replace":
            self._replace_anchor_image()
        elif action_id == "crop":
            self._crop_anchor_image()
        elif action_id == "click_point":
            self._set_anchor_click_point()
        elif action_id == "paste_replace":
            self._paste_replace_anchor_image()

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 - Qt override name.
        if watched in {
            self._preview,
            self._replace_button,
            self._crop_button,
            self._click_point_button,
        } and (_is_image_paste_event(event)):
            self._paste_replace_anchor_image()
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if (
            _is_image_paste_event(event)
            and not _focus_accepts_text_paste(QApplication.focusWidget())
        ):
            self._paste_replace_anchor_image()
            event.accept()
            return
        super().keyPressEvent(event)

    def _replace_anchor_image(self) -> None:
        anchor = self._selected_anchor()
        if anchor is None:
            return
        if not _replace_anchor_image_from_file(anchor, self._project_dir, self):
            return
        self._append_log(f"已替换锚点图片: {anchor.name}")
        self._autosave_script()
        self._refresh()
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

    def _paste_replace_anchor_image(self) -> None:
        anchor = self._selected_anchor()
        if anchor is None:
            return
        if not _replace_anchor_image_from_clipboard(anchor, self._project_dir, self):
            return
        self._append_log(f"已粘贴替换锚点图片: {anchor.name}")
        self._autosave_script()
        self._refresh()

    def _crop_anchor_image(self) -> None:
        anchor = self._selected_anchor()
        if anchor is None:
            return
        if not _crop_anchor_image_with_selection(anchor, self._project_dir, self):
            return
        self._append_log(f"已裁剪锚点: {anchor.name}")
        self._autosave_script()
        self._refresh()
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

    def _set_anchor_click_point(self) -> None:
        anchor = self._selected_anchor()
        if anchor is None:
            return
        if not _set_anchor_click_point_with_selection(anchor, self._project_dir, self):
            return
        self._append_log(f"已设置点击点: {anchor.name}")
        self._autosave_script()
        self._refresh()

    def _auto_apply_action_edits(self) -> None:
        self._apply_action_edits(log_change=False)

    def _apply_action_edits(self, *, log_change: bool = True) -> None:
        if self._loading_action_fields:
            return
        action = self._selected_action()
        if action is None:
            return
        delay_ms = self._action_delay.value()
        timeout_ms = self._action_timeout.value()
        timeout_policy = self._timeout_policy.currentData()
        timeout_target_index = (
            self._timeout_target.value() - 1
            if timeout_policy == TIMEOUT_RETRY_STEP
            else None
        )
        changed = (
            action.delay_ms != delay_ms
            or action.timeout_ms != timeout_ms
            or action.timeout_policy != timeout_policy
            or action.timeout_target_index != timeout_target_index
        )
        if not changed:
            return
        action.delay_ms = delay_ms
        action.timeout_ms = timeout_ms
        action.timeout_policy = timeout_policy
        action.timeout_target_index = timeout_target_index
        if log_change:
            self._append_log("已更新动作。")
        self._autosave_script()
        self._refresh_actions()

    def _apply_action_table_item(self, item: QTableWidgetItem) -> None:
        if self._loading_action_fields:
            return
        row = item.row()
        col = item.column()
        action = self._action_by_row(row)
        if action is None:
            return
        text = item.text().strip()
        try:
            value = int(text)
        except ValueError:
            self._refresh_actions()
            self._action_table.setCurrentCell(row, col)
            return
        changed = False
        if col == 3:
            value = max(0, value)
            changed = action.delay_ms != value
            action.delay_ms = value
        elif col == 4:
            value = max(100, value)
            changed = action.timeout_ms != value
            action.timeout_ms = value
        elif col == 6:
            target_index = max(0, min(value - 1, len(self._script.actions) - 1))
            changed = action.timeout_target_index != target_index
            action.timeout_target_index = target_index
            if action.timeout_policy != TIMEOUT_RETRY_STEP:
                action.timeout_policy = TIMEOUT_RETRY_STEP
                changed = True
            value = target_index + 1
        else:
            return
        if not changed:
            return
        self._loading_action_fields = True
        item.setText(str(value))
        self._loading_action_fields = False
        self._autosave_script()
        self._select_action(row, col, -1, -1)

    def _delete_selected_action(self) -> None:
        row = self._action_table.currentRow()
        if row < 0 or row >= len(self._script.actions):
            return
        del self._script.actions[row]
        self._script.workflow = build_linear_workflow(self._script)
        self._script.settings["workflow_edited"] = False
        self._append_log("已删除动作。")
        self._autosave_script()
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
        self._autosave_script()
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
        self._coordinate_fallback.blockSignals(True)
        self._coordinate_fallback.setChecked(
            bool(self._script.settings.get("allow_coordinate_fallback", True))
        )
        self._coordinate_fallback.blockSignals(False)
        script_name = self._current_script_path.name if self._current_script_path else "未保存"
        self._script_file_label.setText(script_name)
        self._script_file_label.setToolTip(str(self._current_script_path or ""))
        self._status.setText(
            f"当前脚本：{len(self._script.anchors)} 个锚点，"
            f"{len(self._script.actions)} 个动作"
        )
        selected = self._anchor_list.currentRow()
        self._anchor_list.blockSignals(True)
        self._anchor_list.clear()
        for anchor in self._script.anchors:
            label = anchor.name
            details = f"{anchor.match_method}, {anchor.threshold:.2f}"
            if anchor.parent_anchor_id:
                details = f"{details}, parent"
            if anchor.window_process or anchor.window_title:
                details = f"{details}, window"
            item = QListWidgetItem(label)
            item.setToolTip(details)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            self._anchor_list.addItem(item)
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
            label = anchor.name
            details = f"{anchor.match_method}, {anchor.threshold:.2f}"
            if anchor.parent_anchor_id:
                details = f"{details}, parent"
            if anchor.window_process or anchor.window_title:
                details = f"{details}, window"
            item = QListWidgetItem(label)
            item.setToolTip(details)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            self._anchor_list.addItem(item)
        self._anchor_list.blockSignals(False)
        if self._script.anchors:
            self._anchor_list.setCurrentRow(max(0, min(selected, len(self._script.anchors) - 1)))
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        self._loading_action_fields = True
        self._action_table.blockSignals(True)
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
                item = QTableWidgetItem(value)
                if col in {3, 4, 6}:
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
                else:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self._action_table.setItem(row, col, item)
        self._action_table.blockSignals(False)
        self._loading_action_fields = False
        self._action_table.resizeColumnsToContents()

    def _select_action(
        self,
        current_row: int,
        _current_column: int,
        _previous_row: int,
        _previous_column: int,
    ) -> None:
        self._loading_action_fields = True
        try:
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
        finally:
            self._loading_action_fields = False

    def _select_anchor(self, row: int) -> None:
        self._loading_anchor_fields = True
        anchor = self._anchor_by_row(row)
        if anchor is None:
            self._preview.set_preview_text("未选择锚点")
            self._name.clear()
            self._threshold.setValue(DEFAULT_THRESHOLD)
            self._click_point_button.setEnabled(False)
            self._loading_anchor_fields = False
            return
        self._click_point_button.setEnabled(True)
        self._name.setText(anchor.name)
        self._threshold.setValue(anchor.threshold)
        self._method.setCurrentText(anchor.match_method)
        if not anchor.image_path:
            self._preview.set_preview_text("点击图片区域替换图片")
            self._loading_anchor_fields = False
            return
        image_path = resolve_anchor_image_path(anchor, self._project_dir)
        pixmap = QPixmap(str(image_path))
        if pixmap.isNull():
            self._preview.set_preview_text("图片无法预览，点击替换")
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

    def _clear_logs(self) -> None:
        self._log_lines.clear()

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

    def _last_script_dialog_path(self) -> Path:
        raw_value = self._settings.value(LAST_SCRIPT_SETTING_KEY, "")
        if raw_value:
            path = Path(str(raw_value)).expanduser()
            if not path.is_absolute():
                path = Path.cwd() / path
            if path.exists():
                return path
            if path.parent.exists():
                return path.parent
        if self._current_script_path is not None:
            return self._current_script_path
        return self._selected_project_dir()

    def _load_last_script(self) -> bool:
        raw_value = self._settings.value(LAST_SCRIPT_SETTING_KEY, "")
        if not raw_value:
            return False
        path = Path(str(raw_value)).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        if not path.is_file():
            return False
        try:
            self._script = load_script(path)
        except Exception as exc:  # noqa: BLE001 - startup should not be interrupted.
            self._append_log(f"加载上一次脚本失败: {exc}")
            return False
        self._current_script_path = path
        self._project_dir = path.parent
        self._project_dir_input.setText(str(self._project_dir))
        self._append_script_summary("已加载上一次脚本", path)
        return True

    def _remember_script_path(self, path: Path) -> None:
        self._settings.setValue(LAST_SCRIPT_SETTING_KEY, str(path))
        self._settings.setValue(WORK_DIR_SETTING_KEY, str(path.parent))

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

    def _save_script_to_path(
        self,
        path: Path,
        *,
        copy_assets: bool = False,
        log_prefix: str = "已保存",
    ) -> bool:
        target = path
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if copy_assets:
                copy_project_assets(self._script, self._project_dir, target.parent)
            save_script(self._script, target)
        except Exception as exc:  # noqa: BLE001 - show filesystem errors to the user.
            QMessageBox.warning(self, "保存失败", str(exc))
            self._append_log(f"保存失败: {exc}")
            return False
        self._current_script_path = target
        self._remember_script_path(target)
        self._append_log(f"{log_prefix}: {target}")
        return True

    def _autosave_script(self, *, log_success: bool = False) -> bool:
        path = self._current_script_path
        if path is None:
            if log_success:
                self._append_log("未保存脚本，跳过自动保存。请先使用保存或另存为。")
            return False
        try:
            save_script(self._script, path)
        except Exception as exc:  # noqa: BLE001 - autosave failures should be visible.
            self._append_log(f"自动保存失败: {exc}")
            return False
        self._current_script_path = path
        self._remember_script_path(path)
        if log_success:
            self._append_log(f"已自动保存: {path}")
        return True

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
        self._current_script_path = target
        self._remember_script_path(target)
        self._script_file_label.setText(target.name)
        self._script_file_label.setToolTip(str(target))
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
        self._remember_script_path(path)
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
        self._log_window.hide()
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


def _format_search_region_ratio(ratio: tuple[float, float, float, float] | None) -> str:
    if ratio is None:
        return "无取图范围"
    left, top, width, height = ratio
    return (
        f"{left * 100:.1f}%, {top * 100:.1f}%, "
        f"{width * 100:.1f}%, {height * 100:.1f}%"
    )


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
