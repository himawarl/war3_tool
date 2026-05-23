from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from war3_tool.tools.visual_script_recorder.service import (
    PARAM_BOOL,
    PARAM_NUMBER,
    RuntimeParameter,
    VisualScript,
    has_admin_privileges,
    load_script,
    playback_script,
    validate_visual_script,
)

WORK_DIR_SETTING_KEY = "script_runner/work_dir"
SCRIPT_SUFFIX = ".war3vrec.json"
DEFAULT_CLICK_JITTER_PX = 3


class _ScriptRunnerThread(QThread):
    completed = Signal()
    failed = Signal(str)

    def __init__(
        self,
        script: VisualScript,
        project_dir: Path,
        stop_event: threading.Event,
        runtime_parameters: dict[str, Any],
        click_jitter_px: int,
    ) -> None:
        super().__init__()
        self._script = script
        self._project_dir = project_dir
        self._stop_event = stop_event
        self._runtime_parameters = runtime_parameters
        self._click_jitter_px = click_jitter_px

    def run(self) -> None:
        try:
            playback_script(
                self._script,
                project_dir=self._project_dir,
                stop_event=self._stop_event,
                runtime_parameters=self._runtime_parameters,
                click_jitter_px=self._click_jitter_px,
            )
        except Exception as exc:  # noqa: BLE001 - execution failures must reach the UI.
            self.failed.emit(str(exc))
        else:
            self.completed.emit()


class ScriptRunnerPanel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPanel")
        self._settings = QSettings("war3_tool", "War3 Tool")
        self._work_dir = self._configured_work_dir()
        self._current_script: VisualScript | None = None
        self._current_script_path: Path | None = None
        self._parameter_editors: dict[str, QWidget] = {}
        self._runner_thread: _ScriptRunnerThread | None = None
        self._stop_event = threading.Event()

        self._work_dir_input = QLineEdit(str(self._work_dir))
        self._choose_dir_button = QPushButton("选择目录")
        self._refresh_button = QPushButton("刷新")
        self._search = QLineEdit()
        self._script_tree = QTreeWidget()
        self._script_tree.setHeaderLabels(["脚本"])
        self._summary = QLabel("请选择脚本")
        self._summary.setWordWrap(True)
        self._preset_selector = QComboBox()
        self._parameter_host = QWidget()
        self._parameter_form = QFormLayout(self._parameter_host)
        self._coordinate_fallback = QCheckBox("允许坐标兜底")
        self._click_jitter = QSpinBox()
        self._validate_button = QPushButton("校验脚本")
        self._run_button = QPushButton("正式执行")
        self._stop_button = QPushButton("停止")
        self._log = QPlainTextEdit()

        self._build_layout()
        self._connect_signals()
        self._refresh_script_tree()

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        title = QLabel("脚本执行器")
        title.setObjectName("panelTitle")
        description = QLabel("选择工作目录中的脚本，设置运行参数后执行。正式执行不显示调试标记。")
        description.setObjectName("panelDescription")
        description.setWordWrap(True)

        work_dir_row = QHBoxLayout()
        work_dir_row.addWidget(QLabel("工作目录"))
        work_dir_row.addWidget(self._work_dir_input, 1)
        work_dir_row.addWidget(self._choose_dir_button)
        work_dir_row.addWidget(self._refresh_button)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self._search.setPlaceholderText("搜索脚本")
        left_layout.addWidget(self._search)
        left_layout.addWidget(self._script_tree, 1)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self._summary)
        right_layout.addWidget(QLabel("参数预设"))
        right_layout.addWidget(self._preset_selector)
        right_layout.addWidget(self._parameter_host)

        self._coordinate_fallback.setChecked(True)
        self._click_jitter.setRange(0, 10)
        self._click_jitter.setValue(DEFAULT_CLICK_JITTER_PX)
        self._click_jitter.setSuffix(" px")
        options_form = QFormLayout()
        options_form.addRow("坐标兜底", self._coordinate_fallback)
        options_form.addRow("随机抖动", self._click_jitter)
        right_layout.addLayout(options_form)

        button_row = QHBoxLayout()
        button_row.addWidget(self._validate_button)
        button_row.addWidget(self._run_button)
        button_row.addWidget(self._stop_button)
        button_row.addStretch(1)
        right_layout.addLayout(button_row)

        self._log.setReadOnly(True)
        self._log.setPlaceholderText("正式执行只显示简要状态和失败原因。")
        right_layout.addWidget(self._log, 1)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 760])

        root.addWidget(title)
        root.addWidget(description)
        root.addLayout(work_dir_row)
        root.addWidget(splitter, 1)
        self._stop_button.setEnabled(False)
        self._set_script_controls_enabled(False)

    def _connect_signals(self) -> None:
        self._choose_dir_button.clicked.connect(self._choose_work_dir)
        self._refresh_button.clicked.connect(self._refresh_script_tree)
        self._search.textChanged.connect(self._refresh_script_tree)
        self._script_tree.currentItemChanged.connect(self._select_script_item)
        self._preset_selector.currentIndexChanged.connect(self._apply_selected_preset)
        self._validate_button.clicked.connect(self._validate_current_script)
        self._run_button.clicked.connect(self._run_current_script)
        self._stop_button.clicked.connect(self._stop_running_script)

    def _default_work_dir(self) -> Path:
        return Path.cwd() / "asserts" / "scripts"

    def _legacy_default_work_dir(self) -> Path:
        return Path.cwd() / "assert" / "scripts"

    def _configured_work_dir(self) -> Path:
        raw_value = self._settings.value(WORK_DIR_SETTING_KEY, "")
        if not raw_value:
            return self._default_work_dir()
        path = Path(str(raw_value)).expanduser()
        absolute_path = path if path.is_absolute() else Path.cwd() / path
        if absolute_path == self._legacy_default_work_dir():
            return self._default_work_dir()
        return path

    def _selected_work_dir(self) -> Path:
        raw_value = self._work_dir_input.text().strip()
        path = Path(raw_value).expanduser() if raw_value else self._default_work_dir()
        if not path.is_absolute():
            path = Path.cwd() / path
        self._work_dir_input.setText(str(path))
        return path

    def _choose_work_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            "选择脚本工作目录",
            str(self._selected_work_dir()),
        )
        if not path:
            return
        self._work_dir = Path(path)
        self._work_dir_input.setText(str(self._work_dir))
        self._settings.setValue(WORK_DIR_SETTING_KEY, str(self._work_dir))
        self._refresh_script_tree()

    def _refresh_script_tree(self) -> None:
        self._work_dir = self._selected_work_dir()
        self._settings.setValue(WORK_DIR_SETTING_KEY, str(self._work_dir))
        query = self._search.text().strip().lower()
        self._script_tree.clear()
        self._current_script = None
        self._current_script_path = None
        self._clear_parameters()
        self._set_script_controls_enabled(False)
        if not self._work_dir.exists():
            root_item = QTreeWidgetItem([f"{self._work_dir} 不存在"])
            self._script_tree.addTopLevelItem(root_item)
            self._summary.setText("工作目录不存在。")
            return

        scripts = sorted(self._work_dir.rglob(f"*{SCRIPT_SUFFIX}"))
        if query:
            scripts = [
                path
                for path in scripts
                if query in path.relative_to(self._work_dir).as_posix().lower()
            ]
        root_item = QTreeWidgetItem([self._work_dir.name or str(self._work_dir)])
        self._script_tree.addTopLevelItem(root_item)
        directory_items: dict[Path, QTreeWidgetItem] = {self._work_dir: root_item}
        for script_path in scripts:
            parent_path = script_path.parent
            lineage = []
            while parent_path != self._work_dir and parent_path not in directory_items:
                lineage.append(parent_path)
                parent_path = parent_path.parent
            for directory in reversed(lineage):
                parent_item = directory_items[directory.parent]
                item = QTreeWidgetItem([directory.name])
                parent_item.addChild(item)
                directory_items[directory] = item
            parent_item = directory_items[script_path.parent]
            item = QTreeWidgetItem([script_path.name])
            item.setData(0, Qt.ItemDataRole.UserRole, str(script_path))
            parent_item.addChild(item)
        root_item.setExpanded(True)
        self._summary.setText(f"找到 {len(scripts)} 个脚本。")

    def _select_script_item(
        self,
        current: QTreeWidgetItem | None,
        _previous: QTreeWidgetItem | None,
    ) -> None:
        if current is None:
            return
        raw_path = current.data(0, Qt.ItemDataRole.UserRole)
        if not raw_path:
            return
        path = Path(str(raw_path))
        try:
            script = load_script(path)
        except Exception as exc:  # noqa: BLE001 - script parse errors must be visible.
            self._current_script = None
            self._current_script_path = None
            self._set_script_controls_enabled(False)
            self._summary.setText(f"加载失败: {exc}")
            return
        self._current_script = script
        self._current_script_path = path
        self._coordinate_fallback.setChecked(
            bool(script.settings.get("allow_coordinate_fallback", True))
        )
        self._build_parameter_form(script)
        self._set_script_controls_enabled(True)
        self._summary.setText(
            f"{path.name}\n"
            f"路径: {path}\n"
            f"动作 {len(script.actions)} 个，锚点 {len(script.anchors)} 个，"
            f"子流程 {len(script.subflows)} 个，参数 {len(script.parameters)} 个"
        )

    def _build_parameter_form(self, script: VisualScript) -> None:
        self._clear_parameters()
        self._preset_selector.clear()
        self._preset_selector.addItem("手动", "")
        for preset in script.parameter_presets:
            self._preset_selector.addItem(preset.name, preset.id)
        for parameter in script.parameters:
            editor = self._create_parameter_editor(parameter)
            self._parameter_editors[parameter.id] = editor
            label = parameter.name or parameter.id
            self._parameter_form.addRow(label, editor)

    def _clear_parameters(self) -> None:
        while self._parameter_form.rowCount():
            self._parameter_form.removeRow(0)
        self._parameter_editors.clear()
        self._preset_selector.clear()
        self._preset_selector.addItem("手动", "")

    def _create_parameter_editor(self, parameter: RuntimeParameter) -> QWidget:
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
            index = editor.findText(str(parameter.default or ""))
            editor.setCurrentIndex(max(0, index))
            return editor
        return QLineEdit(str(parameter.default or ""))

    def _apply_selected_preset(self) -> None:
        script = self._current_script
        if script is None:
            return
        preset_id = self._preset_selector.currentData()
        if not preset_id:
            return
        preset = next((item for item in script.parameter_presets if item.id == preset_id), None)
        if preset is None:
            return
        for parameter in script.parameters:
            if parameter.id not in preset.values:
                continue
            self._set_editor_value(parameter, preset.values[parameter.id])

    def _runtime_parameter_values(self) -> dict[str, Any]:
        script = self._current_script
        if script is None:
            return {}
        values: dict[str, Any] = {}
        for parameter in script.parameters:
            editor = self._parameter_editors.get(parameter.id)
            if parameter.type == PARAM_BOOL and isinstance(editor, QCheckBox):
                values[parameter.id] = editor.isChecked()
            elif parameter.type == PARAM_NUMBER and isinstance(editor, QDoubleSpinBox):
                values[parameter.id] = editor.value()
            elif isinstance(editor, QComboBox):
                values[parameter.id] = editor.currentText()
            elif isinstance(editor, QLineEdit):
                values[parameter.id] = editor.text()
        return values

    def _set_editor_value(self, parameter: RuntimeParameter, value: Any) -> None:
        editor = self._parameter_editors.get(parameter.id)
        if parameter.type == PARAM_BOOL and isinstance(editor, QCheckBox):
            editor.setChecked(bool(value))
        elif parameter.type == PARAM_NUMBER and isinstance(editor, QDoubleSpinBox):
            editor.setValue(float(value or 0))
        elif isinstance(editor, QComboBox):
            index = editor.findText(str(value))
            editor.setCurrentIndex(max(0, index))
        elif isinstance(editor, QLineEdit):
            editor.setText(str(value))

    def _validate_current_script(self) -> None:
        if self._current_script is None:
            return
        issues = validate_visual_script(self._current_script)
        if issues:
            QMessageBox.warning(self, "脚本校验失败", "\n".join(issues[:20]))
            self._append_log(f"校验失败: {len(issues)} 个问题。")
        else:
            QMessageBox.information(self, "脚本校验通过", "脚本结构校验通过。")
            self._append_log("校验通过。")

    def _run_current_script(self) -> None:
        if self._current_script is None or self._current_script_path is None:
            return
        if self._runner_thread is not None and self._runner_thread.isRunning():
            return
        if not has_admin_privileges():
            QMessageBox.warning(
                self,
                "需要管理员权限",
                "请用管理员权限启动本工具后再执行脚本。",
            )
            return
        issues = validate_visual_script(self._current_script)
        if issues:
            QMessageBox.warning(self, "脚本校验失败", "\n".join(issues[:20]))
            return
        script = self._current_script
        script.settings["allow_coordinate_fallback"] = self._coordinate_fallback.isChecked()
        self._stop_event.clear()
        self._runner_thread = _ScriptRunnerThread(
            script,
            self._current_script_path.parent,
            self._stop_event,
            self._runtime_parameter_values(),
            self._click_jitter.value(),
        )
        self._runner_thread.completed.connect(self._on_runner_completed)
        self._runner_thread.failed.connect(self._on_runner_failed)
        self._runner_thread.finished.connect(self._on_runner_finished)
        self._set_running(True)
        self._append_log(f"开始执行: {self._current_script_path.name}")
        self.window().hide()
        self._runner_thread.start()

    def _stop_running_script(self) -> None:
        self._stop_event.set()
        self._append_log("正在停止脚本...")

    def _on_runner_completed(self) -> None:
        self._append_log("执行完成。")

    def _on_runner_failed(self, message: str) -> None:
        self._append_log(f"执行失败: {message}")
        self._show_window()
        QMessageBox.warning(self, "执行失败", message)

    def _on_runner_finished(self) -> None:
        self._set_running(False)
        self._runner_thread = None
        self._show_window()

    def _set_running(self, running: bool) -> None:
        self._run_button.setEnabled(not running and self._current_script is not None)
        self._validate_button.setEnabled(not running and self._current_script is not None)
        self._stop_button.setEnabled(running)
        self._script_tree.setEnabled(not running)
        self._choose_dir_button.setEnabled(not running)
        self._refresh_button.setEnabled(not running)

    def _set_script_controls_enabled(self, enabled: bool) -> None:
        self._validate_button.setEnabled(enabled)
        self._run_button.setEnabled(enabled)
        self._coordinate_fallback.setEnabled(enabled)
        self._click_jitter.setEnabled(enabled)
        self._preset_selector.setEnabled(enabled)

    def _append_log(self, message: str) -> None:
        self._log.appendPlainText(message)

    def _show_window(self) -> None:
        window = self.window()
        window.showNormal()
        window.raise_()
        window.activateWindow()


def create_panel() -> QWidget:
    return ScriptRunnerPanel()
