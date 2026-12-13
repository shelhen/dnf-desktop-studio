"""Inventory filters, native Qt slot grid and companion selection."""
from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QLabel, QListView,
    QListWidget, QListWidgetItem, QPushButton, QStyle, QStyledItemDelegate, QVBoxLayout,
)

from ui.components.dialogs import style_dialog
from ui.components.icon_loader import get_icon_loader
from ui.theme import rarity_qcolor
from ui.widgets import format_dnf_tooltip_html


def bag_kind(item):
    if item.get("is_equipment") or item.get("kind") == "equipment":
        return "装备"
    cat, sub = item.get("category"), item.get("subcategory")
    # The catalog groups both of these under 材料. A generic dungeon
    # material may also contain the word 任务, so don't use a substring match.
    if sub == "任务物品" or cat == "任务":
        return "任务"
    if sub == "副职业材料" or cat == "副职业":
        return "副职业"
    if cat == "材料":
        return "材料"
    if cat in {"消耗品", "礼盒与随机罐", "强化与功能券", "本服特色功能券(DP2)",
               "宠物与契约", "时装与装扮券", "设计图与卷轴"}:
        return "消耗品"
    return {1: "装备", 2: "消耗品", 3: "材料"}.get(item.get("item_type"), "其他")


def mail_kind(item):
    if item.get("avata_flag"):
        return "时装"
    if item.get("creature_flag"):
        return "宠物"
    return "装备" if item.get("is_equipment") else "物品"


class _SlotPainter(QStyledItemDelegate):
    """Only paint the viewport, without allocating a widget per item."""

    def paint(self, painter, option, index):
        painter.save()
        try:
            rect = option.rect.adjusted(3, 3, -3, -3)
            selected = bool(option.state & QStyle.State_Selected)
            hover = bool(option.state & QStyle.State_MouseOver)
            color = index.data(Qt.ForegroundRole).color()
            painter.setPen(QPen(QColor("#F7C970" if selected else "#729BDA" if hover else "#2C3A55"),
                                2 if selected else 1))
            painter.setBrush(QColor("#263653" if selected else "#1D2B43" if hover else "#141D2E"))
            painter.drawRoundedRect(rect, 5, 5)
            font = option.font
            font.setPixelSize(11)
            painter.setFont(font)
            painter.setPen(QColor("#91A3C2"))
            header = rect.adjusted(6, 2, -6, 0)
            painter.drawText(header, Qt.AlignLeft | Qt.AlignTop, index.data(Qt.UserRole))
            painter.setPen(QColor("#6BE9B0"))
            painter.drawText(header, Qt.AlignRight | Qt.AlignTop, index.data(Qt.UserRole + 1))
            box = QRect(rect.center().x() - 18, rect.top() + 19, 38, 38)
            painter.setPen(color.darker(160))
            painter.setBrush(QColor("#0C101A"))
            painter.drawRoundedRect(box, 3, 3)
            icon = index.data(Qt.DecorationRole)
            name = index.data(Qt.DisplayRole)
            if icon and not icon.isNull():
                icon.paint(painter, box.adjusted(2, 2, -2, -2))
            else:
                painter.setPen(color)
                painter.drawText(box, Qt.AlignCenter, name[:2])
            font.setPixelSize(12)
            painter.setFont(font)
            painter.setPen(color)
            title = rect.adjusted(4, 59, -4, -2)
            painter.drawText(title, Qt.AlignCenter, painter.fontMetrics().elidedText(name, Qt.ElideRight, title.width()))
        finally:
            painter.restore()


class InventoryGrid(QListWidget):
    CELL = QSize(110, 89)

    def __init__(self):
        super().__init__()
        self._generation = 0
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setUniformItemSizes(True)
        self.setGridSize(self.CELL)
        self.setItemDelegate(_SlotPainter(self))
        self.setAccessibleName("物品格子")
        self.empty = QLabel("暂无物品", self.viewport())
        self.empty.setStyleSheet("color:#91A3C2;")
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.empty.setAlignment(Qt.AlignCenter)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.empty.setGeometry(self.viewport().rect())

    def populate(self, rows, empty_text):
        self._generation += 1
        token = self._generation
        icons = {}
        self.setUpdatesEnabled(False)
        try:
            self.clear()
            self.empty.setText(empty_text)
            self.empty.setVisible(not rows)
            for row, item in enumerate(rows):
                iid = int(item.get("item_id") or 0)
                if iid > 0:
                    icons.setdefault(iid, []).append(row)
                cell = QListWidgetItem(str(item.get("name") or f"物品 {iid}"))
                cell.setSizeHint(self.CELL)
                cell.setForeground(rarity_qcolor(item.get("rarity")))
                cell.setToolTip(format_dnf_tooltip_html(item))
                cell.setData(Qt.UserRole, f"#{item['slot']}" if "slot" in item else "邮件")
                tag = ""
                if item.get("worn"):
                    tag = "已穿戴"
                elif item.get("upgrade"):
                    tag = f"+{item['upgrade']}"
                elif int(item.get("count") or 0) > 1:
                    tag = f"×{item['count']}"
                elif "stomach" in item:
                    tag = f"饱食 {item['stomach']}"
                elif item.get("gold"):
                    tag = "金币"
                cell.setData(Qt.UserRole + 1, tag)
                self.addItem(cell)
            self.scrollToTop()
        finally:
            self.setUpdatesEnabled(True)

        def loaded(iid, pixmap):
            if token == self._generation and not pixmap.isNull():
                icon = QIcon(pixmap)
                for row in icons[iid]:
                    self.item(row).setIcon(icon)

        if icons:
            get_icon_loader().request_many(self, icons, loaded, valid=lambda: token == self._generation)


class PetProtectionDialog(QDialog):
    """No implicit 'not equipped' assumption when the database lacks this field."""

    def __init__(self, rows, parent, *, selected=False):
        super().__init__(parent)
        self.setWindowTitle("删除选中宠物 · 保留随行宠物" if selected else "清空宠物栏 · 保留随行宠物")
        layout = QVBoxLayout(self)
        scope = "仅清理选中的宠物" if selected else "清理全部已领取宠物"
        label = QLabel(f"本次将{scope}。当前无法自动判断哪只宠物正在随行，请指定要保留的宠物。若不确定，请取消并在游戏中核对。")
        label.setWordWrap(True)
        layout.addWidget(label)
        self.choice = QComboBox()
        self.choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.choice.addItem("请选择要保留的随行宠物")
        for row in rows:
            self.choice.addItem(f"槽位 {row['slot']}  ·  {row['name']}  ·  编号 {row['ui_id']}", row["ui_id"])
        self.choice.addItem("我已确认未携带宠物，清空全部已领取宠物", 0)
        layout.addWidget(self.choice)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("取消")
        cancel.setDefault(True)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.next = QPushButton("核对清理范围")
        self.next.setEnabled(False)
        self.next.clicked.connect(self.accept)
        self.choice.currentIndexChanged.connect(lambda idx: self.next.setEnabled(idx > 0))
        buttons.addWidget(self.next)
        layout.addLayout(buttons)
        style_dialog(self, preferred=(510, 220), minimum=(360, 180))
