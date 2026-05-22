from __future__ import annotations

import shutil
import threading
import uuid
from collections.abc import Callable
from pathlib import Path

from NodeGraphQt import BaseNode, NodeGraph
from PySide6.QtCore import QEvent, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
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
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from war3_tool.tools.visual_script_recorder.service import (
    DEFAULT_CROP_SIZE,
    DEFAULT_THRESHOLD,
    DEFAULT_TIMEOUT_MS,
    EDGE_SUCCESS,
    EDGE_TIMEOUT,
    MATCH_ORB,
    MATCH_TEMPLATE,
    MATCH_TEMPLATE_ORB,
    TIMEOUT_NEXT,
    TIMEOUT_RETRY_STEP,
    TIMEOUT_STOP,
    OptionalDependencyError,
    PlaybackStoppedError,
    RecordedAction,
    RecorderSession,
    VisualAnchor,
    VisualScript,
    action_label,
    action_node_id,
    anchor_display_name,
    build_linear_workflow,
    capture_screen,
    copy_project_assets,
    crop_around_point,
    has_admin_privileges,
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


class _WorkflowActionNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Action"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output(EDGE_SUCCESS)
        self.add_output(EDGE_TIMEOUT)
        self.create_property("action_index", 0)


class _WorkflowConditionNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Condition"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output("true")
        self.add_output("false")
        self.create_property("node_kind", "condition")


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


class _WorkflowLoopNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Loop"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in")
        self.add_output("body")
        self.add_output("done")
        self.create_property("node_kind", "loop")


class _WorkflowMergeNode(BaseNode):
    __identifier__ = "war3.visual_workflow"
    NODE_NAME = "Merge"

    def __init__(self) -> None:
        super().__init__()
        self.add_input("in_1")
        self.add_input("in_2")
        self.add_output("next")
        self.create_property("node_kind", "merge")


WORKFLOW_NODE_TYPES = {
    "start": ("war3.visual_workflow._WorkflowStartNode", "开始"),
    "end": ("war3.visual_workflow._WorkflowEndNode", "结束"),
    "action": ("war3.visual_workflow._WorkflowActionNode", "动作步骤"),
    "condition": ("war3.visual_workflow._WorkflowConditionNode", "条件分支"),
    "image_condition": ("war3.visual_workflow._WorkflowImageConditionNode", "图片判断"),
    "wait": ("war3.visual_workflow._WorkflowWaitNode", "等待"),
    "loop": ("war3.visual_workflow._WorkflowLoopNode", "循环"),
    "merge": ("war3.visual_workflow._WorkflowMergeNode", "合流"),
}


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
        if (
            event.button() == Qt.MouseButton.LeftButton
            and not self._pixmap.isNull()
        ):
            self._open_dialog()
            event.accept()
            return
        super().mousePressEvent(event)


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

        self._step_selector = QComboBox()
        self._step_detail = QPlainTextEdit()
        self._anchor_selector = QComboBox()
        self._anchor_preview = _ImagePreviewWidget("未选择图片资源", "图片资源预览")
        self._anchor_detail = QPlainTextEdit()

        self._workflow_graph = NodeGraph()
        for node_class in (
            _WorkflowActionNode,
            _WorkflowConditionNode,
            _WorkflowStartNode,
            _WorkflowEndNode,
            _WorkflowWaitNode,
            _WorkflowImageConditionNode,
            _WorkflowLoopNode,
            _WorkflowMergeNode,
        ):
            self._workflow_graph.register_node(node_class)
        self._workflow_graph_widget = self._workflow_graph.widget
        self._workflow_graph.viewer().viewport().installEventFilter(self)

        self._generate_button = QPushButton("重新生成")
        self._save_button = QPushButton("保存流程")
        self._apply_timeout_edges_button = QPushButton("应用超时连线")
        self._delete_selection_button = QPushButton("删除选中")

        self._build_layout()
        self._connect_signals()
        self._refresh_resources()
        if not self._script.workflow.get("nodes"):
            self._script.workflow = build_linear_workflow(self._script)
        self._render_workflow()
        QShortcut(QKeySequence("Delete"), self, activated=self._delete_graph_selection)

    def _build_layout(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        title_row = QHBoxLayout()
        title = QLabel("流程图")
        title.setObjectName("panelTitle")
        title_row.addWidget(title)
        title_row.addStretch(1)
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
        splitter.setSizes([260, 780, 220])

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
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(QLabel("节点工具箱"))
        tools = [
            ("开始", "start"),
            ("结束", "end"),
            ("动作步骤", "action"),
            ("图片判断", "image_condition"),
            ("条件分支", "condition"),
            ("等待", "wait"),
            ("循环", "loop"),
            ("合流", "merge"),
        ]
        for label, node_kind in tools:
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, kind=node_kind: self._add_tool_node(kind))
            layout.addWidget(button)
        layout.addStretch(1)
        return panel

    def _connect_signals(self) -> None:
        self._generate_button.clicked.connect(self._regenerate_workflow)
        self._save_button.clicked.connect(self._save_workflow)
        self._apply_timeout_edges_button.clicked.connect(self._apply_timeout_edges)
        self._delete_selection_button.clicked.connect(self._delete_graph_selection)
        self._step_selector.currentIndexChanged.connect(self._refresh_step_detail)
        self._anchor_selector.currentIndexChanged.connect(self._refresh_anchor_detail)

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
                ]
            )
        )

    def _regenerate_workflow(self) -> None:
        self._script.workflow = build_linear_workflow(self._script)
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
        node = self._workflow_graph.create_node(
            type_name,
            name=name,
            pos=(160, 120),
        )
        for key, value in properties.items():
            if node.has_property(key):
                node.set_property(key, value)

    def _render_workflow(self) -> None:
        self._workflow_graph.clear_session()
        workflow = self._script.workflow or build_linear_workflow(self._script)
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
                name = action_label(
                    self._script.actions[action_index],
                    self._script.anchors,
                    action_index,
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
            if node.has_property("anchor_id"):
                node.set_property("anchor_id", str(node_data.get("anchor_id") or ""))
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

    def _workflow_from_graph(self) -> dict:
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
        return {"nodes": nodes, "edges": edges}

    def _save_workflow(self) -> None:
        self._script.workflow = self._workflow_from_graph()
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
        self._script.workflow = workflow
        if self._on_saved is not None:
            self._on_saved()

    def _delete_graph_selection(self) -> None:
        for port_a, port_b in self._workflow_graph.selected_pipes():
            port_a.disconnect_from(port_b)
        selected_nodes = self._workflow_graph.selected_nodes()
        if selected_nodes:
            self._workflow_graph.delete_nodes(selected_nodes)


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
        self._workflow_window: WorkflowEditorWindow | None = None

        self._crop_size = QSpinBox()
        self._start_button = QPushButton("开始录制")
        self._stop_button = QPushButton("停止录制")
        self._workflow_button = QPushButton("流程图")
        self._export_button = QPushButton("导出脚本")
        self._open_button = QPushButton("打开脚本")
        self._test_button = QPushButton("测试识别")
        self._play_button = QPushButton("本地回放")
        self._stop_playback_button = QPushButton("停止回放")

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

        self._crop_size.setRange(32, 256)
        self._crop_size.setSingleStep(16)
        self._crop_size.setValue(DEFAULT_CROP_SIZE)

        control_row = QHBoxLayout()
        control_row.addWidget(QLabel("锚点尺寸"))
        control_row.addWidget(self._crop_size)
        for button in (
            self._start_button,
            self._stop_button,
            self._workflow_button,
            self._test_button,
            self._play_button,
            self._stop_playback_button,
            self._open_button,
            self._export_button,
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
        self._log.setReadOnly(True)
        self._log.setPlaceholderText("录制和识别日志")
        self._stop_button.setEnabled(False)
        self._stop_playback_button.setEnabled(False)

        layout.addWidget(title)
        layout.addWidget(description)
        layout.addLayout(control_row)
        layout.addWidget(self._status)
        layout.addLayout(content_row, 1)
        layout.addWidget(self._log, 1)

    def _connect_signals(self) -> None:
        self._start_button.clicked.connect(self._start_recording)
        self._stop_button.clicked.connect(self._stop_recording)
        self._workflow_button.clicked.connect(self._open_workflow_editor)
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
        if not has_admin_privileges():
            message = "请用管理员权限启动本工具后再进行录制。"
            self._append_log(message)
            QMessageBox.warning(self, "需要管理员权限", message)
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
        self.window().hide()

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
        self._append_log("已删除动作。")
        self._refresh()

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
        self._action_table.setColumnCount(7)
        self._action_table.setHorizontalHeaderLabels(
            ["#", "类型", "锚点/按键", "延迟", "超时", "超时策略", "目标步骤"]
        )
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
            values = [
                str(row + 1),
                action.type,
                target,
                str(action.delay_ms),
                str(action.timeout_ms),
                action.timeout_policy,
                timeout_target,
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
        anchor = self._anchor_by_row(row)
        if anchor is None:
            self._preview.set_preview_text("未选择锚点")
            self._name.clear()
            self._threshold.setValue(DEFAULT_THRESHOLD)
            return
        self._name.setText(anchor.name)
        self._threshold.setValue(anchor.threshold)
        self._method.setCurrentText(anchor.match_method)
        image_path = resolve_anchor_image_path(anchor, self._project_dir)
        pixmap = QPixmap(str(image_path))
        if pixmap.isNull():
            self._preview.set_preview_text("图片无法预览")
            return
        self._preview.set_preview_pixmap(pixmap)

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
