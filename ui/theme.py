"""
Fluent Dark Studio QSS Theme for DNF Desktop Studio.
Combines the compact, high-efficiency layout of classic desktop GM tools (RY工具)
with modern dark slate cards, crisp typography, smooth hover states, and DNF rarity colors.
"""

from PySide6.QtGui import QColor

RARITY_HEX = {
    0: "#E8EEF9",
    1: "#68D5ED",
    2: "#B36BFF",
    3: "#FF3BFF",
    4: "#FFB400",
    5: "#FF6B6B",
    6: "#FF8424",
    7: "#F472B6",
}


def rarity_qcolor(rarity: int) -> QColor:
    return QColor(RARITY_HEX.get(int(rarity or 0), "#E8EEF9"))


FLUENT_DARK_QSS = """
/* ==================== Global Base ==================== */
QWidget {
    background-color: #0E131D;
    color: #E6EDF7;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Segoe UI Symbol", "Segoe UI Emoji", sans-serif;
    font-size: 13px;
}

QMainWindow, QDialog {
    background-color: #0B0F18;
}

QLabel {
    background-color: transparent;
}

/* ==================== Top Header Bar ==================== */
QFrame#TopHeader {
    background-color: #131A28;
    border-bottom: 1px solid #23304A;
}

QLabel#BrandTitle {
    font-size: 16px;
    font-weight: 700;
    color: #FFFFFF;
}

QLabel#BrandSub {
    font-size: 11px;
    color: #8A9BB8;
}

QLabel#SelectedBanner {
    background-color: #192338;
    border: 1px solid #2A3B5E;
    border-radius: 7px;
    padding: 5px 12px;
    color: #93C5FD;
    font-weight: 600;
}

QLabel.StatusPill {
    background-color: #182032;
    border: 1px solid #293652;
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 12px;
    color: #9AA9C4;
}
QLabel.StatusPill[status="ok"] {
    background-color: rgba(34, 197, 94, 0.14);
    border-color: rgba(34, 197, 94, 0.50);
    color: #4ADE80;
}
QLabel.StatusPill[status="err"] {
    background-color: rgba(239, 68, 68, 0.14);
    border-color: rgba(239, 68, 68, 0.50);
    color: #F87171;
}
QLabel.StatusPill[status="warn"] {
    background-color: rgba(245, 158, 11, 0.16);
    border-color: rgba(245, 158, 11, 0.50);
    color: #FBBF24;
}

/* ==================== Main Tabs (RY-inspired Top Ribbon) ==================== */
QTabWidget::pane {
    border: none;
    background-color: #0E131D;
}

QTabBar::tab {
    background-color: #141B29;
    color: #96A6C2;
    border: 1px solid #222E46;
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    padding: 8px 12px;
    margin-right: 3px;
    font-weight: 600;
    font-size: 13px;
}
QTabBar::tab:hover {
    background-color: #1C263B;
    color: #FFFFFF;
}
QTabBar::tab:selected {
    background-color: #2563EB;
    border-color: #3B82F6;
    color: #FFFFFF;
}

/* Nested Subtabs */
QTabWidget#SubTabs QTabBar::tab {
    padding: 6px 14px;
    font-size: 12.5px;
    background-color: #151C2C;
}
QTabWidget#SubTabs QTabBar::tab:selected {
    background-color: #1E3A8A;
    border-color: #3B82F6;
}

/* ==================== GroupBox / Cards ==================== */
QGroupBox {
    background-color: #141B2A;
    border: 1px solid #24314A;
    border-radius: 9px;
    margin-top: 14px;
    padding: 8px 10px 8px 10px;
    font-weight: 700;
    color: #CBD5E1;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    top: 2px;
    padding: 0 6px;
    color: #93C5FD;
    background-color: #141B2A;
}

QFrame.Card {
    background-color: #141B2A;
    border: 1px solid #24314A;
    border-radius: 9px;
}

QFrame#StageBox {
    background-color: #0A0E17;
    border: 1px solid #293855;
    border-radius: 10px;
}

/* ==================== Buttons ==================== */
QPushButton {
    background-color: #1E283D;
    color: #E6EDF7;
    border: 1px solid #2E3D5C;
    border-radius: 6px;
    padding: 5px 10px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #283652;
    border-color: #4F7CFF;
    color: #FFFFFF;
}
QPushButton:pressed {
    background-color: #1A2438;
}
QPushButton:disabled {
    background-color: #151B28;
    color: #55637A;
    border-color: #1F2838;
}

QPushButton[variant="primary"] {
    background-color: #2563EB;
    border-color: #3B82F6;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton[variant="primary"]:hover {
    background-color: #3B82F6;
}

QPushButton[variant="success"] {
    background-color: #16A34A;
    border-color: #22C55E;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton[variant="success"]:hover {
    background-color: #22C55E;
}

QPushButton[variant="danger"] {
    background-color: rgba(220, 38, 38, 0.20);
    border-color: rgba(239, 68, 68, 0.55);
    color: #FCA5A5;
    font-weight: 600;
}
QPushButton[variant="danger"]:hover {
    background-color: #DC2626;
    color: #FFFFFF;
}

QPushButton[variant="accent"] {
    background-color: #D97706;
    border-color: #F59E0B;
    color: #FFFFFF;
    font-weight: 700;
}
QPushButton[variant="accent"]:hover {
    background-color: #F59E0B;
}

QPushButton[active="true"] {
    background-color: #2563EB;
    border-color: #60A5FA;
    color: #FFFFFF;
    font-weight: 700;
}

/* ==================== Inputs & Combos ==================== */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit, QPlainTextEdit {
    background-color: #0B101A;
    color: #F1F5F9;
    border: 1px solid #2A3854;
    border-radius: 6px;
    padding: 4px 8px;
    selection-background-color: #2563EB;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QTextEdit:focus, QPlainTextEdit:focus {
    border-color: #4F7CFF;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: #121927;
    color: #E6EDF7;
    border: 1px solid #334669;
    selection-background-color: #2563EB;
    outline: none;
}

/* ==================== Tables & Trees ==================== */
QTableWidget, QTreeWidget, QListWidget {
    background-color: #0C111B;
    alternate-background-color: #111826;
    border: 1px solid #23304A;
    border-radius: 7px;
    gridline-color: #1B253A;
    outline: none;
}
QTableWidget::item, QTreeWidget::item, QListWidget::item {
    padding: 4px 6px;
}
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {
    background-color: rgba(37, 99, 235, 0.35);
    color: #FFFFFF;
}
QHeaderView::section {
    background-color: #161F31;
    color: #9FB1CE;
    border: none;
    border-right: 1px solid #24324E;
    border-bottom: 1px solid #24324E;
    padding: 6px 8px;
    font-weight: 600;
}

/* ==================== Progress & Status Bar ==================== */
QProgressBar {
    background-color: #0B101A;
    border: 1px solid #26344E;
    border-radius: 5px;
    text-align: center;
    color: #E2E8F0;
    height: 16px;
    font-size: 11px;
}
QProgressBar::chunk {
    background-color: #2563EB;
    border-radius: 4px;
}

QStatusBar {
    background-color: #111723;
    border-top: 1px solid #222E46;
    color: #93A4C2;
    font-size: 12px;
}

/* ==================== Scrollbars ==================== */
QScrollBar:vertical {
    background: #0D121C;
    width: 10px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: #2A3854;
    border-radius: 5px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: #3E547E;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar:horizontal {
    background: #0D121C;
    height: 10px;
}
QScrollBar::handle:horizontal {
    background: #2A3854;
    border-radius: 5px;
    min-width: 28px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}

QCheckBox {
    spacing: 6px;
    color: #CBD5E1;
    background: transparent;
}
QCheckBox:checked { color: #93C5FD; }
QCheckBox:hover { color: #E4EFFF; }
QCheckBox:disabled { color: #78839A; }
QCheckBox::indicator:unchecked {
    border: 1px solid #586D8E;
    border-radius: 3px;
    background: #101927;
}
QSplitter::handle {
    background-color: #1C263B;
}

/* ==================== Authentic DNF Dark-Gold Hover Tooltip ==================== */
QToolTip {
    background-color: #0B0D14;
    color: #E2E8F0;
    border: 1px solid #C89B3C;
    border-radius: 6px;
    padding: 8px 10px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
    font-size: 12px;
}
"""
