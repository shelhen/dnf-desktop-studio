"""Chinese, screen-bounded dialogs shared by desktop workflows."""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QFrame,
    QHBoxLayout, QLabel, QMessageBox, QScrollArea, QSizePolicy,
    QTextBrowser, QVBoxLayout, QWidget,
)


BUTTON_TEXT = {
    "Ok": "确定", "Save": "保存", "SaveAll": "全部保存", "Open": "打开",
    "Yes": "是", "YesToAll": "全部是", "No": "否", "NoToAll": "全部否",
    "Abort": "中止", "Retry": "重试", "Ignore": "忽略", "Close": "关闭",
    "Cancel": "取消", "Discard": "放弃", "Help": "帮助", "Apply": "应用",
    "Reset": "重置", "RestoreDefaults": "恢复默认",
}
_ENGLISH_BUTTONS = {
    "ok", "save", "save all", "open", "yes", "yes to all", "no", "no to all",
    "abort", "retry", "ignore", "close", "cancel", "discard", "help", "apply",
    "reset", "restore defaults",
}

_DIALOG_STYLE = """
QDialog#StudioDialog { background: #101722; color: #E6EDF7; }
QDialog#StudioDialog QLabel#DialogTitle { color: #F1F5F9; font-size: 18px; font-weight: 700; }
QDialog#StudioDialog QLabel#DialogSubtitle { color: #93A4BD; font-size: 12px; }
QDialog#StudioDialog QTextBrowser#DialogMessage {
    background: #151F2E; border: 1px solid #2B3A50; border-radius: 10px;
    color: #DAE4F2; selection-background-color: #284C79;
}
QDialog#StudioDialog QScrollArea#DialogScroll { background: transparent; border: none; }
QDialog#StudioDialog QDialogButtonBox QPushButton { min-width: 78px; min-height: 28px; padding: 5px 12px; }
QDialog#StudioDialog QDialogButtonBox QPushButton:default { border: 1px solid #6A95D8; }
QDialog#StudioDialog QLineEdit, QDialog#StudioDialog QSpinBox { min-height: 26px; }
"""


def localize_standard_buttons(box, *, force: bool = False):
    """Translate standard labels while retaining custom actions such as 保存模板."""
    enum_owner = QMessageBox if isinstance(box, QMessageBox) else QDialogButtonBox
    for name, text in BUTTON_TEXT.items():
        standard = getattr(enum_owner.StandardButton, name, None)
        if standard is None:
            continue
        button = box.button(standard)
        if button is None:
            continue
        current = button.text().replace("&", "").replace("...", "").strip().lower()
        if force or current in _ENGLISH_BUTTONS:
            button.setText(text)


def make_button_box(buttons, parent=None, *, labels=None, default=None):
    box = QDialogButtonBox(buttons, parent)
    localize_standard_buttons(box, force=True)
    for standard, text in (labels or {}).items():
        if box.button(standard) is not None:
            box.button(standard).setText(text)
    for button in box.buttons():
        button.setAutoDefault(False)
    if default is not None and box.button(default) is not None:
        box.button(default).setDefault(True)
    return box


def _available_geometry(widget):
    parent = widget.parentWidget()
    screen = parent.screen() if parent is not None else widget.screen()
    screen = screen or QApplication.primaryScreen()
    return screen.availableGeometry() if screen is not None else None


def style_dialog(dialog, *, preferred=(540, 360), minimum=(400, 220)):
    """Apply the common shell and constrain client size to the available screen."""
    dialog.setObjectName("StudioDialog")
    dialog.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
    dialog.setSizeGripEnabled(True)
    dialog.setStyleSheet(_DIALOG_STYLE)
    available = _available_geometry(dialog)
    width_limit = max(240, available.width() - 48) if available is not None else 1000
    height_limit = max(180, available.height() - 72) if available is not None else 800
    dialog.setMaximumSize(width_limit, height_limit)
    dialog.setMinimumSize(min(minimum[0], width_limit), min(minimum[1], height_limit))
    dialog.resize(min(preferred[0], width_limit), min(preferred[1], height_limit))
    if dialog.layout() is not None:
        dialog.layout().setContentsMargins(20, 18, 20, 18)
        dialog.layout().setSpacing(14)
    for box in dialog.findChildren(QDialogButtonBox):
        localize_standard_buttons(box)


def add_dialog_heading(layout, title: str, subtitle: str = "", *, kind="information"):
    row = QHBoxLayout()
    row.setSpacing(12)
    accents = {"danger": ("!", "#F87171", "#351D25"), "warning": ("!", "#FBBF24", "#342B19"),
               "error": ("!", "#F87171", "#351D25"), "settings": ("⚙", "#93C5FD", "#1A2D46"),
               "information": ("i", "#93C5FD", "#1A2D46")}
    symbol, color, background = accents.get(kind, accents["information"])
    badge = QLabel(symbol)
    badge.setAlignment(Qt.AlignCenter)
    badge.setFixedSize(42, 42)
    badge.setStyleSheet(f"background:{background}; color:{color}; border:1px solid {color}; border-radius:12px; font-size:23px; font-weight:700;")
    row.addWidget(badge, 0, Qt.AlignTop)
    text = QVBoxLayout()
    text.setSpacing(4)
    text.setAlignment(Qt.AlignTop)
    heading = QLabel(title)
    heading.setObjectName("DialogTitle")
    heading.setTextFormat(Qt.PlainText)
    heading.setWordWrap(True)
    heading.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    text.addWidget(heading)
    if subtitle:
        detail = QLabel(subtitle)
        detail.setObjectName("DialogSubtitle")
        detail.setTextFormat(Qt.PlainText)
        detail.setWordWrap(True)
        text.addWidget(detail)
    row.addLayout(text, 1)
    layout.addLayout(row)
    return heading


def make_scroll_body(parent=None):
    scroll = QScrollArea(parent)
    scroll.setObjectName("DialogScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    body = QWidget()
    layout = QVBoxLayout(body)
    layout.setContentsMargins(0, 0, 8, 0)
    layout.setSpacing(12)
    scroll.setWidget(body)
    return scroll, body, layout


class StudioMessageDialog(QDialog):
    def __init__(self, parent, title: str, text: str, *, kind="information", confirm=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        add_dialog_heading(layout, title, "请核对操作内容后选择" if confirm else "操作提示", kind=kind)
        self.body = QTextBrowser()
        self.body.setObjectName("DialogMessage")
        self.body.setOpenLinks(False)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.body.document().setDocumentMargin(14)
        self.body.setPlainText(str(text))
        self.body.setMinimumHeight(72)
        layout.addWidget(self.body, 1)
        buttons = QDialogButtonBox.Yes | QDialogButtonBox.No if confirm else QDialogButtonBox.Ok
        default = QDialogButtonBox.No if confirm else QDialogButtonBox.Ok
        self.button_box = make_button_box(buttons, self, default=default)
        if confirm:
            self.button_box.button(QDialogButtonBox.Yes).clicked.connect(self.accept)
            self.button_box.button(QDialogButtonBox.No).clicked.connect(self.reject)
            self.button_box.button(QDialogButtonBox.Yes).setProperty("variant", "danger" if kind == "danger" else "primary")
        else:
            self.button_box.accepted.connect(self.accept)
            self.button_box.rejected.connect(self.reject)
            self.button_box.button(QDialogButtonBox.Ok).setProperty("variant", "primary")
        layout.addWidget(self.button_box)
        self.body.document().setTextWidth(480)
        body_height = math.ceil(self.body.document().size().height())
        style_dialog(self, preferred=(560, min(560, max(264, body_height + 156))))
        self.button_box.button(default).setFocus(Qt.OtherFocusReason)


def confirm_dialog(parent, title: str, text: str, *, danger=True) -> bool:
    dialog = StudioMessageDialog(parent, title, text, kind="danger" if danger else "information", confirm=True)
    return dialog.exec() == QDialog.Accepted


def show_warning(parent, title: str, text: str):
    return StudioMessageDialog(parent, title, text, kind="warning").exec()


def show_error(parent, title: str, text: str):
    return StudioMessageDialog(parent, title, text, kind="error").exec()


def show_information(parent, title: str, text: str):
    return StudioMessageDialog(parent, title, text).exec()


def localize_file_dialog(dialog):
    for label, text in ((QFileDialog.LookIn, "位置:"), (QFileDialog.FileName, "文件名:"),
                        (QFileDialog.FileType, "文件类型:"), (QFileDialog.Reject, "取消")):
        dialog.setLabelText(label, text)
    accept = "保存" if dialog.acceptMode() == QFileDialog.AcceptSave else "打开"
    dialog.setLabelText(QFileDialog.Accept, "选择" if dialog.fileMode() == QFileDialog.Directory else accept)
    for box in dialog.findChildren(QDialogButtonBox):
        localize_standard_buttons(box)


def choose_path(parent, title: str, current: str, *, is_dir=False, name_filter="") -> str:
    dialog = QFileDialog(parent, title, current)
    dialog.setOption(QFileDialog.DontUseNativeDialog, True)
    dialog.setFileMode(QFileDialog.Directory if is_dir else QFileDialog.ExistingFile)
    if is_dir:
        dialog.setOption(QFileDialog.ShowDirsOnly, True)
    if name_filter:
        dialog.setNameFilter(name_filter)
    localize_file_dialog(dialog)
    style_dialog(dialog, preferred=(760, 520), minimum=(420, 300))
    if dialog.exec() == QDialog.Accepted and dialog.selectedFiles():
        return dialog.selectedFiles()[0]
    return ""


class _DialogLocalizer(QObject):
    def eventFilter(self, watched, event):
        if event.type() == QEvent.Show:
            if isinstance(watched, (QMessageBox, QDialogButtonBox)):
                localize_standard_buttons(watched)
            elif isinstance(watched, QFileDialog):
                localize_file_dialog(watched)
        return False


def install_dialog_localization(app):
    localizer = getattr(app, "_studio_dialog_localizer", None)
    if localizer is None:
        localizer = _DialogLocalizer(app)
        app._studio_dialog_localizer = localizer
        app.installEventFilter(localizer)
    return localizer
