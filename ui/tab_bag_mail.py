"""
Tab: Unified Character Bag, Equipment, Avatar, Creature & Mailbox Manager.
Supports rich DNF dark-gold hover tooltips, async NPK icons, multi-select batch delete,
in-place restricted attribute editing (grade/durability/upgrade/forge/amplify/count/gold),
and one-click cleanup actions.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.components.async_requests import RequestScope, run_for
from ui.components.tables import fit_page_content
from ui.components.tables import readonly_item as _ro_item, configure_table as _configure_table
from ui.components.icon_loader import get_icon_loader
from ui.components.item_options import populate_amplify_combo, populate_grade_combo
from ui.components.dialogs import make_scroll_body, style_dialog
from core.studio_service import AMPLIFY_OPTION_NAMES, studio_service
from ui.theme import RARITY_HEX, rarity_qcolor
from ui.widgets import AppState, confirm_danger, format_dnf_tooltip_html

SPACE_LABELS: Dict[str, str] = {
    "equipslot": "已穿戴装备栏 (equipslot)",
    "inventory": "普通背包 (inventory)",
    "postal": "未领取邮箱 (postal)",
}






def _format_amplify_text(amp_opt: int, amp_val: int) -> str:
    if amp_opt > 0 and amp_val > 0:
        lbl = AMPLIFY_OPTION_NAMES.get(amp_opt, f"红字#{amp_opt}")
        short = lbl.replace("异次元", "")
        return f"{short}+{amp_val}"
    return "-"


def _format_forge_amp_text(forge: int, amp_opt: int, amp_val: int) -> str:
    parts: List[str] = []
    if forge > 0:
        parts.append(f"锻造+{forge}")
    amp_txt = _format_amplify_text(amp_opt, amp_val)
    if amp_txt != "-":
        parts.append(amp_txt)
    return " / ".join(parts) if parts else "-"


class ItemEditDialog(QDialog):
    """
    Smart restricted attribute editor for equipment, stackable items, and unclaimed mail.
    - Equipment: ONLY grade, durability, upgrade (0-31), forge (0-8), amplify type/value (+ gold for mail).
    - Stackable: ONLY count (+ gold for mail) + quick Delete shortcut.
    - Avatar/Creature mail: ONLY gold + quick Delete shortcut.
    """

    def __init__(
        self,
        *,
        state: AppState,
        charac_no: int,
        uid: int,
        space: str,  # "equipslot" | "inventory" | "postal"
        item: Dict[str, Any],
        icon: Optional[QIcon] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._request_scope = RequestScope(self)
        self.state = state
        self.charac_no = charac_no
        self.uid = uid
        self.space = space
        self.item = dict(item)
        self._busy = False

        self.is_postal = space == "postal"
        self.is_av_or_cre = self.is_postal and bool(
            int(item.get("avata_flag") or 0) or int(item.get("creature_flag") or 0)
        )
        self.is_equipment = (not self.is_av_or_cre) and bool(item.get("is_equipment"))

        title_kind = "编辑邮件附件" if self.is_postal else ("编辑装备属性" if self.is_equipment else "编辑消耗品/材料数量")
        self.setWindowTitle(f"{title_kind} — {item.get('name', '')}")
        self.setMinimumWidth(460)

        self._build_ui(icon)
        style_dialog(self, preferred=(560, 560 if self.is_equipment else 380), minimum=(460, 300))

    def _build_ui(self, icon: Optional[QIcon]) -> None:
        root = QVBoxLayout(self)
        scroll, _body, lay = make_scroll_body(self)
        root.addWidget(scroll, 1)

        # Header summary card
        hdr = QFrame()
        hdr.setProperty("class", "Card")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(12, 10, 12, 10)
        hl.setSpacing(10)

        lbl_ic = QLabel()
        lbl_ic.setFixedSize(36, 36)
        lbl_ic.setAlignment(Qt.AlignCenter)
        lbl_ic.setStyleSheet("background: #0A0E17; border: 1px solid #2A3854; border-radius: 6px;")
        if icon is not None and not icon.isNull():
            lbl_ic.setPixmap(icon.pixmap(30, 30))
        else:
            lbl_ic.setText("📦")
        hl.addWidget(lbl_ic)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        rar = int(self.item.get("rarity") or 0)
        rhex = RARITY_HEX.get(rar, "#E8EEF9")
        lbl_name = QLabel(str(self.item.get("name") or f"物品#{self.item.get('item_id', '')}"))
        lbl_name.setTextFormat(Qt.PlainText)
        lbl_name.setWordWrap(True)
        lbl_name.setStyleSheet(f"font-size: 14px; font-weight: 700; color: {rhex}; background: transparent;")
        lbl_name.setToolTip(format_dnf_tooltip_html(self.item))
        info_col.addWidget(lbl_name)

        loc_txt = (
            f"邮件 postal_id={self.item.get('postal_id')}"
            if self.is_postal
            else f"{SPACE_LABELS.get(self.space, self.space)} · 槽位 #{self.item.get('slot')}"
        )
        lbl_meta = QLabel(f"ID: {self.item.get('item_id')}  |  {loc_txt}")
        lbl_meta.setWordWrap(True)
        lbl_meta.setStyleSheet("font-size: 12px; color: #94A3B8; background: transparent;")
        info_col.addWidget(lbl_meta)
        hl.addLayout(info_col, 1)
        lay.addWidget(hdr)

        # Restricted parameter form
        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)

        self.cb_grade: Optional[QComboBox] = None
        self.sp_endurance: Optional[QSpinBox] = None
        self.sp_upgrade: Optional[QSpinBox] = None
        self.sp_forge: Optional[QSpinBox] = None
        self.cb_amp_opt: Optional[QComboBox] = None
        self.sp_amp_val: Optional[QSpinBox] = None
        self.sp_count: Optional[QSpinBox] = None
        self.sp_gold: Optional[QSpinBox] = None

        if self.is_equipment:
            self.cb_grade = QComboBox()
            populate_grade_combo(self.cb_grade, studio_service.get_grade_presets())
            self.cb_grade.insertItem(0, "保持不变", "")
            self.cb_grade.setCurrentIndex(0)
            form.addRow("装备品级:", self.cb_grade)

            self.sp_endurance = QSpinBox()
            self.sp_endurance.setRange(0, 999)
            self.sp_endurance.setValue(max(0, min(999, int(self.item.get("endurance") or 0))))
            form.addRow("耐久度:", self.sp_endurance)

            self.sp_upgrade = QSpinBox()
            self.sp_upgrade.setRange(0, 31)
            self.sp_upgrade.setPrefix("+")
            self.sp_upgrade.setValue(max(0, min(31, int(self.item.get("upgrade") or 0))))
            form.addRow("强化等级 (0-31):", self.sp_upgrade)

            self.sp_forge = QSpinBox()
            self.sp_forge.setRange(0, 8)
            self.sp_forge.setPrefix("锻造 +")
            self.sp_forge.setValue(max(0, min(8, int(self.item.get("forge") or 0))))
            form.addRow("锻造等级 (0-8):", self.sp_forge)

            self.cb_amp_opt = QComboBox()
            cur_amp_opt = int(self.item.get("amplify_option") or 0)
            populate_amplify_combo(self.cb_amp_opt)
            self.cb_amp_opt.setCurrentIndex(max(0, self.cb_amp_opt.findData(cur_amp_opt)))
            form.addRow("红字增幅类型:", self.cb_amp_opt)

            self.sp_amp_val = QSpinBox()
            self.sp_amp_val.setRange(0, 65535)
            self.sp_amp_val.setValue(max(0, min(65535, int(self.item.get("amplify_value") or 0))))
            self.sp_amp_val.setEnabled(cur_amp_opt > 0)
            self.cb_amp_opt.currentIndexChanged.connect(self._on_amp_opt_changed)
            form.addRow("红字增幅数值:", self.sp_amp_val)
        elif self.is_av_or_cre:
            lbl_note = QLabel("时装 / 宠物邮件不可修改装备强化属性，仅支持修改随信金币或直接删除此邮件。")
            lbl_note.setWordWrap(True)
            lbl_note.setStyleSheet("color: #FBBF24; font-size: 12px;")
            lay.addWidget(lbl_note)
        else:
            self.sp_count = QSpinBox()
            self.sp_count.setRange(1, 999999)
            self.sp_count.setValue(max(1, min(999999, int(self.item.get("count") or 1))))
            form.addRow("物品数量:", self.sp_count)

        if self.is_postal:
            self.sp_gold = QSpinBox()
            self.sp_gold.setRange(0, 2_000_000_000)
            self.sp_gold.setSingleStep(100000)
            self.sp_gold.setValue(max(0, min(2_000_000_000, int(self.item.get("gold") or 0))))
            form.addRow("随信金币:", self.sp_gold)

        lay.addLayout(form)

        # Safety hint
        hint_text = (
            "提示：修改未领取邮件后，在游戏内小退重进邮箱即可看到最新属性。"
            if self.is_postal
            else "提示：修改背包/已穿戴装备需角色先退到「选择频道」界面，避免被服务端内存缓存覆盖。"
        )
        lbl_hint = QLabel(hint_text)
        lbl_hint.setWordWrap(True)
        lbl_hint.setStyleSheet("color: #8A9BB8; font-size: 11.5px;")
        lay.addWidget(lbl_hint)

        self.lbl_error = QLabel("")
        self.lbl_error.setWordWrap(True)
        self.lbl_error.setStyleSheet("color: #F87171; font-size: 12px; font-weight: 600;")
        self.lbl_error.setVisible(False)
        lay.addWidget(self.lbl_error)
        lay.addStretch(1)

        # Footer action buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        del_label = "🗑️ 删除此邮件" if self.is_postal else "🗑️ 删除此物品"
        self.btn_delete = QPushButton(del_label)
        self.btn_delete.setProperty("variant", "danger")
        self.btn_delete.clicked.connect(self._on_delete)
        btn_row.addWidget(self.btn_delete)

        btn_row.addStretch(1)

        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("💾 保存修改")
        self.btn_save.setProperty("variant", "primary")
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self._on_save)
        btn_row.addWidget(self.btn_save)

        root.addLayout(btn_row)

    def _on_amp_opt_changed(self) -> None:
        if not self.cb_amp_opt or not self.sp_amp_val:
            return
        opt = int(self.cb_amp_opt.currentData() or 0)
        self.sp_amp_val.setEnabled(opt > 0)
        if opt == 0:
            self.sp_amp_val.setValue(0)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.btn_save.setEnabled(not busy)
        self.btn_delete.setEnabled(not busy)
        self.btn_cancel.setEnabled(not busy)

    def _on_save(self) -> None:
        if self._busy:
            return
        self.lbl_error.setVisible(False)

        kwargs: Dict[str, Any] = {}
        if self.is_equipment:
            grade_val = str(self.cb_grade.currentData() or "") if self.cb_grade else ""
            amp_opt = int(self.cb_amp_opt.currentData() or 0) if self.cb_amp_opt else 0
            amp_val = int(self.sp_amp_val.value()) if (self.sp_amp_val and amp_opt > 0) else 0
            kwargs.update(
                {
                    "grade": grade_val or None,
                    "endurance": int(self.sp_endurance.value()) if self.sp_endurance else None,
                    "upgrade": int(self.sp_upgrade.value()) if self.sp_upgrade else None,
                    "forge": int(self.sp_forge.value()) if self.sp_forge else None,
                    "amplify_option": amp_opt,
                    "amplify_value": amp_val,
                }
            )
        elif not self.is_av_or_cre:
            kwargs["count"] = int(self.sp_count.value()) if self.sp_count else 1

        if self.is_postal and self.sp_gold is not None:
            kwargs["gold"] = int(self.sp_gold.value())

        self._set_busy(True)

        if self.is_postal:
            pid = int(self.item["postal_id"])

            def _run() -> str:
                return studio_service.edit_postal_mail(pid, **kwargs)
        else:
            slot = int(self.item["slot"])

            def _run() -> str:
                return studio_service.edit_inventory_slot(
                    self.charac_no,
                    self.uid,
                    self.space,
                    slot,
                    **kwargs,
                )

        def _done(msg: str) -> None:
            self._set_busy(False)
            self.state.notify(msg)
            self.accept()

        def _err(err: str) -> None:
            self._set_busy(False)
            self.lbl_error.setText(err)
            self.lbl_error.setVisible(True)
            self.state.notify(err, True)

        run_for(self, _run, on_done=_done, on_error=_err)

    def _on_delete(self) -> None:
        if self._busy:
            return
        name = str(self.item.get("name") or f"物品#{self.item.get('item_id', '')}")
        if self.is_postal:
            pid = int(self.item["postal_id"])
            if not confirm_danger(
                self,
                "确认删除邮件",
                f"确定永久删除邮件 #{pid}（{name}）吗？\n删除后无法恢复。",
            ):
                return

            def _run() -> str:
                return studio_service.delete_postal_ids([pid])
        else:
            slot = int(self.item["slot"])
            if not confirm_danger(
                self,
                "确认删除物品",
                f"确定永久删除【{name}】（槽位 #{slot}）吗？\n注意：角色须退到选择频道界面，删除后不可恢复。",
            ):
                return

            def _run() -> str:
                return studio_service.delete_inventory_slots(self.charac_no, self.uid, self.space, [slot])

        self.lbl_error.setVisible(False)
        self._set_busy(True)

        def _done(msg: str) -> None:
            self._set_busy(False)
            self.state.notify(msg)
            self.accept()

        def _err(err: str) -> None:
            self._set_busy(False)
            self.lbl_error.setText(err)
            self.lbl_error.setVisible(True)
            self.state.notify(err, True)

        run_for(self, _run, on_done=_done, on_error=_err)


class BagMailTab(QWidget):
    """Unified character equipment, bag, avatar, creature, and unclaimed mailbox inspector & editor."""

    def __init__(
        self,
        state: AppState,
        on_reload_all: Callable[[], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._request_scope = RequestScope(self)
        self.state = state
        self.on_reload_all = on_reload_all
        self._loaded_charac_no: Optional[int] = None

        self._equipped_rows: List[Dict[str, Any]] = []
        self._inventory_rows: List[Dict[str, Any]] = []
        self._inventory_filtered: List[Dict[str, Any]] = []
        self._avatar_rows: List[Dict[str, Any]] = []
        self._creature_rows: List[Dict[str, Any]] = []
        self._mail_rows: List[Dict[str, Any]] = []

        self._icon_tokens: Dict[str, int] = {
            "equipslot": 0,
            "inventory": 0,
            "avatars": 0,
            "creatures": 0,
            "mails": 0,
        }

        self._build_ui()
        fit_page_content(self)
        self.state.selection_changed.connect(self._on_selection_changed)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(8)

        # ---- Top control & quick cleanup bar ----
        top_card = QFrame()
        top_card.setProperty("class", "Card")
        tcl = QVBoxLayout(top_card)
        tcl.setContentsMargins(10, 8, 10, 8)
        tcl.setSpacing(8)

        row1 = QHBoxLayout()
        row1.setSpacing(10)
        self.btn_refresh = QPushButton("↻ 刷新角色物品")
        self.btn_refresh.setProperty("variant", "primary")
        self.btn_refresh.clicked.connect(self.refresh_current)
        row1.addWidget(self.btn_refresh)

        self.lbl_money = QLabel("💰 角色金币：--")
        self.lbl_money.setStyleSheet("font-weight: 700; color: #FBBF24; padding: 0 6px;")
        row1.addWidget(self.lbl_money)

        self.lbl_summary = QLabel("未加载角色数据 — 请先在顶部选择目标角色")
        self.lbl_summary.setStyleSheet("color: #94A3B8; font-size: 12px;")
        row1.addWidget(self.lbl_summary, 1)
        tcl.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        lbl_clean = QLabel("快捷清理（均需二次确认）：")
        lbl_clean.setStyleSheet("color: #CBD5E1; font-weight: 600; font-size: 12px;")
        row2.addWidget(lbl_clean)

        self.btn_clear_av_keep_aura = QPushButton("👗 清时装(保留光环)")
        self.btn_clear_av_keep_aura.setProperty("variant", "accent")
        self.btn_clear_av_keep_aura.setToolTip("清空当前角色时装栏，自动保留所有光环装扮（需角色退到选择频道界面）")
        self.btn_clear_av_keep_aura.clicked.connect(
            lambda: self._run_cleanup_action(
                "clear_avatar_keep_aura",
                "确认清理时装（保留光环）",
                "确定清空当前角色的所有时装（自动保留光环装扮）吗？\n\n注意：角色须先退到「选择频道」界面，操作不可撤销。",
                self.btn_clear_av_keep_aura,
            )
        )
        row2.addWidget(self.btn_clear_av_keep_aura)

        self.btn_clear_unworn_av = QPushButton("清未穿戴时装")
        self.btn_clear_unworn_av.setToolTip("仅清理未穿戴在身上的时装背包（slot >= 10）")
        self.btn_clear_unworn_av.clicked.connect(
            lambda: self._run_cleanup_action(
                "clear_avatar",
                "确认清理未穿戴时装",
                "确定清空当前角色背包中所有未穿戴的时装（slot >= 10）吗？\n\n注意：角色须先退到「选择频道」界面，操作不可撤销。",
                self.btn_clear_unworn_av,
            )
        )
        row2.addWidget(self.btn_clear_unworn_av)

        self.btn_clear_bag = QPushButton("清空普通包裹")
        self.btn_clear_bag.setProperty("variant", "danger")
        self.btn_clear_bag.clicked.connect(
            lambda: self._run_cleanup_action(
                "clear_bag",
                "确认清空普通包裹",
                "高危操作：确定清空当前角色的整个普通背包（inventory）吗？\n\n注意：角色须先退到「选择频道」界面，清空后无法恢复！",
                self.btn_clear_bag,
            )
        )
        row2.addWidget(self.btn_clear_bag)

        self.btn_clear_creature = QPushButton("清空宠物栏")
        self.btn_clear_creature.setProperty("variant", "danger")
        self.btn_clear_creature.clicked.connect(
            lambda: self._run_cleanup_action(
                "clear_creature",
                "确认清空宠物栏",
                "确定清空当前角色的宠物栏（creature_items）吗？\n\n注意：角色须先退到「选择频道」界面，操作不可撤销。",
                self.btn_clear_creature,
            )
        )
        row2.addWidget(self.btn_clear_creature)

        self.btn_clear_postal = QPushButton("清空邮箱")
        self.btn_clear_postal.setProperty("variant", "danger")
        self.btn_clear_postal.clicked.connect(
            lambda: self._run_cleanup_action(
                "clear_postal",
                "确认清空角色邮箱",
                "确定永久删除当前角色邮箱中的所有未领取邮件与信件记录吗？\n此操作不可恢复。",
                self.btn_clear_postal,
            )
        )
        row2.addWidget(self.btn_clear_postal)

        row2.addStretch(1)
        tcl.addLayout(row2)
        root.addWidget(top_card)

        # ---- Inner #SubTabs with 5 crisp tables ----
        self.sub_tabs = QTabWidget()
        self.sub_tabs.setObjectName("SubTabs")

        self.sub_tabs.addTab(self._build_equipped_tab(), "⚔️ 已穿戴装备 (equipslot)")
        self.sub_tabs.addTab(self._build_inventory_tab(), "🎒 普通背包与消耗品 (inventory)")
        self.sub_tabs.addTab(self._build_avatars_tab(), "👗 时装栏 (user_items)")
        self.sub_tabs.addTab(self._build_creatures_tab(), "🐾 宠物栏 (creature_items)")
        self.sub_tabs.addTab(self._build_mails_tab(), "📬 未领取邮箱 (postal)")

        root.addWidget(self.sub_tabs, 1)

    # ==================== 5 Sub-Tab Builders ====================

    def _build_equipped_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        hint = QLabel("悬停任意格子可查看 DNF 装备详情；双击或点编辑可改强化/锻造/红字/品级/耐久（支持 Ctrl/Shift 多选删除）")
        hint.setStyleSheet("color: #94A3B8; font-size: 12px;")
        bar.addWidget(hint, 1)

        self.btn_edit_eq = QPushButton("✏️ 编辑属性 (+强化/锻造/红字/品级/耐久)")
        self.btn_edit_eq.setProperty("variant", "primary")
        self.btn_edit_eq.clicked.connect(self._on_edit_selected_equipped)
        bar.addWidget(self.btn_edit_eq)

        self.btn_del_eq = QPushButton("🗑️ 批量删除选中")
        self.btn_del_eq.setProperty("variant", "danger")
        self.btn_del_eq.clicked.connect(self._on_delete_selected_equipped)
        bar.addWidget(self.btn_del_eq)
        lay.addLayout(bar)

        self.tbl_equipped = QTableWidget()
        _configure_table(
            self.tbl_equipped,
            ["图标", "槽位", "物品ID", "装备名称", "强化", "锻造", "红字增幅", "耐久", "分类"],
            multi_select=True,
        )
        self.tbl_equipped.setColumnWidth(0, 46)
        self.tbl_equipped.setColumnWidth(1, 58)
        self.tbl_equipped.setColumnWidth(2, 95)
        self.tbl_equipped.setColumnWidth(3, 270)
        self.tbl_equipped.setColumnWidth(4, 70)
        self.tbl_equipped.setColumnWidth(5, 70)
        self.tbl_equipped.setColumnWidth(6, 115)
        self.tbl_equipped.setColumnWidth(7, 68)
        self.tbl_equipped.cellDoubleClicked.connect(lambda r, _c: self._open_equipped_editor(r))
        lay.addWidget(self.tbl_equipped, 1)
        return page

    def _build_inventory_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.ed_inv_filter = QLineEdit()
        self.ed_inv_filter.setPlaceholderText("实时搜索背包物品名称、ID、分类或子类...")
        self.ed_inv_filter.textChanged.connect(self._render_inventory_table)
        bar.addWidget(self.ed_inv_filter, 1)

        btn_clear_flt = QPushButton("清空筛选")
        btn_clear_flt.clicked.connect(self.ed_inv_filter.clear)
        bar.addWidget(btn_clear_flt)

        self.lbl_inv_count = QLabel("共 0 件")
        self.lbl_inv_count.setStyleSheet("color: #94A3B8; font-size: 12px;")
        bar.addWidget(self.lbl_inv_count)

        self.btn_edit_inv = QPushButton("✏️ 编辑选中")
        self.btn_edit_inv.setProperty("variant", "primary")
        self.btn_edit_inv.clicked.connect(self._on_edit_selected_inventory)
        bar.addWidget(self.btn_edit_inv)

        self.btn_del_inv = QPushButton("🗑️ 批量删除选中")
        self.btn_del_inv.setProperty("variant", "danger")
        self.btn_del_inv.clicked.connect(self._on_delete_selected_inventory)
        bar.addWidget(self.btn_del_inv)
        lay.addLayout(bar)

        self.tbl_inventory = QTableWidget()
        _configure_table(
            self.tbl_inventory,
            ["图标", "槽位", "物品ID", "物品名称", "类型", "数量/强化", "锻造/红字", "耐久", "分类"],
            multi_select=True,
        )
        self.tbl_inventory.setColumnWidth(0, 46)
        self.tbl_inventory.setColumnWidth(1, 58)
        self.tbl_inventory.setColumnWidth(2, 95)
        self.tbl_inventory.setColumnWidth(3, 250)
        self.tbl_inventory.setColumnWidth(4, 80)
        self.tbl_inventory.setColumnWidth(5, 90)
        self.tbl_inventory.setColumnWidth(6, 130)
        self.tbl_inventory.setColumnWidth(7, 65)
        self.tbl_inventory.cellDoubleClicked.connect(lambda r, _c: self._open_inventory_editor(r))
        lay.addWidget(self.tbl_inventory, 1)
        return page

    def _build_avatars_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        hint = QLabel("支持 Ctrl / Shift 多选精准删除时装（删除前请先在游戏内退到「选择频道」界面，以免被内存缓存覆盖）")
        hint.setStyleSheet("color: #94A3B8; font-size: 12px;")
        bar.addWidget(hint, 1)

        self.btn_del_avatars = QPushButton("🗑️ 批量删除选中时装")
        self.btn_del_avatars.setProperty("variant", "danger")
        self.btn_del_avatars.clicked.connect(self._on_delete_selected_avatars)
        bar.addWidget(self.btn_del_avatars)
        lay.addLayout(bar)

        self.tbl_avatars = QTableWidget()
        _configure_table(
            self.tbl_avatars,
            ["图标", "ui_id", "槽位", "状态", "物品ID", "时装名称", "部位"],
            multi_select=True,
        )
        self.tbl_avatars.setColumnWidth(0, 46)
        self.tbl_avatars.setColumnWidth(1, 88)
        self.tbl_avatars.setColumnWidth(2, 60)
        self.tbl_avatars.setColumnWidth(3, 95)
        self.tbl_avatars.setColumnWidth(4, 100)
        self.tbl_avatars.setColumnWidth(5, 310)
        lay.addWidget(self.tbl_avatars, 1)
        return page

    def _build_creatures_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        hint = QLabel("支持 Ctrl / Shift 多选删除角色宠物栏中的宠物（角色须退到「选择频道」界面）")
        hint.setStyleSheet("color: #94A3B8; font-size: 12px;")
        bar.addWidget(hint, 1)

        self.btn_del_creatures = QPushButton("🗑️ 批量删除选中宠物")
        self.btn_del_creatures.setProperty("variant", "danger")
        self.btn_del_creatures.clicked.connect(self._on_delete_selected_creatures)
        bar.addWidget(self.btn_del_creatures)
        lay.addLayout(bar)

        self.tbl_creatures = QTableWidget()
        _configure_table(
            self.tbl_creatures,
            ["图标", "ui_id", "槽位", "物品ID", "宠物名称", "饱食度"],
            multi_select=True,
        )
        self.tbl_creatures.setColumnWidth(0, 46)
        self.tbl_creatures.setColumnWidth(1, 90)
        self.tbl_creatures.setColumnWidth(2, 65)
        self.tbl_creatures.setColumnWidth(3, 105)
        self.tbl_creatures.setColumnWidth(4, 340)
        lay.addWidget(self.tbl_creatures, 1)
        return page

    def _build_mails_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        hint = QLabel("显示最近 100 封未领取邮件；支持双击/点选编辑强化、锻造、红字、数量或金币，以及多选批量删除")
        hint.setStyleSheet("color: #94A3B8; font-size: 12px;")
        bar.addWidget(hint, 1)

        self.btn_edit_mail = QPushButton("✏️ 编辑邮件")
        self.btn_edit_mail.setProperty("variant", "primary")
        self.btn_edit_mail.clicked.connect(self._on_edit_selected_mail)
        bar.addWidget(self.btn_edit_mail)

        self.btn_del_mails = QPushButton("🗑️ 批量删除选中邮件")
        self.btn_del_mails.setProperty("variant", "danger")
        self.btn_del_mails.clicked.connect(self._on_delete_selected_mails)
        bar.addWidget(self.btn_del_mails)
        lay.addLayout(bar)

        self.tbl_mails = QTableWidget()
        _configure_table(
            self.tbl_mails,
            ["图标", "postal_id", "邮件号", "物品ID", "物品名称", "数量/强化", "锻造/红字", "耐久/金币", "类型标记", "时间"],
            multi_select=True,
        )
        self.tbl_mails.setColumnWidth(0, 46)
        self.tbl_mails.setColumnWidth(1, 82)
        self.tbl_mails.setColumnWidth(2, 76)
        self.tbl_mails.setColumnWidth(3, 92)
        self.tbl_mails.setColumnWidth(4, 215)
        self.tbl_mails.setColumnWidth(5, 84)
        self.tbl_mails.setColumnWidth(6, 120)
        self.tbl_mails.setColumnWidth(7, 110)
        self.tbl_mails.setColumnWidth(8, 82)
        self.tbl_mails.cellDoubleClicked.connect(lambda r, _c: self._open_mail_editor(r))
        lay.addWidget(self.tbl_mails, 1)
        return page

    # ==================== State Hooks & Data Loading ====================

    def _on_selection_changed(self, _acc: Optional[Dict[str, Any]], ch: Optional[Dict[str, Any]]) -> None:
        self._request_scope.invalidate("bag")
        self._clear_all_views()
        self.btn_refresh.setEnabled(True)
        if not ch:
            return
        if self.isVisible():
            self.refresh_current()

    def _require_char(self) -> Optional[Dict[str, Any]]:
        ch = self.state.selected_char
        if not ch:
            self.state.notify("请先在顶部选择目标角色", True)
            return None
        return ch

    def _clear_all_views(self) -> None:
        self._loaded_charac_no = None
        for key in self._icon_tokens:
            self._icon_tokens[key] += 1
        self.lbl_money.setText("💰 角色金币：--")
        self.lbl_summary.setText("当前未选中角色")
        self._equipped_rows = []
        self._inventory_rows = []
        self._inventory_filtered = []
        self._avatar_rows = []
        self._creature_rows = []
        self._mail_rows = []
        for tbl in (
            self.tbl_equipped,
            self.tbl_inventory,
            self.tbl_avatars,
            self.tbl_creatures,
            self.tbl_mails,
        ):
            tbl.setRowCount(0)
        self.lbl_inv_count.setText("共 0 件")
        self.sub_tabs.setTabText(0, "⚔️ 已穿戴装备 (equipslot)")
        self.sub_tabs.setTabText(1, "🎒 普通背包与消耗品 (inventory)")
        self.sub_tabs.setTabText(2, "👗 时装栏 (user_items)")
        self.sub_tabs.setTabText(3, "🐾 宠物栏 (creature_items)")
        self.sub_tabs.setTabText(4, "📬 未领取邮箱 (postal)")

    def _require_loaded_char(self) -> Optional[Dict[str, Any]]:
        ch = self._require_char()
        if ch and self._loaded_charac_no != int(ch["charac_no"]):
            self.state.notify("正在切换角色，请等待当前角色物品加载完成后再操作", True)
            return None
        return ch

    def refresh_current(self) -> None:
        ch = self._require_char()
        if not ch:
            self._clear_all_views()
            return
        cno = int(ch["charac_no"])
        cname = str(ch.get("charac_name", cno))
        self.btn_refresh.setEnabled(False)
        self.lbl_summary.setText(f"正在读取 {cname} 的装备、背包、时装、宠物与未领取邮箱...")

        def _fetch() -> Dict[str, Any]:
            return studio_service.get_character_bag_overview(cno)

        def _done(data: Dict[str, Any]) -> None:
            self.btn_refresh.setEnabled(True)
            self._loaded_charac_no = cno
            self._populate_all(data, cname)

        def _err(err: str) -> None:
            self.btn_refresh.setEnabled(True)
            self.lbl_summary.setText("读取角色物品失败")
            self.state.notify(f"读取角色物品失败：{err}", True)

        run_for(self, _fetch, key='bag', on_done=_done, on_error=_err)

    # ==================== Table Population + Tooltip + Async Icons ====================

    def _apply_row_cells(self, tbl: QTableWidget, row: int, cells: List[QTableWidgetItem], tip_html: str) -> None:
        for col, cell in enumerate(cells):
            if tip_html:
                cell.setToolTip(tip_html)
            tbl.setItem(row, col, cell)

    def _load_table_icons_async(self, key, tbl, row_map) -> None:
        self._icon_tokens[key] += 1
        token = self._icon_tokens[key]

        def apply_icon(iid, pixmap):
            if pixmap.isNull():
                return
            icon = QIcon(pixmap)
            for row in row_map.get(iid, []):
                cell = tbl.item(row, 0)
                if cell is not None:
                    cell.setIcon(icon)

        get_icon_loader().request_many(
            self, (iid for iid in row_map if iid > 0), apply_icon,
            valid=lambda: token == self._icon_tokens[key],
        )

    def _item_icon(self, item_id: int) -> Optional[QIcon]:
        pixmap = get_icon_loader().get(item_id)
        return QIcon(pixmap) if pixmap is not None else None

    def _populate_all(self, data: Dict[str, Any], cname: str) -> None:
        money = int(data.get("money") or 0)
        equipped = data.get("equipped") or []
        inventory = data.get("inventory") or []
        avatars = data.get("avatars") or []
        creatures = data.get("creatures") or []
        mails = data.get("mails") or []

        self._equipped_rows = equipped
        self._inventory_rows = inventory
        self._avatar_rows = avatars
        self._creature_rows = creatures
        self._mail_rows = mails

        self.lbl_money.setText(f"💰 角色金币：{money:,}")
        self.lbl_summary.setText(
            f"{cname} ｜ 已穿戴 {len(equipped)} · 背包 {len(inventory)} · 时装 {len(avatars)} · 宠物 {len(creatures)} · 未领邮件 {len(mails)}"
        )

        self.sub_tabs.setTabText(0, f"⚔️ 已穿戴装备 ({len(equipped)})")
        self.sub_tabs.setTabText(1, f"🎒 普通背包与消耗品 ({len(inventory)})")
        self.sub_tabs.setTabText(2, f"👗 时装栏 ({len(avatars)})")
        self.sub_tabs.setTabText(3, f"🐾 宠物栏 ({len(creatures)})")
        self.sub_tabs.setTabText(4, f"📬 未领取邮箱 ({len(mails)})")

        self._render_equipped_table()
        self._render_inventory_table()
        self._render_avatars_table()
        self._render_creatures_table()
        self._render_mails_table()

    def _render_equipped_table(self) -> None:
        rows = self._equipped_rows
        self.tbl_equipped.setUpdatesEnabled(False)
        self.tbl_equipped.setRowCount(len(rows))
        row_map: Dict[int, List[int]] = {}

        for r, eq in enumerate(rows):
            iid = int(eq.get("item_id") or 0)
            row_map.setdefault(iid, []).append(r)
            rar = int(eq.get("rarity") or 0)
            rclr = rarity_qcolor(rar)
            tip = format_dnf_tooltip_html(eq)

            upg = int(eq.get("upgrade") or 0)
            forge = int(eq.get("forge") or 0)
            amp_opt = int(eq.get("amplify_option") or 0)
            amp_val = int(eq.get("amplify_value") or 0)
            endur = int(eq.get("endurance") or 0)
            cat_txt = " / ".join(x for x in (eq.get("category"), eq.get("subcategory")) if x) or "-"

            c_ic = _ro_item("", Qt.AlignCenter)
            c_ic.setData(Qt.UserRole, int(eq.get("slot", -1)))
            c_slot = _ro_item(str(eq.get("slot", "")), Qt.AlignCenter)
            c_iid = _ro_item(str(iid), Qt.AlignCenter)
            c_name = _ro_item(str(eq.get("name", "")))
            c_name.setForeground(rclr)

            c_upg = _ro_item(f"+{upg}" if upg > 0 else "-", Qt.AlignCenter)
            if upg > 0:
                c_upg.setForeground(QColor("#60A5FA"))
            c_forge = _ro_item(f"+{forge}" if forge > 0 else "-", Qt.AlignCenter)
            if forge > 0:
                c_forge.setForeground(QColor("#FBBF24"))
            amp_txt = _format_amplify_text(amp_opt, amp_val)
            c_amp = _ro_item(amp_txt, Qt.AlignCenter)
            if amp_txt != "-":
                c_amp.setForeground(QColor("#F472B6"))
            c_end = _ro_item(str(endur), Qt.AlignCenter)
            c_cat = _ro_item(cat_txt)

            self._apply_row_cells(
                self.tbl_equipped,
                r,
                [c_ic, c_slot, c_iid, c_name, c_upg, c_forge, c_amp, c_end, c_cat],
                tip,
            )

        self.tbl_equipped.setUpdatesEnabled(True)
        self._load_table_icons_async("equipslot", self.tbl_equipped, row_map)

    def _render_inventory_table(self) -> None:
        kw = self.ed_inv_filter.text().strip().lower()
        if kw:
            rows = [
                it
                for it in self._inventory_rows
                if kw in str(it.get("item_id", "")).lower()
                or kw in str(it.get("name", "")).lower()
                or kw in str(it.get("category", "")).lower()
                or kw in str(it.get("subcategory", "")).lower()
                or kw in str(it.get("group_name", "")).lower()
            ]
        else:
            rows = list(self._inventory_rows)

        self._inventory_filtered = rows
        self.lbl_inv_count.setText(f"显示 {len(rows)} / {len(self._inventory_rows)} 件")

        self.tbl_inventory.setUpdatesEnabled(False)
        self.tbl_inventory.setRowCount(len(rows))
        row_map: Dict[int, List[int]] = {}

        for r, it in enumerate(rows):
            iid = int(it.get("item_id") or 0)
            row_map.setdefault(iid, []).append(r)
            rar = int(it.get("rarity") or 0)
            rclr = rarity_qcolor(rar)
            tip = format_dnf_tooltip_html(it)

            is_eq = bool(it.get("is_equipment"))
            upg = int(it.get("upgrade") or 0)
            forge = int(it.get("forge") or 0)
            amp_opt = int(it.get("amplify_option") or 0)
            amp_val = int(it.get("amplify_value") or 0)
            endur = int(it.get("endurance") or 0)
            cnt = int(it.get("count") or 1)
            cat_txt = " / ".join(x for x in (it.get("category"), it.get("subcategory")) if x) or "-"

            c_ic = _ro_item("", Qt.AlignCenter)
            c_ic.setData(Qt.UserRole, int(it.get("slot", -1)))
            c_slot = _ro_item(str(it.get("slot", "")), Qt.AlignCenter)
            c_iid = _ro_item(str(iid), Qt.AlignCenter)
            c_name = _ro_item(str(it.get("name", "")))
            c_name.setForeground(rclr)

            c_type = _ro_item("装备" if is_eq else "消耗/材料", Qt.AlignCenter)
            c_type.setForeground(QColor("#93C5FD") if is_eq else QColor("#94A3B8"))

            if is_eq:
                c_qty = _ro_item(f"+{upg}" if upg > 0 else "-", Qt.AlignCenter)
                if upg > 0:
                    c_qty.setForeground(QColor("#60A5FA"))
                fa_txt = _format_forge_amp_text(forge, amp_opt, amp_val)
                c_fa = _ro_item(fa_txt, Qt.AlignCenter)
                if fa_txt != "-":
                    c_fa.setForeground(QColor("#F472B6") if (amp_opt > 0 and amp_val > 0) else QColor("#FBBF24"))
                c_end = _ro_item(str(endur), Qt.AlignCenter)
            else:
                c_qty = _ro_item(f"×{cnt:,}", Qt.AlignCenter)
                c_qty.setForeground(QColor("#4ADE80"))
                c_fa = _ro_item("-", Qt.AlignCenter)
                c_end = _ro_item("-", Qt.AlignCenter)

            c_cat = _ro_item(cat_txt)

            self._apply_row_cells(
                self.tbl_inventory,
                r,
                [c_ic, c_slot, c_iid, c_name, c_type, c_qty, c_fa, c_end, c_cat],
                tip,
            )

        self.tbl_inventory.setUpdatesEnabled(True)
        self._load_table_icons_async("inventory", self.tbl_inventory, row_map)

    def _render_avatars_table(self) -> None:
        rows = self._avatar_rows
        self.tbl_avatars.setUpdatesEnabled(False)
        self.tbl_avatars.setRowCount(len(rows))
        row_map: Dict[int, List[int]] = {}

        for r, av in enumerate(rows):
            iid = int(av.get("item_id") or 0)
            row_map.setdefault(iid, []).append(r)
            worn = bool(av.get("worn"))
            tip = format_dnf_tooltip_html(av)

            c_ic = _ro_item("", Qt.AlignCenter)
            c_ic.setData(Qt.UserRole, int(av.get("ui_id", 0)))
            c_ui = _ro_item(str(av.get("ui_id", "")), Qt.AlignCenter)
            c_slot = _ro_item(str(av.get("slot", "")), Qt.AlignCenter)
            c_stat = _ro_item("穿戴中" if worn else "时装背包", Qt.AlignCenter)
            c_stat.setForeground(QColor("#4ADE80") if worn else QColor("#94A3B8"))
            c_iid = _ro_item(str(iid), Qt.AlignCenter)
            c_name = _ro_item(str(av.get("name", "")))
            c_name.setForeground(rarity_qcolor(av.get("rarity", 0)))
            c_sub = _ro_item(str(av.get("subcategory") or "-"))

            self._apply_row_cells(
                self.tbl_avatars,
                r,
                [c_ic, c_ui, c_slot, c_stat, c_iid, c_name, c_sub],
                tip,
            )

        self.tbl_avatars.setUpdatesEnabled(True)
        self._load_table_icons_async("avatars", self.tbl_avatars, row_map)

    def _render_creatures_table(self) -> None:
        rows = self._creature_rows
        self.tbl_creatures.setUpdatesEnabled(False)
        self.tbl_creatures.setRowCount(len(rows))
        row_map: Dict[int, List[int]] = {}

        for r, cr in enumerate(rows):
            iid = int(cr.get("item_id") or 0)
            row_map.setdefault(iid, []).append(r)
            tip = format_dnf_tooltip_html(cr)

            c_ic = _ro_item("", Qt.AlignCenter)
            c_ic.setData(Qt.UserRole, int(cr.get("ui_id", 0)))
            c_ui = _ro_item(str(cr.get("ui_id", "")), Qt.AlignCenter)
            c_slot = _ro_item(str(cr.get("slot", "")), Qt.AlignCenter)
            c_iid = _ro_item(str(iid), Qt.AlignCenter)
            c_name = _ro_item(str(cr.get("name", "")))
            c_name.setForeground(rarity_qcolor(cr.get("rarity", 0)))
            c_stom = _ro_item(str(cr.get("stomach", 0)), Qt.AlignCenter)

            self._apply_row_cells(
                self.tbl_creatures,
                r,
                [c_ic, c_ui, c_slot, c_iid, c_name, c_stom],
                tip,
            )

        self.tbl_creatures.setUpdatesEnabled(True)
        self._load_table_icons_async("creatures", self.tbl_creatures, row_map)

    def _render_mails_table(self) -> None:
        rows = self._mail_rows
        self.tbl_mails.setUpdatesEnabled(False)
        self.tbl_mails.setRowCount(len(rows))
        row_map: Dict[int, List[int]] = {}

        for r, m in enumerate(rows):
            pid = int(m.get("postal_id") or 0)
            iid = int(m.get("item_id") or 0)
            row_map.setdefault(iid, []).append(r)
            tip = format_dnf_tooltip_html(m)

            is_eq = bool(m.get("is_equipment"))
            av_f = int(m.get("avata_flag") or 0)
            cr_f = int(m.get("creature_flag") or 0)
            upg = int(m.get("upgrade") or 0)
            forge = int(m.get("forge") or 0)
            amp_opt = int(m.get("amplify_option") or 0)
            amp_val = int(m.get("amplify_value") or 0)
            endur = int(m.get("endurance") or 0)
            gold = int(m.get("gold") or 0)
            cnt = int(m.get("count") or 1)

            c_ic = _ro_item("", Qt.AlignCenter)
            c_ic.setData(Qt.UserRole, pid)
            c_pid = _ro_item(str(pid), Qt.AlignCenter)
            c_lid = _ro_item(str(m.get("letter_id", "")), Qt.AlignCenter)
            c_iid = _ro_item(str(iid), Qt.AlignCenter)

            disp_name = f"+{upg} {m.get('name', '')}" if (is_eq and upg > 0) else str(m.get("name", ""))
            c_name = _ro_item(disp_name)
            c_name.setForeground(rarity_qcolor(m.get("rarity", 0)))

            if is_eq:
                c_qty = _ro_item(f"+{upg}" if upg > 0 else "装备×1", Qt.AlignCenter)
                if upg > 0:
                    c_qty.setForeground(QColor("#60A5FA"))
                fa_txt = _format_forge_amp_text(forge, amp_opt, amp_val)
                c_fa = _ro_item(fa_txt, Qt.AlignCenter)
                if fa_txt != "-":
                    c_fa.setForeground(QColor("#F472B6") if (amp_opt > 0 and amp_val > 0) else QColor("#FBBF24"))
            elif av_f or cr_f:
                c_qty = _ro_item("×1", Qt.AlignCenter)
                c_fa = _ro_item("-", Qt.AlignCenter)
            else:
                c_qty = _ro_item(f"×{cnt:,}", Qt.AlignCenter)
                c_qty.setForeground(QColor("#4ADE80"))
                c_fa = _ro_item("-", Qt.AlignCenter)

            end_gold_parts: List[str] = []
            if endur > 0:
                end_gold_parts.append(f"耐久 {endur}")
            if gold > 0:
                end_gold_parts.append(f"{gold:,}G")
            c_eg = _ro_item(" / ".join(end_gold_parts) if end_gold_parts else "-", Qt.AlignCenter)
            if gold > 0:
                c_eg.setForeground(QColor("#FBBF24"))

            flags: List[str] = []
            if av_f:
                flags.append("时装")
            if cr_f:
                flags.append("宠物")
            if not flags:
                flags.append("装备" if is_eq else "普通")
            flag_txt = "+".join(flags)
            c_flg = _ro_item(flag_txt, Qt.AlignCenter)
            if av_f or cr_f:
                c_flg.setForeground(QColor("#FBBF24"))

            c_time = _ro_item(str(m.get("occ_time", "")))

            self._apply_row_cells(
                self.tbl_mails,
                r,
                [c_ic, c_pid, c_lid, c_iid, c_name, c_qty, c_fa, c_eg, c_flg, c_time],
                tip,
            )

        self.tbl_mails.setUpdatesEnabled(True)
        self._load_table_icons_async("mails", self.tbl_mails, row_map)

    # ==================== Quick Cleanup Actions ====================

    def _run_cleanup_action(self, action: str, title: str, msg: str, btn: QPushButton) -> None:
        ch = self._require_loaded_char()
        if not ch:
            return
        cname = str(ch.get("charac_name", ch["charac_no"]))
        if not confirm_danger(self, title, f"目标角色：【{cname}】\n\n{msg}"):
            return
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)
        btn.setEnabled(False)

        def _run() -> str:
            return studio_service.run_gm_action(action, cno, uid)

        def _done(res: str) -> None:
            btn.setEnabled(True)
            self.state.notify(res)
            self.refresh_current()

        def _err(err: str) -> None:
            btn.setEnabled(True)
            self.state.notify(err, True)

        run_for(self, _run, on_done=_done, on_error=_err)

    # ==================== In-Place Editing Handlers ====================

    def _open_equipped_editor(self, row: int) -> None:
        ch = self._require_loaded_char()
        if not ch or not (0 <= row < len(self._equipped_rows)):
            return
        item = self._equipped_rows[row]
        icon = self._item_icon(int(item.get("item_id") or 0))
        dlg = ItemEditDialog(
            state=self.state,
            charac_no=int(ch["charac_no"]),
            uid=int(ch.get("uid") or 0),
            space="equipslot",
            item=item,
            icon=icon,
            parent=self,
        )
        if dlg.exec() == QDialog.Accepted:
            self.refresh_current()

    def _on_edit_selected_equipped(self) -> None:
        rows = sorted({idx.row() for idx in self.tbl_equipped.selectionModel().selectedRows()})
        if not rows:
            self.state.notify("请先在已穿戴装备列表中选中一件装备", True)
            return
        self._open_equipped_editor(rows[0])

    def _open_inventory_editor(self, row: int) -> None:
        ch = self._require_loaded_char()
        if not ch or not (0 <= row < len(self._inventory_filtered)):
            return
        item = self._inventory_filtered[row]
        icon = self._item_icon(int(item.get("item_id") or 0))
        dlg = ItemEditDialog(
            state=self.state,
            charac_no=int(ch["charac_no"]),
            uid=int(ch.get("uid") or 0),
            space="inventory",
            item=item,
            icon=icon,
            parent=self,
        )
        if dlg.exec() == QDialog.Accepted:
            self.refresh_current()

    def _on_edit_selected_inventory(self) -> None:
        rows = sorted({idx.row() for idx in self.tbl_inventory.selectionModel().selectedRows()})
        if not rows:
            self.state.notify("请先在普通背包列表中选中一件物品", True)
            return
        self._open_inventory_editor(rows[0])

    def _open_mail_editor(self, row: int) -> None:
        ch = self._require_loaded_char()
        if not ch or not (0 <= row < len(self._mail_rows)):
            return
        item = self._mail_rows[row]
        icon = self._item_icon(int(item.get("item_id") or 0))
        dlg = ItemEditDialog(
            state=self.state,
            charac_no=int(ch["charac_no"]),
            uid=int(ch.get("uid") or 0),
            space="postal",
            item=item,
            icon=icon,
            parent=self,
        )
        if dlg.exec() == QDialog.Accepted:
            self.refresh_current()

    def _on_edit_selected_mail(self) -> None:
        rows = sorted({idx.row() for idx in self.tbl_mails.selectionModel().selectedRows()})
        if not rows:
            self.state.notify("请先在邮箱列表中选中一封邮件", True)
            return
        self._open_mail_editor(rows[0])

    # ==================== Multi-Select Batch Delete Handlers ====================

    def _on_delete_selected_equipped(self) -> None:
        ch = self._require_loaded_char()
        if not ch:
            return
        sel = sorted({idx.row() for idx in self.tbl_equipped.selectionModel().selectedRows()})
        if not sel:
            self.state.notify("请先选择至少一件已穿戴装备", True)
            return
        slots = [int(self._equipped_rows[r]["slot"]) for r in sel if 0 <= r < len(self._equipped_rows)]
        if not slots:
            return
        if not confirm_danger(
            self,
            "确认批量删除已穿戴装备",
            f"确定永久删除选中的 {len(slots)} 件已穿戴装备吗？\n（角色须退到「选择频道」界面，删除后不可恢复）",
        ):
            return
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)
        self.btn_del_eq.setEnabled(False)

        def _run() -> str:
            return studio_service.delete_inventory_slots(cno, uid, "equipslot", slots)

        def _done(msg: str) -> None:
            self.btn_del_eq.setEnabled(True)
            self.state.notify(msg)
            self.refresh_current()

        def _err(err: str) -> None:
            self.btn_del_eq.setEnabled(True)
            self.state.notify(err, True)

        run_for(self, _run, on_done=_done, on_error=_err)

    def _on_delete_selected_inventory(self) -> None:
        ch = self._require_loaded_char()
        if not ch:
            return
        sel = sorted({idx.row() for idx in self.tbl_inventory.selectionModel().selectedRows()})
        if not sel:
            self.state.notify("请先在背包中选择至少一件物品", True)
            return
        slots = [int(self._inventory_filtered[r]["slot"]) for r in sel if 0 <= r < len(self._inventory_filtered)]
        if not slots:
            return
        if not confirm_danger(
            self,
            "确认批量删除背包物品",
            f"确定永久删除选中的 {len(slots)} 件背包物品吗？\n（角色须退到「选择频道」界面，删除后不可恢复）",
        ):
            return
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)
        self.btn_del_inv.setEnabled(False)

        def _run() -> str:
            return studio_service.delete_inventory_slots(cno, uid, "inventory", slots)

        def _done(msg: str) -> None:
            self.btn_del_inv.setEnabled(True)
            self.state.notify(msg)
            self.refresh_current()

        def _err(err: str) -> None:
            self.btn_del_inv.setEnabled(True)
            self.state.notify(err, True)

        run_for(self, _run, on_done=_done, on_error=_err)

    def _on_delete_selected_avatars(self) -> None:
        ch = self._require_loaded_char()
        if not ch:
            return
        sel = sorted({idx.row() for idx in self.tbl_avatars.selectionModel().selectedRows()})
        if not sel:
            self.state.notify("请先在时装列表中选择至少一件时装", True)
            return
        ui_ids = [int(self._avatar_rows[r]["ui_id"]) for r in sel if 0 <= r < len(self._avatar_rows)]
        if not ui_ids:
            return
        if not confirm_danger(
            self,
            "确认批量删除选中时装",
            f"确定永久删除选中的 {len(ui_ids)} 件时装吗？\n（角色须退到「选择频道」界面，删除后不可恢复）",
        ):
            return
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)
        self.btn_del_avatars.setEnabled(False)

        def _run() -> str:
            return studio_service.delete_avatar_ui_ids(cno, uid, ui_ids)

        def _done(msg: str) -> None:
            self.btn_del_avatars.setEnabled(True)
            self.state.notify(msg)
            self.refresh_current()

        def _err(err: str) -> None:
            self.btn_del_avatars.setEnabled(True)
            self.state.notify(err, True)

        run_for(self, _run, on_done=_done, on_error=_err)

    def _on_delete_selected_creatures(self) -> None:
        ch = self._require_loaded_char()
        if not ch:
            return
        sel = sorted({idx.row() for idx in self.tbl_creatures.selectionModel().selectedRows()})
        if not sel:
            self.state.notify("请先在宠物列表中选择至少一只宠物", True)
            return
        ui_ids = [int(self._creature_rows[r]["ui_id"]) for r in sel if 0 <= r < len(self._creature_rows)]
        if not ui_ids:
            return
        if not confirm_danger(
            self,
            "确认批量删除选中宠物",
            f"确定永久删除选中的 {len(ui_ids)} 只宠物吗？\n（角色须退到「选择频道」界面，删除后不可恢复）",
        ):
            return
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)
        self.btn_del_creatures.setEnabled(False)

        def _run() -> str:
            return studio_service.delete_creature_ui_ids(cno, uid, ui_ids)

        def _done(msg: str) -> None:
            self.btn_del_creatures.setEnabled(True)
            self.state.notify(msg)
            self.refresh_current()

        def _err(err: str) -> None:
            self.btn_del_creatures.setEnabled(True)
            self.state.notify(err, True)

        run_for(self, _run, on_done=_done, on_error=_err)

    def _on_delete_selected_mails(self) -> None:
        ch = self._require_loaded_char()
        if not ch:
            return
        sel = sorted({idx.row() for idx in self.tbl_mails.selectionModel().selectedRows()})
        if not sel:
            self.state.notify("请先在邮箱列表中选择至少一封邮件", True)
            return
        postal_ids = [int(self._mail_rows[r]["postal_id"]) for r in sel if 0 <= r < len(self._mail_rows)]
        if not postal_ids:
            return
        if not confirm_danger(
            self,
            "确认批量删除选中邮件",
            f"确定永久删除选中的 {len(postal_ids)} 封未领取邮件吗？\n此操作直接清理数据库 postal 表，不可恢复。",
        ):
            return
        self.btn_del_mails.setEnabled(False)

        def _run() -> str:
            return studio_service.delete_postal_ids(postal_ids)

        def _done(msg: str) -> None:
            self.btn_del_mails.setEnabled(True)
            self.state.notify(msg)
            self.refresh_current()

        def _err(err: str) -> None:
            self.btn_del_mails.setEnabled(True)
            self.state.notify(err, True)

        run_for(self, _run, on_done=_done, on_error=_err)
