"""A bounded, scrollable rich tooltip shared by cards, tables and skill lists."""
from __future__ import annotations

import weakref

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QAbstractItemView, QFrame, QTextBrowser, QVBoxLayout, QWidget
from shiboken6 import isValid


class RichToolTip(QFrame):
    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setObjectName("DnfRichToolTip")
        self.setStyleSheet(
            "QFrame#DnfRichToolTip { background:#0B0D14; border:1px solid #C89B3C; border-radius:6px; }"
            "QTextBrowser { background:transparent; border:none; padding:0; color:#CBD5E1; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(False)
        self.text.setOpenLinks(False)
        self.text.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.text)
        self._owner = None
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._check_hover)

    def show_html(self, owner, html, position):
        screen = QApplication.screenAt(position) or QApplication.primaryScreen()
        if screen is None:
            return
        bounds = screen.availableGeometry().adjusted(6, 6, -6, -6)
        width = min(420, bounds.width())
        self.text.setHtml(html)
        self.text.document().setTextWidth(width - 44)
        height = min(int(self.text.document().size().height()) + 30, int(bounds.height() * .72))
        self.resize(width, max(80, height))
        x = min(position.x() + 16, bounds.right() - width + 1)
        y = min(position.y() + 18, bounds.bottom() - self.height() + 1)
        self.move(max(bounds.left(), x), max(bounds.top(), y))
        self._owner = weakref.ref(owner)
        self.text.verticalScrollBar().setValue(0)
        self.show()
        self._timer.start()

    def _check_hover(self):
        owner = self._owner() if self._owner else None
        point = QCursor.pos()
        within_popup = self.frameGeometry().adjusted(-10, -10, 10, 10).contains(point)
        within_owner = owner is not None and isValid(owner) and owner.isVisible() and owner.rect().contains(owner.mapFromGlobal(point))
        if not within_popup and not within_owner:
            self.hide()
            self._timer.stop()


class TooltipController(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.popup = RichToolTip()
        app.installEventFilter(self)
        app.aboutToQuit.connect(self.popup.close)

    def eventFilter(self, target, event):
        if not isValid(self.popup):
            return False
        if event.type() in (QEvent.WindowDeactivate, QEvent.Close) and target is not self.popup:
            if isinstance(target, QWidget) and target.isWindow():
                self.popup.hide()
        if event.type() != QEvent.ToolTip or not isinstance(target, QWidget):
            return False
        html = target.toolTip()
        parent = target.parentWidget()
        if isinstance(parent, QAbstractItemView) and target is parent.viewport():
            index = parent.indexAt(event.pos())
            html = index.data(Qt.ToolTipRole) if index.isValid() else ""
        if not html:
            self.popup.hide()
            return False
        # Plain one-line controls retain native Qt hints; item/skill content scrolls.
        if "<" not in html and "\n" not in html and len(html) < 160:
            return False
        if "<" not in html:
            from html import escape
            html = "<div>" + escape(html).replace("\n", "<br/>") + "</div>"
        self.popup.show_html(target, html, event.globalPos())
        event.accept()
        return True


def install_tooltips(app):
    if not hasattr(app, "_dnf_tooltips"):
        app._dnf_tooltips = TooltipController(app)
    return app._dnf_tooltips
