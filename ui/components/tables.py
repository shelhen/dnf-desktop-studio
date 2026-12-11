"""Consistent table defaults shared by the character, quest and workshop pages."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFormLayout, QLabel, QLayout, QSizePolicy,
    QTableWidget, QTableWidgetItem,
)


def readonly_item(text, align=Qt.AlignLeft | Qt.AlignVCenter):
    item = QTableWidgetItem(str(text))
    item.setTextAlignment(align)
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    return item


def configure_table(table: QTableWidget, headers, multi_select=False, editable=False, *, multi=None):
    if multi is not None:
        multi_select = multi
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.ExtendedSelection if multi_select else QAbstractItemView.SingleSelection)
    table.setEditTriggers(
        QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed | QAbstractItemView.AnyKeyPressed
        if editable else QAbstractItemView.NoEditTriggers
    )
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(32)
    table.setIconSize(QSize(28, 28))
    table.setSortingEnabled(False)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    table.setWordWrap(False)
    header = table.horizontalHeader()
    header.setStretchLastSection(True)
    header.setHighlightSections(False)
    header.setMinimumSectionSize(44)


def fit_page_content(page):
    """Let descriptions and selectors shrink before they force a page off-screen."""
    for label in page.findChildren(QLabel):
        if len(label.text()) > 18:
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    for combo in page.findChildren(QComboBox):
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(10)
    for form in page.findChildren(QFormLayout):
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    # Hidden tab layouts may otherwise retain the pre-wrap minimum width until shown.
    for layout in reversed(page.findChildren(QLayout)):
        layout.invalidate()
    page.updateGeometry()
