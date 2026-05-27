from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

IMAGE_FILE_FILTER = "Images (*.png *.jpg *.jpeg *.bmp *.webp);;All Files (*)"


class ImagePicker(QWidget):
    image_changed = Signal(QPixmap)
    file_selected = Signal(str)
    image_pasted = Signal(QPixmap)
    image_copied = Signal(QPixmap)

    def __init__(
        self,
        *,
        empty_text: str = "未选择图片",
        button_text: str = "选择文件",
        dialog_title: str = "选择图片",
        preview_size: tuple[int, int] | None = None,
        start_dir: str | Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._image_path: Path | None = None
        self._start_dir = Path(start_dir) if start_dir is not None else None
        self._preview = _ClipboardImagePreview(empty_text, preview_size=preview_size)
        self._button = QPushButton(button_text)
        self._button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._dialog_title = dialog_title

        layout_class = QVBoxLayout if preview_size is not None else QHBoxLayout
        layout = layout_class(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._preview)
        layout.addWidget(self._button)
        if preview_size is not None:
            self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            self.setFixedWidth(max(preview_size[0], self._button.sizeHint().width()))

        self._button.clicked.connect(self.choose_file)
        self._preview.copy_requested.connect(self._copy_current_image)
        self._preview.paste_requested.connect(self._paste_image)

    def choose_file(self) -> None:
        if self._image_path is not None:
            start_dir = str(self._image_path.parent)
        elif self._start_dir is not None:
            start_dir = str(self._start_dir)
        else:
            start_dir = ""
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            self._dialog_title,
            start_dir,
            IMAGE_FILE_FILTER,
        )
        if path:
            self.set_image_path(path)

    def set_image_path(self, path: str | Path) -> bool:
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            QMessageBox.warning(self, "图片无效", f"无法读取图片: {path}")
            return False
        self._image_path = Path(path)
        self._preview.set_pixmap(pixmap)
        self.file_selected.emit(str(self._image_path))
        self.image_changed.emit(pixmap)
        return True

    def set_pixmap(self, pixmap: QPixmap, *, image_path: str | Path | None = None) -> None:
        self._image_path = Path(image_path) if image_path is not None else None
        self._preview.set_pixmap(pixmap)
        self.image_changed.emit(pixmap)

    def clear(self) -> None:
        self._image_path = None
        self._preview.clear_image()

    def image_path(self) -> Path | None:
        return self._image_path

    def pixmap(self) -> QPixmap:
        return self._preview.pixmap_copy()

    def has_image(self) -> bool:
        return not self._preview.pixmap_copy().isNull()

    def button(self) -> QPushButton:
        return self._button

    def preview(self) -> QWidget:
        return self._preview

    def set_start_dir(self, path: str | Path | None) -> None:
        self._start_dir = Path(path) if path is not None else None

    def _copy_current_image(self) -> None:
        pixmap = self._preview.pixmap_copy()
        if pixmap.isNull():
            return
        QApplication.clipboard().setPixmap(pixmap)
        self.image_copied.emit(pixmap)

    def _paste_image(self) -> None:
        pixmap = clipboard_pixmap()
        if pixmap is None:
            return
        self._image_path = None
        self._preview.set_pixmap(pixmap)
        self.image_pasted.emit(pixmap)
        self.image_changed.emit(pixmap)


class _ClipboardImagePreview(QLabel):
    copy_requested = Signal()
    paste_requested = Signal()

    def __init__(self, empty_text: str, *, preview_size: tuple[int, int] | None = None) -> None:
        super().__init__(empty_text)
        self._empty_text = empty_text
        self._pixmap = QPixmap()
        self._preview_size = preview_size
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if preview_size is None:
            self.setMinimumSize(180, 120)
        else:
            self.setFixedSize(preview_size[0], preview_size[1])
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._sync_style()

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self._pixmap = QPixmap(pixmap)
        self._update_scaled_pixmap()

    def clear_image(self) -> None:
        self._pixmap = QPixmap()
        self.setPixmap(QPixmap())
        self.setText(self._empty_text)

    def pixmap_copy(self) -> QPixmap:
        return QPixmap(self._pixmap)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_requested.emit()
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.Paste):
            self.paste_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        super().resizeEvent(event)
        self._update_scaled_pixmap()

    def focusInEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        super().focusInEvent(event)
        self._sync_style()

    def focusOutEvent(self, event) -> None:  # noqa: N802 - Qt override name.
        super().focusOutEvent(event)
        self._sync_style()

    def _update_scaled_pixmap(self) -> None:
        if self._pixmap.isNull():
            self.setPixmap(QPixmap())
            self.setText(self._empty_text)
            return
        self.setText("")
        max_size = self._preview_size or (self.width(), self.height())
        if self._pixmap.width() <= max_size[0] and self._pixmap.height() <= max_size[1]:
            super().setPixmap(self._pixmap)
            return
        scaled = self._pixmap.scaled(
            max_size[0],
            max_size[1],
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        super().setPixmap(scaled)

    def _sync_style(self) -> None:
        border = "#60a5fa" if self.hasFocus() else "#334155"
        self.setStyleSheet(
            f"border: 1px solid {border}; background: #0f172a; color: #cbd5e1;"
        )


def clipboard_pixmap() -> QPixmap | None:
    clipboard = QApplication.clipboard()
    pixmap = clipboard.pixmap()
    if not pixmap.isNull():
        return pixmap
    image = clipboard.image()
    if image.isNull():
        return None
    pixmap = QPixmap.fromImage(image)
    return None if pixmap.isNull() else pixmap
