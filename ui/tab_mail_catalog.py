"""
DNF Auction House & Mail Catalog Tab for DNF Desktop Studio.
Combines an authentic DNF 拍卖行 (Auction House) interface — automatic job filtering,
3-level job-aware category tree, dark-gold DNF hover attribute tooltips, live animated
sprite preview — with RY工具-style fast single/batch/preset mailing (native avata_flag /
creature_flag / superior_100 grade & full durability).
"""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QSize, Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import db_local
from ui.components.async_requests import run_for
from ui.components.icon_loader import get_icon_loader
from ui.components.item_options import RARITY_OPTIONS, populate_grade_combo, populate_amplify_combo
from ui.components.dialogs import add_dialog_heading, make_button_box, style_dialog
from core.preview_service import ANIM_KEY_TO_JOB
from core.studio_service import studio_service
from ui.theme import RARITY_HEX, rarity_qcolor
from ui.widgets import (
    AppState,
    SpritePlayerWidget,
    confirm_danger,
    format_dnf_tooltip_html,
    format_explain_plaintext,
)

PAGE_SIZE = 40


class _SavePresetDialog(QDialog):
    """Simple dialog to save the current batch mail cart as a reusable preset pack."""

    def __init__(self, count: int, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("保存为补给包模板")

        lay = QVBoxLayout(self)
        add_dialog_heading(lay, "保存补给包模板", f"将当前 {count} 项物品保存为可重复使用的发件清单")
        form = QFormLayout()
        form.setSpacing(10)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)

        self.ed_name = QLineEdit()
        self.ed_name.setPlaceholderText("例如：深渊搬砖补给包 / 85毕业套装")
        self.ed_desc = QLineEdit()
        self.ed_desc.setPlaceholderText(f"包含 {count} 项物品（可选描述）")

        form.addRow("补给包名称:", self.ed_name)
        form.addRow("备注说明:", self.ed_desc)
        lay.addLayout(form)

        self.lbl_validation = QLabel("请输入补给包名称")
        self.lbl_validation.setStyleSheet("color: #F87171; font-size: 12px;")
        self.lbl_validation.hide()
        lay.addWidget(self.lbl_validation)
        self.ed_name.textChanged.connect(lambda text: self.lbl_validation.setVisible(not bool(text.strip())))
        lay.addStretch(1)
        btns = make_button_box(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel, self,
            labels={QDialogButtonBox.Save: "保存模板"}, default=QDialogButtonBox.Save,
        )
        btns.button(QDialogButtonBox.Save).setProperty("variant", "primary")
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        style_dialog(self, preferred=(560, 300), minimum=(420, 240))

    def _on_accept(self) -> None:
        if not self.ed_name.text().strip():
            self.lbl_validation.show()
            self.ed_name.setFocus()
            return
        self.accept()

    def get_values(self) -> Tuple[str, str]:
        return self.ed_name.text().strip(), self.ed_desc.text().strip()


class MailCatalogTab(QWidget):
    """DNF Auction House Catalog + Hover Tooltips + Live Sprite Preview + Fast Mail Center."""

    def __init__(self, state: AppState, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.state = state

        # Filter & pagination state
        self._raw_tree: List[Dict[str, Any]] = []
        self._filter_kind: str = ""
        self._filter_cat: str = ""
        self._filter_grp: str = ""
        self._filter_sub: str = ""
        self._active_job_id: Optional[int] = self._extract_char_job_id(state.selected_char)
        self._page: int = 1
        self._total: int = 0
        self._total_pages: int = 1

        # Current page items & selected item
        self._items: List[Dict[str, Any]] = []
        self._selected_item: Optional[Dict[str, Any]] = None
        self._preview_job_key: str = ""

        # Async request guards & icon cache
        self._search_token: int = 0
        self._icon_token: int = 0
        self._preview_token: int = 0
        self._icons = get_icon_loader()
        self._jobs_meta: List[Dict[str, str]] = studio_service.list_wardrobe_jobs()

        self._build_ui()
        self._wire_signals()
        self._update_job_filter_ui()

        # Async initial population (non-blocking)
        QTimer.singleShot(60, self.refresh_categories)
        QTimer.singleShot(120, self._load_presets)
        QTimer.singleShot(160, self._load_mail_logs)

    # ==================== UI Construction ====================

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 6, 0, 0)
        root.setSpacing(0)

        splitter = QSplitter(Qt.Horizontal)
        self._main_splitter = splitter
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(5)

        left_pane = self._build_left_pane()
        center_pane = self._build_center_pane()
        right_pane = self._build_right_pane()

        splitter.addWidget(left_pane)
        splitter.addWidget(center_pane)
        splitter.addWidget(right_pane)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([185, 650, 330])
        splitter.splitterMoved.connect(lambda *_: self._update_table_columns())

        root.addWidget(splitter, 1)

    def _build_left_pane(self) -> QWidget:
        pane = QFrame()
        pane.setProperty("class", "Card")
        pane.setMinimumWidth(170)
        pane.setMaximumWidth(320)

        lay = QVBoxLayout(pane)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        lbl = QLabel("🏛️ 拍卖行分类")
        lbl.setStyleSheet("font-weight: 700; color: #F5C451; font-size: 13px;")
        btn_reload = QPushButton("↻")
        btn_reload.setToolTip("刷新分类统计")
        btn_reload.setFixedSize(28, 26)
        btn_reload.clicked.connect(self.refresh_categories)
        hdr.addWidget(lbl, 1)
        hdr.addWidget(btn_reload)
        lay.addLayout(hdr)

        self.lbl_tree_scope = QLabel("全职业分类目录")
        self.lbl_tree_scope.setWordWrap(True)
        self.lbl_tree_scope.setStyleSheet(
            "color: #FBBF24; background-color: rgba(200, 155, 60, 0.12); "
            "border: 1px solid rgba(200, 155, 60, 0.35); border-radius: 5px; "
            "padding: 3px 8px; font-size: 11.5px; font-weight: 600;"
        )
        lay.addWidget(self.lbl_tree_scope)

        self.btn_all_items = QPushButton("📦 全部物品")
        self.btn_all_items.setProperty("active", "true")
        self.btn_all_items.clicked.connect(self._on_click_all_items)
        lay.addWidget(self.btn_all_items)

        self.cat_tree = QTreeWidget()
        self.cat_tree.setHeaderHidden(True)
        self.cat_tree.setIndentation(14)
        self.cat_tree.setAnimated(True)
        self.cat_tree.setUniformRowHeights(True)
        self.cat_tree.itemClicked.connect(self._on_tree_clicked)
        lay.addWidget(self.cat_tree, 1)

        return pane

    def _build_center_pane(self) -> QWidget:
        pane = QWidget()
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(6, 0, 6, 0)
        lay.setSpacing(6)

        # ---- Top Auction-House Filter Bar ----
        filt_card = QFrame()
        filt_card.setObjectName("AuctionFilterCard")
        filt_card.setStyleSheet(
            "QFrame#AuctionFilterCard {"
            "  background-color: #141B2A;"
            "  border: 1px solid #4A3D22;"
            "  border-radius: 9px;"
            "}"
        )
        fc_lay = QVBoxLayout(filt_card)
        fc_lay.setContentsMargins(10, 7, 10, 8)
        fc_lay.setSpacing(6)

        # Row 1: Auction-House Job Filter + Character Badge + Favorites + Reset
        ah_top = QGridLayout()
        ah_top.setSpacing(8)

        lbl_ah_tag = QLabel("🏛️ DNF 拍卖行")
        lbl_ah_tag.setStyleSheet(
            "color: #F5C451; font-weight: 700; font-size: 13px; "
            "background: transparent; border: none;"
        )
        ah_top.addWidget(lbl_ah_tag, 0, 0)

        self.chk_job_only = QCheckBox("🎯 仅显示当前角色可用职业")
        self.chk_job_only.setChecked(True)
        self.chk_job_only.setToolTip(
            "开启后自动隐藏其他职业的武器与时装分支，并仅展示当前选中角色可用的物品"
        )
        self.chk_job_only.setStyleSheet(
            "QCheckBox {"
            "  color: #FDE68A; font-weight: 700; font-size: 12.5px;"
            "  background-color: rgba(200, 155, 60, 0.16);"
            "  border: 1px solid rgba(200, 155, 60, 0.55);"
            "  border-radius: 6px; padding: 3px 10px;"
            "}"
            "QCheckBox:hover {"
            "  background-color: rgba(200, 155, 60, 0.26);"
            "  border-color: #F5C451;"
            "}"
        )
        self.chk_job_only.toggled.connect(self._on_job_only_toggled)
        ah_top.addWidget(self.chk_job_only, 0, 1, 1, 2)

        self.lbl_ah_char = QLabel("未选择角色")
        self.lbl_ah_char.setStyleSheet(
            "color: #93C5FD; font-size: 11.5px; background: transparent; border: none;"
        )
        self.lbl_ah_char.setWordWrap(True)
        ah_top.addWidget(self.lbl_ah_char, 1, 0)

        self.chk_fav = QCheckBox("★只看收藏")
        self.chk_fav.setStyleSheet("QCheckBox { background: transparent; color: #FBBF24; font-weight: 600; }")
        self.chk_fav.toggled.connect(lambda _: self._load_items(1))
        ah_top.addWidget(self.chk_fav, 1, 1)

        btn_reset = QPushButton("重置筛选")
        btn_reset.setFixedHeight(25)
        btn_reset.setStyleSheet("padding: 2px 9px; font-size: 12px;")
        btn_reset.clicked.connect(self._reset_filters)
        ah_top.addWidget(btn_reset, 1, 2)
        ah_top.setColumnStretch(0, 1)

        fc_lay.addLayout(ah_top)

        # Row 2: Search input + Rarity + Min/Max Level + Search button
        fl = QGridLayout()
        fl.setSpacing(6)

        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("搜索物品名 / ID / 属性 / 附魔关键词（回车搜索）...")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.returnPressed.connect(lambda: self._load_items(1))
        self.ed_search.setMinimumWidth(100)
        fl.addWidget(self.ed_search, 0, 0, 1, 4)

        self.cb_rarity = QComboBox()
        self.cb_rarity.setFixedWidth(96)
        for label, val in RARITY_OPTIONS:
            self.cb_rarity.addItem(label, val)
        self.cb_rarity.currentIndexChanged.connect(lambda _: self._load_items(1))
        fl.addWidget(self.cb_rarity, 1, 0)

        self.sp_min_lv = QSpinBox()
        self.sp_min_lv.setRange(0, 85)
        self.sp_min_lv.setSpecialValueText("最小Lv")
        self.sp_min_lv.setPrefix("Lv≥")
        self.sp_min_lv.setFixedWidth(82)
        self.sp_min_lv.setToolTip("最低穿戴等级（0 表示不限）")
        fl.addWidget(self.sp_min_lv, 1, 1)

        self.sp_max_lv = QSpinBox()
        self.sp_max_lv.setRange(0, 85)
        self.sp_max_lv.setSpecialValueText("最大Lv")
        self.sp_max_lv.setPrefix("Lv≤")
        self.sp_max_lv.setFixedWidth(82)
        self.sp_max_lv.setToolTip("最高穿戴等级（0 表示不限）")
        fl.addWidget(self.sp_max_lv, 1, 2)

        self.btn_search = QPushButton("🔍 搜索")
        self.btn_search.setProperty("variant", "primary")
        self.btn_search.clicked.connect(lambda: self._load_items(1))
        fl.addWidget(self.btn_search, 1, 3)
        fl.setColumnStretch(3, 1)

        fc_lay.addLayout(fl)
        lay.addWidget(filt_card)

        # ---- Info & Pager Row ----
        pager_row = QHBoxLayout()
        pager_row.setContentsMargins(2, 0, 2, 0)
        pager_row.setSpacing(6)

        self.lbl_count = QLabel("正在加载拍卖行图鉴...")
        self.lbl_count.setWordWrap(True)
        self.lbl_count.setStyleSheet("color: #93A4C2; font-size: 12px;")
        pager_row.addWidget(self.lbl_count, 1)

        self.btn_prev = QPushButton("◀ 上一页")
        self.btn_prev.setFixedHeight(26)
        self.btn_prev.clicked.connect(self._prev_page)
        self.lbl_page = QLabel("1 / 1")
        self.lbl_page.setAlignment(Qt.AlignCenter)
        self.lbl_page.setMinimumWidth(68)
        self.lbl_page.setStyleSheet("color: #CBD5E1; font-weight: 600;")
        self.btn_next = QPushButton("下一页 ▶")
        self.btn_next.setFixedHeight(26)
        self.btn_next.clicked.connect(self._next_page)

        pager_row.addWidget(self.btn_prev)
        pager_row.addWidget(self.lbl_page)
        pager_row.addWidget(self.btn_next)
        lay.addLayout(pager_row)

        # ---- Vertical Splitter: Items Table + Detail/Preview Card ----
        vsplit = QSplitter(Qt.Vertical)
        vsplit.setChildrenCollapsible(False)
        vsplit.setHandleWidth(5)

        self.tbl_items = QTableWidget(0, 7)
        self.tbl_items.setHorizontalHeaderLabels(["图标", "ID", "物品名称", "品级", "Lv", "分类", "属性与附魔简述"])
        self.tbl_items.setIconSize(QSize(28, 28))
        self.tbl_items.verticalHeader().setDefaultSectionSize(34)
        self.tbl_items.verticalHeader().setVisible(False)
        self.tbl_items.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_items.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_items.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_items.setAlternatingRowColors(True)
        self.tbl_items.setWordWrap(False)
        self.tbl_items.setMouseTracking(True)

        hh = self.tbl_items.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.Fixed)
        hh.setSectionResizeMode(4, QHeaderView.Fixed)
        hh.setSectionResizeMode(5, QHeaderView.Interactive)
        hh.setSectionResizeMode(6, QHeaderView.Interactive)
        self.tbl_items.setColumnWidth(0, 42)
        self.tbl_items.setColumnWidth(1, 72)
        self.tbl_items.setColumnWidth(2, 195)
        self.tbl_items.setColumnWidth(3, 56)
        self.tbl_items.setColumnWidth(4, 42)
        self.tbl_items.setColumnWidth(5, 130)

        # Selection changes cover mouse and keyboard without double preview renders.
        self.tbl_items.cellDoubleClicked.connect(self._on_item_double_clicked)
        self.tbl_items.itemSelectionChanged.connect(self._on_table_selection_changed)

        vsplit.addWidget(self.tbl_items)

        # ---- Item Detail & Dynamic Preview Card ----
        detail_card = self._build_detail_card()
        vsplit.addWidget(detail_card)
        vsplit.setStretchFactor(0, 3)
        vsplit.setStretchFactor(1, 1)
        vsplit.setSizes([455, 205])

        lay.addWidget(vsplit, 1)
        return pane

    def _build_detail_card(self) -> QFrame:
        card = QFrame()
        card.setProperty("class", "Card")
        card.setMinimumHeight(185)

        hl = QHBoxLayout(card)
        hl.setContentsMargins(10, 8, 10, 8)
        hl.setSpacing(10)

        # Left: Sprite preview stage
        self.sprite_preview = SpritePlayerWidget(scale=1.6, min_height=140)
        self.sprite_preview.setFixedWidth(112)
        self.sprite_preview.set_status("点击上方物品\n查看动态预览")
        hl.addWidget(self.sprite_preview)

        # Right: Metadata + Explain + Action buttons
        right_col = QVBoxLayout()
        right_col.setSpacing(6)

        title_row = QVBoxLayout()
        self.lbl_det_name = QLabel("未选中物品（悬停列表行查看 DNF 属性卡，双击快速填入右侧发件）")
        self.lbl_det_name.setWordWrap(True)
        self.lbl_det_name.setStyleSheet("font-size: 14px; font-weight: 700; color: #E2E8F0;")
        self.lbl_det_meta = QLabel("")
        self.lbl_det_meta.setWordWrap(True)
        self.lbl_det_meta.setStyleSheet("color: #8A9BB8; font-size: 12px;")
        title_row.addWidget(self.lbl_det_name, 1)
        title_row.addWidget(self.lbl_det_meta)
        right_col.addLayout(title_row)

        self.txt_explain = QPlainTextEdit()
        self.txt_explain.setReadOnly(True)
        self.txt_explain.setPlaceholderText("此处显示物品完整属性、套装/技能加成与附魔说明...")
        self.txt_explain.setMaximumHeight(98)
        right_col.addWidget(self.txt_explain, 1)

        btn_row = QGridLayout()
        btn_row.setSpacing(6)

        self.btn_det_send = QPushButton("🚀 填入并发送")
        self.btn_det_send.setProperty("variant", "primary")
        self.btn_det_send.setEnabled(False)
        self.btn_det_send.clicked.connect(self._on_quick_fill_and_send)

        self.btn_det_cart = QPushButton("＋ 加入清单")
        self.btn_det_cart.setEnabled(False)
        self.btn_det_cart.clicked.connect(self._on_quick_add_cart)

        self.btn_det_fav = QPushButton("★ 收藏")
        self.btn_det_fav.setEnabled(False)
        self.btn_det_fav.clicked.connect(self._on_toggle_favorite)

        self.btn_det_wardrobe = QPushButton("👗 去试衣间")
        self.btn_det_wardrobe.setEnabled(False)
        self.btn_det_wardrobe.clicked.connect(self._on_try_in_wardrobe)

        self.btn_det_workshop = QPushButton("⚒️ 魔改装备")
        self.btn_det_workshop.setEnabled(False)
        self.btn_det_workshop.clicked.connect(self._on_open_in_workshop)

        btn_row.addWidget(self.btn_det_send, 0, 0)
        btn_row.addWidget(self.btn_det_cart, 0, 1)
        btn_row.addWidget(self.btn_det_fav, 0, 2)
        btn_row.addWidget(self.btn_det_wardrobe, 1, 0)
        btn_row.addWidget(self.btn_det_workshop, 1, 1)

        right_col.addLayout(btn_row)
        hl.addLayout(right_col, 1)
        return card

    def _build_right_pane(self) -> QWidget:
        pane = QFrame()
        pane.setProperty("class", "Card")
        pane.setMinimumWidth(300)
        pane.setMaximumWidth(450)

        lay = QVBoxLayout(pane)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(0)

        self.right_tabs = QTabWidget()
        self.right_tabs.setObjectName("SubTabs")
        self.right_tabs.addTab(self._build_subtab_mail(), "✉️ 发件与清单")
        self.right_tabs.addTab(self._build_subtab_presets(), "🎁 补给包")
        self.right_tabs.addTab(self._build_subtab_logs(), "🧾 记录")
        self.right_tabs.currentChanged.connect(self._on_right_subtab_changed)

        lay.addWidget(self.right_tabs, 1)
        return pane

    def _build_subtab_mail(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 8, 6, 6)
        lay.setSpacing(8)

        # ---- Compact Single Mail Form ----
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)

        self.sp_item_id = QSpinBox()
        self.sp_item_id.setRange(0, 2147483647)
        self.ed_item_name = QLineEdit()
        self.ed_item_name.setPlaceholderText("备注名称（可留空）")

        self.sp_count = QSpinBox()
        self.sp_count.setRange(1, 999999)
        self.sp_count.setValue(1)
        self.ed_durability = QLineEdit()
        self.ed_durability.setPlaceholderText("留空自动满耐久")

        self.cb_grade = QComboBox()
        populate_grade_combo(self.cb_grade, studio_service.get_grade_presets())

        self.sp_upgrade = QSpinBox()
        self.sp_upgrade.setRange(0, 31)
        self.sp_upgrade.setPrefix("+")
        self.sp_forge = QSpinBox()
        self.sp_forge.setRange(0, 8)
        self.sp_forge.setPrefix("锻")

        self.cb_amp_opt = QComboBox()
        populate_amplify_combo(self.cb_amp_opt)
        self.sp_amp_val = QSpinBox()
        self.sp_amp_val.setRange(0, 9999)
        self.sp_amp_val.setPrefix("值 ")

        self.sp_gold = QSpinBox()
        self.sp_gold.setRange(0, 2147483647)
        self.sp_gold.setSingleStep(100000)
        self.chk_seal = QCheckBox("封装")

        self.ed_letter = QLineEdit("DNF Desktop Studio 邮件发放")

        grid.addWidget(QLabel("物品 ID:"), 0, 0)
        grid.addWidget(self.sp_item_id, 0, 1)
        grid.addWidget(QLabel("备注:"), 0, 2)
        grid.addWidget(self.ed_item_name, 0, 3)

        grid.addWidget(QLabel("数量:"), 1, 0)
        grid.addWidget(self.sp_count, 1, 1)
        grid.addWidget(QLabel("耐久度:"), 1, 2)
        grid.addWidget(self.ed_durability, 1, 3)

        grid.addWidget(QLabel("装备品级:"), 2, 0)
        grid.addWidget(self.cb_grade, 2, 1, 1, 3)

        grid.addWidget(QLabel("强化(0-31):"), 3, 0)
        grid.addWidget(self.sp_upgrade, 3, 1)
        grid.addWidget(QLabel("锻造(0-8):"), 3, 2)
        grid.addWidget(self.sp_forge, 3, 3)

        grid.addWidget(QLabel("红字增幅:"), 4, 0)
        grid.addWidget(self.cb_amp_opt, 4, 1)
        grid.addWidget(QLabel("增幅值:"), 4, 2)
        grid.addWidget(self.sp_amp_val, 4, 3)

        grid.addWidget(QLabel("随信金币:"), 5, 0)
        grid.addWidget(self.sp_gold, 5, 1, 1, 2)
        grid.addWidget(self.chk_seal, 5, 3)

        grid.addWidget(QLabel("邮件正文:"), 6, 0)
        grid.addWidget(self.ed_letter, 6, 1, 1, 3)

        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        lay.addLayout(grid)

        # Single action buttons
        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        self.btn_send_single = QPushButton("🚀 发送邮件")
        self.btn_send_single.setProperty("variant", "primary")
        self.btn_send_single.clicked.connect(self._send_single_mail)

        self.btn_add_cart = QPushButton("＋ 加入清单")
        self.btn_add_cart.clicked.connect(self._add_form_to_cart)

        act_row.addWidget(self.btn_send_single, 3)
        act_row.addWidget(self.btn_add_cart, 2)
        lay.addLayout(act_row)

        # Divider
        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet("background-color: #23304A; max-height: 1px;")
        lay.addWidget(sep)

        # ---- Batch Cart Section ----
        cart_hdr = QHBoxLayout()
        self.lbl_cart_title = QLabel("📋 批量发送清单 (0 项)")
        self.lbl_cart_title.setWordWrap(True)
        self.lbl_cart_title.setStyleSheet("font-weight: 700; color: #93C5FD;")
        self.btn_save_preset = QPushButton("💾 存为补给包")
        self.btn_save_preset.setFixedHeight(26)
        self.btn_save_preset.clicked.connect(self._save_cart_as_preset)
        self.btn_clear_cart = QPushButton("清空")
        self.btn_clear_cart.setProperty("variant", "danger")
        self.btn_clear_cart.setFixedHeight(26)
        self.btn_clear_cart.clicked.connect(self._clear_cart)

        cart_hdr.addWidget(self.lbl_cart_title, 1)
        cart_hdr.addWidget(self.btn_save_preset)
        cart_hdr.addWidget(self.btn_clear_cart)
        lay.addLayout(cart_hdr)

        self.tbl_cart = QTableWidget(0, 5)
        self.tbl_cart.setHorizontalHeaderLabels(["ID", "名称", "数量", "强化", "操作"])
        self.tbl_cart.verticalHeader().setVisible(False)
        self.tbl_cart.verticalHeader().setDefaultSectionSize(28)
        self.tbl_cart.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_cart.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_cart.setAlternatingRowColors(True)

        ch = self.tbl_cart.horizontalHeader()
        ch.setSectionResizeMode(0, QHeaderView.Fixed)
        ch.setSectionResizeMode(1, QHeaderView.Stretch)
        ch.setSectionResizeMode(2, QHeaderView.Fixed)
        ch.setSectionResizeMode(3, QHeaderView.Fixed)
        ch.setSectionResizeMode(4, QHeaderView.Fixed)
        self.tbl_cart.setColumnWidth(0, 68)
        self.tbl_cart.setColumnWidth(2, 46)
        self.tbl_cart.setColumnWidth(3, 46)
        self.tbl_cart.setColumnWidth(4, 44)
        lay.addWidget(self.tbl_cart, 1)

        self.btn_send_batch = QPushButton("📦 一键批量发送到当前角色邮箱")
        self.btn_send_batch.setProperty("variant", "success")
        self.btn_send_batch.setMinimumHeight(34)
        self.btn_send_batch.clicked.connect(self._send_batch_mail)
        lay.addWidget(self.btn_send_batch)

        return w

    def _build_subtab_presets(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 8, 6, 6)
        lay.setSpacing(6)

        top = QHBoxLayout()
        lbl = QLabel("常用补给包与套装模板")
        lbl.setStyleSheet("color: #93A4C2; font-size: 12px;")
        btn_ref = QPushButton("↻ 刷新")
        btn_ref.setFixedHeight(26)
        btn_ref.clicked.connect(self._load_presets)
        top.addWidget(lbl, 1)
        top.addWidget(btn_ref)
        lay.addLayout(top)

        self.preset_scroll = QScrollArea()
        self.preset_scroll.setWidgetResizable(True)
        self.preset_scroll.setFrameShape(QFrame.NoFrame)
        self.preset_container = QWidget()
        self.preset_layout = QVBoxLayout(self.preset_container)
        self.preset_layout.setContentsMargins(0, 0, 2, 0)
        self.preset_layout.setSpacing(8)
        self.preset_layout.addStretch(1)
        self.preset_scroll.setWidget(self.preset_container)

        lay.addWidget(self.preset_scroll, 1)
        return w

    def _build_subtab_logs(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 8, 6, 6)
        lay.setSpacing(6)

        top = QHBoxLayout()
        self.lbl_logs_info = QLabel("最近 50 条发件记录")
        self.lbl_logs_info.setStyleSheet("color: #93A4C2; font-size: 12px;")
        btn_ref = QPushButton("↻ 刷新")
        btn_ref.setFixedHeight(26)
        btn_ref.clicked.connect(self._load_mail_logs)
        top.addWidget(self.lbl_logs_info, 1)
        top.addWidget(btn_ref)
        lay.addLayout(top)

        self.tbl_logs = QTableWidget(0, 4)
        self.tbl_logs.setHorizontalHeaderLabels(["时间", "角色", "物品", "数量/属性"])
        self.tbl_logs.verticalHeader().setVisible(False)
        self.tbl_logs.verticalHeader().setDefaultSectionSize(28)
        self.tbl_logs.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_logs.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_logs.setAlternatingRowColors(True)

        lh = self.tbl_logs.horizontalHeader()
        lh.setSectionResizeMode(0, QHeaderView.Fixed)
        lh.setSectionResizeMode(1, QHeaderView.Fixed)
        lh.setSectionResizeMode(2, QHeaderView.Stretch)
        lh.setSectionResizeMode(3, QHeaderView.Fixed)
        self.tbl_logs.setColumnWidth(0, 84)
        self.tbl_logs.setColumnWidth(1, 74)
        self.tbl_logs.setColumnWidth(3, 66)

        lay.addWidget(self.tbl_logs, 1)
        return w

    def _wire_signals(self) -> None:
        self.state.cart_changed.connect(self._sync_cart_table)
        self.state.selection_changed.connect(self._on_selection_changed)

    # ==================== Job Auto-Filter Helpers ====================

    @staticmethod
    def _extract_char_job_id(ch: Optional[Dict[str, Any]]) -> Optional[int]:
        if not ch or ch.get("job") is None:
            return None
        try:
            return int(ch["job"])
        except (TypeError, ValueError):
            return None

    def _current_job_info(self) -> Optional[Dict[str, str]]:
        return studio_service.get_job_filter_info(self._active_job_id)

    def _is_job_filter_effective(self) -> bool:
        return self.chk_job_only.isChecked() and self._current_job_info() is not None

    def _update_job_filter_ui(self) -> None:
        ch = self.state.selected_char
        jinfo = self._current_job_info()
        if jinfo:
            self.chk_job_only.setText(f"🎯 仅显示 {jinfo['label']} 可用")
            cname = str(ch.get("charac_name") or "") if ch else ""
            lv = int(ch.get("lev") or 0) if ch else 0
            self.lbl_ah_char.setText(f"角色: {cname} · Lv.{lv}" if cname else f"职业: {jinfo['label']}")
            if self.chk_job_only.isChecked():
                self.lbl_tree_scope.setText(f"🎯 已过滤为：{jinfo['label']} 可用")
                self.lbl_tree_scope.setStyleSheet(
                    "color: #FDE68A; background-color: rgba(200, 155, 60, 0.16); "
                    "border: 1px solid rgba(200, 155, 60, 0.45); border-radius: 5px; "
                    "padding: 3px 8px; font-size: 11.5px; font-weight: 600;"
                )
            else:
                self.lbl_tree_scope.setText("📂 全职业分类目录（未开启职业过滤）")
                self.lbl_tree_scope.setStyleSheet(
                    "color: #93A4C2; background-color: rgba(30, 41, 59, 0.55); "
                    "border: 1px solid #26344E; border-radius: 5px; "
                    "padding: 3px 8px; font-size: 11.5px;"
                )
        else:
            self.chk_job_only.setText("🎯 仅显示当前角色可用职业")
            self.lbl_ah_char.setText("未选择角色（显示全职业）")
            self.lbl_tree_scope.setText("📂 全职业分类目录（选择角色后自动过滤）")
            self.lbl_tree_scope.setStyleSheet(
                "color: #93A4C2; background-color: rgba(30, 41, 59, 0.55); "
                "border: 1px solid #26344E; border-radius: 5px; "
                "padding: 3px 8px; font-size: 11.5px;"
            )

    def _on_selection_changed(self, _acc: Optional[Dict[str, Any]], ch: Optional[Dict[str, Any]]) -> None:
        new_job_id = self._extract_char_job_id(ch)
        job_changed = new_job_id != self._active_job_id
        self._active_job_id = new_job_id
        self._update_job_filter_ui()

        if self.chk_job_only.isChecked() and job_changed:
            if self._raw_tree:
                self._populate_category_tree(self._raw_tree)
            self._load_items(1)

    def _on_job_only_toggled(self, _checked: bool) -> None:
        self._update_job_filter_ui()
        if self._raw_tree:
            self._populate_category_tree(self._raw_tree)
        self._load_items(1)

    def _reset_filters(self) -> None:
        blockers = [QSignalBlocker(self.cb_rarity), QSignalBlocker(self.chk_fav)]
        self.ed_search.clear()
        self.cb_rarity.setCurrentIndex(0)
        self.sp_min_lv.setValue(0)
        self.sp_max_lv.setValue(0)
        self.chk_fav.setChecked(False)
        del blockers
        self._load_items(1)

    # ==================== Public API ====================

    def refresh_assets(self) -> None:
        """Invalidate visible reads after switching client/resource configuration."""
        self._search_token += 1
        self._icon_token += 1
        self._preview_token += 1
        self._selected_item = None
        self.refresh_categories()

    def refresh_categories(self) -> None:
        """Reload the 3-level category tree and refresh page 1 asynchronously."""

        def _fetch() -> List[Dict[str, Any]]:
            return studio_service.get_category_tree()

        def _done(tree: List[Dict[str, Any]]) -> None:
            self._raw_tree = tree
            self._populate_category_tree(tree)
            self._load_items(1)

        def _err(err: str) -> None:
            self.state.notify(f"加载物品分类失败：{err}", True)

        run_for(self, _fetch, key="categories", on_done=_done, on_error=_err)

    # ==================== Category Tree ====================

    def _set_btn_active(self, btn: QPushButton, active: bool) -> None:
        btn.setProperty("active", "true" if active else "false")
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _filter_tree_for_job(self, tree: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Hide incompatible weapon & avatar job branches when job filter is enabled."""
        if not self._is_job_filter_effective():
            return tree
        jinfo = self._current_job_info()
        if not jinfo:
            return tree

        allowed_weapon_groups = {jinfo["weapon_group"], "其他职业", ""}
        allowed_avatar_groups = {jinfo["avatar_group"], "通用装扮", ""}

        filtered: List[Dict[str, Any]] = []
        for node in tree:
            cat = node.get("category") or ""
            groups = node.get("groups") or []
            subcats = node.get("subcategories") or []

            if cat == "武器":
                kept_groups = [g for g in groups if g.get("name", "") in allowed_weapon_groups]
                node_cnt = sum(int(g.get("count", 0)) for g in kept_groups) + sum(int(s.get("count", 0)) for s in subcats)
                filtered.append(
                    {
                        **node,
                        "count": node_cnt,
                        "groups": kept_groups,
                        "subcategories": subcats,
                    }
                )
            elif cat == "时装装扮":
                kept_groups = [g for g in groups if g.get("name", "") in allowed_avatar_groups]
                node_cnt = sum(int(g.get("count", 0)) for g in kept_groups) + sum(int(s.get("count", 0)) for s in subcats)
                filtered.append(
                    {
                        **node,
                        "count": node_cnt,
                        "groups": kept_groups,
                        "subcategories": subcats,
                    }
                )
            else:
                filtered.append(node)
        return filtered

    def _populate_category_tree(self, tree: List[Dict[str, Any]]) -> None:
        visible_tree = self._filter_tree_for_job(tree)

        # Ensure active filter group is still compatible with visible tree
        if self._filter_cat in ("武器", "时装装扮") and self._filter_grp:
            valid_grps = set()
            for node in visible_tree:
                if node.get("category") == self._filter_cat:
                    for g in node.get("groups") or []:
                        valid_grps.add(g.get("name", ""))
            if self._filter_grp not in valid_grps:
                self._filter_grp = ""
                self._filter_sub = ""

        self.cat_tree.clear()
        total_cnt = 0
        selected_tree_item: Optional[QTreeWidgetItem] = None

        for node in visible_tree:
            node_cnt = int(node.get("count", 0))
            total_cnt += node_cnt
            kind = node["kind"]
            cat = node["category"]
            top_item = QTreeWidgetItem([f"{cat} ({node_cnt:,})"])
            top_data = {"kind": kind, "category": cat, "group_name": "", "subcategory": ""}
            top_item.setData(0, Qt.UserRole, top_data)
            if (
                self._filter_cat == cat
                and not self._filter_grp
                and not self._filter_sub
                and (not self._filter_kind or self._filter_kind == kind)
            ):
                selected_tree_item = top_item

            for grp in node.get("groups") or []:
                g_item = QTreeWidgetItem([f"{grp['name']} ({grp['count']:,})"])
                g_data = {"kind": kind, "category": cat, "group_name": grp["name"], "subcategory": ""}
                g_item.setData(0, Qt.UserRole, g_data)
                if self._filter_cat == cat and self._filter_grp == grp["name"] and not self._filter_sub:
                    selected_tree_item = g_item

                for sub in grp.get("subcategories") or []:
                    s_item = QTreeWidgetItem([f"{sub['name']} ({sub['count']:,})"])
                    s_item.setData(
                        0,
                        Qt.UserRole,
                        {
                            "kind": kind,
                            "category": cat,
                            "group_name": grp["name"],
                            "subcategory": sub["name"],
                        },
                    )
                    if (
                        self._filter_cat == cat
                        and self._filter_grp == grp["name"]
                        and self._filter_sub == sub["name"]
                    ):
                        selected_tree_item = s_item
                    g_item.addChild(s_item)
                top_item.addChild(g_item)

            for sub in node.get("subcategories") or []:
                s_item = QTreeWidgetItem([f"{sub['name']} ({sub['count']:,})"])
                s_item.setData(
                    0,
                    Qt.UserRole,
                    {"kind": kind, "category": cat, "group_name": "", "subcategory": sub["name"]},
                )
                if self._filter_cat == cat and not self._filter_grp and self._filter_sub == sub["name"]:
                    selected_tree_item = s_item
                top_item.addChild(s_item)

            self.cat_tree.addTopLevelItem(top_item)

            # When job-filtered, auto-expand 武器 branch so user immediately sees their job's weapons
            if self._is_job_filter_effective() and cat == "武器":
                top_item.setExpanded(True)

        if selected_tree_item is not None:
            self.cat_tree.setCurrentItem(selected_tree_item)
            parent = selected_tree_item.parent()
            while parent is not None:
                parent.setExpanded(True)
                parent = parent.parent()
            self._set_btn_active(self.btn_all_items, False)
        elif not self._filter_cat:
            self._set_btn_active(self.btn_all_items, True)

        self.btn_all_items.setText(f"📦 全部物品 ({total_cnt:,})")

    def _on_click_all_items(self) -> None:
        self._filter_kind = ""
        self._filter_cat = ""
        self._filter_grp = ""
        self._filter_sub = ""
        self.cat_tree.clearSelection()
        self._set_btn_active(self.btn_all_items, True)
        self._load_items(1)

    def _on_tree_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        data = item.data(0, Qt.UserRole)
        if not isinstance(data, dict):
            return
        self._filter_kind = data.get("kind", "")
        self._filter_cat = data.get("category", "")
        self._filter_grp = data.get("group_name", "")
        self._filter_sub = data.get("subcategory", "")
        self._set_btn_active(self.btn_all_items, False)
        self._load_items(1)

    # ==================== Item Catalog Search & Rendering ====================

    def _load_items(self, page: int = 1) -> None:
        self.tbl_items.setEnabled(False)
        self._preview_token += 1
        self._selected_item = None
        for button in (self.btn_det_send, self.btn_det_cart, self.btn_det_fav, self.btn_det_wardrobe, self.btn_det_workshop):
            button.setEnabled(False)
        self.sprite_preview.set_status("选择物品查看动态预览")
        self.lbl_det_name.setText("选择物品查看属性")
        self.lbl_det_meta.clear()
        self.txt_explain.clear()
        self._page = max(1, page)
        self._icon_token += 1
        self._search_token += 1
        token = self._search_token

        q = self.ed_search.text().strip()
        rarity = self.cb_rarity.currentData()
        min_lv = self.sp_min_lv.value() or None
        max_lv = self.sp_max_lv.value() or None
        only_fav = self.chk_fav.isChecked()
        job_id = self._active_job_id
        job_only = self.chk_job_only.isChecked()

        kwargs = {
            "job_id": job_id,
            "job_only": job_only,
            "q": q,
            "kind": self._filter_kind,
            "category": self._filter_cat,
            "group_name": self._filter_grp,
            "subcategory": self._filter_sub,
            "rarity": rarity,
            "min_level": min_lv,
            "max_level": max_lv,
            "only_favorites": only_fav,
            "page": self._page,
            "page_size": PAGE_SIZE,
        }

        self.lbl_count.setText("正在查询拍卖行图鉴...")

        def _query() -> Dict[str, Any]:
            return studio_service.search_items_with_job_filter(**kwargs)

        def _done(res: Dict[str, Any]) -> None:
            if token != self._search_token:
                return
            self._render_items_table(res)

        def _err(err: str) -> None:
            if token != self._search_token:
                return
            self.lbl_count.setText("查询失败")
            self.state.notify(f"物品查询失败：{err}", True)

        run_for(self, _query, key="catalog", on_done=_done, on_error=_err)

    def _render_items_table(self, res: Dict[str, Any]) -> None:
        self._items = res.get("items", [])
        self._total = int(res.get("total", 0))
        self._total_pages = max(1, math.ceil(self._total / PAGE_SIZE))
        if self._page > self._total_pages:
            self._load_items(self._total_pages)
            return

        crumb_parts = [x for x in (self._filter_cat, self._filter_grp, self._filter_sub) if x]
        crumb = " / ".join(crumb_parts) if crumb_parts else "全部物品"
        jinfo = self._current_job_info() if self._is_job_filter_effective() else None
        job_tag = f" · 🎯{jinfo['label']}" if jinfo else ""
        self.lbl_count.setText(f"[{crumb}{job_tag}] 共 {self._total:,} 件（鼠标悬停任意行弹出 DNF 属性卡）")
        self.lbl_page.setText(f"{self._page} / {self._total_pages}")
        self.btn_prev.setEnabled(self._page > 1)
        self.btn_next.setEnabled(self._page < self._total_pages)

        self.tbl_items.setEnabled(True)
        blocker = QSignalBlocker(self.tbl_items)
        self.tbl_items.clearSelection()
        self.tbl_items.setCurrentCell(-1, -1)
        self.tbl_items.setUpdatesEnabled(False)
        self.tbl_items.setRowCount(len(self._items))

        row_map: Dict[int, int] = {}
        missing_ids: List[int] = []

        for row, it in enumerate(self._items):
            iid = int(it["item_id"])
            row_map[iid] = row
            rarity = int(it.get("rarity") or 0)
            rcolor = rarity_qcolor(rarity)
            tooltip_html = format_dnf_tooltip_html(it)

            # Col 0: Icon
            ic_item = QTableWidgetItem()
            cached = self._icons.get(iid)
            if cached is not None:
                ic_item.setIcon(QIcon(cached))
            else:
                missing_ids.append(iid)

            # Col 1: ID
            id_item = QTableWidgetItem(str(iid))
            id_item.setTextAlignment(Qt.AlignCenter)

            # Col 2: Name (colored by rarity, star if favorite)
            name_text = ("★ " if it.get("is_fav") else "") + str(it.get("name") or "")
            name_item = QTableWidgetItem(name_text)
            name_item.setForeground(rcolor)

            # Col 3: Rarity
            rar_item = QTableWidgetItem(str(it.get("rarity_name") or ""))
            rar_item.setForeground(rcolor)
            rar_item.setTextAlignment(Qt.AlignCenter)

            # Col 4: Level
            lv = int(it.get("min_level") or 0)
            lv_item = QTableWidgetItem(str(lv) if lv > 0 else "-")
            lv_item.setTextAlignment(Qt.AlignCenter)

            # Col 5: Category / Subcategory
            cat_parts = [x for x in (it.get("group_name"), it.get("subcategory")) if x]
            cat_str = " · ".join(cat_parts) if cat_parts else str(it.get("category") or "")
            cat_item = QTableWidgetItem(cat_str)

            # Col 6: Brief explain
            brief = " · ".join(format_explain_plaintext(it.get("explain")).splitlines()[:3]).strip()
            if len(brief) > 120:
                brief = brief[:120] + "..."
            desc_item = QTableWidgetItem(brief)

            # Attach authentic DNF dark-gold hover tooltip to EVERY cell in the row
            row_cells = (ic_item, id_item, name_item, rar_item, lv_item, cat_item, desc_item)
            for col_idx, cell in enumerate(row_cells):
                cell.setToolTip(tooltip_html)
                self.tbl_items.setItem(row, col_idx, cell)

        self.tbl_items.setUpdatesEnabled(True)
        del blocker
        self._update_table_columns()

        # Async icon batch loader (chunked so top rows appear immediately)
        self._icon_token += 1
        ic_token = self._icon_token
        if missing_ids:
            self._load_icons_async(missing_ids, row_map, ic_token)

    def _load_icons_async(self, item_ids: List[int], row_map: Dict[int, int], token: int) -> None:
        def apply(item_id, pixmap):
            row = row_map.get(item_id)
            if row is not None and row < len(self._items) and int(self._items[row]["item_id"]) == item_id:
                cell = self.tbl_items.item(row, 0)
                if cell is not None:
                    cell.setIcon(QIcon(pixmap))
        self._icons.request_many(self, item_ids, apply, valid=lambda: token == self._icon_token)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_table_columns()

    def _update_table_columns(self):
        if not hasattr(self, "tbl_items"):
            return
        width = self.tbl_items.viewport().width()
        self.tbl_items.setColumnHidden(5, width < 710)
        self.tbl_items.setColumnHidden(6, width < 900)

    def _prev_page(self) -> None:
        if self._page > 1:
            self._load_items(self._page - 1)

    def _next_page(self) -> None:
        if self._page < self._total_pages:
            self._load_items(self._page + 1)

    # ==================== Item Selection & Dynamic Preview ====================

    def _on_table_selection_changed(self) -> None:
        row = self.tbl_items.currentRow()
        if 0 <= row < len(self._items):
            self._show_item_detail(self._items[row])

    def _on_item_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._items):
            self._show_item_detail(self._items[row])

    def _on_item_double_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._items):
            it = self._items[row]
            self._show_item_detail(it)
            self._populate_mail_form(it)
            self.right_tabs.setCurrentIndex(0)
            self.state.notify(f"已填入右侧发件表单：{it['name']} (ID:{it['item_id']})")

    def _infer_job_key(self, it: Dict[str, Any]) -> str:
        # Prefer active selected character's wardrobe_key if compatible
        cur_jinfo = self._current_job_info()
        cur_wkey = cur_jinfo["wardrobe_key"] if cur_jinfo else ""

        pjson = it.get("preview_json") or ""
        if pjson:
            try:
                meta = json.loads(pjson)
                jobs_map = meta.get("jobs") or {}
                if cur_wkey:
                    for ak in jobs_map:
                        if ANIM_KEY_TO_JOB.get(ak) == cur_wkey:
                            return cur_wkey
                for ak in jobs_map:
                    if ak in ANIM_KEY_TO_JOB:
                        return ANIM_KEY_TO_JOB[ak]
            except Exception:
                pass
        grp = it.get("group_name") or ""
        if cur_jinfo and grp and grp in (cur_jinfo["avatar_group"], cur_jinfo["weapon_group"]):
            return cur_wkey
        for j in self._jobs_meta:
            if grp and (j["group_name"] == grp or j["weapon_group"] == grp):
                return j["key"]
        return cur_wkey

    def _is_wardrobe_compatible(self, it: Dict[str, Any]) -> bool:
        cat = it.get("category") or ""
        sub = it.get("subcategory") or ""
        if cat in ("时装装扮", "武器"):
            return True
        if cat == "宠物与装扮" and sub == "宠物":
            return True
        return bool(it.get("preview_json"))

    def _show_item_detail(self, it: Dict[str, Any]) -> None:
        self._selected_item = it
        self._preview_job_key = self._infer_job_key(it)

        iid = int(it["item_id"])
        rarity = int(it.get("rarity") or 0)
        hex_color = RARITY_HEX.get(rarity, "#E8EEF9")
        tip_html = format_dnf_tooltip_html(it)

        self.lbl_det_name.setText(str(it.get("name") or f"物品#{iid}"))
        self.lbl_det_name.setStyleSheet(f"font-size: 14px; font-weight: 700; color: {hex_color};")
        self.lbl_det_name.setToolTip(tip_html)
        self.sprite_preview.setToolTip(tip_html)

        cat_parts = [x for x in (it.get("category"), it.get("group_name"), it.get("subcategory")) if x]
        dur = int(it.get("durability") or 0)
        dur_str = f"满耐久 {dur}" if dur > 0 else "无耐久"
        lv = int(it.get("min_level") or 0)
        self.lbl_det_meta.setText(f"ID: {iid} ｜ {' / '.join(cat_parts)} ｜ Lv.{lv} ｜ {dur_str}")

        explain = format_explain_plaintext(it.get("explain"))
        self.txt_explain.setPlainText(explain if explain else "（暂无附加属性描述）")

        self.btn_det_send.setEnabled(True)
        self.btn_det_cart.setEnabled(True)
        self.btn_det_fav.setEnabled(True)
        self.btn_det_fav.setText("★ 取消收藏" if it.get("is_fav") else "★ 收藏")
        self.btn_det_wardrobe.setEnabled(self._is_wardrobe_compatible(it))
        self.btn_det_workshop.setEnabled(it.get("kind") == "equipment")

        # Dynamic sprite preview
        self._preview_token += 1
        ptoken = self._preview_token
        preferred_jk = self._preview_job_key or None
        if it.get("preview_json"):
            self.sprite_preview.set_status("正在渲染动态贴图...")

            def _render() -> Dict[str, Any]:
                return studio_service.render_item_preview(iid, job_key=preferred_jk)

            def _done(payload: Dict[str, Any]) -> None:
                if ptoken != self._preview_token:
                    return
                if payload.get("job_key"):
                    self._preview_job_key = str(payload["job_key"])
                self.sprite_preview.load_payload(payload)

            def _err(err: str) -> None:
                if ptoken != self._preview_token:
                    return
                self.sprite_preview.set_status(f"渲染失败\n{err[:40]}")

            run_for(self, _render, key="preview", on_done=_done, on_error=_err)
        else:
            self.sprite_preview.set_status("该物品无穿戴动态贴图")

    def _populate_mail_form(self, it: Dict[str, Any]) -> None:
        self.sp_item_id.setValue(int(it["item_id"]))
        self.ed_item_name.setText(str(it.get("name") or ""))
        dur = int(it.get("durability") or 0)
        self.ed_durability.setText(str(dur) if dur > 0 else "")

    # ==================== Detail Quick Actions ====================

    def _on_quick_fill_and_send(self) -> None:
        if not self._selected_item:
            return
        self._populate_mail_form(self._selected_item)
        self.right_tabs.setCurrentIndex(0)
        self._send_single_mail()

    def _on_quick_add_cart(self) -> None:
        if not self._selected_item:
            return
        it = self._selected_item
        dur = int(it.get("durability") or 0)
        entry = {
            "item_id": int(it["item_id"]),
            "name": str(it.get("name") or f"物品#{it['item_id']}"),
            "count": 1,
            "upgrade": self.sp_upgrade.value(),
            "amplify_option": int(self.cb_amp_opt.currentData() or 0),
            "amplify_value": self.sp_amp_val.value(),
            "forge": self.sp_forge.value(),
            "gold": 0,
            "seal_flag": 1 if self.chk_seal.isChecked() else 0,
            "grade": str(self.cb_grade.currentData() or "superior_100"),
            "endurance": dur if dur > 0 else None,
        }
        self.state.add_to_cart(entry)

    def _on_toggle_favorite(self) -> None:
        if not self._selected_item:
            return
        it = self._selected_item
        iid = int(it["item_id"])

        def _toggle() -> bool:
            return db_local.toggle_favorite(iid)

        def _done(is_fav: bool) -> None:
            it["is_fav"] = 1 if is_fav else 0
            if self._selected_item and int(self._selected_item["item_id"]) == iid:
                self.btn_det_fav.setText("★ 取消收藏" if is_fav else "★ 收藏")
            for row, row_it in enumerate(self._items):
                if int(row_it["item_id"]) == iid:
                    row_it["is_fav"] = 1 if is_fav else 0
                    cell = self.tbl_items.item(row, 2)
                    if cell is not None:
                        cell.setText(("★ " if is_fav else "") + str(row_it.get("name") or ""))
                    break
            self.state.notify(f"{'已收藏' if is_fav else '已取消收藏'}：{it.get('name', iid)}")
            if self.chk_fav.isChecked() and not is_fav:
                self._load_items(self._page)

        run_for(self, _toggle, on_done=_done, on_error=lambda err: self.state.notify(f"收藏操作失败：{err}", True))

    def _on_try_in_wardrobe(self) -> None:
        if not self._selected_item:
            return
        self.state.try_wardrobe_item.emit(dict(self._selected_item), self._preview_job_key)

    def _on_open_in_workshop(self) -> None:
        if not self._selected_item or self._selected_item.get("kind") != "equipment":
            return
        self.state.open_workshop_item.emit(int(self._selected_item["item_id"]))

    # ==================== Mail Form & Batch Cart ====================

    def _parse_endurance(self) -> Optional[int]:
        txt = self.ed_durability.text().strip()
        if not txt:
            return None
        try:
            return max(0, int(txt))
        except ValueError:
            return None

    def _collect_form_entry(self) -> Optional[Dict[str, Any]]:
        iid = self.sp_item_id.value()
        gold = self.sp_gold.value()
        if iid <= 0 and gold <= 0:
            self.state.notify("请输入有效的物品 ID 或随信金币！", True)
            return None
        return {
            "item_id": iid,
            "name": self.ed_item_name.text().strip() or ("金币邮件" if iid == 0 else f"物品#{iid}"),
            "count": self.sp_count.value(),
            "upgrade": self.sp_upgrade.value(),
            "amplify_option": int(self.cb_amp_opt.currentData() or 0),
            "amplify_value": self.sp_amp_val.value(),
            "forge": self.sp_forge.value(),
            "gold": gold,
            "seal_flag": 1 if self.chk_seal.isChecked() else 0,
            "grade": str(self.cb_grade.currentData() or "superior_100"),
            "endurance": self._parse_endurance(),
        }

    def _require_selected_char(self) -> Optional[Dict[str, Any]]:
        ch = self.state.selected_char
        if not ch:
            self.state.notify("请先在「基础数据」或顶部栏选择一个目标角色！", True)
            return None
        return ch

    def _send_single_mail(self) -> None:
        ch = self._require_selected_char()
        if not ch:
            return
        entry = self._collect_form_entry()
        if not entry:
            return

        item_name = self.ed_item_name.text().strip()
        letter_text = self.ed_letter.text().strip() or "DNF Desktop Studio 邮件发放"
        self.btn_send_single.setEnabled(False)
        self.btn_det_send.setEnabled(False)

        def _send() -> str:
            return studio_service.send_single_mail(
                charac_no=int(ch["charac_no"]),
                charac_name=str(ch["charac_name"]),
                item_id=entry["item_id"],
                item_name=item_name,
                count=entry["count"],
                upgrade=entry["upgrade"],
                amplify_option=entry["amplify_option"],
                amplify_value=entry["amplify_value"],
                forge=entry["forge"],
                gold=entry["gold"],
                seal_flag=entry["seal_flag"],
                grade=entry["grade"],
                endurance=entry["endurance"],
                letter_text=letter_text,
            )

        def _done(msg: str) -> None:
            self.btn_send_single.setEnabled(True)
            self.btn_det_send.setEnabled(self._selected_item is not None)
            self.state.notify(msg)
            self._load_mail_logs()

        def _err(err: str) -> None:
            self.btn_send_single.setEnabled(True)
            self.btn_det_send.setEnabled(self._selected_item is not None)
            self.state.notify(f"发送邮件失败：{err}", True)

        run_for(self, _send, on_done=_done, on_error=_err)

    def _add_form_to_cart(self) -> None:
        entry = self._collect_form_entry()
        if not entry:
            return
        self.state.add_to_cart(entry)

    def _sync_cart_table(self, cart: List[Dict[str, Any]]) -> None:
        self.lbl_cart_title.setText(f"📋 批量发送清单 ({len(cart)} 项)")
        self.tbl_cart.setRowCount(len(cart))
        for idx, it in enumerate(cart):
            id_cell = QTableWidgetItem(str(it.get("item_id", 0)))
            id_cell.setTextAlignment(Qt.AlignCenter)
            self.tbl_cart.setItem(idx, 0, id_cell)

            self.tbl_cart.setItem(idx, 1, QTableWidgetItem(str(it.get("name") or f"物品#{it.get('item_id')}")))

            cnt_cell = QTableWidgetItem(str(it.get("count", 1)))
            cnt_cell.setTextAlignment(Qt.AlignCenter)
            self.tbl_cart.setItem(idx, 2, cnt_cell)

            up = int(it.get("upgrade", 0))
            fg = int(it.get("forge", 0))
            up_str = f"+{up}" if up > 0 else "-"
            if fg > 0:
                up_str = f"{up_str}/锻{fg}" if up > 0 else f"锻{fg}"
            up_cell = QTableWidgetItem(up_str)
            up_cell.setTextAlignment(Qt.AlignCenter)
            self.tbl_cart.setItem(idx, 3, up_cell)

            btn_del = QPushButton("✕")
            btn_del.setProperty("variant", "danger")
            btn_del.setFixedSize(32, 22)
            btn_del.setToolTip("移出清单")
            btn_del.clicked.connect(lambda _chk=False, r=idx: self.state.remove_cart_index(r))
            wrap = QWidget()
            wl = QHBoxLayout(wrap)
            wl.setContentsMargins(2, 1, 2, 1)
            wl.setAlignment(Qt.AlignCenter)
            wl.addWidget(btn_del)
            self.tbl_cart.setCellWidget(idx, 4, wrap)

    def _clear_cart(self) -> None:
        if not self.state.cart:
            return
        self.state.clear_cart()
        self.state.notify("已清空批量发送清单")

    def _save_cart_as_preset(self) -> None:
        if not self.state.cart:
            self.state.notify("批量发送清单为空，请先添加物品！", True)
            return
        dlg = _SavePresetDialog(len(self.state.cart), self)
        if dlg.exec() != QDialog.Accepted:
            return
        name, desc = dlg.get_values()
        items_copy = [dict(x) for x in self.state.cart]

        def _save() -> int:
            return db_local.save_preset(name, desc, items_copy)

        def _done(_pid: int) -> None:
            self.state.notify(f"补给包模板【{name}】已保存（共 {len(items_copy)} 项）")
            self._load_presets()

        run_for(self, _save, on_done=_done, on_error=lambda err: self.state.notify(f"保存补给包失败：{err}", True))

    def _send_batch_mail(self) -> None:
        ch = self._require_selected_char()
        if not ch:
            return
        if not self.state.cart:
            self.state.notify("批量发送清单为空！", True)
            return

        items_copy = [dict(x) for x in self.state.cart]
        grade = str(self.cb_grade.currentData() or "superior_100")
        letter_text = self.ed_letter.text().strip() or "DNF Desktop Studio 批量发放"
        self.btn_send_batch.setEnabled(False)

        def _send() -> str:
            return studio_service.send_batch_mail(
                charac_no=int(ch["charac_no"]),
                charac_name=str(ch["charac_name"]),
                items=items_copy,
                grade=grade,
                letter_text=letter_text,
            )

        def _done(msg: str) -> None:
            self.btn_send_batch.setEnabled(True)
            self.state.notify(msg)
            self._load_mail_logs()

        def _err(err: str) -> None:
            self.btn_send_batch.setEnabled(True)
            self.state.notify(f"批量发送失败：{err}", True)

        run_for(self, _send, on_done=_done, on_error=_err)

    # ==================== Presets Sub-Tab ====================

    def _on_right_subtab_changed(self, idx: int) -> None:
        if idx == 1:
            self._load_presets()
        elif idx == 2:
            self._load_mail_logs()

    def _load_presets(self) -> None:
        run_for(self,
            db_local.list_presets, key="presets",
            on_done=self._render_presets,
            on_error=lambda err: self.state.notify(f"加载补给包失败：{err}", True),
        )

    def _render_presets(self, presets: List[Dict[str, Any]]) -> None:
        while self.preset_layout.count():
            item = self.preset_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not presets:
            empty = QLabel("暂无补给包模板，可在「单件/批量发件」中将清单存为补给包。")
            empty.setWordWrap(True)
            empty.setStyleSheet("color: #64748B; padding: 16px;")
            self.preset_layout.addWidget(empty)
            self.preset_layout.addStretch(1)
            return

        for p in presets:
            card = QFrame()
            card.setProperty("class", "Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(5)

            items = p.get("items") or []
            title = QLabel(f"🎁 {p['name']}  ({len(items)} 项)")
            title.setStyleSheet("font-weight: 700; color: #E2E8F0;")
            cl.addWidget(title)

            if p.get("description"):
                desc = QLabel(str(p["description"]))
                desc.setWordWrap(True)
                desc.setStyleSheet("color: #8A9BB8; font-size: 12px;")
                cl.addWidget(desc)

            preview_lines = [
                f"• {it.get('name') or it.get('item_id')} ×{it.get('count', 1)}"
                + (f" (+{it['upgrade']})" if int(it.get("upgrade", 0)) > 0 else "")
                for it in items[:5]
            ]
            if len(items) > 5:
                preview_lines.append(f"… 等共 {len(items)} 项")
            lbl_items = QLabel("\n".join(preview_lines))
            lbl_items.setWordWrap(True)
            lbl_items.setStyleSheet("color: #93C5FD; font-size: 11.5px;")
            cl.addWidget(lbl_items)

            brow = QHBoxLayout()
            brow.setSpacing(6)
            btn_send = QPushButton("🚀 一键发放")
            btn_send.setProperty("variant", "primary")
            btn_send.setFixedHeight(26)
            btn_send.clicked.connect(lambda _chk=False, pr=p: self._send_preset(pr))

            btn_load = QPushButton("📥 载入清单")
            btn_load.setFixedHeight(26)
            btn_load.clicked.connect(lambda _chk=False, pr=p: self._load_preset_to_cart(pr))

            btn_del = QPushButton("删除")
            btn_del.setProperty("variant", "danger")
            btn_del.setFixedHeight(26)
            btn_del.clicked.connect(
                lambda _chk=False, pid=int(p["id"]), pname=str(p["name"]): self._delete_preset(pid, pname)
            )

            brow.addWidget(btn_send)
            brow.addWidget(btn_load)
            brow.addWidget(btn_del)
            cl.addLayout(brow)

            self.preset_layout.addWidget(card)

        self.preset_layout.addStretch(1)

    def _send_preset(self, preset: Dict[str, Any]) -> None:
        ch = self._require_selected_char()
        if not ch:
            return
        items = preset.get("items") or []
        if not items:
            self.state.notify("该补给包内没有任何物品！", True)
            return

        grade = str(self.cb_grade.currentData() or "superior_100")
        letter = f"补给包发放：{preset['name']}"

        def _go() -> str:
            return studio_service.send_batch_mail(
                charac_no=int(ch["charac_no"]),
                charac_name=str(ch["charac_name"]),
                items=items,
                grade=grade,
                letter_text=letter,
            )

        def _done(msg: str) -> None:
            self.state.notify(msg)
            self._load_mail_logs()

        run_for(self, _go, on_done=_done, on_error=lambda err: self.state.notify(f"补给包发放失败：{err}", True))

    def _load_preset_to_cart(self, preset: Dict[str, Any]) -> None:
        items = preset.get("items") or []
        for it in items:
            self.state.cart.append(dict(it))
        self.state.cart_changed.emit(self.state.cart)
        self.right_tabs.setCurrentIndex(0)
        self.state.notify(f"已载入补给包【{preset['name']}】的 {len(items)} 项物品到批量清单")

    def _delete_preset(self, preset_id: int, preset_name: str) -> None:
        if not confirm_danger(self, "删除补给包模板", f"确定要删除补给包模板【{preset_name}】吗？"):
            return

        def _del() -> None:
            db_local.delete_preset(preset_id)

        def _done(_: Any) -> None:
            self.state.notify(f"已删除补给包模板【{preset_name}】")
            self._load_presets()

        run_for(self, _del, on_done=_done, on_error=lambda err: self.state.notify(f"删除失败：{err}", True))

    # ==================== Mail Logs Sub-Tab ====================

    def _load_mail_logs(self) -> None:
        run_for(self,
            db_local.list_mail_logs,
            50, key="mail_logs",
            on_done=self._render_mail_logs,
            on_error=lambda err: self.state.notify(f"加载发送记录失败：{err}", True),
        )

    def _render_mail_logs(self, logs: List[Dict[str, Any]]) -> None:
        self.lbl_logs_info.setText(f"最近 {len(logs)} 条发件记录")
        self.tbl_logs.setRowCount(len(logs))
        for r, row in enumerate(logs):
            sent_at = str(row.get("sent_at") or "")
            short_time = sent_at[5:16] if len(sent_at) >= 16 else sent_at
            t_item = QTableWidgetItem(short_time)
            t_item.setToolTip(sent_at)
            self.tbl_logs.setItem(r, 0, t_item)

            ch_item = QTableWidgetItem(str(row.get("charac_name") or row.get("charac_no")))
            self.tbl_logs.setItem(r, 1, ch_item)

            iname = str(row.get("item_name") or f"物品#{row.get('item_id')}")
            i_item = QTableWidgetItem(iname)
            i_item.setToolTip(f"ID: {row.get('item_id')} | 邮件#{row.get('letter_id')}")
            self.tbl_logs.setItem(r, 2, i_item)

            parts = [f"×{row.get('count', 1)}"]
            if int(row.get("upgrade", 0)) > 0:
                parts.append(f"+{row['upgrade']}")
            if int(row.get("forge", 0)) > 0:
                parts.append(f"锻{row['forge']}")
            if int(row.get("gold", 0)) > 0:
                parts.append(f"{int(row['gold']) // 10000}万金")
            c_item = QTableWidgetItem(" ".join(parts))
            c_item.setTextAlignment(Qt.AlignCenter)
            self.tbl_logs.setItem(r, 3, c_item)
