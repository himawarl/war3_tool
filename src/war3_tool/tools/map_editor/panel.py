from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QThread, Signal, Slot
from PySide6.QtGui import QCloseEvent, QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from war3_tool.tools.map_editor.service import (
    DEFAULT_MALL_ITEM_COUNT,
    DEFAULT_OUTPUT_ROOT,
    DEFAULT_UNLOCK_LEVEL,
    PatchOptions,
    PatchSummary,
    run_batch,
)
from war3_tool.tools.w3x_analyzer.service import discover_maps, normalize_map_paths


class _PatchWorker(QObject):
    log = Signal(str)
    progress = Signal(int, int)
    finished = Signal(list)

    def __init__(self, map_paths: list[Path], output_root: Path, options: PatchOptions) -> None:
        super().__init__()
        self._map_paths = map_paths
        self._output_root = output_root
        self._options = options

    @Slot()
    def run(self) -> None:
        results = run_batch(
            self._map_paths,
            output_root=self._output_root,
            options=self._options,
            on_log=self.log.emit,
            on_progress=lambda done, total, _summary: self.progress.emit(done, total),
        )
        self.finished.emit(results)


class MapEditorPanel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPanel")
        self.setAcceptDrops(True)
        self._paths: list[Path] = []
        self._thread: QThread | None = None
        self._worker: _PatchWorker | None = None

        self._file_list = QListWidget()
        self._output_root = QLineEdit(str(DEFAULT_OUTPUT_ROOT))
        self._unlock_mall = QCheckBox("解除商城限制")
        self._unlock_map_level = QCheckBox("解除地图等级限制")
        self._unlock_platform = QCheckBox("解除平台验证")
        self._map_level = QSpinBox()
        self._mall_count = QSpinBox()
        self._progress = QProgressBar()
        self._log = QPlainTextEdit()
        self._start_button = QPushButton("开始改图")

        self._build_layout()
        self._connect_signals()
        self._install_drop_handlers()

    def _build_layout(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        title = QLabel("改图")
        title.setObjectName("panelTitle")
        description = QLabel("选择 .w3x/.w3m 地图，输出解除商城和地图等级限制后的副本。")
        description.setObjectName("panelDescription")
        description.setWordWrap(True)

        output_row = QHBoxLayout()
        output_row.addWidget(QLabel("输出目录"))
        output_row.addWidget(self._output_root, 1)
        choose_output = QPushButton("选择")
        choose_output.clicked.connect(self._choose_output_root)
        output_row.addWidget(choose_output)

        file_actions = QHBoxLayout()
        choose_files = QPushButton("选择文件")
        choose_folder = QPushButton("加入文件夹")
        remove_button = QPushButton("移除选中")
        clear_button = QPushButton("清空列表")
        choose_files.clicked.connect(self._choose_files)
        choose_folder.clicked.connect(self._choose_folder)
        remove_button.clicked.connect(self._remove_selected)
        clear_button.clicked.connect(self._clear_files)
        file_actions.addWidget(choose_files)
        file_actions.addWidget(choose_folder)
        file_actions.addWidget(remove_button)
        file_actions.addWidget(clear_button)
        file_actions.addStretch(1)

        self._file_list.setAlternatingRowColors(True)
        self._file_list.setMinimumHeight(140)

        self._unlock_mall.setChecked(True)
        self._unlock_map_level.setChecked(True)
        self._unlock_platform.setChecked(True)
        self._map_level.setRange(1, 65535)
        self._map_level.setValue(DEFAULT_UNLOCK_LEVEL)
        self._mall_count.setRange(1, 65535)
        self._mall_count.setValue(DEFAULT_MALL_ITEM_COUNT)

        options = QFormLayout()
        options.setContentsMargins(0, 0, 0, 0)
        options.addRow("", self._unlock_platform)
        options.addRow("", self._unlock_mall)
        options.addRow("商城道具数量", self._mall_count)
        options.addRow("", self._unlock_map_level)
        options.addRow("地图等级", self._map_level)

        action_row = QHBoxLayout()
        open_output = QPushButton("打开输出目录")
        self._start_button.setDefault(True)
        self._start_button.clicked.connect(self._start)
        open_output.clicked.connect(self._open_output_root)
        action_row.addWidget(self._start_button)
        action_row.addWidget(open_output)
        action_row.addStretch(1)

        self._progress.setRange(0, 1)
        self._progress.setValue(0)
        self._log.setReadOnly(True)
        self._log.setPlaceholderText("改图日志")

        layout.addWidget(title)
        layout.addWidget(description)
        layout.addLayout(output_row)
        layout.addLayout(file_actions)
        layout.addWidget(self._file_list)
        layout.addLayout(options)
        layout.addLayout(action_row)
        layout.addWidget(self._progress)
        layout.addWidget(self._log, 1)

    def _connect_signals(self) -> None:
        self._unlock_map_level.toggled.connect(self._map_level.setEnabled)
        self._unlock_mall.toggled.connect(self._mall_count.setEnabled)

    def _install_drop_handlers(self) -> None:
        drop_targets = (
            self,
            self._file_list,
            self._file_list.viewport(),
            self._log,
            self._log.viewport(),
        )
        for target in drop_targets:
            target.setAcceptDrops(True)
            target.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.DragEnter and self._event_has_local_files(event):
            event.acceptProposedAction()
            return True
        if event.type() == QEvent.Type.DragMove and self._event_has_local_files(event):
            event.acceptProposedAction()
            return True
        if event.type() == QEvent.Type.Drop and self._event_has_local_files(event):
            self._handle_drop_event(event)
            return True
        return super().eventFilter(watched, event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if self._event_has_local_files(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802
        if self._event_has_local_files(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        self._handle_drop_event(event)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._thread is not None and self._thread.isRunning():
            self._thread.quit()
            self._thread.wait(1000)
        super().closeEvent(event)

    def _event_has_local_files(self, event: QEvent) -> bool:
        mime_data = (
            event.mimeData()
            if isinstance(event, QDragEnterEvent | QDragMoveEvent | QDropEvent)
            else None
        )
        return bool(mime_data and any(url.isLocalFile() for url in mime_data.urls()))

    def _handle_drop_event(self, event: QDragEnterEvent | QDropEvent) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        files: list[Path] = []
        for path in paths:
            files.extend(discover_maps(path) if path.is_dir() else [path])
        self._add_files(files)
        event.acceptProposedAction()

    def _choose_files(self) -> None:
        paths, _filter = QFileDialog.getOpenFileNames(
            self,
            "选择 W3X/W3M 地图文件",
            "",
            "Warcraft III maps (*.w3x *.w3m);;All files (*.*)",
        )
        self._add_files(paths)

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择包含 W3X/W3M 地图的文件夹")
        if not folder:
            return
        try:
            paths = discover_maps(folder)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "文件夹错误", str(exc))
            return
        if not paths:
            QMessageBox.information(self, "没有地图", "这个文件夹里没有找到 .w3x/.w3m 文件。")
            return
        self._add_files(paths)

    def _choose_output_root(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录", self._output_root.text())
        if folder:
            self._output_root.setText(folder)

    def _open_output_root(self) -> None:
        output_root = self._output_path()
        output_root.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(output_root)  # type: ignore[attr-defined]
            return
        QMessageBox.information(self, "输出目录", str(output_root))

    def _add_files(self, paths: list[str] | list[Path]) -> None:
        normalized = normalize_map_paths(paths)
        existing = {str(path).lower() for path in self._paths}
        added = 0
        for path in normalized:
            key = str(path).lower()
            if key in existing:
                continue
            self._paths.append(path)
            self._file_list.addItem(str(path))
            existing.add(key)
            added += 1
        if added:
            self._append_log(f"已加入 {added} 个地图文件。")

    def _remove_selected(self) -> None:
        for item in self._file_list.selectedItems():
            row = self._file_list.row(item)
            self._file_list.takeItem(row)
            del self._paths[row]

    def _clear_files(self) -> None:
        if self._is_running():
            return
        self._paths.clear()
        self._file_list.clear()
        self._progress.setValue(0)

    def _start(self) -> None:
        if self._is_running():
            return
        if not self._paths:
            QMessageBox.information(self, "没有地图", "请先选择至少一个 .w3x/.w3m 地图文件。")
            return
        if (
            not self._unlock_platform.isChecked()
            and not self._unlock_mall.isChecked()
            and not self._unlock_map_level.isChecked()
        ):
            QMessageBox.warning(self, "没有改图选项", "请至少选择一个需要解除的限制。")
            return

        self._log.clear()
        self._set_running(True)
        self._progress.setRange(0, len(self._paths))
        self._progress.setValue(0)

        self._thread = QThread(self)
        self._worker = _PatchWorker(
            map_paths=list(self._paths),
            output_root=self._output_path(),
            options=PatchOptions(
                unlock_mall=self._unlock_mall.isChecked(),
                unlock_map_level=self._unlock_map_level.isChecked(),
                unlock_platform=self._unlock_platform.isChecked(),
                map_level=self._map_level.value(),
                mall_item_count=self._mall_count.value(),
            ),
        )
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.log.connect(self._append_log)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.finished.connect(self._thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.finished.connect(self._clear_worker)
        self._thread.start()

    @Slot(int, int)
    def _on_progress(self, done: int, total: int) -> None:
        self._progress.setRange(0, total)
        self._progress.setValue(done)

    @Slot(list)
    def _on_finished(self, results: list[PatchSummary]) -> None:
        failures = sum(1 for item in results if not item.succeeded)
        changed = sum(1 for item in results if item.changed)
        self._append_log(f"全部处理完成。改动 {changed} 个，失败 {failures} 个。")
        self._set_running(False)

    @Slot()
    def _clear_worker(self) -> None:
        self._thread = None
        self._worker = None

    @Slot(str)
    def _append_log(self, message: str) -> None:
        self._log.appendPlainText(message)

    def _output_path(self) -> Path:
        raw_value = self._output_root.text().strip().strip('"')
        return Path(raw_value or DEFAULT_OUTPUT_ROOT).expanduser().resolve()

    def _set_running(self, running: bool) -> None:
        self._start_button.setEnabled(not running)
        self._start_button.setText("改图中..." if running else "开始改图")

    def _is_running(self) -> bool:
        return self._thread is not None and self._thread.isRunning()


def create_panel() -> QWidget:
    return MapEditorPanel()
