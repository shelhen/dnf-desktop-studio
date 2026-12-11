"""
Tab 6: Visual PVF Workshop (Structured Equipment Designer, Structured Skill & NUT Editor,
Staged Publish Queue) + Server/VMware Ops, Snapshots & Client Config Editor.
"""

from __future__ import annotations

import re
import math
from html import escape
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from core import db_local, pvf_schema_editor, pvf_writer, workshop_service
from ui.components.async_requests import RequestScope, run_for
from ui.components.tables import fit_page_content
from ui.components.dialogs import add_dialog_heading, style_dialog
from ui.components.tables import readonly_item as _ro_item, configure_table as _setup_table
from core.studio_service import studio_service
from ui.theme import RARITY_HEX, rarity_qcolor
from ui.widgets import AppState, confirm_danger, format_dnf_tooltip_html

from ui.components.workshop_catalog import (
    RARITY_LABELS, PATCH_TYPE_LABELS, SKILL_AREA_OPTIONS, SKILL_OP_OPTIONS, EXTRA_EFFECT_TEMPLATES,
)


def _all_effect_templates() -> Dict[str, Dict[str, str]]:
    merged: Dict[str, Dict[str, str]] = {}
    for k, v in workshop_service.EQUIPMENT_EFFECT_TEMPLATES.items():
        merged[k] = {
            "label": str(v.get("label", k)),
            "desc": str(v.get("desc", "自动注入到 .equ 触发脚本区块")),
            "snippet": str(v.get("snippet", "")),
        }
    for k, v in EXTRA_EFFECT_TEMPLATES.items():
        if k not in merged:
            merged[k] = dict(v)
    return merged


def _norm_job_key(job_tag: str) -> str:
    return str(job_tag or "").strip().strip("[]").replace(" ", "").lower()


def _fmt_job_tag(job_key: str) -> str:
    s = str(job_key or "").strip()
    if not s:
        return "[swordman]"
    if not s.startswith("["):
        s = f"[{s}]"
    return s


def _mono_font(size: int = 10) -> QFont:
    f = QFont("Consolas", size)
    f.setStyleHint(QFont.Monospace)
    return f




def _ed_item(text: str, align: Qt.AlignmentFlag = Qt.AlignLeft | Qt.AlignVCenter) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setTextAlignment(align)
    it.setFlags(it.flags() | Qt.ItemIsEditable)
    return it




def _lookup_skill_names_db(pairs: List[Tuple[str, int]]) -> Dict[Tuple[str, int], str]:
    """Resolve (normalized_job_key, skill_id) -> Chinese skill name from local SQLite skills table."""
    if not pairs:
        return {}
    out: Dict[Tuple[str, int], str] = {}
    try:
        workshop_service.ensure_skills_table()
        with db_local.get_conn() as conn:
            for jraw, sid in set(pairs):
                jk = _norm_job_key(jraw)
                row = conn.execute(
                    "SELECT name FROM skills WHERE job_key = ? AND skill_id = ? LIMIT 1",
                    (jk, int(sid)),
                ).fetchone()
                if not row:
                    row = conn.execute(
                        "SELECT name FROM skills WHERE skill_id = ? LIMIT 1",
                        (int(sid),),
                    ).fetchone()
                if row and row["name"]:
                    out[(jk, int(sid))] = str(row["name"])
    except Exception:
        pass
    return out


class WorkshopOpsTab(QWidget):
    """Combined Visual PVF Workshop + Publish Queue + Ops & Client Config Studio tab."""

    def __init__(
        self,
        state: AppState,
        on_refresh_status: Callable[[], None],
        on_reindex_pvf: Callable[[], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._request_scope = RequestScope(self)
        self.state = state
        self.on_refresh_status = on_refresh_status
        self.on_reindex_pvf = on_reindex_pvf

        # Equipment Designer state
        self._eq_template_path: str = ""
        self._eq_orig_id: int = 0
        self._eq_suggested_id: int = 90000001
        self._eq_base_text: str = ""
        self._eq_effect_checks: Dict[str, QCheckBox] = {}
        self._eq_effect_defs: Dict[str, Dict[str, str]] = _all_effect_templates()
        self._eq_sk_search_results: List[Dict[str, Any]] = []
        self._skill_name_cache: Dict[Tuple[str, int], str] = {}
        self._eq_raw_user_edited: bool = False

        # Skill / NUT Workshop state
        self._skills_loaded: bool = False
        self._skills_rows: List[Dict[str, Any]] = []
        self._cur_skill_path: str = ""
        self._cur_skill_name: str = ""
        self._skill_base_text: str = ""
        self._skill_parsed: Dict[str, Any] = {}
        self._skill_orig_static: List[float] = []
        self._nut_rows: List[Dict[str, Any]] = []
        self._cur_nut_path: str = ""

        # Staged & Publish state
        self._staged_rows: List[Dict[str, Any]] = []
        self._publishing: bool = False
        self._publish_timer = QTimer(self)
        self._publish_timer.setInterval(300)
        self._publish_timer.timeout.connect(self._poll_publish_state)

        # Ops & Client config state
        self._port_cards: Dict[str, QLabel] = {}
        self._client_configs: Dict[str, str] = {}
        self._client_config_drafts: Dict[str, str] = {}
        self._active_client_cfg = ""
        self._server_status_pending = False

        self._build_ui()
        fit_page_content(self)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self.sub_tabs = QTabWidget()
        self.sub_tabs.setObjectName("SubTabs")
        self.sub_tabs.addTab(self._build_equipment_tab(), "⚒️ 可视化装备设计器")
        self.sub_tabs.addTab(self._build_skill_nut_tab(), "⚔️ 可视化技能工坊")
        self.sub_tabs.addTab(self._build_publish_tab(), "🚀 待发布队列与打包同步")
        self.sub_tabs.addTab(self._build_ops_tab(), "🖥️ 运维、快照与客户端配置")
        self.sub_tabs.currentChanged.connect(self._on_subtab_changed)

        root.addWidget(self.sub_tabs, 1)

    def _on_subtab_changed(self, idx: int) -> None:
        if idx == 1 and not self._skills_loaded:
            self._search_skills()
        elif idx == 2:
            self.refresh_staged_queue()
        elif idx == 3:
            self._refresh_server_status()
            self._refresh_backups()
            self._load_client_configs()

    # ==================== Sub-tab 1: Visual Equipment Designer ====================

    def _build_equipment_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 8, 6, 6)
        lay.setSpacing(8)

        # 1. Top Template Picker Bar
        top = QFrame()
        top.setProperty("class", "Card")
        tl = QVBoxLayout(top)
        tl.setContentsMargins(10, 8, 10, 8)
        tl.setSpacing(6)

        srow = QHBoxLayout()
        srow.setSpacing(8)
        self.ed_eq_search = QLineEdit()
        self.ed_eq_search.setPlaceholderText("输入装备名称或 ID 搜索底模（如 荒古 / 别云剑 / 魔战 / 精炼 / 10000...）")
        self.ed_eq_search.returnPressed.connect(self._search_template_equipment)
        srow.addWidget(self.ed_eq_search, 1)

        self.btn_eq_search = QPushButton("🔍 搜索底模")
        self.btn_eq_search.setProperty("variant", "primary")
        self.btn_eq_search.clicked.connect(self._search_template_equipment)
        srow.addWidget(self.btn_eq_search)

        self.lbl_eq_template = QLabel("当前底模：尚未载入（请搜索并点击下方结果，或在物品图鉴页点击「发送到装备工坊」）")
        self.lbl_eq_template.setStyleSheet("color: #93C5FD; font-size: 12px; font-weight: 600;")
        tl.addLayout(srow)
        tl.addWidget(self.lbl_eq_template)

        self.list_eq_results = QComboBox()
        self.list_eq_results.addItem("搜索底模后，在此选择装备", 0)
        self.list_eq_results.setMaxVisibleItems(12)
        self.list_eq_results.activated.connect(self._on_template_result_clicked)
        tl.addWidget(self.list_eq_results)
        lay.addWidget(top)

        # 2. Structured 5-Card Visual Tabs (No raw code required!)
        self.eq_editor_tabs = QTabWidget()
        self.eq_editor_tabs.setObjectName("SubTabs")
        self.eq_editor_tabs.addTab(self._build_eq_cards_1_to_3(), "📋 ①基础信息 · ②攻击四维 · ③速度暴击属强")
        self.eq_editor_tabs.addTab(self._build_eq_card_4_skills(), "⚡ ④技能等级 +N 与技能强化词条")
        self.eq_editor_tabs.addTab(self._build_eq_card_5_effects(), "✨ ⑤常用特效积木")
        self.eq_editor_tabs.addTab(self._build_eq_raw_source_tab(), "📄 查看生成源码(可选)")
        self.eq_editor_tabs.currentChanged.connect(self._on_eq_inner_tab_changed)
        lay.addWidget(self.eq_editor_tabs, 1)

        # 3. Prominent Bottom Action Bar
        act_bar = QFrame()
        act_bar.setProperty("class", "Card")
        al = QHBoxLayout(act_bar)
        al.setContentsMargins(12, 8, 12, 8)
        al.setSpacing(10)

        self.lbl_eq_bottom_hint = QLabel("💡 直接在上方卡片填写数值即可，无需看懂 PVF 代码；保存后会自动加入待发布队列")
        self.lbl_eq_bottom_hint.setStyleSheet("color: #94A3B8; font-size: 12px;")
        al.addWidget(self.lbl_eq_bottom_hint, 1)

        self.btn_eq_preview = QPushButton("👁️ 预览生成结果")
        self.btn_eq_preview.setMinimumHeight(34)
        self.btn_eq_preview.clicked.connect(self._on_preview_eq_result)
        al.addWidget(self.btn_eq_preview)

        self.btn_eq_stage_form = QPushButton("💾 保存并加入待发布队列")
        self.btn_eq_stage_form.setProperty("variant", "primary")
        self.btn_eq_stage_form.setMinimumHeight(34)
        self.btn_eq_stage_form.clicked.connect(self._on_stage_eq_from_form)
        al.addWidget(self.btn_eq_stage_form)

        lay.addWidget(act_bar)
        return page

    def _mk_int_spin(self, lo: int = -99999, hi: int = 999999, suffix: str = "") -> QSpinBox:
        sp = QSpinBox()
        sp.setRange(lo, hi)
        if suffix:
            sp.setSuffix(suffix)
        return sp

    def _mk_dbl_spin(
        self,
        lo: float = -100.0,
        hi: float = 500.0,
        decimals: int = 1,
        step: float = 1.0,
        suffix: str = "%",
    ) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setDecimals(decimals)
        sp.setSingleStep(step)
        if suffix:
            sp.setSuffix(suffix)
        return sp

    def _build_eq_cards_1_to_3(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        wrap = QWidget()
        vl = QVBoxLayout(wrap)
        vl.setContentsMargins(6, 8, 8, 8)
        vl.setSpacing(10)

        # ---- Card 1: Basic Info & Save Mode ----
        grp1 = QGroupBox("卡片 1 — 基本信息与保存模式")
        g1 = QGridLayout(grp1)
        g1.setSpacing(8)

        self.cb_eq_mode = QComboBox()
        self.cb_eq_mode.addItem("克隆为新装备 (分配新 ID，不破坏原装备)", "new")
        self.cb_eq_mode.addItem("覆盖原装备 (直接修改当前底模装备)", "edit")
        self.cb_eq_mode.currentIndexChanged.connect(self._on_eq_mode_changed)

        self.sp_eq_target_id = self._mk_int_spin(1, 999999999)
        self.sp_eq_target_id.setValue(90000001)

        self.ed_eq_name = QLineEdit()
        self.ed_eq_name.setPlaceholderText("例如：极·荒古遗尘巨剑")

        self.cb_eq_rarity = QComboBox()
        for rv, rlbl in RARITY_LABELS:
            self.cb_eq_rarity.addItem(rlbl, rv)
        self.cb_eq_rarity.setCurrentIndex(4)

        self.sp_eq_min_lv = self._mk_int_spin(0, 120, " 级")
        self.sp_eq_min_lv.setValue(85)

        self.sp_eq_durability = self._mk_int_spin(0, 999)
        self.sp_eq_durability.setValue(35)

        self.ed_basic_explain = QPlainTextEdit()
        self.ed_basic_explain.setMaximumHeight(58)
        self.ed_basic_explain.setPlaceholderText("基础属性说明（显示在游戏内装备悬浮框上方）")

        self.ed_detail_explain = QPlainTextEdit()
        self.ed_detail_explain.setMaximumHeight(64)
        self.ed_detail_explain.setPlaceholderText("详细说明/背景文案（显示在装备悬浮框下方）")

        g1.addWidget(QLabel("保存模式:"), 0, 0)
        g1.addWidget(self.cb_eq_mode, 0, 1, 1, 3)
        g1.addWidget(QLabel("目标 ID:"), 0, 4)
        g1.addWidget(self.sp_eq_target_id, 0, 5)

        g1.addWidget(QLabel("装备名称:"), 1, 0)
        g1.addWidget(self.ed_eq_name, 1, 1, 1, 3)
        g1.addWidget(QLabel("装备品级:"), 1, 4)
        g1.addWidget(self.cb_eq_rarity, 1, 5)

        g1.addWidget(QLabel("穿戴等级:"), 2, 0)
        g1.addWidget(self.sp_eq_min_lv, 2, 1)
        g1.addWidget(QLabel("耐久度:"), 2, 2)
        g1.addWidget(self.sp_eq_durability, 2, 3)

        g1.addWidget(QLabel("基础说明:"), 3, 0, Qt.AlignTop)
        g1.addWidget(self.ed_basic_explain, 3, 1, 1, 5)
        g1.addWidget(QLabel("详细说明:"), 4, 0, Qt.AlignTop)
        g1.addWidget(self.ed_detail_explain, 4, 1, 1, 5)

        vl.addWidget(grp1)

        # ---- Row for Card 2 & Card 3 side-by-side on wide windows ----
        mid_row = QHBoxLayout()
        mid_row.setSpacing(10)

        # ---- Card 2: Attack, Defense & 4 Core Stats ----
        grp2 = QGroupBox("卡片 2 — 面板攻击与防御四维")
        g2 = QGridLayout(grp2)
        g2.setSpacing(7)

        self.sp_phys_atk = self._mk_int_spin(0, 999999)
        self.sp_mag_atk = self._mk_int_spin(0, 999999)
        self.sp_ind_atk = self._mk_int_spin(0, 999999)
        self.sp_phys_def = self._mk_int_spin(0, 999999)
        self.sp_mag_def = self._mk_int_spin(0, 999999)

        self.sp_str = self._mk_int_spin(-9999, 999999)
        self.sp_int = self._mk_int_spin(-9999, 999999)
        self.sp_vit = self._mk_int_spin(-9999, 999999)
        self.sp_spi = self._mk_int_spin(-9999, 999999)

        self.sp_hp_max = self._mk_int_spin(-99999, 9999999)
        self.sp_mp_max = self._mk_int_spin(-99999, 9999999)

        g2.addWidget(QLabel("物理攻击力:"), 0, 0)
        g2.addWidget(self.sp_phys_atk, 0, 1)
        g2.addWidget(QLabel("魔法攻击力:"), 0, 2)
        g2.addWidget(self.sp_mag_atk, 0, 3)

        g2.addWidget(QLabel("独立攻击力:"), 1, 0)
        g2.addWidget(self.sp_ind_atk, 1, 1)
        g2.addWidget(QLabel("物理防御力:"), 1, 2)
        g2.addWidget(self.sp_phys_def, 1, 3)

        g2.addWidget(QLabel("魔法防御力:"), 2, 0)
        g2.addWidget(self.sp_mag_def, 2, 1)
        g2.addWidget(QLabel("力量:"), 2, 2)
        g2.addWidget(self.sp_str, 2, 3)

        g2.addWidget(QLabel("智力:"), 3, 0)
        g2.addWidget(self.sp_int, 3, 1)
        g2.addWidget(QLabel("体力:"), 3, 2)
        g2.addWidget(self.sp_vit, 3, 3)

        g2.addWidget(QLabel("精神:"), 4, 0)
        g2.addWidget(self.sp_spi, 4, 1)
        g2.addWidget(QLabel("HP 上限:"), 4, 2)
        g2.addWidget(self.sp_hp_max, 4, 3)

        g2.addWidget(QLabel("MP 上限:"), 5, 0)
        g2.addWidget(self.sp_mp_max, 5, 1)
        mid_row.addWidget(grp2, 1)

        # ---- Card 3: Speed, Crit & Elemental Stats ----
        grp3 = QGroupBox("卡片 3 — 速度、暴击与属性强化")
        g3 = QGridLayout(grp3)
        g3.setSpacing(7)

        self.sp_atk_spd_pct = self._mk_dbl_spin(-50.0, 500.0, decimals=1, step=0.5, suffix="%")
        self.sp_cast_spd_pct = self._mk_dbl_spin(-50.0, 500.0, decimals=1, step=0.5, suffix="%")
        self.sp_move_spd_pct = self._mk_dbl_spin(-50.0, 500.0, decimals=1, step=0.5, suffix="%")
        self.sp_phys_crit = self._mk_dbl_spin(-100.0, 500.0, decimals=1, step=1.0, suffix="%")
        self.sp_mag_crit = self._mk_dbl_spin(-100.0, 500.0, decimals=1, step=1.0, suffix="%")

        self.cb_eq_elem_prop = QComboBox()
        for val, lbl in pvf_schema_editor.ELEM_PROP_OPTIONS:
            self.cb_eq_elem_prop.addItem(lbl, val)

        self.sp_all_elem = self._mk_int_spin(-999, 9999)
        self.sp_fire_elem = self._mk_int_spin(-999, 9999)
        self.sp_water_elem = self._mk_int_spin(-999, 9999)
        self.sp_light_elem = self._mk_int_spin(-999, 9999)
        self.sp_dark_elem = self._mk_int_spin(-999, 9999)

        g3.addWidget(QLabel("攻击速度:"), 0, 0)
        g3.addWidget(self.sp_atk_spd_pct, 0, 1)
        g3.addWidget(QLabel("施放速度:"), 0, 2)
        g3.addWidget(self.sp_cast_spd_pct, 0, 3)

        g3.addWidget(QLabel("移动速度:"), 1, 0)
        g3.addWidget(self.sp_move_spd_pct, 1, 1)
        g3.addWidget(QLabel("物理暴击:"), 1, 2)
        g3.addWidget(self.sp_phys_crit, 1, 3)

        g3.addWidget(QLabel("魔法暴击:"), 2, 0)
        g3.addWidget(self.sp_mag_crit, 2, 1)
        g3.addWidget(QLabel("附加属性攻击:"), 2, 2)
        g3.addWidget(self.cb_eq_elem_prop, 2, 3)

        g3.addWidget(QLabel("所有属性强化:"), 3, 0)
        g3.addWidget(self.sp_all_elem, 3, 1)
        g3.addWidget(QLabel("火属性强化:"), 3, 2)
        g3.addWidget(self.sp_fire_elem, 3, 3)

        g3.addWidget(QLabel("冰属性强化:"), 4, 0)
        g3.addWidget(self.sp_water_elem, 4, 1)
        g3.addWidget(QLabel("光属性强化:"), 4, 2)
        g3.addWidget(self.sp_light_elem, 4, 3)

        g3.addWidget(QLabel("暗属性强化:"), 5, 0)
        g3.addWidget(self.sp_dark_elem, 5, 1)
        mid_row.addWidget(grp3, 1)

        vl.addLayout(mid_row)
        vl.addStretch(1)

        scroll.setWidget(wrap)
        return scroll

    def _build_eq_card_4_skills(self) -> QWidget:
        page = QWidget()
        vl = QVBoxLayout(page)
        vl.setContentsMargins(6, 8, 6, 6)
        vl.setSpacing(8)

        # Shared Chinese Skill Name Search Picker (No need to memorize skill IDs!)
        picker_box = QGroupBox("🔍 中文技能名搜索添加器（输入中文名即可添加技能等级或强化，无需背技能 ID）")
        pl = QVBoxLayout(picker_box)
        pl.setSpacing(6)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self.cb_eq_sk_job = QComboBox()
        self.cb_eq_sk_job.addItem("全部职业", "")
        for jkey, jname, _ in workshop_service.SKILL_JOB_LSTS:
            self.cb_eq_sk_job.addItem(jname, jkey)
        self.cb_eq_sk_job.setMinimumWidth(135)

        self.ed_eq_sk_search = QLineEdit()
        self.ed_eq_sk_search.setPlaceholderText("输入中文技能名（如 拔刀斩 / 暴走 / 幻影剑舞 / 破极兵刃），回车搜索...")
        self.ed_eq_sk_search.returnPressed.connect(self._search_eq_picker_skills)

        self.btn_eq_sk_search = QPushButton("🔍 搜索技能")
        self.btn_eq_sk_search.setProperty("variant", "primary")
        self.btn_eq_sk_search.clicked.connect(self._search_eq_picker_skills)

        row1.addWidget(self.cb_eq_sk_job)
        row1.addWidget(self.ed_eq_sk_search, 1)
        row1.addWidget(self.btn_eq_sk_search)
        pl.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QLabel("选中技能:"))
        self.cb_eq_sk_pick = QComboBox()
        self.cb_eq_sk_pick.setMinimumWidth(260)
        self.cb_eq_sk_pick.addItem("（请先在上方搜索中文技能名）", None)
        row2.addWidget(self.cb_eq_sk_pick, 1)

        self.sp_eq_sk_lv = QSpinBox()
        self.sp_eq_sk_lv.setRange(-10, 30)
        self.sp_eq_sk_lv.setValue(2)
        self.sp_eq_sk_lv.setPrefix("等级 +")
        row2.addWidget(self.sp_eq_sk_lv)

        btn_add_lv = QPushButton("➕ 添加到技能等级表")
        btn_add_lv.setProperty("variant", "success")
        btn_add_lv.clicked.connect(self._on_add_eq_skill_levelup)
        row2.addWidget(btn_add_lv)

        btn_add_sd = QPushButton("⚡ 添加到技能强化表")
        btn_add_sd.setProperty("variant", "accent")
        btn_add_sd.clicked.connect(self._on_add_eq_skill_data_from_picker)
        row2.addWidget(btn_add_sd)
        pl.addLayout(row2)

        vl.addWidget(picker_box)

        # Splitter for [skill levelup] table & [skill data up] table
        sp = QTabWidget()
        sp.setObjectName("SubTabs")

        # Table 4A: [skill levelup]
        grp_lv = QGroupBox("技能等级加成表 ([skill levelup] — 双击可直接改技能 ID 或 +等级)")
        glv = QVBoxLayout(grp_lv)
        glv.setSpacing(6)

        lv_bar = QHBoxLayout()
        lbl_lv_tip = QLabel("提示：修改表格内数值实时生效，支持双击编辑「职业标签」「技能ID」「等级加成」")
        lbl_lv_tip.setStyleSheet("color: #94A3B8; font-size: 12px;")
        lv_bar.addWidget(lbl_lv_tip, 1)
        btn_lv_manual = QPushButton("+ 手动新增一行")
        btn_lv_manual.clicked.connect(lambda: self._append_eq_skill_lv_row("[swordman]", 1, 1, ""))
        btn_lv_del = QPushButton("🗑️ 删除选中行")
        btn_lv_del.setProperty("variant", "danger")
        btn_lv_del.clicked.connect(self._on_delete_eq_skill_lv_row)
        lv_bar.addWidget(btn_lv_manual)
        lv_bar.addWidget(btn_lv_del)
        glv.addLayout(lv_bar)

        self.tbl_eq_skill_lv = QTableWidget()
        _setup_table(self.tbl_eq_skill_lv, ["职业标签", "技能ID", "技能中文名(参考)", "等级加成 (+N)"], editable=True)
        self.tbl_eq_skill_lv.setColumnWidth(0, 145)
        self.tbl_eq_skill_lv.setColumnWidth(1, 90)
        self.tbl_eq_skill_lv.setColumnWidth(2, 240)
        glv.addWidget(self.tbl_eq_skill_lv, 1)
        sp.addTab(grp_lv, "技能等级加成")

        # Table 4B: [skill data up]
        grp_sd = QGroupBox("技能冷却 / 伤害 / 范围强化词条表 ([skill data up] — 直接双击「数值」列修改，如 30 改为 80)")
        gsd = QVBoxLayout(grp_sd)
        gsd.setSpacing(6)

        sd_bar = QHBoxLayout()
        lbl_sd_tip = QLabel("说明：异界/特化装备的技能冷却、攻击力、范围强化均在此列出，改完数值直接保存即可")
        lbl_sd_tip.setStyleSheet("color: #94A3B8; font-size: 12px;")
        sd_bar.addWidget(lbl_sd_tip, 1)
        btn_sd_manual = QPushButton("+ 手动新增强化行")
        btn_sd_manual.clicked.connect(
            lambda: self._append_eq_skill_data_row(
                {"job": "[swordman]", "skill_id": 1, "area": "[dungeon]", "data_type": "[level]", "index": 0, "op": "%", "value": 30.0}
            )
        )
        btn_sd_del = QPushButton("🗑️ 删除选中行")
        btn_sd_del.setProperty("variant", "danger")
        btn_sd_del.clicked.connect(self._on_delete_eq_skill_data_row)
        sd_bar.addWidget(btn_sd_manual)
        sd_bar.addWidget(btn_sd_del)
        gsd.addLayout(sd_bar)

        self.tbl_eq_skill_data = QTableWidget()
        _setup_table(
            self.tbl_eq_skill_data,
            ["职业标签", "技能ID", "技能名称", "生效区域", "强化类型", "参数索引", "运算", "强化数值"],
            editable=True,
        )
        self.tbl_eq_skill_data.setColumnWidth(0, 120)
        self.tbl_eq_skill_data.setColumnWidth(1, 70)
        self.tbl_eq_skill_data.setColumnWidth(2, 150)
        self.tbl_eq_skill_data.setColumnWidth(3, 125)
        self.tbl_eq_skill_data.setColumnWidth(4, 155)
        self.tbl_eq_skill_data.setColumnWidth(5, 70)
        self.tbl_eq_skill_data.setColumnWidth(6, 95)
        gsd.addWidget(self.tbl_eq_skill_data, 1)
        sp.addTab(grp_sd, "技能强化词条")

        vl.addWidget(sp, 1)
        return page

    def _build_eq_card_5_effects(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        wrap = QWidget()
        vl = QVBoxLayout(wrap)
        vl.setContentsMargins(6, 8, 8, 8)
        vl.setSpacing(10)

        grp = QGroupBox("卡片 5 — 常用特效积木（勾选即自动注入白字 / 黄字 / 暴伤 / 破防 / 三速等特效脚本）")
        gl = QGridLayout(grp)
        gl.setSpacing(10)

        for idx, (ekey, info) in enumerate(self._eq_effect_defs.items()):
            card = QFrame()
            card.setProperty("class", "Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(3)

            cb = QCheckBox(info["label"])
            cb.setStyleSheet("font-weight: 700; color: #E2E8F0;")
            self._eq_effect_checks[ekey] = cb
            cl.addWidget(cb)

            desc = QLabel(info.get("desc", ""))
            desc.setStyleSheet("color: #94A3B8; font-size: 11.5px;")
            desc.setWordWrap(True)
            cl.addWidget(desc)

            gl.addWidget(card, idx // 2, idx % 2)

        vl.addWidget(grp)

        tip = QLabel(
            "💡 勾选任意特效积木后，点击底部「💾 保存并加入待发布队列」会自动写入标准 86nut 兼容触发脚本，\n"
            "无需手写 [if] / [then] 语法；若底模已包含相同片段则自动去重。"
        )
        tip.setStyleSheet("color: #93C5FD; font-size: 12px; padding: 6px;")
        vl.addWidget(tip)
        vl.addStretch(1)

        scroll.setWidget(wrap)
        return scroll

    def _build_eq_raw_source_tab(self) -> QWidget:
        page = QWidget()
        vl = QVBoxLayout(page)
        vl.setContentsMargins(6, 8, 6, 6)
        vl.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        lbl = QLabel("高级可选区：此处自动展示由可视化卡片编译生成的 .equ 源码，普通用户无需修改。")
        lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
        bar.addWidget(lbl, 1)

        btn_regen = QPushButton("🔄 从可视化卡片重新生成")
        btn_regen.clicked.connect(self._sync_eq_source_from_cards)
        bar.addWidget(btn_regen)

        self.btn_eq_stage_raw = QPushButton("💾 按此处手改源码入队")
        self.btn_eq_stage_raw.setProperty("variant", "success")
        self.btn_eq_stage_raw.clicked.connect(self._on_stage_eq_from_raw)
        bar.addWidget(self.btn_eq_stage_raw)
        vl.addLayout(bar)

        self.ed_eq_raw = QPlainTextEdit()
        self.ed_eq_raw.setFont(_mono_font(10))
        self.ed_eq_raw.setPlaceholderText("请先在顶部搜索并载入一件底模装备，此处将自动展示生成的 #PVF_File .equ 源码...")
        self.ed_eq_raw.textChanged.connect(self._on_eq_raw_text_changed)
        vl.addWidget(self.ed_eq_raw, 1)
        return page

    def _on_eq_raw_text_changed(self) -> None:
        if self.ed_eq_raw.hasFocus():
            self._eq_raw_user_edited = True

    def _on_eq_inner_tab_changed(self, idx: int) -> None:
        # Auto-compile when user switches to optional raw source tab (unless manually edited)
        if idx == 3 and self._eq_base_text and not self._eq_raw_user_edited:
            self._sync_eq_source_from_cards(silent=True)

    # ---- Equipment Template Search & Load ----

    def _search_template_equipment(self) -> None:
        q = self.ed_eq_search.text().strip()
        self.btn_eq_search.setEnabled(False)

        def _go() -> Dict[str, Any]:
            return studio_service.search_items(kind="equipment", q=q, page_size=30)

        def _done(res: Dict[str, Any]) -> None:
            self.btn_eq_search.setEnabled(True)
            items = res.get("items") or []
            self.list_eq_results.clear()
            for it in items:
                iid = int(it["item_id"])
                name = str(it.get("name", ""))
                cat = str(it.get("subcategory") or it.get("category") or "")
                lv = int(it.get("min_level") or 0)
                rar = int(it.get("rarity") or 0)
                self.list_eq_results.addItem(f"[{iid}] {name}  ·  Lv.{lv}  ·  {cat}", iid)
                row = self.list_eq_results.count() - 1
                self.list_eq_results.setItemData(row, rarity_qcolor(rar), Qt.ForegroundRole)
                self.list_eq_results.setItemData(row, format_dnf_tooltip_html(it), Qt.ToolTipRole)
            if not items:
                self.list_eq_results.addItem("未找到匹配底模，请调整名称或 ID", 0)
            else:
                self.list_eq_results.setCurrentIndex(-1)
                self.list_eq_results.setPlaceholderText(f"找到 {len(items)} 件底模，点击选择并载入")
            self.state.notify(f"找到 {len(items)} 件底模装备（共匹配 {res.get('total', len(items))} 件，鼠标悬停可看属性）")

        def _err(err: str) -> None:
            self.btn_eq_search.setEnabled(True)
            self.state.notify(f"搜索底模装备失败：{err}", True)

        run_for(self, _go, key='equipment_search', on_done=_done, on_error=_err)

    def _on_template_result_clicked(self, index: int) -> None:
        iid = int(self.list_eq_results.itemData(index) or 0)
        if iid > 0:
            self.load_equipment_for_design(iid)

    def load_equipment_for_design(self, item_id: int) -> None:
        """Public method: switch to Visual Equipment Designer and load item_id."""
        self.sub_tabs.setCurrentIndex(0)
        self.eq_editor_tabs.setCurrentIndex(0)
        self.lbl_eq_template.setText(f"正在解析底模装备 #{item_id} ...")
        self._eq_template_path = ""
        self._eq_base_text = ""

        def _go() -> Dict[str, Any]:
            data = workshop_service.load_equipment_for_editor(int(item_id))
            raw_text = str(data.get("raw_text") or "")
            structured = pvf_schema_editor.parse_structured_equipment(raw_text)
            pairs: List[Tuple[str, int]] = []
            for s in structured.get("skill_levelups") or []:
                pairs.append((str(s.get("job", "")), int(s.get("skill_id", 0))))
            for u in structured.get("skill_data_ups") or []:
                pairs.append((str(u.get("job", "")), int(u.get("skill_id", 0))))
            sk_names = _lookup_skill_names_db(pairs)
            data["structured"] = structured
            data["skill_names"] = sk_names
            return data

        def _done(data: Dict[str, Any]) -> None:
            self._populate_equipment_editor(data)
            st = data.get("structured") or {}
            self.state.notify(f"已载入底模装备 #{item_id}（{st.get('name') or data['fields'].get('name', '')}）")

        def _err(err: str) -> None:
            self.lbl_eq_template.setText("载入底模失败")
            self.state.notify(f"载入装备失败：{err}", True)

        run_for(self, _go, key='equipment', on_done=_done, on_error=_err)

    def _populate_equipment_editor(self, data: Dict[str, Any]) -> None:
        item = data.get("item") or {}
        st = data.get("structured") or pvf_schema_editor.parse_structured_equipment(str(data.get("raw_text") or ""))
        sk_names: Dict[Tuple[str, int], str] = data.get("skill_names") or {}
        self._skill_name_cache.update(sk_names)

        self._eq_template_path = str(data.get("pvf_path") or "")
        self._eq_orig_id = int(item.get("item_id") or 0)
        self._eq_suggested_id = int(data.get("suggested_new_id") or 90000001)
        self._eq_base_text = str(data.get("raw_text") or "")
        self._eq_raw_user_edited = False

        eq_name = str(st.get("name") or item.get("name") or "")
        self.lbl_eq_template.setText(f"当前底模：#{self._eq_orig_id} {eq_name}  ({self._eq_template_path})")
        self._on_eq_mode_changed()

        # Card 1
        self.ed_eq_name.setText(eq_name)
        rar = int(st.get("rarity") if st.get("rarity") is not None else item.get("rarity") or 4)
        r_idx = self.cb_eq_rarity.findData(rar)
        if r_idx >= 0:
            self.cb_eq_rarity.setCurrentIndex(r_idx)
        self.sp_eq_min_lv.setValue(int(st.get("min_level") or 0))
        self.sp_eq_durability.setValue(int(st.get("durability") or 0))
        self.ed_basic_explain.setPlainText(str(st.get("basic_explain") or "").replace(r"\n", "\n"))
        self.ed_detail_explain.setPlainText(str(st.get("detail_explain") or "").replace(r"\n", "\n"))

        # Card 2
        self.sp_phys_atk.setValue(int(st.get("phys_atk") or 0))
        self.sp_mag_atk.setValue(int(st.get("mag_atk") or 0))
        self.sp_ind_atk.setValue(int(st.get("ind_atk") or 0))
        self.sp_phys_def.setValue(int(st.get("phys_def") or 0))
        self.sp_mag_def.setValue(int(st.get("mag_def") or 0))
        self.sp_str.setValue(int(st.get("str") or 0))
        self.sp_int.setValue(int(st.get("int") or 0))
        self.sp_vit.setValue(int(st.get("vit") or 0))
        self.sp_spi.setValue(int(st.get("spi") or 0))
        self.sp_hp_max.setValue(int(st.get("hp_max") or 0))
        self.sp_mp_max.setValue(int(st.get("mp_max") or 0))

        # Card 3
        self.sp_atk_spd_pct.setValue(float(st.get("atk_spd_pct") or 0.0))
        self.sp_cast_spd_pct.setValue(float(st.get("cast_spd_pct") or 0.0))
        self.sp_move_spd_pct.setValue(float(st.get("move_spd_pct") or 0.0))
        self.sp_phys_crit.setValue(float(st.get("phys_crit") or 0.0))
        self.sp_mag_crit.setValue(float(st.get("mag_crit") or 0.0))

        ep = str(st.get("elemental_property") or "none").strip().lower()
        ep_idx = self.cb_eq_elem_prop.findData(ep)
        self.cb_eq_elem_prop.setCurrentIndex(ep_idx if ep_idx >= 0 else 0)

        self.sp_all_elem.setValue(int(st.get("all_elem") or 0))
        self.sp_fire_elem.setValue(int(st.get("fire_elem") or 0))
        self.sp_water_elem.setValue(int(st.get("water_elem") or 0))
        self.sp_light_elem.setValue(int(st.get("light_elem") or 0))
        self.sp_dark_elem.setValue(int(st.get("dark_elem") or 0))

        # Card 4A: [skill levelup]
        self.tbl_eq_skill_lv.setRowCount(0)
        for s in st.get("skill_levelups") or []:
            jtag = _fmt_job_tag(str(s.get("job") or ""))
            sid = int(s.get("skill_id") or 0)
            lv = int(s.get("level") or 0)
            sname = self._skill_name_cache.get((_norm_job_key(jtag), sid), "")
            self._append_eq_skill_lv_row(jtag, sid, lv, sname)

        # Card 4B: [skill data up]
        self.tbl_eq_skill_data.setRowCount(0)
        for u in st.get("skill_data_ups") or []:
            self._append_eq_skill_data_row(u)

        # Update tab badge counts for Card 4
        n_lv = self.tbl_eq_skill_lv.rowCount()
        n_sd = self.tbl_eq_skill_data.rowCount()
        cnt_txt = f" ({n_lv + n_sd})" if (n_lv + n_sd) > 0 else ""
        self.eq_editor_tabs.setTabText(1, f"⚡ ④技能等级 +N 与技能强化词条{cnt_txt}")

        # Card 5: Reset effect templates
        for cb in self._eq_effect_checks.values():
            cb.setChecked(False)

        # Sync raw source preview
        self.ed_eq_raw.blockSignals(True)
        self.ed_eq_raw.setPlainText(self._eq_base_text)
        self.ed_eq_raw.blockSignals(False)

    def _on_eq_mode_changed(self) -> None:
        mode = self.cb_eq_mode.currentData()
        if mode == "new":
            self.sp_eq_target_id.setValue(self._eq_suggested_id)
        elif self._eq_orig_id > 0:
            self.sp_eq_target_id.setValue(self._eq_orig_id)

    # ---- Card 4 Helpers: Chinese Skill Picker + Editable Tables ----

    def _search_eq_picker_skills(self) -> None:
        job_key = str(self.cb_eq_sk_job.currentData() or "")
        q = self.ed_eq_sk_search.text().strip()
        self.btn_eq_sk_search.setEnabled(False)

        def _go() -> Dict[str, Any]:
            return workshop_service.list_skills(job_key=job_key, q=q)

        def _done(res: Dict[str, Any]) -> None:
            self.btn_eq_sk_search.setEnabled(True)
            total = int(res.get("indexed_total") or 0)
            skills = res.get("skills") or []
            self._eq_sk_search_results = skills
            self.cb_eq_sk_pick.clear()
            if total == 0:
                self.cb_eq_sk_pick.addItem("（技能库尚未扫描，请先去「可视化技能工坊」点击扫描技能表）", None)
                self.state.notify("技能索引为空，请先到「⚔️ 可视化技能工坊」点击「⚡ 扫描技能表」", True)
                return
            if not skills:
                self.cb_eq_sk_pick.addItem("（未找到匹配技能，请换个关键词）", None)
                self.state.notify(f"未找到包含「{q}」的技能")
                return
            for sk in skills[:80]:
                jk = str(sk.get("job_key") or "")
                jn = str(sk.get("job_name") or jk)
                sid = int(sk.get("skill_id") or 0)
                sname = str(sk.get("name") or "")
                self._skill_name_cache[(_norm_job_key(jk), sid)] = sname
                self.cb_eq_sk_pick.addItem(f"{sname}  [{jn} · ID:{sid}]", sk)
            self.state.notify(f"检索到 {len(skills)} 个匹配技能，可直接点击按钮添加到装备")

        def _err(err: str) -> None:
            self.btn_eq_sk_search.setEnabled(True)
            self.state.notify(f"搜索技能失败：{err}", True)

        run_for(self, _go, key='equipment_skills', on_done=_done, on_error=_err)

    def _append_eq_skill_lv_row(self, job_tag: str, skill_id: int, level: int, skill_name: str = "") -> None:
        r = self.tbl_eq_skill_lv.rowCount()
        self.tbl_eq_skill_lv.insertRow(r)
        jtag = _fmt_job_tag(job_tag)
        sname = skill_name or self._skill_name_cache.get((_norm_job_key(jtag), int(skill_id)), f"技能#{skill_id}")
        self.tbl_eq_skill_lv.setItem(r, 0, _ed_item(jtag))
        self.tbl_eq_skill_lv.setItem(r, 1, _ed_item(str(int(skill_id)), Qt.AlignCenter))
        self.tbl_eq_skill_lv.setItem(r, 2, _ro_item(sname))
        lv_item = _ed_item(str(int(level)), Qt.AlignCenter)
        lv_item.setForeground(QColor("#4ADE80"))
        self.tbl_eq_skill_lv.setItem(r, 3, lv_item)

    def _on_add_eq_skill_levelup(self) -> None:
        sk = self.cb_eq_sk_pick.currentData()
        if not isinstance(sk, dict):
            self.state.notify("请先在上方输入中文技能名搜索并选择一个技能", True)
            return
        lv = self.sp_eq_sk_lv.value()
        if lv == 0:
            self.state.notify("技能等级加成不能为 0", True)
            return
        jtag = _fmt_job_tag(str(sk.get("job_key") or "swordman"))
        sid = int(sk.get("skill_id") or 0)
        sname = str(sk.get("name") or "")
        self._append_eq_skill_lv_row(jtag, sid, lv, sname)
        self.state.notify(f"已添加技能等级加成：[{sname}] Lv {lv:+d}")

    def _on_delete_eq_skill_lv_row(self) -> None:
        rows = sorted({idx.row() for idx in self.tbl_eq_skill_lv.selectionModel().selectedRows()}, reverse=True)
        if not rows:
            cur = self.tbl_eq_skill_lv.currentRow()
            if cur >= 0:
                rows = [cur]
        for r in rows:
            self.tbl_eq_skill_lv.removeRow(r)

    def _append_eq_skill_data_row(self, entry: Dict[str, Any]) -> None:
        r = self.tbl_eq_skill_data.rowCount()
        self.tbl_eq_skill_data.insertRow(r)

        jtag = _fmt_job_tag(str(entry.get("job") or "[swordman]"))
        sid = int(entry.get("skill_id") or 0)
        sname = self._skill_name_cache.get((_norm_job_key(jtag), sid), f"技能#{sid}")
        area = str(entry.get("area") or "[dungeon]").strip()
        dtype = str(entry.get("data_type") or "[level]").strip()
        idx_val = int(entry.get("index") or 0)
        op = str(entry.get("op") or "%").strip()
        val = float(entry.get("value") or 0.0)
        val_str = str(int(val)) if val.is_integer() else f"{val:g}"

        self.tbl_eq_skill_data.setItem(r, 0, _ed_item(jtag))
        self.tbl_eq_skill_data.setItem(r, 1, _ed_item(str(sid), Qt.AlignCenter))
        self.tbl_eq_skill_data.setItem(r, 2, _ro_item(sname))

        cb_area = QComboBox()
        found_area = False
        for a_val, a_lbl in SKILL_AREA_OPTIONS:
            cb_area.addItem(a_lbl, a_val)
            if a_val == area:
                found_area = True
        if not found_area and area:
            cb_area.addItem(area, area)
        cb_area.setCurrentIndex(max(0, cb_area.findData(area)))
        self.tbl_eq_skill_data.setCellWidget(r, 3, cb_area)

        cb_dtype = QComboBox()
        found_dt = False
        for dt_val, dt_lbl in pvf_schema_editor.SKILL_DATA_TYPE_LABELS.items():
            cb_dtype.addItem(f"{dt_lbl} {dt_val}", dt_val)
            if dt_val == dtype:
                found_dt = True
        if not found_dt and dtype:
            cb_dtype.addItem(dtype, dtype)
        cb_dtype.setCurrentIndex(max(0, cb_dtype.findData(dtype)))
        self.tbl_eq_skill_data.setCellWidget(r, 4, cb_dtype)

        self.tbl_eq_skill_data.setItem(r, 5, _ed_item(str(idx_val), Qt.AlignCenter))

        cb_op = QComboBox()
        found_op = False
        for o_val, o_lbl in SKILL_OP_OPTIONS:
            cb_op.addItem(o_lbl, o_val)
            if o_val == op:
                found_op = True
        if not found_op and op:
            cb_op.addItem(op, op)
        cb_op.setCurrentIndex(max(0, cb_op.findData(op)))
        self.tbl_eq_skill_data.setCellWidget(r, 6, cb_op)

        val_item = _ed_item(val_str, Qt.AlignCenter)
        val_item.setForeground(QColor("#FBBF24"))
        self.tbl_eq_skill_data.setItem(r, 7, val_item)

    def _on_add_eq_skill_data_from_picker(self) -> None:
        sk = self.cb_eq_sk_pick.currentData()
        if not isinstance(sk, dict):
            self.state.notify("请先在上方搜索并选择一个技能", True)
            return
        jtag = _fmt_job_tag(str(sk.get("job_key") or "swordman"))
        sid = int(sk.get("skill_id") or 0)
        sname = str(sk.get("name") or "")
        self._skill_name_cache[(_norm_job_key(jtag), sid)] = sname
        self._append_eq_skill_data_row(
            {
                "job": jtag,
                "skill_id": sid,
                "area": "[dungeon]",
                "data_type": "[level]",
                "index": 0,
                "op": "%",
                "value": 30.0,
            }
        )
        self.state.notify(f"已添加 [{sname}] 技能强化词条（默认 +30%，可双击数值列自由修改）")

    def _on_delete_eq_skill_data_row(self) -> None:
        rows = sorted({idx.row() for idx in self.tbl_eq_skill_data.selectionModel().selectedRows()}, reverse=True)
        if not rows:
            cur = self.tbl_eq_skill_data.currentRow()
            if cur >= 0:
                rows = [cur]
        for r in rows:
            self.tbl_eq_skill_data.removeRow(r)

    # ---- Collect, Compile, Preview & Stage Equipment ----

    def _collect_eq_structured_data(self) -> Tuple[Dict[str, Any], List[str]]:
        skill_levelups: List[Dict[str, Any]] = []
        for r in range(self.tbl_eq_skill_lv.rowCount()):
            j_it = self.tbl_eq_skill_lv.item(r, 0)
            s_it = self.tbl_eq_skill_lv.item(r, 1)
            l_it = self.tbl_eq_skill_lv.item(r, 3)
            try:
                jtag = _fmt_job_tag(j_it.text() if j_it else "")
                sid = int((s_it.text() if s_it else "").strip())
                lv = int((l_it.text() if l_it else "").strip())
                if sid <= 0 or lv == 0:
                    raise ValueError("技能 ID 须大于 0，等级加成不能为 0")
                skill_levelups.append({"job": jtag, "skill_id": sid, "level": lv})
            except (TypeError, ValueError) as exc:
                raise ValueError(f"技能等级表第 {r + 1} 行：请填写有效的整数技能 ID 和非零等级加成") from exc

        skill_data_ups: List[Dict[str, Any]] = []
        for r in range(self.tbl_eq_skill_data.rowCount()):
            j_it = self.tbl_eq_skill_data.item(r, 0)
            s_it = self.tbl_eq_skill_data.item(r, 1)
            cb_area = self.tbl_eq_skill_data.cellWidget(r, 3)
            cb_dtype = self.tbl_eq_skill_data.cellWidget(r, 4)
            idx_it = self.tbl_eq_skill_data.item(r, 5)
            cb_op = self.tbl_eq_skill_data.cellWidget(r, 6)
            v_it = self.tbl_eq_skill_data.item(r, 7)
            try:
                jtag = _fmt_job_tag(j_it.text() if j_it else "")
                sid = int((s_it.text() if s_it else "").strip())
                area = str(cb_area.currentData() if isinstance(cb_area, QComboBox) else "[dungeon]")
                dtype = str(cb_dtype.currentData() if isinstance(cb_dtype, QComboBox) else "[level]")
                idx_v = int((idx_it.text() if idx_it else "").strip())
                op = str(cb_op.currentData() if isinstance(cb_op, QComboBox) else "%")
                val = float((v_it.text() if v_it else "").strip())
                if sid <= 0 or not math.isfinite(val):
                    raise ValueError("技能 ID 或数值无效")
                if sid > 0:
                    skill_data_ups.append(
                        {
                            "job": jtag,
                            "skill_id": sid,
                            "area": area,
                            "data_type": dtype,
                            "index": idx_v,
                            "op": op,
                            "value": val,
                        }
                    )
            except (TypeError, ValueError) as exc:
                raise ValueError(f"技能强化表第 {r + 1} 行：技能 ID / 参数索引须为整数，强化数值须为有限数字") from exc

        data: Dict[str, Any] = {
            "name": self.ed_eq_name.text().strip(),
            "rarity": int(self.cb_eq_rarity.currentData() or 0),
            "min_level": self.sp_eq_min_lv.value(),
            "durability": self.sp_eq_durability.value(),
            "basic_explain": self.ed_basic_explain.toPlainText().strip(),
            "detail_explain": self.ed_detail_explain.toPlainText().strip(),
            "phys_atk": self.sp_phys_atk.value(),
            "mag_atk": self.sp_mag_atk.value(),
            "ind_atk": self.sp_ind_atk.value(),
            "phys_def": self.sp_phys_def.value(),
            "mag_def": self.sp_mag_def.value(),
            "str": self.sp_str.value(),
            "int": self.sp_int.value(),
            "vit": self.sp_vit.value(),
            "spi": self.sp_spi.value(),
            "hp_max": self.sp_hp_max.value(),
            "mp_max": self.sp_mp_max.value(),
            "atk_spd_pct": self.sp_atk_spd_pct.value(),
            "cast_spd_pct": self.sp_cast_spd_pct.value(),
            "move_spd_pct": self.sp_move_spd_pct.value(),
            "phys_crit": self.sp_phys_crit.value(),
            "mag_crit": self.sp_mag_crit.value(),
            "elemental_property": str(self.cb_eq_elem_prop.currentData() or "none"),
            "all_elem": self.sp_all_elem.value(),
            "fire_elem": self.sp_fire_elem.value(),
            "water_elem": self.sp_water_elem.value(),
            "light_elem": self.sp_light_elem.value(),
            "dark_elem": self.sp_dark_elem.value(),
            "skill_levelups": skill_levelups,
            "skill_data_ups": skill_data_ups,
        }
        effects = [k for k, cb in self._eq_effect_checks.items() if cb.isChecked()]
        return data, effects

    def _compile_eq_from_cards(self) -> Tuple[str, Dict[str, Any], List[str]]:
        data, effects = self._collect_eq_structured_data()
        # Pass effect_keys=None to compile_structured_equipment and safely append curated snippets below
        compiled = pvf_schema_editor.compile_structured_equipment(
            self._eq_base_text,
            data,
            effect_keys=None,
        )
        for ek in effects:
            info = self._eq_effect_defs.get(ek)
            if info:
                snippet = info["snippet"].strip()
                if snippet and snippet not in compiled:
                    compiled = compiled.rstrip() + "\n\n" + snippet + "\n"
        return compiled, data, effects

    def _sync_eq_source_from_cards(self, silent: bool = False) -> None:
        if not self._eq_base_text:
            if not silent:
                self.state.notify("请先在顶部搜索并载入一件底模装备", True)
            return
        try:
            compiled, _, _ = self._compile_eq_from_cards()
        except ValueError as exc:
            self.state.notify(str(exc), True)
            return
        self._eq_raw_user_edited = False
        self.ed_eq_raw.blockSignals(True)
        self.ed_eq_raw.setPlainText(compiled)
        self.ed_eq_raw.blockSignals(False)
        if not silent:
            self.state.notify("已根据可视化卡片重新生成 .equ 源码")

    def _on_preview_eq_result(self) -> None:
        if not self._eq_base_text:
            self.state.notify("请先在顶部搜索并载入一件底模装备", True)
            return
        try:
            compiled, data, effects = self._compile_eq_from_cards()
        except ValueError as exc:
            self.state.notify(str(exc), True)
            return
        self._eq_raw_user_edited = False
        self.ed_eq_raw.blockSignals(True)
        self.ed_eq_raw.setPlainText(compiled)
        self.ed_eq_raw.blockSignals(False)

        # Build friendly DNF-style visual preview dialog (no raw code required!)
        rar = int(data.get("rarity") or 4)
        rar_color = RARITY_HEX.get(rar, "#FFB400")
        rar_label = next((lbl for rv, lbl in RARITY_LABELS if rv == rar), str(rar))
        mode_str = "克隆新装备" if self.cb_eq_mode.currentData() == "new" else "覆盖原装备"
        tid = self.sp_eq_target_id.value()

        stat_rows: List[str] = []
        ep = str(data.get("elemental_property") or "none")
        if ep != "none":
            ep_lbl = next((l for v, l in pvf_schema_editor.ELEM_PROP_OPTIONS if v == ep), ep)
            stat_rows.append(f"<span style='color:#FBBF24; font-weight:700;'>{escape(ep_lbl)}</span>")
        for label, key, unit in [
            ("物理攻击力", "phys_atk", ""),
            ("魔法攻击力", "mag_atk", ""),
            ("独立攻击力", "ind_atk", ""),
            ("物理防御力", "phys_def", ""),
            ("魔法防御力", "mag_def", ""),
            ("力量", "str", ""),
            ("智力", "int", ""),
            ("体力", "vit", ""),
            ("精神", "spi", ""),
            ("HP 上限", "hp_max", ""),
            ("MP 上限", "mp_max", ""),
            ("攻击速度", "atk_spd_pct", "%"),
            ("施放速度", "cast_spd_pct", "%"),
            ("移动速度", "move_spd_pct", "%"),
            ("物理暴击", "phys_crit", "%"),
            ("魔法暴击", "mag_crit", "%"),
            ("所有属性强化", "all_elem", ""),
            ("火属性强化", "fire_elem", ""),
            ("冰属性强化", "water_elem", ""),
            ("光属性强化", "light_elem", ""),
            ("暗属性强化", "dark_elem", ""),
        ]:
            val = data.get(key)
            if val and float(val) != 0:
                sval = f"{val:g}" if isinstance(val, float) else str(val)
                sign = "+" if float(val) > 0 else ""
                stat_rows.append(f"{label} {sign}{sval}{unit}")

        sk_rows: List[str] = []
        for s in data.get("skill_levelups") or []:
            sname = self._skill_name_cache.get((_norm_job_key(s["job"]), int(s["skill_id"])), f"技能#{s['skill_id']}")
            sk_rows.append(f"[{sname}] Lv {int(s['level']):+d}")
        for u in data.get("skill_data_ups") or []:
            sname = self._skill_name_cache.get((_norm_job_key(u["job"]), int(u["skill_id"])), f"技能#{u['skill_id']}")
            dt_lbl = pvf_schema_editor.SKILL_DATA_TYPE_LABELS.get(u["data_type"], u["data_type"])
            sk_rows.append(f"[{sname}] {dt_lbl} {u['op']} {u['value']:g}")

        eff_rows = [self._eq_effect_defs[k]["label"] for k in effects if k in self._eq_effect_defs]

        html = [
            f"<div style='font-family: Microsoft YaHei UI; color:#E2E8F0; line-height:1.55;'>",
            f"<div style='font-size:16px; font-weight:700; color:{rar_color};'>{escape(data['name'] or '(未命名)')}</div>",
            f"<div style='color:#94A3B8; font-size:12px;'>{mode_str} · 目标ID #{tid} · {rar_label} · Lv.{data['min_level']} · 耐久 {data['durability']}</div>",
            "<hr style='border:none; border-top:1px solid #334155; margin:8px 0;'/>",
        ]
        if stat_rows:
            html.append("<div style='color:#93C5FD;'>" + "<br/>".join(stat_rows) + "</div>")
        if sk_rows:
            html.append("<hr style='border:none; border-top:1px solid #334155; margin:8px 0;'/>")
            html.append("<div style='color:#4ADE80;'><b>技能加成与强化：</b><br/>" + "<br/>".join(escape(row) for row in sk_rows) + "</div>")
        if eff_rows:
            html.append("<hr style='border:none; border-top:1px solid #334155; margin:8px 0;'/>")
            html.append("<div style='color:#FBBF24;'><b>附加特效积木：</b><br/>" + "<br/>".join(escape(row) for row in eff_rows) + "</div>")
        if data.get("basic_explain") or data.get("detail_explain"):
            html.append("<hr style='border:none; border-top:1px solid #334155; margin:8px 0;'/>")
            exp_txt = (data.get("basic_explain") or "") + ("\n" + data["detail_explain"] if data.get("detail_explain") else "")
            html.append("<div style='color:#CBD5E1; font-size:12px;'>" + escape(exp_txt).replace("\n", "<br/>") + "</div>")
        html.append("</div>")

        dlg = QDialog(self)
        dlg.setWindowTitle("装备生成效果预览")
        dl = QVBoxLayout(dlg)
        add_dialog_heading(dl, "装备效果预览", "检查属性与说明，关闭预览后可继续编辑")
        tb = QTextBrowser()
        tb.setHtml("".join(html))
        dl.addWidget(tb, 1)

        btn_row = QHBoxLayout()
        btn_src = QPushButton("📄 查看生成的底层源码")
        btn_src.clicked.connect(lambda: (dlg.accept(), self.eq_editor_tabs.setCurrentIndex(3)))
        btn_close = QPushButton("关闭预览")
        btn_close.setProperty("variant", "primary")
        btn_close.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_src)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        dl.addLayout(btn_row)
        style_dialog(dlg, preferred=(560, 540), minimum=(440, 320))
        dlg.exec()

    def _on_stage_eq_from_form(self) -> None:
        if not self._eq_template_path or not self._eq_base_text:
            self.state.notify("请先搜索并载入一件底模装备后再保存入队", True)
            return
        mode = str(self.cb_eq_mode.currentData() or "new")
        target_id = self.sp_eq_target_id.value()
        template_path = self._eq_template_path
        try:
            compiled, data, _ = self._compile_eq_from_cards()
        except ValueError as exc:
            self.state.notify(str(exc), True)
            return
        self.ed_eq_raw.blockSignals(True)
        self.ed_eq_raw.setPlainText(compiled)
        self.ed_eq_raw.blockSignals(False)
        self._eq_raw_user_edited = False

        self.btn_eq_stage_form.setEnabled(False)

        def _go() -> dict:
            return workshop_service.save_equipment_design(
                mode=mode,
                target_id=target_id,
                template_pvf_path=template_path,
                raw_text=compiled,
                fields={"name": data.get("name", "")},
            )

        def _done(ent: dict) -> None:
            self.btn_eq_stage_form.setEnabled(True)
            self.state.notify(f"已保存并加入待发布队列：{ent.get('title')} ({ent.get('pvf_path')})")
            self.refresh_staged_queue()

        def _err(err: str) -> None:
            self.btn_eq_stage_form.setEnabled(True)
            self.state.notify(f"入队失败：{err}", True)

        run_for(self, _go, on_done=_done, on_error=_err)

    def _on_stage_eq_from_raw(self) -> None:
        if not self._eq_template_path:
            self.state.notify("请先载入一件底模装备后再入队", True)
            return
        raw_text = self.ed_eq_raw.toPlainText()
        if not raw_text.strip():
            self.state.notify("源码为空，无法入队", True)
            return
        mode = str(self.cb_eq_mode.currentData() or "new")
        target_id = self.sp_eq_target_id.value()
        template_path = self._eq_template_path
        name = self.ed_eq_name.text().strip()
        self.btn_eq_stage_raw.setEnabled(False)

        def _go() -> dict:
            return workshop_service.save_equipment_design(
                mode=mode,
                target_id=target_id,
                template_pvf_path=template_path,
                raw_text=raw_text,
                fields={"name": name},
            )

        def _done(ent: dict) -> None:
            self.btn_eq_stage_raw.setEnabled(True)
            self.state.notify(f"已按手改源码加入待发布队列：{ent.get('title')} ({ent.get('pvf_path')})")
            self.refresh_staged_queue()

        def _err(err: str) -> None:
            self.btn_eq_stage_raw.setEnabled(True)
            self.state.notify(f"源码入队失败：{err}", True)

        run_for(self, _go, on_done=_done, on_error=_err)

    # ==================== Sub-tab 2: Visual Skill Workshop (+ NUT) ====================

    def _build_skill_nut_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 8, 6, 6)
        lay.setSpacing(8)

        # Top Search & Index Bar for All-Job Skill Tree
        bar = QFrame()
        bar.setProperty("class", "Card")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 7, 10, 7)
        bl.setSpacing(8)

        self.cb_skill_job = QComboBox()
        self.cb_skill_job.addItem("全部职业", "")
        for jkey, jname, _ in workshop_service.SKILL_JOB_LSTS:
            self.cb_skill_job.addItem(jname, jkey)
        self.cb_skill_job.currentIndexChanged.connect(lambda _: self._search_skills())
        bl.addWidget(self.cb_skill_job)

        self.ed_skill_q = QLineEdit()
        self.ed_skill_q.setPlaceholderText("输入中文技能名 / ID 搜索全职业技能表...")
        self.ed_skill_q.returnPressed.connect(self._search_skills)
        bl.addWidget(self.ed_skill_q, 1)

        self.btn_skill_search = QPushButton("🔍 查询技能")
        self.btn_skill_search.setProperty("variant", "primary")
        self.btn_skill_search.clicked.connect(self._search_skills)
        bl.addWidget(self.btn_skill_search)

        self.btn_skill_index = QPushButton("⚡ 扫描技能表")
        self.btn_skill_index.setProperty("variant", "accent")
        self.btn_skill_index.clicked.connect(self._on_index_skills)
        bl.addWidget(self.btn_skill_index)

        self.lbl_skill_total = QLabel("已索引：0")
        self.lbl_skill_total.setStyleSheet("color: #94A3B8; font-size: 12px;")
        bl.addWidget(self.lbl_skill_total)
        lay.addWidget(bar)

        # Main Horizontal Splitter: Left Skill Tree | Right Structured Visual Cards + Advanced Tabs
        sp = QSplitter(Qt.Horizontal)

        # Left: All-Job Skill List
        self.tbl_skills = QTableWidget()
        _setup_table(self.tbl_skills, ["职业", "ID", "技能名称", "学习Lv", "最高Lv"])
        self.tbl_skills.setColumnWidth(0, 100)
        self.tbl_skills.setColumnWidth(1, 56)
        self.tbl_skills.setColumnWidth(2, 165)
        self.tbl_skills.setColumnWidth(3, 56)
        self.tbl_skills.itemClicked.connect(self._on_skill_row_clicked)
        sp.addWidget(self.tbl_skills)

        # Right: Visual Parameter Cards + Optional Raw Source + NUT Editor
        right_wrap = QWidget()
        rl = QVBoxLayout(right_wrap)
        rl.setContentsMargins(4, 0, 0, 0)
        rl.setSpacing(6)

        self.lbl_skill_meta = QLabel("请点击左侧任意技能，右侧将自动展开 3 张可视化参数卡片（无需阅读底层脚本）")
        self.lbl_skill_meta.setStyleSheet("color: #93C5FD; font-weight: 700; padding: 2px 4px;")
        self.lbl_skill_meta.setWordWrap(True)
        rl.addWidget(self.lbl_skill_meta)

        self.skill_right_tabs = QTabWidget()
        self.skill_right_tabs.setObjectName("SubTabs")
        self.skill_right_tabs.addTab(self._build_skill_visual_cards(), "🎛️ 可视化参数卡片")
        self.skill_right_tabs.addTab(self._build_skill_raw_tab(), "📄 高级源码 (.skl)")
        self.skill_right_tabs.addTab(self._build_nut_panel(), "🧩 NUT 脚本编辑")
        rl.addWidget(self.skill_right_tabs, 1)

        sp.addWidget(right_wrap)
        sp.setSizes([430, 780])
        lay.addWidget(sp, 1)
        return page

    def _build_skill_visual_cards(self) -> QWidget:
        outer = QWidget()
        ol = QVBoxLayout(outer)
        ol.setContentsMargins(2, 6, 2, 2)
        ol.setSpacing(8)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        content = QWidget()
        vl = QVBoxLayout(content)
        vl.setContentsMargins(4, 2, 8, 4)
        vl.setSpacing(10)

        # ---- Skill Card 1: Basics & Cost Controls ----
        grp1 = QGroupBox("① 基础与消耗控制")
        g1 = QGridLayout(grp1)
        g1.setSpacing(8)

        self.sp_sk_reqlv = QSpinBox()
        self.sp_sk_reqlv.setRange(1, 100)
        self.sp_sk_reqlv.setValue(1)
        self.sp_sk_reqlv.setSuffix(" 级")

        self.sp_sk_maxlv = QSpinBox()
        self.sp_sk_maxlv.setRange(1, 100)
        self.sp_sk_maxlv.setValue(20)
        self.sp_sk_maxlv.setSuffix(" 级")

        self.lbl_sk_cost_preview = QLabel("当前消耗：请先选择技能")
        self.lbl_sk_cost_preview.setStyleSheet("color: #94A3B8; font-size: 12px;")
        self.lbl_sk_cost_preview.setWordWrap(True)

        self.chk_mp_zero = QCheckBox("💧 零 MP 消耗")
        self.chk_cube_zero = QCheckBox("💎 免无色小晶块")
        self.chk_instant_cast = QCheckBox("⚡ 瞬发 (0ms 读条)")
        for cb in (self.chk_mp_zero, self.chk_cube_zero, self.chk_instant_cast):
            cb.setStyleSheet("font-weight: 600; color: #E2E8F0;")

        g1.addWidget(QLabel("学习等级:"), 0, 0)
        g1.addWidget(self.sp_sk_reqlv, 0, 1)
        g1.addWidget(QLabel("最高等级:"), 0, 2)
        g1.addWidget(self.sp_sk_maxlv, 0, 3)

        chk_row = QHBoxLayout()
        chk_row.setSpacing(18)
        chk_row.addWidget(self.chk_mp_zero)
        chk_row.addWidget(self.chk_cube_zero)
        chk_row.addWidget(self.chk_instant_cast)
        chk_row.addStretch(1)
        g1.addLayout(chk_row, 1, 0, 1, 4)
        g1.addWidget(self.lbl_sk_cost_preview, 2, 0, 1, 4)
        vl.addWidget(grp1)

        # ---- Skill Card 2: Cooldown & Global Damage Multiplier ----
        grp2 = QGroupBox("② 冷却与伤害倍率控制")
        g2 = QVBoxLayout(grp2)
        g2.setSpacing(8)

        self.lbl_sk_cd_preview = QLabel("当前各等级冷却(秒)：尚未载入技能")
        self.lbl_sk_cd_preview.setStyleSheet(
            "background-color: #0B101A; border: 1px solid #24324E; border-radius: 6px; "
            "padding: 6px 10px; color: #93C5FD; font-size: 12px;"
        )
        self.lbl_sk_cd_preview.setWordWrap(True)
        g2.addWidget(self.lbl_sk_cd_preview)

        cd_grid = QGridLayout()
        cd_grid.setSpacing(8)

        self.chk_cd_scale = QCheckBox("冷却倍率 (如 0.5 = 减半):")
        self.sp_cd_scale = QDoubleSpinBox()
        self.sp_cd_scale.setRange(0.0, 10.0)
        self.sp_cd_scale.setSingleStep(0.1)
        self.sp_cd_scale.setDecimals(2)
        self.sp_cd_scale.setValue(0.5)
        self.sp_cd_scale.setSuffix(" 倍")

        self.chk_cd_fixed = QCheckBox("固定冷却秒数 (如 1.0 秒):")
        self.sp_cd_fixed_sec = QDoubleSpinBox()
        self.sp_cd_fixed_sec.setRange(0.0, 600.0)
        self.sp_cd_fixed_sec.setSingleStep(0.5)
        self.sp_cd_fixed_sec.setDecimals(1)
        self.sp_cd_fixed_sec.setValue(1.0)
        self.sp_cd_fixed_sec.setSuffix(" 秒")

        # Keep scale & fixed mutually exclusive for clarity
        self.chk_cd_scale.toggled.connect(lambda on: self.chk_cd_fixed.setChecked(False) if on else None)
        self.chk_cd_fixed.toggled.connect(lambda on: self.chk_cd_scale.setChecked(False) if on else None)

        cd_grid.addWidget(self.chk_cd_scale, 0, 0)
        cd_grid.addWidget(self.sp_cd_scale, 0, 1)
        cd_grid.addWidget(self.chk_cd_fixed, 1, 0)
        cd_grid.addWidget(self.sp_cd_fixed_sec, 1, 1)
        g2.addLayout(cd_grid)

        # Global Damage Multiplier highlight strip
        dmg_frame = QFrame()
        dmg_frame.setStyleSheet(
            "QFrame { background-color: rgba(217, 119, 6, 0.10); border: 1px solid rgba(245, 158, 11, 0.45); border-radius: 7px; }"
        )
        dl = QHBoxLayout(dmg_frame)
        dl.setContentsMargins(10, 7, 10, 7)
        dl.setSpacing(8)

        lbl_dmg = QLabel("伤害倍率:")
        lbl_dmg.setStyleSheet("color: #FBBF24; font-weight: 700; background: transparent; border: none;")
        dl.addWidget(lbl_dmg)

        self.sp_dmg_scale = QDoubleSpinBox()
        self.sp_dmg_scale.setRange(0.1, 100.0)
        self.sp_dmg_scale.setSingleStep(0.5)
        self.sp_dmg_scale.setDecimals(2)
        self.sp_dmg_scale.setValue(1.0)
        self.sp_dmg_scale.setSuffix(" 倍")
        self.sp_dmg_scale.setMinimumWidth(96)
        self.sp_dmg_scale.valueChanged.connect(self._refresh_skill_level_info_preview)
        dl.addWidget(self.sp_dmg_scale)

        for mult_val, mult_lbl in [(1.0, "原版×1"), (2.0, "双倍×2"), (3.0, "×3"), (5.0, "×5"), (10.0, "×10")]:
            b = QPushButton(mult_lbl)
            b.setMinimumHeight(30)
            b.clicked.connect(lambda _=False, mv=mult_val: self.sp_dmg_scale.setValue(mv))
            dl.addWidget(b)
        dl.addStretch(1)
        g2.addWidget(dmg_frame)
        vl.addWidget(grp2)

        # ---- Skill Card 3: Core Values ([static data] editable + [level info] preview) ----
        grp3 = QGroupBox("③ 核心数值与等级成长")
        g3 = QVBoxLayout(grp3)
        g3.setSpacing(6)

        st_bar = QHBoxLayout()
        lbl_st = QLabel("[static data] 静态参数（攻击范围、持续时间、多段次数等，双击「当前数值」直接修改）:")
        lbl_st.setStyleSheet("color: #CBD5E1; font-size: 12px;")
        st_bar.addWidget(lbl_st, 1)
        btn_st_add = QPushButton("+ 新增参数")
        btn_st_add.clicked.connect(self._on_add_static_data_row)
        btn_st_rst = QPushButton("↺ 还原默认")
        btn_st_rst.clicked.connect(self._on_reset_static_data_table)
        st_bar.addWidget(btn_st_add)
        st_bar.addWidget(btn_st_rst)
        g3.addLayout(st_bar)

        self.tbl_sk_static = QTableWidget()
        _setup_table(self.tbl_sk_static, ["参数编号", "当前数值（双击修改）", "原始数值"], editable=True)
        self.tbl_sk_static.setColumnWidth(0, 95)
        self.tbl_sk_static.setColumnWidth(1, 180)
        self.tbl_sk_static.setMinimumHeight(130)
        self.tbl_sk_static.setMaximumHeight(185)
        g3.addWidget(self.tbl_sk_static)

        self.lbl_sk_lvl_preview_hdr = QLabel("[level info] 各等级伤害/倍率数据预览:")
        self.lbl_sk_lvl_preview_hdr.setStyleSheet("color: #CBD5E1; font-size: 12px; margin-top: 4px;")
        g3.addWidget(self.lbl_sk_lvl_preview_hdr)

        self.tbl_sk_level_info = QTableWidget()
        _setup_table(self.tbl_sk_level_info, ["等级", "参数 1", "参数 2", "参数 3"])
        self.tbl_sk_level_info.setMinimumHeight(140)
        g3.addWidget(self.tbl_sk_level_info)

        vl.addWidget(grp3)
        scroll.setWidget(content)
        ol.addWidget(scroll, 1)

        # Bottom Action Bar for Visual Skill Cards
        act = QFrame()
        act.setProperty("class", "Card")
        al = QHBoxLayout(act)
        al.setContentsMargins(10, 7, 10, 7)
        al.setSpacing(8)

        btn_sk_reset = QPushButton("↺ 还原原版参数")
        btn_sk_reset.clicked.connect(self._on_reset_skill_cards)
        al.addWidget(btn_sk_reset)

        btn_sk_preview = QPushButton("👁️ 生成并查看源码")
        btn_sk_preview.clicked.connect(self._on_preview_skill_source)
        al.addWidget(btn_sk_preview)

        al.addStretch(1)

        self.btn_stage_skill_visual = QPushButton("⚡ 生成修改并加入待发布队列")
        self.btn_stage_skill_visual.setProperty("variant", "primary")
        self.btn_stage_skill_visual.setMinimumHeight(34)
        self.btn_stage_skill_visual.clicked.connect(self._on_stage_skill_from_cards)
        al.addWidget(self.btn_stage_skill_visual)

        ol.addWidget(act)
        return outer

    def _build_skill_raw_tab(self) -> QWidget:
        page = QWidget()
        vl = QVBoxLayout(page)
        vl.setContentsMargins(4, 6, 4, 4)
        vl.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        btn_sync = QPushButton("🔄 从可视化卡片生成源码")
        btn_sync.setProperty("variant", "primary")
        btn_sync.clicked.connect(self._on_sync_skill_raw_from_cards)
        btn_rst = QPushButton("↺ 还原原始 .skl")
        btn_rst.clicked.connect(self._on_reset_skill_source)
        bar.addWidget(btn_sync)
        bar.addWidget(btn_rst)
        bar.addStretch(1)
        self.btn_stage_skill = QPushButton("💾 按此处源码加入待发布队列")
        self.btn_stage_skill.setProperty("variant", "success")
        self.btn_stage_skill.clicked.connect(self._on_stage_skill_from_raw)
        bar.addWidget(self.btn_stage_skill)
        vl.addLayout(bar)

        self.ed_skill_raw = QPlainTextEdit()
        self.ed_skill_raw.setFont(_mono_font(10))
        self.ed_skill_raw.setPlaceholderText("请先在左侧选择技能；高级用户也可直接在此手改 .skl 脚本后点击入队...")
        vl.addWidget(self.ed_skill_raw, 1)
        return page

    def _build_nut_panel(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.setSpacing(8)

        bar = QFrame()
        bar.setProperty("class", "Card")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 7, 10, 7)
        bl.setSpacing(8)

        self.ed_nut_q = QLineEdit()
        self.ed_nut_q.setPlaceholderText("输入 .nut 路径关键词（如 swordman / dungeon / skill / item）...")
        self.ed_nut_q.returnPressed.connect(self._search_nuts)
        bl.addWidget(self.ed_nut_q, 1)

        self.btn_nut_search = QPushButton("🔍 搜索 NUT 脚本")
        self.btn_nut_search.setProperty("variant", "primary")
        self.btn_nut_search.clicked.connect(self._search_nuts)
        bl.addWidget(self.btn_nut_search)

        self.lbl_nut_count = QLabel("未搜索")
        self.lbl_nut_count.setStyleSheet("color: #94A3B8; font-size: 12px;")
        bl.addWidget(self.lbl_nut_count)
        lay.addWidget(bar)

        sp = QSplitter(Qt.Vertical)

        self.tbl_nuts = QTableWidget()
        _setup_table(self.tbl_nuts, ["PVF 内 .nut 脚本路径", "大小 (B)"])
        self.tbl_nuts.setColumnWidth(0, 480)
        self.tbl_nuts.itemClicked.connect(self._on_nut_row_clicked)
        sp.addWidget(self.tbl_nuts)

        bottom = QWidget()
        rl = QVBoxLayout(bottom)
        rl.setContentsMargins(0, 4, 0, 0)
        rl.setSpacing(6)

        hdr = QHBoxLayout()
        self.lbl_nut_cur = QLabel("请搜索并点击上方 .nut 脚本查看或编辑")
        self.lbl_nut_cur.setStyleSheet("color: #93C5FD; font-weight: 600;")
        hdr.addWidget(self.lbl_nut_cur, 1)

        self.btn_stage_nut = QPushButton("💾 将此 NUT 脚本加入待发布队列")
        self.btn_stage_nut.setProperty("variant", "success")
        self.btn_stage_nut.clicked.connect(self._on_stage_nut)
        hdr.addWidget(self.btn_stage_nut)
        rl.addLayout(hdr)

        self.ed_nut_raw = QPlainTextEdit()
        self.ed_nut_raw.setFont(_mono_font(10))
        rl.addWidget(self.ed_nut_raw, 1)

        sp.addWidget(bottom)
        sp.setSizes([210, 360])
        lay.addWidget(sp, 1)
        return panel

    # ---- Skill Tree & Visual Parameter Cards Logic ----

    def _on_index_skills(self) -> None:
        self.btn_skill_index.setEnabled(False)
        self.state.notify("正在从 Script.pvf 扫描全职业技能表，请稍候...")

        def _go() -> Dict[str, Any]:
            return workshop_service.index_all_skills()

        def _done(res: Dict[str, Any]) -> None:
            self.btn_skill_index.setEnabled(True)
            self.state.notify(f"技能表扫描完成！共索引 {res.get('count', 0):,} 个技能（{res.get('jobs', 0)} 个职业）")
            self._search_skills()

        def _err(err: str) -> None:
            self.btn_skill_index.setEnabled(True)
            self.state.notify(f"扫描技能表失败：{err}", True)

        run_for(self, _go, on_done=_done, on_error=_err)

    def _search_skills(self) -> None:
        job_key = str(self.cb_skill_job.currentData() or "")
        q = self.ed_skill_q.text().strip()
        self.btn_skill_search.setEnabled(False)

        def _go() -> Dict[str, Any]:
            return workshop_service.list_skills(job_key=job_key, q=q)

        def _done(res: Dict[str, Any]) -> None:
            self.btn_skill_search.setEnabled(True)
            self._skills_loaded = True
            total = int(res.get("indexed_total") or 0)
            skills = res.get("skills") or []
            self._skills_rows = skills
            self.lbl_skill_total.setText(f"已索引：{total:,}（显示 {len(skills)}）")
            self.tbl_skills.setRowCount(len(skills))
            for r, sk in enumerate(skills):
                self.tbl_skills.setItem(r, 0, _ro_item(str(sk.get("job_name", ""))))
                self.tbl_skills.setItem(r, 1, _ro_item(str(sk.get("skill_id", "")), Qt.AlignCenter))
                self.tbl_skills.setItem(r, 2, _ro_item(str(sk.get("name", ""))))
                self.tbl_skills.setItem(r, 3, _ro_item(str(sk.get("required_level", "")), Qt.AlignCenter))
                self.tbl_skills.setItem(r, 4, _ro_item(str(sk.get("max_level", "")), Qt.AlignCenter))
            if total == 0:
                self.state.notify("技能表为空，请先点击「⚡ 扫描技能表」", True)

        def _err(err: str) -> None:
            self.btn_skill_search.setEnabled(True)
            self.state.notify(f"查询技能失败：{err}", True)

        run_for(self, _go, key='skills', on_done=_done, on_error=_err)

    def _on_skill_row_clicked(self, item: QTableWidgetItem) -> None:
        r = item.row()
        if not (0 <= r < len(self._skills_rows)):
            return
        sk = self._skills_rows[r]
        pvf_path = str(sk.get("pvf_path") or "")
        if not pvf_path:
            return
        self.lbl_skill_meta.setText(f"正在解析技能 {sk.get('name', '')} ({pvf_path}) ...")
        self._cur_skill_path = ""
        self._skill_base_text = ""

        def _go() -> Dict[str, Any]:
            data = workshop_service.load_skill_for_editor(pvf_path)
            raw_text = str(data.get("raw_text") or "")
            parsed = pvf_schema_editor.parse_structured_skill(raw_text)
            # Fallback for case-sensitive [consume MP] if needed
            if not parsed.get("consume_mp") and data.get("consume_mp"):
                try:
                    parsed["consume_mp"] = [int(float(x)) for x in data["consume_mp"]]
                except Exception:
                    pass
            data["parsed"] = parsed
            return data

        def _done(data: Dict[str, Any]) -> None:
            self._cur_skill_path = str(data.get("pvf_path") or pvf_path)
            self._cur_skill_name = str(data.get("name") or sk.get("name") or "")
            self._skill_base_text = str(data.get("raw_text") or "")
            self._skill_parsed = data.get("parsed") or pvf_schema_editor.parse_structured_skill(self._skill_base_text)
            self._populate_skill_cards(self._skill_parsed)
            self.ed_skill_raw.setPlainText(self._skill_base_text)
            self.state.notify(f"已载入技能：{self._cur_skill_name}")

        def _err(err: str) -> None:
            self.lbl_skill_meta.setText("载入技能失败")
            self.state.notify(f"载入技能脚本失败：{err}", True)

        run_for(self, _go, key='skill', on_done=_done, on_error=_err)

    def _populate_skill_cards(self, parsed: Dict[str, Any]) -> None:
        name = parsed.get("name") or self._cur_skill_name
        req_lv = max(1, int(parsed.get("required_level") or 1))
        max_lv = max(1, int(parsed.get("maximum_level") or 20))
        sp_cost = int(parsed.get("learn_sp") or 0)
        cube_cnt = int(parsed.get("cube_count") or 0)

        self.lbl_skill_meta.setText(
            f"⚔️ 当前技能：{name}  ·  {self._cur_skill_path}  ｜  SP:{sp_cost}  ·  无色消耗:{cube_cnt} 个"
        )

        # Card 1
        self.sp_sk_reqlv.setValue(req_lv)
        self.sp_sk_maxlv.setValue(max_lv)
        self.chk_mp_zero.setChecked(False)
        self.chk_cube_zero.setChecked(False)
        self.chk_instant_cast.setChecked(False)

        mp_list = parsed.get("consume_mp") or []
        cast_list = parsed.get("casting_time_ms") or []
        mp_txt = ", ".join(str(x) for x in mp_list[:8]) + (" ..." if len(mp_list) > 8 else "") if mp_list else "无"
        cast_txt = (
            ", ".join(f"{x / 1000.0:g}s" for x in cast_list[:6]) + (" ..." if len(cast_list) > 6 else "")
            if cast_list
            else "瞬发 (0s)"
        )
        self.lbl_sk_cost_preview.setText(
            f"当前 MP 消耗：[{mp_txt}]   ｜   当前读条：[{cast_txt}]   ｜   无色小晶块：{cube_cnt} 个"
        )

        # Card 2
        cool_ms = parsed.get("cool_time_ms") or []
        if cool_ms:
            cd_parts = [f"Lv{i + 1}:{v / 1000.0:g}s" for i, v in enumerate(cool_ms[:10])]
            suffix = f" ... (共 {len(cool_ms)} 级)" if len(cool_ms) > 10 else ""
            self.lbl_sk_cd_preview.setText("当前各等级冷却(秒)：" + "  ·  ".join(cd_parts) + suffix)
        else:
            self.lbl_sk_cd_preview.setText("当前各等级冷却(秒)：无冷却数据（被动技能或未配置 [cool time]）")

        self.chk_cd_scale.setChecked(False)
        self.chk_cd_fixed.setChecked(False)
        self.sp_dmg_scale.blockSignals(True)
        self.sp_dmg_scale.setValue(1.0)
        self.sp_dmg_scale.blockSignals(False)

        # Card 3: [static data]
        self._skill_orig_static = [float(x) for x in (parsed.get("static_data") or [])]
        self._fill_static_data_table(self._skill_orig_static)

        # Card 3: [level info] preview
        self._refresh_skill_level_info_preview()

    def _fill_static_data_table(self, values: List[float]) -> None:
        self.tbl_sk_static.setRowCount(len(values))
        for i, v in enumerate(values):
            v_str = str(int(v)) if float(v).is_integer() else f"{float(v):g}"
            self.tbl_sk_static.setItem(i, 0, _ro_item(f"参数 #{i}", Qt.AlignCenter))
            ed = _ed_item(v_str, Qt.AlignCenter)
            ed.setForeground(QColor("#FBBF24"))
            self.tbl_sk_static.setItem(i, 1, ed)
            self.tbl_sk_static.setItem(i, 2, _ro_item(v_str, Qt.AlignCenter))

    def _on_add_static_data_row(self) -> None:
        r = self.tbl_sk_static.rowCount()
        self.tbl_sk_static.insertRow(r)
        self.tbl_sk_static.setItem(r, 0, _ro_item(f"参数 #{r}", Qt.AlignCenter))
        ed = _ed_item("0", Qt.AlignCenter)
        ed.setForeground(QColor("#FBBF24"))
        self.tbl_sk_static.setItem(r, 1, ed)
        self.tbl_sk_static.setItem(r, 2, _ro_item("新增", Qt.AlignCenter))

    def _on_reset_static_data_table(self) -> None:
        self._fill_static_data_table(self._skill_orig_static)

    def _refresh_skill_level_info_preview(self) -> None:
        rows = self._skill_parsed.get("level_rows") or []
        cols = int(self._skill_parsed.get("level_cols") or 0)
        dmg_scale = float(self.sp_dmg_scale.value())
        scaled_active = abs(dmg_scale - 1.0) > 1e-4

        if not rows or cols <= 0:
            self.lbl_sk_lvl_preview_hdr.setText("[level info] 预览：当前技能无 [level info] 等级成长数据")
            self.tbl_sk_level_info.setRowCount(0)
            return

        show_cols = min(cols, 12)
        show_rows = rows[:20]
        scale_badge = f"（已预览 ×{dmg_scale:g} 倍放大效果，>5 的数值将按倍率放大）" if scaled_active else "（原版数值）"
        self.lbl_sk_lvl_preview_hdr.setText(
            f"[level info] 预览：每级 {cols} 列，共 {len(rows)} 级 {scale_badge}"
        )

        headers = ["等级"] + [f"列{c + 1}" for c in range(show_cols)]
        self.tbl_sk_level_info.setColumnCount(len(headers))
        self.tbl_sk_level_info.setHorizontalHeaderLabels(headers)
        self.tbl_sk_level_info.setColumnWidth(0, 56)
        self.tbl_sk_level_info.setRowCount(len(show_rows))

        for r_idx, chunk in enumerate(show_rows):
            self.tbl_sk_level_info.setItem(r_idx, 0, _ro_item(f"Lv.{r_idx + 1}", Qt.AlignCenter))
            for c_idx in range(show_cols):
                if c_idx < len(chunk):
                    raw_v = float(chunk[c_idx])
                    if scaled_active and raw_v > 5:
                        nv = raw_v * dmg_scale
                        txt = str(int(round(nv))) if raw_v.is_integer() else f"{nv:.2f}"
                        cell = _ro_item(txt, Qt.AlignCenter)
                        cell.setForeground(QColor("#4ADE80"))
                    else:
                        txt = str(int(raw_v)) if raw_v.is_integer() else f"{raw_v:g}"
                        cell = _ro_item(txt, Qt.AlignCenter)
                    self.tbl_sk_level_info.setItem(r_idx, c_idx + 1, cell)
                else:
                    self.tbl_sk_level_info.setItem(r_idx, c_idx + 1, _ro_item("", Qt.AlignCenter))

    def _collect_static_data_override(self) -> Optional[List[float]]:
        cnt = self.tbl_sk_static.rowCount()
        if cnt == 0:
            return None
        vals: List[float] = []
        for r in range(cnt):
            it = self.tbl_sk_static.item(r, 1)
            raw = (it.text() if it else "").strip()
            try:
                value = float(raw)
                if not math.isfinite(value):
                    raise ValueError("non-finite value")
                vals.append(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"静态参数表第 {r + 1} 行（参数 #{r}）：请输入有限数字，当前内容为 {raw!r}") from exc
        if len(vals) == len(self._skill_orig_static) and all(
            abs(a - b) < 1e-6 for a, b in zip(vals, self._skill_orig_static)
        ):
            return None
        return vals

    def _compile_skill_from_cards(self) -> str:
        base = self._skill_base_text or self.ed_skill_raw.toPlainText()
        cd_scale = self.sp_cd_scale.value() if self.chk_cd_scale.isChecked() else None
        cd_fixed_sec = self.sp_cd_fixed_sec.value() if self.chk_cd_fixed.isChecked() else None
        dmg_scale = self.sp_dmg_scale.value()
        static_ov = self._collect_static_data_override()

        return pvf_schema_editor.compile_structured_skill(
            base,
            required_level=self.sp_sk_reqlv.value(),
            maximum_level=self.sp_sk_maxlv.value(),
            cd_scale=cd_scale,
            cd_fixed_sec=cd_fixed_sec,
            mp_zero=self.chk_mp_zero.isChecked(),
            cube_zero=self.chk_cube_zero.isChecked(),
            instant_cast=self.chk_instant_cast.isChecked(),
            damage_scale=dmg_scale if abs(dmg_scale - 1.0) > 1e-4 else None,
            static_data_override=static_ov,
        )

    def _on_reset_skill_cards(self) -> None:
        if not self._skill_base_text:
            self.state.notify("尚未载入任何技能", True)
            return
        self._skill_parsed = pvf_schema_editor.parse_structured_skill(self._skill_base_text)
        self._populate_skill_cards(self._skill_parsed)
        self.ed_skill_raw.setPlainText(self._skill_base_text)
        self.state.notify("已还原该技能的全部原版参数")

    def _on_sync_skill_raw_from_cards(self) -> None:
        if not self._skill_base_text:
            self.state.notify("请先在左侧点击选择一个技能", True)
            return
        try:
            compiled = self._compile_skill_from_cards()
        except ValueError as exc:
            self.state.notify(str(exc), True)
            return
        self.ed_skill_raw.setPlainText(compiled)
        self.state.notify("已根据可视化卡片更新 .skl 源码")

    def _on_preview_skill_source(self) -> None:
        if not self._skill_base_text:
            self.state.notify("请先在左侧点击选择一个技能", True)
            return
        try:
            compiled = self._compile_skill_from_cards()
        except ValueError as exc:
            self.state.notify(str(exc), True)
            return
        self.ed_skill_raw.setPlainText(compiled)
        self.skill_right_tabs.setCurrentIndex(1)
        self.state.notify("已生成最新 .skl 脚本并切换至高级源码预览")

    def _on_reset_skill_source(self) -> None:
        if self._skill_base_text:
            self.ed_skill_raw.setPlainText(self._skill_base_text)
            self.state.notify("已还原技能原始 .skl 源码")

    def _on_stage_skill_from_cards(self) -> None:
        if not self._cur_skill_path or not self._skill_base_text:
            self.state.notify("请先在左侧点击选择一个技能后再入队", True)
            return
        try:
            compiled = self._compile_skill_from_cards()
        except ValueError as exc:
            self.state.notify(str(exc), True)
            return
        self.ed_skill_raw.setPlainText(compiled)
        self._stage_skill_text(compiled, self.btn_stage_skill_visual)

    def _on_stage_skill_from_raw(self) -> None:
        if not self._cur_skill_path:
            self.state.notify("请先在左侧选择并载入一个技能脚本", True)
            return
        txt = self.ed_skill_raw.toPlainText()
        if not txt.strip():
            self.state.notify("技能源码为空", True)
            return
        self._stage_skill_text(txt, self.btn_stage_skill)

    def _stage_skill_text(self, content_text: str, btn: QPushButton) -> None:
        btn.setEnabled(False)
        pvf_path = self._cur_skill_path
        title = f"修改技能：{self._cur_skill_name or pvf_path}"

        def _go() -> dict:
            return pvf_writer.stage_patch(
                pvf_path=pvf_path,
                content_text=content_text,
                patch_type="skill_edit",
                title=title,
                is_binary_script=True,
            )

        def _done(ent: dict) -> None:
            btn.setEnabled(True)
            self.state.notify(f"已生成修改并加入待发布队列：{ent.get('title')}")
            self.refresh_staged_queue()

        def _err(err: str) -> None:
            btn.setEnabled(True)
            self.state.notify(f"技能修改入队失败：{err}", True)

        run_for(self, _go, on_done=_done, on_error=_err)

    # ---- NUT Script Browser & Editor ----

    def _search_nuts(self) -> None:
        q = self.ed_nut_q.text().strip()
        self.btn_nut_search.setEnabled(False)

        def _go() -> List[Dict[str, Any]]:
            return workshop_service.search_nut_scripts(q=q, limit=150)

        def _done(rows: List[Dict[str, Any]]) -> None:
            self.btn_nut_search.setEnabled(True)
            self._nut_rows = rows
            self.lbl_nut_count.setText(f"找到 {len(rows)} 个 .nut 文件")
            self.tbl_nuts.setRowCount(len(rows))
            for r, it in enumerate(rows):
                self.tbl_nuts.setItem(r, 0, _ro_item(str(it.get("pvf_path", ""))))
                self.tbl_nuts.setItem(r, 1, _ro_item(f"{int(it.get('size', 0)):,}", Qt.AlignRight | Qt.AlignVCenter))

        def _err(err: str) -> None:
            self.btn_nut_search.setEnabled(True)
            self.state.notify(f"搜索 NUT 脚本失败：{err}", True)

        run_for(self, _go, key='nuts', on_done=_done, on_error=_err)

    def _on_nut_row_clicked(self, item: QTableWidgetItem) -> None:
        r = item.row()
        if not (0 <= r < len(self._nut_rows)):
            return
        pvf_path = str(self._nut_rows[r].get("pvf_path") or "")
        if not pvf_path:
            return
        self.lbl_nut_cur.setText(f"正在读取 {pvf_path} ...")
        self._cur_nut_path = ""

        def _go() -> Dict[str, Any]:
            return workshop_service.load_nut_script(pvf_path)

        def _done(data: Dict[str, Any]) -> None:
            self._cur_nut_path = str(data.get("pvf_path") or pvf_path)
            tag = " [已暂存修改]" if data.get("is_staged") else ""
            self.lbl_nut_cur.setText(f"当前脚本：{self._cur_nut_path}{tag}")
            self.ed_nut_raw.setPlainText(str(data.get("content") or ""))

        def _err(err: str) -> None:
            self.lbl_nut_cur.setText("读取脚本失败")
            self.state.notify(f"读取 NUT 脚本失败：{err}", True)

        run_for(self, _go, key='nut', on_done=_done, on_error=_err)

    def _on_stage_nut(self) -> None:
        if not self._cur_nut_path:
            self.state.notify("请先选择一个 .nut 脚本", True)
            return
        txt = self.ed_nut_raw.toPlainText()
        pvf_path = self._cur_nut_path
        self.btn_stage_nut.setEnabled(False)

        def _go() -> dict:
            return pvf_writer.stage_patch(
                pvf_path=pvf_path,
                content_text=txt,
                patch_type="nut_edit",
                title=f"修改 NUT：{Path(pvf_path).name}",
                is_binary_script=False,
            )

        def _done(ent: dict) -> None:
            self.btn_stage_nut.setEnabled(True)
            self.state.notify(f"已加入待发布队列：{ent.get('title')}")
            self.refresh_staged_queue()

        def _err(err: str) -> None:
            self.btn_stage_nut.setEnabled(True)
            self.state.notify(f"NUT 脚本入队失败：{err}", True)

        run_for(self, _go, on_done=_done, on_error=_err)

    # ==================== Sub-tab 3: Staged Queue & Publish ====================

    def _build_publish_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 8, 6, 6)
        lay.setSpacing(8)

        # Toolbar
        bar = QFrame()
        bar.setProperty("class", "Card")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 8, 10, 8)
        bl.setSpacing(8)

        self.lbl_queue_summary = QLabel("待发布补丁：0 项")
        self.lbl_queue_summary.setStyleSheet("font-weight: 700; color: #93C5FD;")
        bl.addWidget(self.lbl_queue_summary, 1)

        btn_ref = QPushButton("↻ 刷新队列")
        btn_ref.clicked.connect(self.refresh_staged_queue)
        bl.addWidget(btn_ref)

        btn_rm = QPushButton("🗑️ 移除选中")
        btn_rm.setProperty("variant", "danger")
        btn_rm.clicked.connect(self._on_remove_staged)
        bl.addWidget(btn_rm)

        btn_clr = QPushButton("🧹 清空队列")
        btn_clr.setProperty("variant", "danger")
        btn_clr.clicked.connect(self._on_clear_staged)
        bl.addWidget(btn_clr)
        lay.addWidget(bar)

        # Splitter: Staged table | Content preview
        sp = QSplitter(Qt.Vertical)
        self.tbl_staged = QTableWidget()
        _setup_table(self.tbl_staged, ["类型", "标题", "PVF 目标路径", "编译方式", "更新时间"])
        self.tbl_staged.setColumnWidth(0, 95)
        self.tbl_staged.setColumnWidth(1, 260)
        self.tbl_staged.setColumnWidth(2, 340)
        self.tbl_staged.setColumnWidth(3, 115)
        self.tbl_staged.itemSelectionChanged.connect(self._on_staged_selected)
        sp.addWidget(self.tbl_staged)

        prev_box = QGroupBox("选中补丁内容预览（只读）")
        pl = QVBoxLayout(prev_box)
        self.ed_staged_preview = QPlainTextEdit()
        self.ed_staged_preview.setReadOnly(True)
        self.ed_staged_preview.setFont(_mono_font(9))
        pl.addWidget(self.ed_staged_preview)
        sp.addWidget(prev_box)
        sp.setSizes([320, 180])
        lay.addWidget(sp, 1)

        # Publish panel
        pub_box = QGroupBox("一键打包 Script.pvf 与双端同步")
        pbl = QVBoxLayout(pub_box)
        pbl.setSpacing(8)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(16)
        self.chk_sync_sftp = QCheckBox("自动 SFTP 同步到 CentOS 虚拟机")
        self.chk_sync_sftp.setChecked(True)
        self.chk_restart_srv = QCheckBox("同步后自动重启服务端 (/root/run)")
        self.chk_restart_srv.setChecked(True)
        opt_row.addWidget(self.chk_sync_sftp)
        opt_row.addWidget(self.chk_restart_srv)
        opt_row.addStretch(1)
        pbl.addLayout(opt_row)

        prog_row = QHBoxLayout()
        prog_row.setSpacing(10)
        self.bar_publish = QProgressBar()
        self.bar_publish.setRange(0, 100)
        self.bar_publish.setValue(0)
        self.bar_publish.setFixedHeight(20)
        prog_row.addWidget(self.bar_publish, 1)

        self.btn_publish = QPushButton("🚀 一键打包 Script.pvf 并双端同步")
        self.btn_publish.setProperty("variant", "success")
        self.btn_publish.setMinimumHeight(34)
        self.btn_publish.clicked.connect(self._on_publish_staged)
        prog_row.addWidget(self.btn_publish)
        pbl.addLayout(prog_row)

        self.lbl_publish_log = QLabel("就绪 — 打包前会自动备份当前 Script.pvf 到本地 backups 目录")
        self.lbl_publish_log.setStyleSheet("color: #94A3B8; font-size: 12px;")
        pbl.addWidget(self.lbl_publish_log)

        lay.addWidget(pub_box)
        return page

    def refresh_staged_queue(self) -> None:
        self._request_scope.invalidate("queue_preview")
        self.ed_staged_preview.clear()
        def _go() -> List[Dict[str, Any]]:
            return pvf_writer.list_staged_patches()

        def _done(rows: List[Dict[str, Any]]) -> None:
            self._staged_rows = rows
            cnt = len(rows)
            self.lbl_queue_summary.setText(f"待发布补丁：{cnt} 项")
            self.sub_tabs.setTabText(2, f"🚀 待发布队列与打包同步 ({cnt})" if cnt else "🚀 待发布队列与打包同步")
            self.tbl_staged.setRowCount(cnt)
            for r, it in enumerate(rows):
                ptype = PATCH_TYPE_LABELS.get(str(it.get("patch_type", "")), str(it.get("patch_type", "")))
                mode = "二进制脚本" if it.get("is_binary_script", True) else "明文 CP950"
                self.tbl_staged.setItem(r, 0, _ro_item(ptype, Qt.AlignCenter))
                self.tbl_staged.setItem(r, 1, _ro_item(str(it.get("title", ""))))
                self.tbl_staged.setItem(r, 2, _ro_item(str(it.get("pvf_path", ""))))
                self.tbl_staged.setItem(r, 3, _ro_item(mode, Qt.AlignCenter))
                self.tbl_staged.setItem(r, 4, _ro_item(str(it.get("updated_at", "")), Qt.AlignCenter))
            if cnt == 0:
                self.ed_staged_preview.clear()

        run_for(self, _go, key='queue', on_done=_done, on_error=lambda e: self.state.notify(f"刷新待发布队列失败：{e}", True))

    def _on_staged_selected(self) -> None:
        self._request_scope.invalidate("queue_preview")
        rows = self.tbl_staged.selectionModel().selectedRows()
        if not rows:
            self.ed_staged_preview.clear()
            return
        r = rows[0].row()
        if not (0 <= r < len(self._staged_rows)):
            return
        pvf_path = str(self._staged_rows[r].get("pvf_path") or "")

        def _go() -> str:
            return pvf_writer.get_staged_content(pvf_path) or ""

        run_for(self, _go, key='queue_preview', on_done=lambda txt: self.ed_staged_preview.setPlainText(txt[:30000]))

    def _on_remove_staged(self) -> None:
        rows = self.tbl_staged.selectionModel().selectedRows()
        if not rows:
            self.state.notify("请先选中一条待发布补丁", True)
            return
        r = rows[0].row()
        if not (0 <= r < len(self._staged_rows)):
            return
        pvf_path = str(self._staged_rows[r].get("pvf_path") or "")

        def _go() -> bool:
            return pvf_writer.remove_staged_patch(pvf_path)

        def _done(_ok: bool) -> None:
            self.state.notify(f"已移除补丁：{pvf_path}")
            self.refresh_staged_queue()

        run_for(self, _go, on_done=_done, on_error=lambda e: self.state.notify(f"移除失败：{e}", True))

    def _on_clear_staged(self) -> None:
        if not self._staged_rows:
            self.state.notify("当前队列已为空")
            return
        if not confirm_danger(self, "确认清空队列", f"确定清空全部 {len(self._staged_rows)} 项待发布补丁吗？"):
            return

        def _go() -> None:
            pvf_writer.clear_staged_patches()

        def _done(_res: Any) -> None:
            self.state.notify("已清空待发布队列")
            self.refresh_staged_queue()

        run_for(self, _go, on_done=_done, on_error=lambda e: self.state.notify(f"清空失败：{e}", True))

    def _on_publish_staged(self) -> None:
        if self._publishing:
            self.state.notify("正在打包同步中，请稍候...", True)
            return
        if not self._staged_rows:
            self.state.notify("待发布队列为空，请先在装备或技能工坊加入修改项", True)
            return

        sync_sftp = self.chk_sync_sftp.isChecked()
        restart_srv = self.chk_restart_srv.isChecked() and sync_sftp
        msg = f"即将把 {len(self._staged_rows)} 项修改打包进 Script.pvf（会自动先备份原 PVF）。"
        if sync_sftp:
            msg += "\n同时通过 SFTP 同步至 CentOS 虚拟机"
            if restart_srv:
                msg += "并重启 /root/run 服务端。"
        if not confirm_danger(self, "确认一键打包与发布", msg):
            return

        self._publishing = True
        self.btn_publish.setEnabled(False)
        self.bar_publish.setValue(2)
        self.lbl_publish_log.setText("正在启动打包任务...")
        self.lbl_publish_log.setStyleSheet("color: #93C5FD; font-size: 12px;")
        self._publish_timer.start()

        def _go() -> Dict[str, Any]:
            pvf_writer.publish_staged_patches(sync_to_server=sync_sftp, restart_server=restart_srv)
            return pvf_writer.get_publish_state()

        def _done(final_st: Dict[str, Any]) -> None:
            self._finish_publish_ui(final_st)

        def _err(err: str) -> None:
            self._finish_publish_ui({"stage": "error", "progress": 0, "detail": err, "error": err})

        run_for(self, _go, on_done=_done, on_error=_err)

    def _poll_publish_state(self) -> None:
        st = pvf_writer.get_publish_state()
        pct = int(st.get("progress") or 0)
        detail = str(st.get("detail") or "")
        self.bar_publish.setValue(max(0, min(100, pct)))
        if detail:
            self.lbl_publish_log.setText(detail)

    def _finish_publish_ui(self, st: Dict[str, Any]) -> None:
        self._publish_timer.stop()
        self._publishing = False
        self.btn_publish.setEnabled(True)
        err = str(st.get("error") or "")
        detail = str(st.get("detail") or "")
        pct = int(st.get("progress") or (100 if not err else 0))
        self.bar_publish.setValue(max(0, min(100, pct)))

        if err:
            self.lbl_publish_log.setStyleSheet("color: #F87171; font-size: 12px;")
            self.lbl_publish_log.setText(f"❌ 发布失败：{err}")
            self.state.notify(f"打包同步失败：{err}", True)
        else:
            self.lbl_publish_log.setStyleSheet("color: #4ADE80; font-size: 12px;")
            self.lbl_publish_log.setText(f"✅ {detail or '打包与同步完成'}")
            self.state.notify(detail or "Script.pvf 打包与同步完成")
            self.refresh_staged_queue()
            self.on_refresh_status()

    # ==================== Sub-tab 4: Ops, Snapshots & Client Configs ====================

    def _build_ops_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 8, 6, 6)
        lay.setSpacing(8)

        splitter = QSplitter(Qt.Horizontal)

        # Left column: Status Cards + Memory + Controls + Output Log
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 4, 0)
        ll.setSpacing(8)

        # Port status cards
        grp_st = QGroupBox("服务器与端口实时状态")
        gsl = QVBoxLayout(grp_st)
        gsl.setSpacing(8)

        st_top = QHBoxLayout()
        self.lbl_ops_host = QLabel("主机：--  ｜  df_ 进程：--")
        self.lbl_ops_host.setStyleSheet("color: #93C5FD; font-weight: 600;")
        st_top.addWidget(self.lbl_ops_host, 1)
        self.btn_ops_refresh = QPushButton("↻ 刷新状态")
        self.btn_ops_refresh.clicked.connect(self._refresh_server_status)
        st_top.addWidget(self.btn_ops_refresh)
        gsl.addLayout(st_top)

        grid = QGridLayout()
        grid.setSpacing(6)
        card_specs = [
            ("vm_running", "VMware"),
            ("ssh_22", "SSH"),
            ("mysql_3306", "MySQL"),
            ("bridge_7000", "网关"),
            ("channel_7001", "频道"),
            ("cain01_10011", "一区"),
            ("cain05_10056", "五区"),
        ]
        for idx, (key, label) in enumerate(card_specs):
            card = QFrame()
            card.setProperty("class", "Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(8, 6, 8, 6)
            cl.setSpacing(2)
            t = QLabel(label)
            t.setToolTip(key)
            t.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: 600;")
            v = QLabel("○ 检测中")
            v.setStyleSheet("color: #FBBF24; font-weight: 700; font-size: 12px;")
            cl.addWidget(t)
            cl.addWidget(v)
            self._port_cards[key] = v
            grid.addWidget(card, idx // 4, idx % 4)
        gsl.addLayout(grid)

        self.ed_mem_info = QPlainTextEdit()
        self.ed_mem_info.setReadOnly(True)
        self.ed_mem_info.setFont(_mono_font(9))
        self.ed_mem_info.setMaximumHeight(44)
        self.ed_mem_info.setPlaceholderText("虚拟机内存与 Swap 占用信息...")
        gsl.addWidget(self.ed_mem_info)
        ll.addWidget(grp_st)

        # Control Buttons
        grp_ctrl = QGroupBox("虚拟机、DNF 服务端与客户端快捷控制")
        gcl = QVBoxLayout(grp_ctrl)
        gcl.setSpacing(7)

        r1 = QHBoxLayout()
        r1.setSpacing(6)
        btn_vm_start = QPushButton("▶ 启动虚拟机")
        btn_vm_start.setProperty("variant", "success")
        btn_vm_start.clicked.connect(lambda: self._run_vm_control("start", "启动虚拟机"))

        btn_vm_suspend = QPushButton("⏸ 挂起")
        btn_vm_suspend.clicked.connect(lambda: self._run_vm_control("suspend", "挂起虚拟机"))

        btn_vm_stop = QPushButton("⏹ 软关机")
        btn_vm_stop.setProperty("variant", "danger")
        btn_vm_stop.clicked.connect(lambda: self._run_vm_control("stop", "虚拟机软关机", confirm=True))
        r1.addWidget(btn_vm_start)
        r1.addWidget(btn_vm_suspend)
        r1.addWidget(btn_vm_stop)
        gcl.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(6)
        btn_dnf_restart = QPushButton("🔄 重启 DNF")
        btn_dnf_restart.setProperty("variant", "accent")
        btn_dnf_restart.clicked.connect(lambda: self._run_server_control("restart_dnf", "重启 DNF 服务端", confirm=True))

        btn_dnf_stop = QPushButton("🛑 停止 DNF")
        btn_dnf_stop.setProperty("variant", "danger")
        btn_dnf_stop.clicked.connect(lambda: self._run_server_control("stop_dnf", "停止 DNF 服务端", confirm=True))

        btn_dnf_log = QPushButton("📄 查看日志")
        btn_dnf_log.clicked.connect(lambda: self._run_server_control("tail_log", "查看启动日志", confirm=False))
        r2.addWidget(btn_dnf_restart)
        r2.addWidget(btn_dnf_stop)
        r2.addWidget(btn_dnf_log)
        gcl.addLayout(r2)

        r3 = QHBoxLayout()
        r3.setSpacing(6)
        btn_launch_dof = QPushButton("▶ 启动 DOFLogin")
        btn_launch_dof.setProperty("variant", "success")
        btn_launch_dof.clicked.connect(self._on_launch_dof)

        btn_reindex = QPushButton("🔄 重新解析 Script.pvf")
        btn_reindex.setProperty("variant", "primary")
        btn_reindex.clicked.connect(self.on_reindex_pvf)
        r3.addWidget(btn_launch_dof)
        r3.addWidget(btn_reindex)
        gcl.addLayout(r3)
        ll.addWidget(grp_ctrl)

        # Ops log output
        grp_log = QGroupBox("运维命令输出 / 服务端日志 (/tmp/dnf_run.log)")
        gll = QVBoxLayout(grp_log)
        self.ed_ops_log = QPlainTextEdit()
        self.ed_ops_log.setReadOnly(True)
        self.ed_ops_log.setFont(_mono_font(9))
        self.ed_ops_log.setPlaceholderText("点击「查看日志」或执行运维控制命令后，输出将在此显示...")
        gll.addWidget(self.ed_ops_log)
        ll.addWidget(grp_log, 1)

        splitter.addWidget(left)

        # Right column: Backups + Client Config Online Editor
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(4, 0, 0, 0)
        rl.setSpacing(8)

        # Backups
        grp_bak = QGroupBox("数据快照与 Script.pvf 备份")
        gbl = QVBoxLayout(grp_bak)
        gbl.setSpacing(6)

        bak_bar = QHBoxLayout()
        bak_bar.setSpacing(6)
        self.btn_bak_mysql = QPushButton("备份数据库")
        self.btn_bak_mysql.setProperty("variant", "primary")
        self.btn_bak_mysql.clicked.connect(lambda: self._on_create_backup("mysql"))

        self.btn_bak_pvf = QPushButton("备份 PVF")
        self.btn_bak_pvf.setProperty("variant", "accent")
        self.btn_bak_pvf.clicked.connect(lambda: self._on_create_backup("pvf"))

        btn_bak_ref = QPushButton("↻ 刷新")
        btn_bak_ref.clicked.connect(self._refresh_backups)

        bak_bar.addWidget(self.btn_bak_mysql)
        bak_bar.addWidget(self.btn_bak_pvf)
        bak_bar.addStretch(1)
        bak_bar.addWidget(btn_bak_ref)
        gbl.addLayout(bak_bar)

        self.tbl_backups = QTableWidget()
        _setup_table(self.tbl_backups, ["备份文件名", "大小 (MB)", "创建时间"])
        self.tbl_backups.setColumnWidth(0, 260)
        self.tbl_backups.setColumnWidth(1, 90)
        self.tbl_backups.setMaximumHeight(210)
        gbl.addWidget(self.tbl_backups)
        rl.addWidget(grp_bak)

        # Client Config Online Editor
        grp_cfg = QGroupBox("客户端配置文件在线编辑器")
        gcfg = QVBoxLayout(grp_cfg)
        gcfg.setSpacing(6)

        cfg_bar = QHBoxLayout()
        cfg_bar.setSpacing(8)
        self.cb_client_cfg = QComboBox()
        for fn in ("DNF.toml", "HUD.ini", "exslotequemblem.ini"):
            self.cb_client_cfg.addItem(fn, fn)
        self.cb_client_cfg.currentIndexChanged.connect(self._on_client_cfg_selected)
        cfg_bar.addWidget(QLabel("配置文件:"))
        cfg_bar.addWidget(self.cb_client_cfg, 1)
        gcfg.addLayout(cfg_bar)
        cfg_actions = QHBoxLayout()
        cfg_actions.addStretch(1)

        btn_cfg_reload = QPushButton("↻ 重读")
        btn_cfg_reload.clicked.connect(self._load_client_configs)
        cfg_actions.addWidget(btn_cfg_reload)

        self.btn_cfg_save = QPushButton("💾 保存配置")
        self.btn_cfg_save.setProperty("variant", "success")
        self.btn_cfg_save.clicked.connect(self._on_save_client_cfg)
        cfg_actions.addWidget(self.btn_cfg_save)
        gcfg.addLayout(cfg_actions)

        self.ed_client_cfg = QPlainTextEdit()
        self.ed_client_cfg.setFont(_mono_font(10))
        self.ed_client_cfg.setPlaceholderText("正在读取客户端配置文件...")
        gcfg.addWidget(self.ed_client_cfg, 1)
        rl.addWidget(grp_cfg, 1)

        splitter.addWidget(right)
        splitter.setSizes([600, 580])
        lay.addWidget(splitter, 1)
        return page

    # ==================== Ops & Config Async Methods ====================

    def refresh_ops(self) -> None:
        """Refresh only the active workflow; entering the designer needs no SSH call."""
        self._on_subtab_changed(self.sub_tabs.currentIndex())

    def _refresh_server_status(self) -> None:
        if self._server_status_pending:
            return
        self._server_status_pending = True
        self.btn_ops_refresh.setEnabled(False)

        def _go() -> Dict[str, Any]:
            return studio_service.get_server_status()

        def _done(st: Dict[str, Any]) -> None:
            self._server_status_pending = False
            self.btn_ops_refresh.setEnabled(True)
            host = st.get("host") or "--"
            procs = int(st.get("df_processes") or 0)
            self.lbl_ops_host.setText(f"主机：{host}  ｜  df_ 游戏进程：{procs}")

            ports = st.get("ports") or {}
            status_map = {
                "vm_running": bool(st.get("vm_running")),
                "ssh_22": bool(ports.get("ssh_22")),
                "mysql_3306": bool(ports.get("mysql_3306")),
                "bridge_7000": bool(ports.get("bridge_7000")),
                "channel_7001": bool(ports.get("channel_7001")),
                "cain01_10011": bool(ports.get("cain01_10011")),
                "cain05_10056": bool(ports.get("cain05_10056")),
            }
            for k, ok in status_map.items():
                lbl = self._port_cards.get(k)
                if lbl is not None:
                    if ok:
                        lbl.setText("● 在线")
                        lbl.setStyleSheet("color: #4ADE80; font-weight: 700; font-size: 12px;")
                    else:
                        lbl.setText("○ 离线")
                        lbl.setStyleSheet("color: #F87171; font-weight: 700; font-size: 12px;")

            self.ed_mem_info.setPlainText(str(st.get("memory") or "（SSH 未连接，无法获取内存信息）"))

        def _err(err: str) -> None:
            self._server_status_pending = False
            self.btn_ops_refresh.setEnabled(True)
            self.state.notify(f"刷新服务器状态失败：{err}", True)

        run_for(self, _go, key='server_status', on_done=_done, on_error=_err)

    def _run_vm_control(self, action: str, title: str, confirm: bool = False) -> None:
        if confirm and not confirm_danger(self, f"确认{title}", f"确定执行【{title}】操作吗？"):
            return
        self.state.notify(f"正在执行：{title}...")

        def _go() -> str:
            return studio_service.vm_control(action)

        def _done(out: str) -> None:
            self.ed_ops_log.setPlainText(f"[{title}]\n{out}")
            self.state.notify(f"{title}已完成")
            self._refresh_server_status()
            self.on_refresh_status()

        run_for(self, _go, on_done=_done, on_error=lambda e: self.state.notify(f"{title}失败：{e}", True))

    def _run_server_control(self, action: str, title: str, confirm: bool = False) -> None:
        if confirm and not confirm_danger(self, f"确认{title}", f"确定执行【{title}】吗？在线玩家将会断线。"):
            return
        self.state.notify(f"正在执行：{title}...")

        def _go() -> str:
            return studio_service.server_control(action)

        def _done(out: str) -> None:
            self.ed_ops_log.setPlainText(out or f"[{title}] 执行完成")
            self.state.notify(f"{title}完成")
            if action != "tail_log":
                self._refresh_server_status()
                self.on_refresh_status()

        run_for(self, _go, on_done=_done, on_error=lambda e: self.state.notify(f"{title}失败：{e}", True))

    def _on_launch_dof(self) -> None:
        run_for(self,
            studio_service.launch_dof_login,
            on_done=lambda msg: self.state.notify(msg),
            on_error=lambda err: self.state.notify(f"启动登录器失败：{err}", True),
        )

    def _refresh_backups(self) -> None:
        def _go() -> List[Dict[str, Any]]:
            return studio_service.list_backups()

        def _done(rows: List[Dict[str, Any]]) -> None:
            self.tbl_backups.setRowCount(len(rows))
            for r, it in enumerate(rows):
                self.tbl_backups.setItem(r, 0, _ro_item(str(it.get("name", ""))))
                self.tbl_backups.setItem(r, 1, _ro_item(f"{it.get('size_mb', 0):.2f}", Qt.AlignRight | Qt.AlignVCenter))
                self.tbl_backups.setItem(r, 2, _ro_item(str(it.get("mtime", "")), Qt.AlignCenter))

        run_for(self, _go, key='backups', on_done=_done, on_error=lambda e: self.state.notify(f"读取备份列表失败：{e}", True))

    def _on_create_backup(self, target: str) -> None:
        label = "MySQL 数据库" if target == "mysql" else "Script.pvf"
        self.btn_bak_mysql.setEnabled(False)
        self.btn_bak_pvf.setEnabled(False)
        self.state.notify(f"正在备份 {label}，请稍候...")

        def _go() -> Dict[str, Any]:
            return studio_service.create_backup(target)

        def _done(res: Dict[str, Any]) -> None:
            self.btn_bak_mysql.setEnabled(True)
            self.btn_bak_pvf.setEnabled(True)
            self.state.notify(f"备份成功：{res.get('file')}（{res.get('size_mb')} MB）")
            self._refresh_backups()

        def _err(err: str) -> None:
            self.btn_bak_mysql.setEnabled(True)
            self.btn_bak_pvf.setEnabled(True)
            self.state.notify(f"备份 {label} 失败：{err}", True)

        run_for(self, _go, on_done=_done, on_error=_err)

    def _load_client_configs(self) -> None:
        def _go() -> Dict[str, str]:
            return studio_service.read_client_configs()

        def _done(cfgs: Dict[str, str]) -> None:
            if self._active_client_cfg and self.ed_client_cfg.document().isModified():
                self._client_config_drafts[self._active_client_cfg] = self.ed_client_cfg.toPlainText()
            self._client_configs = cfgs or {}
            cur_name = self.cb_client_cfg.currentData()
            self.cb_client_cfg.blockSignals(True)
            self.cb_client_cfg.clear()
            base_names = ["DNF.toml", "HUD.ini", "exslotequemblem.ini"]
            all_names = list(base_names)
            for k in self._client_configs.keys():
                if k not in all_names:
                    all_names.append(k)
            for fn in all_names:
                suffix = "" if fn in self._client_configs else " (未找到)"
                self.cb_client_cfg.addItem(f"{fn}{suffix}", fn)
            idx = self.cb_client_cfg.findData(cur_name)
            self.cb_client_cfg.setCurrentIndex(idx if idx >= 0 else 0)
            self.cb_client_cfg.blockSignals(False)
            self._on_client_cfg_selected()

        run_for(self, _go, key='client_configs', on_done=_done, on_error=lambda e: self.state.notify(f"读取客户端配置失败：{e}", True))

    def _on_client_cfg_selected(self) -> None:
        if self._active_client_cfg and self.ed_client_cfg.document().isModified():
            self._client_config_drafts[self._active_client_cfg] = self.ed_client_cfg.toPlainText()
        fn = str(self.cb_client_cfg.currentData() or "")
        self._active_client_cfg = fn
        if fn in self._client_config_drafts:
            self.ed_client_cfg.setPlainText(self._client_config_drafts[fn])
            self.ed_client_cfg.document().setModified(True)
        elif fn in self._client_configs:
            self.ed_client_cfg.setPlainText(self._client_configs[fn])
        else:
            self.ed_client_cfg.setPlainText("")
            self.ed_client_cfg.setPlaceholderText(f"客户端目录中未找到 {fn}，保存后将自动创建。")

    def _on_save_client_cfg(self) -> None:
        fn = str(self.cb_client_cfg.currentData() or "")
        if not fn:
            self.state.notify("未选择配置文件", True)
            return
        content = self.ed_client_cfg.toPlainText()
        self.btn_cfg_save.setEnabled(False)

        def _go() -> None:
            studio_service.save_client_config(fn, content)

        def _done(_res: Any) -> None:
            self.btn_cfg_save.setEnabled(True)
            self._client_configs[fn] = content
            if self._active_client_cfg == fn and self.ed_client_cfg.toPlainText() == content:
                self.ed_client_cfg.document().setModified(False)
                self._client_config_drafts.pop(fn, None)
            self.state.notify(f"已保存客户端配置文件：{fn}")

        def _err(err: str) -> None:
            self.btn_cfg_save.setEnabled(True)
            self.state.notify(f"保存 {fn} 失败：{err}", True)

        run_for(self, _go, on_done=_done, on_error=_err)
