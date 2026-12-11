"""
DNF Cash Shop & Animated Character Dressing Room (WardrobeTab) for DNF Desktop Studio.
Feels like DNF's in-game 装扮商城 (Cash Shop):
- Auto-syncs to the globally selected character's job via studio_service.get_job_filter_info
- Dark-gold bordered Dressing Mirror (试衣镜) with 60fps ImagePacks2 multi-layer sprite
  composition + companion pet stage + equipped slots + one-click batch mailing
- 13 Cash Shop slot tabs + multi-column visual item card grid (3-4 columns) with async 40x40
  NPK icons, green worn border & ✔ 已穿戴 badge, and authentic DNF dark-gold hover tooltips
"""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal, QEvent, QTimer
from PySide6.QtGui import QMouseEvent, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ui.components.async_requests import run_for
from ui.components.icon_loader import get_icon_loader
from ui.components.item_options import RARITY_OPTIONS, populate_grade_combo, populate_amplify_combo
from core.preview_service import ANIM_KEY_TO_JOB
from core.studio_service import studio_service
from ui.theme import RARITY_HEX, rarity_qcolor
from ui.widgets import AppState, SpritePlayerWidget, format_dnf_tooltip_html

WARDROBE_SLOTS: List[str] = [
    "上衣装扮",
    "下装装扮",
    "帽子装扮",
    "头发装扮",
    "脸部装扮",
    "胸部装扮",
    "腰部装扮",
    "鞋部装扮",
    "皮肤装扮",
    "光环装扮",
    "武器装扮",
    "武器",
    "宠物",
]

PAGE_SIZE = 24


class _CashShopItemCard(QFrame):
    """DNF Cash-Shop visual item card with 40x40 NPK icon, worn state, and DNF tooltip."""

    clicked = Signal(object)  # item_dict

    def __init__(
        self,
        item: Dict[str, Any],
        is_worn: bool = False,
        pixmap: Optional[QPixmap] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.item = item
        self.item_id = int(item["item_id"])
        self._is_worn = is_worn

        rarity = int(item.get("rarity") or 0)
        self._rarity_hex = RARITY_HEX.get(rarity, "#E8EEF9")

        self.setObjectName("CashShopCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(150)
        self.setFixedHeight(144)

        # Authentic DNF dark-gold hover tooltip on the entire card
        self.setToolTip(format_dnf_tooltip_html(item))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 7)
        lay.setSpacing(4)

        # Top row: rarity tag on left + ✔ 已穿戴 badge on right
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(4)

        rname = str(item.get("rarity_name") or "").strip()
        self.lbl_rarity = QLabel(rname if rname else "装扮")
        self.lbl_rarity.setStyleSheet(
            f"color: {self._rarity_hex}; font-size: 10.5px; font-weight: 600; "
            "background: transparent; border: none;"
        )
        top_row.addWidget(self.lbl_rarity)
        top_row.addStretch(1)

        self.lbl_worn_badge = QLabel("✔ 已穿戴")
        self.lbl_worn_badge.setStyleSheet(
            "color: #4ADE80; background-color: rgba(22, 163, 74, 0.25); "
            "border: 1px solid rgba(74, 222, 128, 0.65); border-radius: 4px; "
            "padding: 1px 5px; font-size: 10.5px; font-weight: 700;"
        )
        self.lbl_worn_badge.setVisible(is_worn)
        top_row.addWidget(self.lbl_worn_badge)
        lay.addLayout(top_row)

        # Center: 40x40 crisp NPK icon in dark-framed DNF icon socket
        icon_row = QHBoxLayout()
        icon_row.setContentsMargins(0, 0, 0, 0)
        icon_row.setAlignment(Qt.AlignCenter)

        self.icon_box = QLabel()
        self.icon_box.setFixedSize(48, 48)
        self.icon_box.setAlignment(Qt.AlignCenter)
        self.icon_box.setStyleSheet(
            f"background-color: #090D16; border: 1px solid {self._rarity_hex}; "
            "border-radius: 6px; color: #475569; font-size: 10px;"
        )
        if pixmap is not None and not pixmap.isNull():
            self.set_icon_pixmap(pixmap)
        else:
            self.icon_box.setText("...")
        icon_row.addWidget(self.icon_box)
        lay.addLayout(icon_row)

        # Item Name (rarity-colored, up to 2 crisp lines)
        raw_name = str(item.get("name") or f"物品#{self.item_id}")
        disp_name = raw_name if len(raw_name) <= 22 else raw_name[:21] + "…"
        self.lbl_name = QLabel(disp_name)
        self.lbl_name.setAlignment(Qt.AlignCenter)
        self.lbl_name.setWordWrap(True)
        self.lbl_name.setMaximumHeight(34)
        self.lbl_name.setStyleSheet(
            f"color: {self._rarity_hex}; font-size: 12px; font-weight: 700; "
            "background: transparent; border: none;"
        )
        lay.addWidget(self.lbl_name)

        # Bottom Meta: Lv.X · ID
        lv = int(item.get("min_level") or 0)
        lv_str = f"Lv.{lv}" if lv > 0 else "全等级"
        self.lbl_meta = QLabel(f"{lv_str} · #{self.item_id}")
        self.lbl_meta.setAlignment(Qt.AlignCenter)
        self.lbl_meta.setStyleSheet(
            "color: #8A9BB8; font-size: 10.5px; background: transparent; border: none;"
        )
        lay.addWidget(self.lbl_meta)

        self._apply_card_style()

    def set_icon_pixmap(self, pm: Optional[QPixmap]) -> None:
        if pm is not None and not pm.isNull():
            scaled = pm.scaled(40, 40, Qt.KeepAspectRatio, Qt.FastTransformation)
            self.icon_box.setText("")
            self.icon_box.setPixmap(scaled)
        else:
            self.icon_box.setPixmap(QPixmap())
            self.icon_box.setText("无图")

    def set_worn(self, worn: bool) -> None:
        if self._is_worn == worn:
            return
        self._is_worn = worn
        self.lbl_worn_badge.setVisible(worn)
        self._apply_card_style()

    def _apply_card_style(self) -> None:
        if self._is_worn:
            self.setStyleSheet(
                "QFrame#CashShopCard {"
                "  background-color: #10241C;"
                "  border: 2px solid #22C55E;"
                "  border-radius: 9px;"
                "}"
                "QFrame#CashShopCard:hover {"
                "  background-color: #153025;"
                "  border: 2px solid #4ADE80;"
                "}"
            )
        else:
            self.setStyleSheet(
                "QFrame#CashShopCard {"
                "  background-color: #131B2B;"
                "  border: 1px solid #263554;"
                "  border-radius: 9px;"
                "}"
                "QFrame#CashShopCard:hover {"
                "  background-color: #1B263D;"
                "  border: 1px solid #C89B3C;"
                "}"
            )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.item)
            event.accept()
            return
        super().mousePressEvent(event)


class WardrobeTab(QWidget):
    """DNF Cash Shop Dressing Room with auto job sync, dark-gold Dressing Mirror, and visual card grid."""

    def __init__(self, state: AppState, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.state = state

        self._jobs: List[Dict[str, str]] = studio_service.list_wardrobe_jobs()
        self._jobs_map: Dict[str, Dict[str, str]] = {j["key"]: j for j in self._jobs}
        self._current_job: str = self._jobs[0]["key"] if self._jobs else "swordman"
        self._current_slot: str = WARDROBE_SLOTS[0]
        self._syncing_job_combo: bool = False

        # Auto-sync initial job from currently selected character if available
        init_wkey = self._resolve_char_wardrobe_key(state.selected_char)
        if init_wkey:
            self._current_job = init_wkey

        # slot_name -> item_dict (includes "宠物" for companion pet)
        self._worn: Dict[str, Dict[str, Any]] = {}
        self._initialized: bool = False
        self._char_rendered_once: bool = False

        # Right Cash Shop catalog state
        self._items: List[Dict[str, Any]] = []
        self._cards: List[_CashShopItemCard] = []
        self._cards_by_id: Dict[int, _CashShopItemCard] = {}
        self._grid_cols: int = 4
        self._page: int = 1
        self._total: int = 0
        self._total_pages: int = 1

        # Async guards & crisp pixmap cache
        self._search_token: int = 0
        self._icon_token: int = 0
        self._char_render_token: int = 0
        self._pet_render_token: int = 0
        self._icons = get_icon_loader()
        self._grid_loading = False
        self._reflow_pending = False

        # Button registries
        self._slot_btns: Dict[str, QPushButton] = {}
        self._scale_btns: Dict[float, QPushButton] = {}

        self._build_ui()
        self._wire_signals()
        self._sync_job_ui_controls()
        self._update_char_sync_label()

    # ==================== UI Construction ====================

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 6, 0, 0)
        root.setSpacing(0)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(5)

        left_pane = self._build_left_pane()
        right_pane = self._build_right_pane()

        splitter.addWidget(left_pane)
        splitter.addWidget(right_pane)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([330, 800])

        root.addWidget(splitter, 1)

    def _build_left_pane(self) -> QWidget:
        pane = QFrame()
        pane.setProperty("class", "Card")
        pane.setMinimumWidth(300)
        pane.setMaximumWidth(440)

        lay = QVBoxLayout(pane)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        # ---- Dressing Mirror Title Header ----
        mirror_hdr = QHBoxLayout()
        lbl_title = QLabel("🪞 装扮试衣镜")
        lbl_title.setStyleSheet("font-size: 14px; font-weight: 700; color: #F5C451;")
        self.lbl_mirror_job = QLabel("")
        self.lbl_mirror_job.setStyleSheet(
            "color: #FDE68A; background-color: rgba(200, 155, 60, 0.16); "
            "border: 1px solid rgba(200, 155, 60, 0.45); border-radius: 5px; "
            "padding: 2px 8px; font-size: 11.5px; font-weight: 600;"
        )
        mirror_hdr.addWidget(lbl_title, 1)
        mirror_hdr.addWidget(self.lbl_mirror_job)
        lay.addLayout(mirror_hdr)

        # ---- Dark-Gold Bordered Animated Mirror Stage (Character + Companion Pet) ----
        mirror_frame = QFrame()
        mirror_frame.setObjectName("DressingMirrorFrame")
        mirror_frame.setStyleSheet(
            "QFrame#DressingMirrorFrame {"
            "  background-color: #080B13;"
            "  border: 2px solid #C89B3C;"
            "  border-radius: 10px;"
            "}"
        )
        mf_lay = QHBoxLayout(mirror_frame)
        mf_lay.setContentsMargins(6, 6, 6, 6)
        mf_lay.setSpacing(6)

        self.char_stage = SpritePlayerWidget(scale=2.0, min_height=210)
        self.char_stage.setStyleSheet(
            "QFrame#StageBox { background-color: #090D17; border: 1px solid #3D3119; border-radius: 7px; }"
        )
        self.char_stage.set_status("等待初始化角色动画...")
        mf_lay.addWidget(self.char_stage, 3)

        self.pet_wrap = QWidget()
        self.pet_wrap.setStyleSheet("background: transparent;")
        pet_lay = QVBoxLayout(self.pet_wrap)
        pet_lay.setContentsMargins(0, 0, 0, 0)
        pet_lay.setSpacing(4)

        self.lbl_pet_name = QLabel("🐾 随行宠物")
        self.lbl_pet_name.setAlignment(Qt.AlignCenter)
        self.lbl_pet_name.setStyleSheet("color: #FBBF24; font-weight: 600; font-size: 11.5px; background: transparent;")
        pet_lay.addWidget(self.lbl_pet_name)

        self.pet_stage = SpritePlayerWidget(scale=1.6, min_height=150)
        self.pet_stage.setStyleSheet(
            "QFrame#StageBox { background-color: #090D17; border: 1px solid #3D3119; border-radius: 7px; }"
        )
        self.pet_stage.set_status("未携带宠物")
        pet_lay.addWidget(self.pet_stage, 1)

        self.pet_wrap.setVisible(False)
        mf_lay.addWidget(self.pet_wrap, 2)
        lay.addWidget(mirror_frame)

        # ---- Stage Controls ----
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(5)

        lbl_sc = QLabel("缩放:")
        lbl_sc.setStyleSheet("color: #8A9BB8; font-size: 12px;")
        ctrl_row.addWidget(lbl_sc)

        for sc, label in ((1.5, "1.5x"), (2.0, "2x"), (3.0, "3x")):
            b = QPushButton(label)
            b.setFixedHeight(26)
            b.setFixedWidth(44)
            b.setStyleSheet("padding: 2px 4px; font-size: 12px;")
            b.setProperty("active", "true" if sc == 2.0 else "false")
            b.clicked.connect(lambda _chk=False, s=sc: self._set_stage_scale(s))
            self._scale_btns[sc] = b
            ctrl_row.addWidget(b)

        ctrl_row.addStretch(1)

        self.btn_play = QPushButton("⏸ 暂停")
        self.btn_play.setFixedHeight(26)
        self.btn_play.clicked.connect(self._toggle_play)
        ctrl_row.addWidget(self.btn_play)

        self.btn_clear_all = QPushButton("🧹 脱下全部")
        self.btn_clear_all.setProperty("variant", "danger")
        self.btn_clear_all.setFixedHeight(26)
        self.btn_clear_all.clicked.connect(self._clear_all_worn)
        ctrl_row.addWidget(self.btn_clear_all)

        lay.addLayout(ctrl_row)

        # ---- Equipped Slots List ----
        eq_hdr = QHBoxLayout()
        self.lbl_worn_title = QLabel("🧥 已穿戴搭配 (0 件)")
        self.lbl_worn_title.setStyleSheet("font-weight: 700; color: #93C5FD;")
        self.btn_unequip_sel = QPushButton("脱下选中部位")
        self.btn_unequip_sel.setFixedHeight(24)
        self.btn_unequip_sel.setStyleSheet("padding: 2px 8px; font-size: 12px;")
        self.btn_unequip_sel.clicked.connect(self._unequip_selected_list_item)
        eq_hdr.addWidget(self.lbl_worn_title, 1)
        eq_hdr.addWidget(self.btn_unequip_sel)
        lay.addLayout(eq_hdr)

        self.lst_worn = QListWidget()
        self.lst_worn.setToolTip("双击任意部位可立即脱下，悬停查看装备属性")
        self.lst_worn.itemDoubleClicked.connect(self._on_worn_item_double_clicked)
        lay.addWidget(self.lst_worn, 1)

        # ---- One-Click Batch Send Outfit ----
        self.btn_send_outfit = QPushButton("📦 一键将当前搭配发到邮箱")
        self.btn_send_outfit.setProperty("variant", "success")
        self.btn_send_outfit.setMinimumHeight(38)
        self.btn_send_outfit.clicked.connect(self._send_outfit_to_mail)
        lay.addWidget(self.btn_send_outfit)

        return pane

    def _build_right_pane(self) -> QWidget:
        pane = QWidget()
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(6, 0, 0, 0)
        lay.setSpacing(6)

        # ---- Cash Shop Header Bar (Auto-synced Job Selector + Active Char Indicator) ----
        shop_hdr = QFrame()
        shop_hdr.setObjectName("CashShopHeader")
        shop_hdr.setStyleSheet(
            "QFrame#CashShopHeader {"
            "  background-color: #141B2A;"
            "  border: 1px solid #4A3D22;"
            "  border-radius: 9px;"
            "}"
        )
        sh_lay = QGridLayout(shop_hdr)
        sh_lay.setContentsMargins(10, 7, 10, 7)
        sh_lay.setSpacing(8)

        lbl_shop = QLabel("🛍️ 装扮商城")
        lbl_shop.setStyleSheet("color: #F5C451; font-weight: 700; font-size: 13.5px; background: transparent;")
        sh_lay.addWidget(lbl_shop, 0, 0)

        lbl_job_txt = QLabel("当前试穿职业:")
        lbl_job_txt.setStyleSheet("color: #CBD5E1; font-size: 12px; font-weight: 600; background: transparent;")
        sh_lay.addWidget(lbl_job_txt, 0, 1)

        self.cb_job = QComboBox()
        self.cb_job.setMinimumWidth(135)
        for j in self._jobs:
            self.cb_job.addItem(j["label"], j["key"])
        self.cb_job.currentIndexChanged.connect(self._on_job_combo_changed)
        sh_lay.addWidget(self.cb_job, 0, 2)

        self.btn_sync_char = QPushButton("🎯 同步当前角色")
        self.btn_sync_char.setFixedHeight(27)
        self.btn_sync_char.setToolTip("自动切换到当前顶部选中角色的职业装扮")
        self.btn_sync_char.setStyleSheet("padding: 2px 9px; font-size: 12px;")
        self.btn_sync_char.clicked.connect(self._sync_to_selected_char_now)
        sh_lay.addWidget(self.btn_sync_char, 0, 3)

        self.lbl_char_sync = QLabel("未选择角色")
        self.lbl_char_sync.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_char_sync.setStyleSheet("color: #93C5FD; font-size: 11.5px; background: transparent;")
        self.lbl_char_sync.setWordWrap(True)
        sh_lay.addWidget(self.lbl_char_sync, 1, 0, 1, 4)
        sh_lay.setColumnStretch(2, 1)

        lay.addWidget(shop_hdr)

        # ---- 13 Slot Filter Tabs ----
        slot_card = QFrame()
        slot_card.setProperty("class", "Card")
        sg = QGridLayout(slot_card)
        sg.setContentsMargins(8, 7, 8, 7)
        sg.setSpacing(5)

        for idx, slot_name in enumerate(WARDROBE_SLOTS):
            btn = QPushButton(slot_name)
            btn.setFixedHeight(28)
            btn.setStyleSheet("padding: 3px 6px; font-size: 12px;")
            btn.setProperty("active", "true" if slot_name == self._current_slot else "false")
            btn.clicked.connect(lambda _chk=False, sn=slot_name: self._select_slot(sn))
            self._slot_btns[slot_name] = btn
            row = 0 if idx < 7 else 1
            col = idx if idx < 7 else idx - 7
            sg.addWidget(btn, row, col)

        lay.addWidget(slot_card)

        # ---- Filter & Pager Bar ----
        filt_card = QFrame()
        filt_card.setProperty("class", "Card")
        fl = QGridLayout(filt_card)
        fl.setContentsMargins(8, 6, 8, 6)
        fl.setSpacing(6)

        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("搜索当前部位装扮 / 武器 / 宠物名称或 ID（回车筛选）...")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.returnPressed.connect(lambda: self._load_slot_items(1))
        fl.addWidget(self.ed_search, 0, 0, 1, 4)

        self.cb_rarity = QComboBox()
        self.cb_rarity.setFixedWidth(96)
        for lbl, val in RARITY_OPTIONS:
            self.cb_rarity.addItem(lbl, val)
        self.cb_rarity.currentIndexChanged.connect(lambda _: self._load_slot_items(1))
        fl.addWidget(self.cb_rarity, 1, 0)

        self.sp_min_lv = QSpinBox()
        self.sp_min_lv.setRange(0, 85)
        self.sp_min_lv.setSpecialValueText("最小Lv")
        self.sp_min_lv.setPrefix("Lv≥")
        self.sp_min_lv.setFixedWidth(82)
        fl.addWidget(self.sp_min_lv, 1, 1)

        self.sp_max_lv = QSpinBox()
        self.sp_max_lv.setRange(0, 85)
        self.sp_max_lv.setSpecialValueText("最大Lv")
        self.sp_max_lv.setPrefix("Lv≤")
        self.sp_max_lv.setFixedWidth(82)
        fl.addWidget(self.sp_max_lv, 1, 2)

        self.btn_filter = QPushButton("🔍 筛选")
        self.btn_filter.setProperty("variant", "primary")
        self.btn_filter.clicked.connect(lambda: self._load_slot_items(1))
        fl.addWidget(self.btn_filter, 1, 3)
        fl.setColumnStretch(3, 1)

        lay.addWidget(filt_card)

        # ---- Info & Pager Row ----
        pager_row = QHBoxLayout()
        pager_row.setContentsMargins(2, 0, 2, 0)
        pager_row.setSpacing(6)

        self.lbl_count = QLabel("点击下方商品卡片即可试穿 / 脱下，悬停弹出 DNF 属性卡")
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

        # ---- Cash Shop Multi-Column Visual Card Grid ----
        self.grid_scroll = QScrollArea()
        self.grid_scroll.setWidgetResizable(True)
        self.grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_scroll.viewport().installEventFilter(self)
        self.grid_scroll.setFrameShape(QFrame.NoFrame)
        self.grid_scroll.setStyleSheet(
            "QScrollArea { background-color: #0B101A; border: 1px solid #23304A; border-radius: 8px; }"
        )

        self.grid_container = QWidget()
        self.grid_container.setStyleSheet("background-color: #0B101A;")
        self.grid_outer_lay = QVBoxLayout(self.grid_container)
        self.grid_outer_lay.setContentsMargins(10, 10, 10, 10)
        self.grid_outer_lay.setSpacing(0)

        self.card_grid = QGridLayout()
        self.card_grid.setSpacing(9)
        self.grid_outer_lay.addLayout(self.card_grid)
        self.grid_outer_lay.addStretch(1)

        self.grid_scroll.setWidget(self.grid_container)
        lay.addWidget(self.grid_scroll, 1)

        return pane

    def _wire_signals(self) -> None:
        self.state.selection_changed.connect(self._on_selection_changed)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._schedule_reflow()

    def eventFilter(self, watched, event):
        if hasattr(self, "grid_scroll") and watched is self.grid_scroll.viewport() and event.type() == QEvent.Resize:
            self._schedule_reflow()
        return super().eventFilter(watched, event)

    def _schedule_reflow(self):
        if not self._reflow_pending:
            self._reflow_pending = True
            QTimer.singleShot(0, self._reflow_cards)

    def _column_count(self):
        width = max(0, self.grid_scroll.viewport().width() - 20)
        return max(1, min(8, (width + 9) // 159))

    def _reflow_cards(self):
        self._reflow_pending = False
        desired = self._column_count()
        if desired != self._grid_cols:
            self._grid_cols = desired
            if self._cards:
                self._relayout_cards()

    # ==================== Public API ====================

    def refresh_assets(self) -> None:
        """Refresh active previews and reject requests for the previous client."""
        self._search_token += 1
        self._icon_token += 1
        self._char_render_token += 1
        self._pet_render_token += 1
        self._char_rendered_once = False
        if self._initialized:
            self._render_character_async()
            self._render_pet_async()
            self._load_slot_items(1)

    def ensure_initialized(self) -> None:
        """Lazy-initialize job render & Cash Shop grid when user first enters the tab."""
        if self._initialized:
            return
        self._initialized = True
        # Sync once more with selected char in case selection updated before first open
        wkey = self._resolve_char_wardrobe_key(self.state.selected_char)
        if wkey and wkey != self._current_job:
            self._current_job = wkey
            self._sync_job_ui_controls()
        self._update_char_sync_label()
        self._render_character_async()
        self._load_slot_items(1)

    def try_item(self, item_dict: Dict[str, Any], job_key: str = "") -> None:
        """Try on an item jumped from the Mail/Catalog tab, switching job & slot automatically."""
        if not item_dict:
            return
        self._initialized = True

        slot = self._resolve_item_slot(item_dict)
        if slot == "宠物":
            self._worn["宠物"] = dict(item_dict)
            if not self._char_rendered_once:
                self._render_character_async()
            self._render_pet_async()
        else:
            target_job = self._resolve_item_job_key(item_dict, job_key)
            if target_job and target_job != self._current_job:
                # Preserve pet across job switches; clear incompatible job-bound pieces
                pet = self._worn.get("宠物")
                self._worn.clear()
                if pet:
                    self._worn["宠物"] = pet
                self._current_job = target_job
                self._sync_job_ui_controls()
            self._worn[slot] = dict(item_dict)
            self._render_character_async()

        self._current_slot = slot
        self._refresh_slot_buttons()
        self._refresh_worn_list()
        self._load_slot_items(1)
        self.state.notify(f"时装商城已试穿【{slot}】：{item_dict.get('name', item_dict.get('item_id'))}")

    # ==================== Character Job Auto-Sync ====================

    def _resolve_char_wardrobe_key(self, char_dict: Optional[Dict[str, Any]]) -> str:
        if not char_dict or char_dict.get("job") is None:
            return ""
        jinfo = studio_service.get_job_filter_info(char_dict.get("job"))
        if not jinfo:
            return ""
        wkey = jinfo.get("wardrobe_key", "")
        return wkey if wkey in self._jobs_map else ""

    def _on_selection_changed(self, _acc: Optional[Dict[str, Any]], char_dict: Optional[Dict[str, Any]]) -> None:
        self._update_char_sync_label()
        wkey = self._resolve_char_wardrobe_key(char_dict)
        if not wkey:
            return
        if wkey != self._current_job:
            if self._initialized:
                self._select_job(wkey)
            else:
                self._current_job = wkey
                self._sync_job_ui_controls()

    def _sync_to_selected_char_now(self) -> None:
        ch = self.state.selected_char
        if not ch:
            self.state.notify("当前未选择角色，请先在顶部栏选择一个角色！", True)
            return
        wkey = self._resolve_char_wardrobe_key(ch)
        if not wkey:
            self.state.notify("未识别该角色的职业模型", True)
            return
        if wkey == self._current_job:
            jlabel = (self._jobs_map.get(wkey) or {}).get("label", wkey)
            self.state.notify(f"当前已是角色职业【{jlabel}】")
            return
        self._select_job(wkey)

    def _update_char_sync_label(self) -> None:
        ch = self.state.selected_char
        if not ch:
            self.lbl_char_sync.setText("未选角色（可手动切换职业）")
            return
        jinfo = studio_service.get_job_filter_info(ch.get("job"))
        cname = str(ch.get("charac_name") or "")
        jlabel = jinfo["label"] if jinfo else str(ch.get("job_name") or "")
        wkey = jinfo["wardrobe_key"] if jinfo else ""
        if wkey and wkey == self._current_job:
            self.lbl_char_sync.setText(f"已同步：{cname} · {jlabel}")
            self.lbl_char_sync.setStyleSheet("color: #4ADE80; font-size: 11.5px; font-weight: 600; background: transparent;")
        else:
            self.lbl_char_sync.setText(f"当前角色：{cname} ({jlabel})")
            self.lbl_char_sync.setStyleSheet("color: #93C5FD; font-size: 11.5px; background: transparent;")

    def _sync_job_ui_controls(self) -> None:
        self._syncing_job_combo = True
        try:
            idx = self.cb_job.findData(self._current_job)
            if idx >= 0:
                self.cb_job.setCurrentIndex(idx)
        finally:
            self._syncing_job_combo = False
        jlabel = (self._jobs_map.get(self._current_job) or {}).get("label", self._current_job)
        self.lbl_mirror_job.setText(jlabel)
        self._update_char_sync_label()

    def _on_job_combo_changed(self, _idx: int) -> None:
        if self._syncing_job_combo:
            return
        jk = str(self.cb_job.currentData() or "")
        if jk:
            self._select_job(jk)

    # ==================== Internal Helpers ====================

    def _set_btn_active(self, btn: QPushButton, active: bool) -> None:
        btn.setProperty("active", "true" if active else "false")
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _refresh_slot_buttons(self) -> None:
        for sn, btn in self._slot_btns.items():
            has_worn = sn in self._worn
            btn.setText(f"● {sn}" if has_worn else sn)
            self._set_btn_active(btn, sn == self._current_slot)

    def _resolve_item_slot(self, item_dict: Dict[str, Any]) -> str:
        cat = str(item_dict.get("category") or "")
        sub = str(item_dict.get("subcategory") or "")
        if cat == "宠物与装扮" and sub == "宠物":
            return "宠物"
        if cat == "武器":
            return "武器"
        if sub in WARDROBE_SLOTS:
            return sub
        return self._current_slot

    def _resolve_item_job_key(self, item_dict: Dict[str, Any], preferred_job: str = "") -> str:
        if preferred_job and preferred_job in self._jobs_map:
            return preferred_job
        pjson = item_dict.get("preview_json") or ""
        if pjson:
            try:
                meta = json.loads(pjson)
                jobs_map = meta.get("jobs") or {}
                cur_j = self._jobs_map.get(self._current_job)
                if cur_j:
                    for ak, jk in ANIM_KEY_TO_JOB.items():
                        if jk == self._current_job and ak in jobs_map:
                            return self._current_job
                for ak in jobs_map:
                    if ak in ANIM_KEY_TO_JOB:
                        return ANIM_KEY_TO_JOB[ak]
            except Exception:
                pass
        grp = str(item_dict.get("group_name") or "")
        if grp:
            for j in self._jobs:
                if j["group_name"] == grp:
                    return j["key"]
            cur = self._jobs_map.get(self._current_job)
            if cur and cur["weapon_group"] == grp:
                return self._current_job
            for j in self._jobs:
                if j["weapon_group"] == grp:
                    return j["key"]
        return self._current_job

    # ==================== Job, Slot & Stage Controls ====================

    def _select_job(self, job_key: str) -> None:
        if job_key not in self._jobs_map or job_key == self._current_job:
            return
        self._current_job = job_key
        pet = self._worn.get("宠物")
        self._worn.clear()
        if pet:
            self._worn["宠物"] = pet

        self._sync_job_ui_controls()
        self._refresh_slot_buttons()
        self._refresh_worn_list()
        if self._initialized:
            self._render_character_async()
            self._load_slot_items(1)

    def _select_slot(self, slot_name: str) -> None:
        if slot_name not in WARDROBE_SLOTS:
            return
        self._current_slot = slot_name
        self._refresh_slot_buttons()
        self._load_slot_items(1)

    def _set_stage_scale(self, scale: float) -> None:
        for sc, btn in self._scale_btns.items():
            self._set_btn_active(btn, sc == scale)
        self.char_stage.set_scale(scale)

    def _toggle_play(self) -> None:
        playing = self.char_stage.toggle_play()
        if self.pet_wrap.isVisible() and self.pet_stage._playing != playing:
            self.pet_stage.toggle_play()
        self.btn_play.setText("⏸ 暂停" if playing else "▶ 播放")

    def _clear_all_worn(self) -> None:
        if not self._worn:
            return
        self._worn.clear()
        self._pet_render_token += 1
        self.pet_wrap.setVisible(False)
        self.pet_stage.set_status("未携带宠物")
        self._refresh_slot_buttons()
        self._refresh_worn_list()
        self._update_cards_worn_styles()
        self._render_character_async()
        self.state.notify("已脱下试衣镜全部装扮、武器与宠物")

    # ==================== Equipped List ====================

    def _refresh_worn_list(self) -> None:
        self.lst_worn.clear()
        ordered_slots = [s for s in WARDROBE_SLOTS if s in self._worn]
        self.lbl_worn_title.setText(f"🧥 已穿戴搭配 ({len(ordered_slots)} 件)")
        for slot in ordered_slots:
            it = self._worn[slot]
            item_w = QListWidgetItem(f"{slot}: {it.get('name', it.get('item_id'))}  (#{it['item_id']})")
            item_w.setData(Qt.UserRole, slot)
            item_w.setForeground(rarity_qcolor(int(it.get("rarity") or 0)))
            item_w.setToolTip(format_dnf_tooltip_html(it))
            self.lst_worn.addItem(item_w)

    def _unequip_slot(self, slot: str) -> None:
        if slot not in self._worn:
            return
        removed = self._worn.pop(slot)
        self._refresh_slot_buttons()
        self._refresh_worn_list()
        self._update_cards_worn_styles()
        if slot == "宠物":
            self._pet_render_token += 1
            self.pet_wrap.setVisible(False)
            self.pet_stage.set_status("未携带宠物")
        else:
            self._render_character_async()
        self.state.notify(f"已脱下【{slot}】：{removed.get('name', removed.get('item_id'))}")

    def _on_worn_item_double_clicked(self, item: QListWidgetItem) -> None:
        slot = item.data(Qt.UserRole)
        if isinstance(slot, str):
            self._unequip_slot(slot)

    def _unequip_selected_list_item(self) -> None:
        item = self.lst_worn.currentItem()
        if not item:
            self.state.notify("请先在已穿戴列表中选中要脱下的部位", True)
            return
        slot = item.data(Qt.UserRole)
        if isinstance(slot, str):
            self._unequip_slot(slot)

    # ==================== Async Sprite Rendering ====================

    def _render_character_async(self) -> None:
        self._char_render_token += 1
        token = self._char_render_token
        self._char_rendered_once = True

        job_key = self._current_job
        item_ids = [int(it["item_id"]) for sl, it in self._worn.items() if sl != "宠物"]
        self.char_stage.set_status("正在合成角色动态贴图...")

        def _render() -> Dict[str, Any]:
            return studio_service.render_wardrobe(job_key, item_ids, include_body=True)

        def _done(payload: Dict[str, Any]) -> None:
            if token != self._char_render_token:
                return
            self.char_stage.load_payload(payload)

        def _err(err: str) -> None:
            if token != self._char_render_token:
                return
            self.char_stage.set_status(f"渲染失败\n{err[:60]}")
            self.state.notify(f"试衣镜渲染失败：{err}", True)

        run_for(self, _render, key="character_preview", on_done=_done, on_error=_err)

    def _render_pet_async(self) -> None:
        self._pet_render_token += 1
        pet = self._worn.get("宠物")
        if not pet:
            self.pet_wrap.setVisible(False)
            self.pet_stage.set_status("未携带宠物")
            return

        self.pet_wrap.setVisible(True)
        self.lbl_pet_name.setText(f"🐾 {pet.get('name', '随行宠物')}")
        self.pet_stage.set_status("正在加载宠物动画...")

        token = self._pet_render_token
        pet_id = int(pet["item_id"])

        def _render() -> Dict[str, Any]:
            return studio_service.render_item_preview(pet_id)

        def _done(payload: Dict[str, Any]) -> None:
            if token != self._pet_render_token:
                return
            self.pet_stage.load_payload(payload)

        def _err(err: str) -> None:
            if token != self._pet_render_token:
                return
            self.pet_stage.set_status(f"宠物渲染失败\n{err[:40]}")

        run_for(self, _render, key="pet_preview", on_done=_done, on_error=_err)

    # ==================== Right Cash Shop Query & Visual Card Grid ====================

    def _build_slot_query_kwargs(self, page: int) -> Dict[str, Any]:
        jinfo = self._jobs_map.get(self._current_job) or {"group_name": "", "weapon_group": ""}
        q = self.ed_search.text().strip()
        rarity = self.cb_rarity.currentData()
        min_lv = self.sp_min_lv.value() or None
        max_lv = self.sp_max_lv.value() or None

        kwargs: Dict[str, Any] = {
            "q": q,
            "rarity": rarity,
            "min_level": min_lv,
            "max_level": max_lv,
            "page": page,
            "page_size": PAGE_SIZE,
        }

        if self._current_slot == "宠物":
            kwargs["category"] = "宠物与装扮"
            kwargs["subcategory"] = "宠物"
        elif self._current_slot == "武器":
            kwargs["category"] = "武器"
            kwargs["group_name"] = jinfo["weapon_group"]
        else:
            kwargs["category"] = "时装装扮"
            kwargs["subcategory"] = self._current_slot
            kwargs["group_name"] = jinfo["group_name"]
        return kwargs

    def _load_slot_items(self, page: int = 1) -> None:
        self._grid_loading = True
        self.grid_container.setEnabled(False)
        self._page = max(1, page)
        self._icon_token += 1
        self._search_token += 1
        token = self._search_token
        kwargs = self._build_slot_query_kwargs(self._page)

        self.lbl_count.setText("正在加载商城货架...")

        def _query() -> Dict[str, Any]:
            return studio_service.search_items(**kwargs)

        def _done(res: Dict[str, Any]) -> None:
            if token != self._search_token:
                return
            self._render_items_grid(res)

        def _err(err: str) -> None:
            if token != self._search_token:
                return
            self.lbl_count.setText("加载失败")
            self.state.notify(f"加载装扮商城失败：{err}", True)

        run_for(self, _query, key="catalog", on_done=_done, on_error=_err)

    def _clear_card_grid(self) -> None:
        self._cards.clear()
        self._cards_by_id.clear()
        while self.card_grid.count():
            item = self.card_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _relayout_cards(self) -> None:
        while self.card_grid.count():
            self.card_grid.takeAt(0)
        cols = max(1, self._grid_cols)
        for idx, card in enumerate(self._cards):
            self.card_grid.addWidget(card, idx // cols, idx % cols)
        for c in range(max(8, self.card_grid.columnCount())):
            self.card_grid.setColumnStretch(c, 1 if c < cols else 0)
            self.card_grid.setColumnMinimumWidth(c, 0)

    def _render_items_grid(self, res: Dict[str, Any]) -> None:
        self._items = res.get("items", [])
        self._total = int(res.get("total", 0))
        self._total_pages = max(1, math.ceil(self._total / PAGE_SIZE))
        if self._page > self._total_pages:
            self._load_slot_items(self._total_pages)
            return

        jlabel = (self._jobs_map.get(self._current_job) or {}).get("label", self._current_job)
        scope = "全部宠物" if self._current_slot == "宠物" else f"{jlabel} · {self._current_slot}"
        self.lbl_count.setText(f"[{scope}] 共 {self._total:,} 件（点击卡片立即试穿/脱下，悬停查看 DNF 属性卡）")
        self.lbl_page.setText(f"{self._page} / {self._total_pages}")
        self.btn_prev.setEnabled(self._page > 1)
        self.btn_next.setEnabled(self._page < self._total_pages)

        self._grid_cols = self._column_count()
        self._grid_loading = False
        self.grid_container.setEnabled(True)

        worn_ids = {int(it["item_id"]) for it in self._worn.values()}
        missing_ids: List[int] = []

        self.grid_container.setUpdatesEnabled(False)
        self._clear_card_grid()

        if not self._items:
            empty_lbl = QLabel("当前筛选条件下暂无装扮或物品")
            empty_lbl.setAlignment(Qt.AlignCenter)
            empty_lbl.setStyleSheet("color: #64748B; padding: 48px; font-size: 13px;")
            self.card_grid.addWidget(empty_lbl, 0, 0, 1, self._grid_cols)
        else:
            cols = max(1, self._grid_cols)
            for idx, it in enumerate(self._items):
                iid = int(it["item_id"])
                is_worn = iid in worn_ids
                cached_pm = self._icons.get(iid)
                if cached_pm is None:
                    missing_ids.append(iid)

                card = _CashShopItemCard(it, is_worn=is_worn, pixmap=cached_pm)
                card.clicked.connect(self._on_card_clicked)
                self._cards.append(card)
                self._cards_by_id[iid] = card
                self.card_grid.addWidget(card, idx // cols, idx % cols)

            for c in range(max(8, self.card_grid.columnCount())):
                self.card_grid.setColumnStretch(c, 1 if c < cols else 0)
                self.card_grid.setColumnMinimumWidth(c, 0)

        self.grid_container.setUpdatesEnabled(True)
        self.grid_scroll.verticalScrollBar().setValue(0)

        self._icon_token += 1
        ic_token = self._icon_token
        if missing_ids:
            self._load_icons_async(missing_ids, ic_token)

    def _update_cards_worn_styles(self) -> None:
        worn_ids = {int(it["item_id"]) for it in self._worn.values()}
        for card in self._cards:
            card.set_worn(card.item_id in worn_ids)

    def _load_icons_async(self, item_ids: List[int], token: int) -> None:
        def apply(item_id, pixmap):
            card = self._cards_by_id.get(item_id)
            if card is not None:
                card.set_icon_pixmap(pixmap)
        self._icons.request_many(self, item_ids, apply, valid=lambda: token == self._icon_token)

    def _on_card_clicked(self, it: Dict[str, Any]) -> None:
        if self._grid_loading:
            return
        slot = self._current_slot
        iid = int(it["item_id"])

        cur_worn = self._worn.get(slot)
        if cur_worn and int(cur_worn["item_id"]) == iid:
            self._unequip_slot(slot)
            return

        self._worn[slot] = dict(it)
        self._refresh_slot_buttons()
        self._refresh_worn_list()
        self._update_cards_worn_styles()

        if slot == "宠物":
            self._render_pet_async()
        else:
            self._render_character_async()

    def _prev_page(self) -> None:
        if self._page > 1:
            self._load_slot_items(self._page - 1)

    def _next_page(self) -> None:
        if self._page < self._total_pages:
            self._load_slot_items(self._page + 1)

    # ==================== Batch Mail Outfit ====================

    def _send_outfit_to_mail(self) -> None:
        ch = self.state.selected_char
        if not ch:
            self.state.notify("请先在「基础数据」或顶部栏选择一个目标角色！", True)
            return
        if not self._worn:
            self.state.notify("当前未穿戴任何时装、武器或宠物，请先点击右侧商城卡片试穿！", True)
            return

        ordered_slots = [s for s in WARDROBE_SLOTS if s in self._worn]
        items = [
            {
                "item_id": int(self._worn[s]["item_id"]),
                "name": str(self._worn[s].get("name") or f"物品#{self._worn[s]['item_id']}"),
                "count": 1,
                "grade": "superior_100",
            }
            for s in ordered_slots
        ]

        self.btn_send_outfit.setEnabled(False)

        def _send() -> str:
            return studio_service.send_batch_mail(
                charac_no=int(ch["charac_no"]),
                charac_name=str(ch["charac_name"]),
                items=items,
                grade="superior_100",
                letter_text="DNF 装扮商城搭配一键发放",
            )

        def _done(msg: str) -> None:
            self.btn_send_outfit.setEnabled(True)
            self.state.notify(msg)

        def _err(err: str) -> None:
            self.btn_send_outfit.setEnabled(True)
            self.state.notify(f"装扮搭配发送失败：{err}", True)

        run_for(self, _send, on_done=_done, on_error=_err)
