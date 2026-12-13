"""Plain numeric level bounds shared by the auction house and wardrobe."""
from __future__ import annotations

from PySide6.QtCore import QRegularExpression, Qt, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QWidget


class LevelFilter(QWidget):
    submitted = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._last_bounds: tuple[int | None, int | None] = (None, None)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.minimum_edit = self._editor("最低")
        self.maximum_edit = self._editor("最高")
        layout.addWidget(QLabel("等级"))
        layout.addWidget(self.minimum_edit)
        layout.addWidget(QLabel("至"))
        layout.addWidget(self.maximum_edit)

    def _editor(self, label: str) -> QLineEdit:
        edit = QLineEdit(self)
        edit.setAccessibleName(label + "等级")
        edit.setPlaceholderText(label)
        edit.setToolTip(f"{label}等级为 1–85，留空或填 0 表示不限，按回车筛选")
        edit.setInputMethodHints(Qt.ImhDigitsOnly)
        # Accept IME full-width digits too. Validate the limit on submit so
        # typing 86 or 100 cannot silently turn into a search for 8 or 10.
        edit.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9０-９]{0,3}"), edit))
        edit.setFixedWidth(62)
        edit.setStyleSheet("QLineEdit { padding: 4px; }")
        edit.setClearButtonEnabled(True)
        edit.returnPressed.connect(self.submitted)
        return edit

    def clear(self) -> None:
        self.minimum_edit.clear()
        self.maximum_edit.clear()

    @staticmethod
    def _bound(edit: QLineEdit) -> int | None:
        value = int(edit.text() or 0) if edit.hasAcceptableInput() else None
        if value is None or value > 85:
            edit.setFocus()
            edit.selectAll()
            raise ValueError(f"请在{edit.accessibleName()}输入 1–85，留空或填 0 表示不限")
        return value or None

    def for_page(self, page: int) -> tuple[int | None, int | None, int]:
        """Apply pending edits even when the user clicks a pager button first."""
        low = self._bound(self.minimum_edit)
        high = self._bound(self.maximum_edit)
        if low and high and low > high:
            self.maximum_edit.setFocus()
            self.maximum_edit.selectAll()
            raise ValueError("最高等级不能低于最低等级")
        if self._last_bounds != (low, high):
            self._last_bounds = (low, high)
            page = 1
        return low, high, max(1, page)
