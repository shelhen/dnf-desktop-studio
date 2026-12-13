"""
Tab: Unified Character Bag, Equipment, Avatar, Creature & Mailbox Manager.
Supports rich DNF dark-gold hover tooltips, async NPK icons, multi-select batch delete,
in-place restricted attribute editing (grade/durability/upgrade/forge/amplify/count/gold),
and one-click cleanup actions.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QSpinBox, QTabBar, QTextBrowser, QVBoxLayout, QWidget,
)

from ui.components.async_requests import RequestScope, run_for
from ui.components.inventory_grid import InventoryGrid, PetProtectionDialog, bag_kind, mail_kind
from ui.components.item_options import populate_amplify_combo, populate_grade_combo
from ui.components.dialogs import make_scroll_body, style_dialog
from core.studio_service import avatar_kind, studio_service
from ui.theme import RARITY_HEX
from ui.widgets import AppState, confirm_danger, format_dnf_tooltip_html

SPACE_LABELS: Dict[str, str] = {
    "equipslot": "已穿戴装备",
    "inventory": "普通包裹",
    "postal": "未领取邮箱",
}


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

        title_kind = "编辑邮件附件" if self.is_postal else ("编辑装备属性" if self.is_equipment else "编辑物品数量")
        self.setWindowTitle(f"{title_kind} — {item.get('name', '')}")
        self.setMinimumWidth(460)

        self._build_ui(icon)
        self._initial = self._fields()
        self.state.selection_changed.connect(self._on_character_changed)
        style_dialog(self, preferred=(560, 560 if self.is_equipment else 380), minimum=(460, 300))

    def _on_character_changed(self, _account, char):
        if not char or int(char["charac_no"]) != self.charac_no:
            self.reject()

    def _can_submit(self):
        char = self.state.selected_char
        if not char or self.charac_no != int(char["charac_no"]):
            self.reject()
            return False
        if not self.is_postal and not self.item.get("snapshot"):
            self.lbl_error.setText("缺少槽位原始数据，请关闭并刷新。")
            self.lbl_error.show()
            return False
        return True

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
            f"邮件 #{self.item.get('postal_id')}"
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
        self.btn_delete.setVisible(self.space != "equipslot")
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

    def _fields(self):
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
        return kwargs

    def _on_save(self) -> None:
        if self._busy or not self._can_submit():
            return
        self.lbl_error.setVisible(False)
        kwargs = {k: v for k, v in self._fields().items() if v != self._initial[k]}
        if not kwargs:
            self.reject()
            return
        self._set_busy(True)

        if self.is_postal:
            pid = int(self.item["postal_id"])

            def _run() -> str:
                return studio_service.edit_postal_mail(pid, charac_no=self.charac_no, **kwargs)
        else:
            slot = int(self.item["slot"])

            def _run() -> str:
                return studio_service.edit_inventory_slot(
                    self.charac_no,
                    self.uid,
                    self.space,
                    slot,
                    expected=self.item["snapshot"],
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
        if self._busy or self.space == "equipslot":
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
                return studio_service.delete_postal_ids([pid], charac_no=self.charac_no)
        else:
            slot = int(self.item["slot"])
            if not confirm_danger(
                self,
                "确认删除物品",
                f"确定永久删除【{name}】（槽位 #{slot}）吗？\n注意：角色须退到选择频道界面，删除后不可恢复。",
            ):
                return

            def _run() -> str:
                return studio_service.delete_inventory_slots(
                    self.charac_no, self.uid, self.space, [slot], expected={slot: self.item["snapshot"]},
                )

        if not self._can_submit():
            return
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
    """One slot view shared by the bag, wardrobe, pets and mailbox."""

    TABS = ("物品栏", "时装", "宠物", "邮箱")
    GROUPS = (
        ("普通包裹", "装备", "消耗品", "材料", "副职业", "任务", "其他", "已穿戴"),
        ("全部", "未穿戴时装", "未穿戴光环", "已穿戴", "其他"),
        ("全部", "饱食度 0", "饱食度 1–49", "饱食度 ≥50"),
        ("全部", "装备", "物品", "时装", "宠物", "附金币"),
    )
    CLEANUPS = {
        "clear_avatar": "清理时装（未穿戴）",
        "clear_aura": "清理光环（未穿戴）",
        "clear_postal": "清空邮箱",
        "clear_creature": "清空宠物栏",
        "clear_bag": "清空普通包裹",
    }

    def __init__(self, state: AppState, on_reload_all: Callable[[], None], parent=None):
        super().__init__(parent)
        self._request_scope = RequestScope(self)
        self.state = state
        self.on_reload_all = on_reload_all
        self._loaded_charac_no = None
        self._writing = False
        self._revision = 0
        self._rows = []
        self._space = "inventory"
        self._build_ui()
        self._clear()
        self._change_tab()
        state.selection_changed.connect(self._on_selection_changed)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(8)
        header = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新物品")
        self.btn_refresh.setProperty("variant", "primary")
        self.btn_refresh.clicked.connect(self.refresh_current)
        header.addWidget(self.btn_refresh)
        self.lbl_money = QLabel()
        self.lbl_money.setStyleSheet("color:#F8C760; font-weight:600; padding:0 6px;")
        header.addWidget(self.lbl_money)
        self.lbl_summary = QLabel()
        self.lbl_summary.setTextFormat(Qt.PlainText)
        self.lbl_summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_summary.setStyleSheet("color:#A7B8CF;")
        header.addWidget(self.lbl_summary, 1)
        self.cleanup_buttons = {}
        for key, name in self.CLEANUPS.items():
            btn = QPushButton(name)
            btn.clicked.connect(lambda _checked=False, action=key: self._cleanup(action))
            self.cleanup_buttons[key] = btn
            header.addWidget(btn)
        root.addLayout(header)

        nav = QHBoxLayout()
        self.sub_tabs = QTabBar()
        self.sub_tabs.setExpanding(False)
        self.sub_tabs.setDrawBase(False)
        for name in self.TABS:
            self.sub_tabs.addTab(name)
        nav.addWidget(self.sub_tabs)
        nav.addStretch()
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("筛选名称、物品 ID 或分类")
        self.search.setMinimumWidth(210)
        self.search.setMaximumWidth(360)
        nav.addWidget(self.search, 1)
        root.addLayout(nav)

        body = QHBoxLayout()
        left = QVBoxLayout()
        self.categories = QTabBar()
        self.categories.setExpanding(False)
        self.categories.setDrawBase(False)
        self.categories.setUsesScrollButtons(True)
        self.categories.setStyleSheet("""
            QTabBar::tab { padding:5px 10px; border:1px solid #293953; border-radius:5px;
                           color:#A7B8CE; font-weight:500; font-size:12px; }
            QTabBar::tab:selected { background:#203861; border-color:#406BB2; color:#E3EEFF; }
            QTabBar::tab:hover { color:white; }
        """)
        left.addWidget(self.categories)
        self.grid = InventoryGrid()
        left.addWidget(self.grid, 1)
        self.info = QLabel()
        self.info.setStyleSheet("color:#8FA5C5; font-size:12px;")
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        left.addWidget(self.info)
        body.addLayout(left, 7)

        panel = QFrame()
        panel.setProperty("class", "Card")
        panel.setMinimumWidth(300)
        detail = QVBoxLayout(panel)
        self.detail_title = QLabel("物品详情")
        self.detail_title.setStyleSheet("font-size:14px; color:#F8C760; font-weight:600;")
        detail.addWidget(self.detail_title)
        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        self.details.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.details.setStyleSheet("QTextBrowser {background:#0D121E; border:1px solid #393422; border-radius:6px; padding:8px; color:#A7B8CE;}")
        detail.addWidget(self.details, 1)
        actions = QHBoxLayout()
        self.btn_edit = QPushButton("编辑物品")
        self.btn_edit.setProperty("variant", "primary")
        self.btn_edit.clicked.connect(self._edit)
        actions.addWidget(self.btn_edit)
        self.btn_delete = QPushButton("删除选中")
        self.btn_delete.setProperty("variant", "danger")
        self.btn_delete.clicked.connect(self._delete)
        actions.addWidget(self.btn_delete)
        detail.addLayout(actions)
        body.addWidget(panel, 3)
        root.addLayout(body, 1)

        self.sub_tabs.currentChanged.connect(self._change_tab)
        self.categories.currentChanged.connect(self._render)
        self.search.textChanged.connect(self._render)
        self.grid.itemSelectionChanged.connect(self._selection)
        self.grid.currentRowChanged.connect(self._selection)
        self.grid.itemDoubleClicked.connect(self._edit)

    def _on_selection_changed(self, _account, char):
        self._request_scope.invalidate("bag")
        self._clear()
        if char and self.isVisible():
            self.refresh_current()

    def _clear(self):
        self._loaded_charac_no = None
        self._populate_all({}, "")
        self.lbl_money.setText("金币  —")
        self.lbl_summary.setText("请先选择角色")

    def refresh_current(self):
        char = self.state.selected_char
        if not char:
            self._clear()
            return
        cno = int(char["charac_no"])
        name = str(char.get("charac_name") or cno)
        self._loaded_charac_no = None
        self._revision += 1
        self.btn_refresh.setEnabled(False)
        self.lbl_summary.setText(f"正在读取 {name} 的物品…")
        self._selection()

        def done(data):
            self._loaded_charac_no = cno
            self._populate_all(data, name)

        def error(msg):
            self._clear()
            self.lbl_summary.setText("读取失败，请刷新")
            self.state.notify(f"读取物品失败：{msg}", True)

        run_for(self, studio_service.get_character_bag_overview, cno, key="bag", on_done=done, on_error=error)

    def _populate_all(self, data, name):
        self._revision += 1
        self.btn_refresh.setEnabled(not self._writing)
        self._equipped_rows = data.get("equipped") or []
        self._inventory_rows = data.get("inventory") or []
        self._avatar_rows = data.get("avatars") or []
        self._creature_rows = data.get("creatures") or []
        self._mail_rows = data.get("mails") or []
        self.lbl_money.setText(f"金币  {int(data.get('money') or 0):,}")
        self.lbl_summary.setText(f"{name}  ·  已穿戴装备 {len(self._equipped_rows)} 件")
        for idx, rows in enumerate((self._inventory_rows, self._avatar_rows, self._creature_rows, self._mail_rows)):
            count = "100+" if idx == 3 and data.get("has_more_mail") else len(rows)
            self.sub_tabs.setTabText(idx, f"{self.TABS[idx]}  {count}")
        self._render()

    def _change_tab(self):
        with QSignalBlocker(self.categories), QSignalBlocker(self.search):
            self.search.clear()
            while self.categories.count():
                self.categories.removeTab(0)
            for category in self.GROUPS[self.sub_tabs.currentIndex()]:
                self.categories.addTab(category)
        self._render()

    def _group(self):
        tab, idx = self.sub_tabs.currentIndex(), self.categories.currentIndex()
        group = self.categories.tabText(idx)
        if tab == 0:
            if group == "已穿戴":
                return "equipslot", self._equipped_rows
            return "inventory", [r for r in self._inventory_rows if not idx or bag_kind(r) == group]
        if tab == 1:
            def matches(row):
                if group == "已穿戴":
                    return row["worn"]
                if group == "其他":
                    return avatar_kind(row) == "其他"
                return not row["worn"] and avatar_kind(row) == group.removeprefix("未穿戴")
            return "avatars", [r for r in self._avatar_rows if not idx or matches(r)]
        if tab == 2:
            def bucket(row):
                value = int(row.get("stomach") or 0)
                return 1 if value <= 0 else 2 if value < 50 else 3
            return "creatures", [r for r in self._creature_rows if not idx or bucket(r) == idx]
        return "postal", [r for r in self._mail_rows if not idx or mail_kind(r) == group
                          or (group == "附金币" and r.get("gold"))]

    def _render(self):
        self._space, rows = self._group()
        query = self.search.text().strip().casefold()
        keys = ("item_id", "name", "category", "subcategory", "group_name")
        self._rows = [row for row in rows if not query or any(query in str(row.get(k, "")).casefold() for k in keys)]
        with QSignalBlocker(self.grid):
            self.grid.populate(self._rows, "没有匹配的物品" if query else "该分类暂无物品")
        self._selection()

    def _selected(self):
        return [self._rows[i.row()] for i in self.grid.selectedIndexes() if 0 <= i.row() < len(self._rows)]

    def _ready(self):
        char = self.state.selected_char
        return bool(not self._writing and char and self._loaded_charac_no == int(char["charac_no"]))

    def _selection(self):
        selected = self._selected()
        n = len(selected)
        active = self.grid.currentRow()
        item = selected[0] if n else None
        if n and 0 <= active < len(self._rows) and self.grid.item(active).isSelected():
            item = self._rows[active]
        ready = self._ready()
        for btn in self.cleanup_buttons.values():
            btn.setEnabled(ready)
        self.detail_title.setText(f"物品详情  ·  已选 {n} 项" if n else "物品详情")
        self.btn_edit.setEnabled(ready and n == 1 and self._space in SPACE_LABELS)
        protected = self._space == "equipslot" or any(row.get("worn") for row in selected)
        self.btn_delete.setEnabled(bool(ready and n and not protected))
        self.btn_delete.setText(f"删除选中 ({n})" if n else "删除选中")
        self.btn_delete.setToolTip("已穿戴物品不可删除，请先在游戏中卸下" if protected else "")
        label = "编辑属性"
        if self._space == "postal":
            label = "编辑邮件"
        elif item:
            label = "编辑装备" if item.get("is_equipment") else "修改数量"
        self.btn_edit.setText(label)
        self.btn_edit.setVisible(self._space in SPACE_LABELS)
        tip = "邮箱仅显示最近 100 封未领取邮件" if self._space == "postal" else "修改前请退到选择频道"
        self.info.setText(f"显示 {len(self._rows)} 项    ·    Ctrl / Shift 多选    ·    {tip}")
        if not item:
            self.details.setPlainText("点击格子查看属性。\n\n双击装备、堆叠物品或邮件可编辑。\n\n已穿戴的装备和时装受删除保护。")
            return
        if self._space == "postal":
            meta = f"邮件 #{item['postal_id']}   ·   信件 #{item['letter_id']}<br/>随信金币 {int(item.get('gold') or 0):,}   ·   {item.get('occ_time', '')}"
        else:
            meta = f"槽位 #{item['slot']}"
            if "ui_id" in item:
                meta += f"   ·   编号 {item['ui_id']}"
            if self._space == "creatures":
                meta += f"   ·   饱食度 {item.get('stomach', 0)}<br/>随行状态请在游戏中核对"
            if self._space == "equipslot" or item.get("worn"):
                meta += "   ·   已穿戴，禁止删除"
        self.details.setHtml(format_dnf_tooltip_html(item) + f"<hr/><div style='color:#A0B5D5'>{meta}</div>")
        self.details.verticalScrollBar().setValue(0)

    def _edit(self):
        if not self.btn_edit.isEnabled() or not self._ready():
            return
        row = self._selected()[0]
        char = self.state.selected_char
        revision = self._revision
        dlg = ItemEditDialog(state=self.state, charac_no=int(char["charac_no"]), uid=int(char.get("uid") or 0),
                             space=self._space, item=row, icon=self.grid.selectedItems()[0].icon(), parent=self)
        if dlg.exec() == QDialog.Accepted and revision == self._revision:
            self.refresh_current()
        dlg.deleteLater()

    def _confirm_write(self, title, message, operation, revision):
        if not self._ready() or self._revision != revision:
            return
        name = self.state.selected_char["charac_name"]
        text = f"目标角色　{name}\n\n{message}\n\n操作不可撤销，确定继续吗？"
        if not confirm_danger(self, title, text) or self._revision != revision or not self._ready():
            return
        self._writing = True
        self.btn_refresh.setEnabled(False)
        self._selection()

        def finished(msg, failed=False):
            self._writing = False
            self.btn_refresh.setEnabled(True)
            self._selection()
            self.state.notify(f"{name} · {msg}", failed)
            if self._revision == revision:
                self.refresh_current()

        run_for(self, operation, on_done=finished, on_error=lambda msg: finished(msg, True))

    def _pet_choice(self, pets, selected):
        dlg = PetProtectionDialog(pets, self, selected=selected)
        keep = dlg.choice.currentData() if dlg.exec() == QDialog.Accepted else None
        dlg.deleteLater()
        return keep

    def _cleanup(self, action, pets=None):
        if not self._ready():
            return
        revision = self._revision
        char = self.state.selected_char
        cno, uid = int(char["charac_no"]), int(char.get("uid") or 0)
        title = self.CLEANUPS[action]
        payload = {}
        if action == "clear_postal":
            message = "将删除该角色的全部邮件、信件及附件，包含列表未显示的邮件。"
        elif action == "clear_bag":
            payload["rows"] = self._inventory_rows
            message = f"将清空普通包裹内全部 {len(self._inventory_rows)} 项，含快捷栏和任务物品。已穿戴装备不受影响。"
        elif action == "clear_creature":
            rows = self._creature_rows
            candidates = pets if pets is not None else rows
            if not candidates:
                self.state.notify("宠物栏为空")
                return
            keep = self._pet_choice(rows, selected=pets is not None)
            if keep is None or self._revision != revision:
                return
            # Include the protected companion in the service's verification list.
            remaining = [r for r in candidates if r["ui_id"] != keep]
            if not remaining:
                self.state.notify("已保留随行宠物，没有需要清理的宠物")
                return
            protected = [r for r in rows if r["ui_id"] == keep]
            payload = {"rows": remaining + protected, "keep": keep}
            title = "删除选中宠物" if pets is not None else title
            note = f"保留 {protected[0]['name']}（编号 {keep}）" if keep else "已确认未携带宠物"
            message = f"{note}。将删除 {len(remaining)} 只宠物，未领取的邮件附件不受影响。"
        else:
            group = "光环" if action == "clear_aura" else "时装"
            rows = [r for r in self._avatar_rows if not r["worn"] and avatar_kind(r) == group]
            payload["rows"] = rows
            message = f"将清理 {len(rows)} 件未穿戴{group}。已穿戴及分类不明的装扮将保留。"
        if "rows" in payload:
            if not payload["rows"]:
                self.state.notify("没有符合条件的物品")
                return
            message += "\n请先退到选择频道。"
        self._confirm_write(title, message, lambda: studio_service.run_gm_action(action, cno, uid, payload), revision)

    def _delete(self):
        if not self.btn_delete.isEnabled() or not self._ready():
            return
        rows = self._selected()
        char = self.state.selected_char
        cno, uid = int(char["charac_no"]), int(char.get("uid") or 0)
        space = self._space
        if space == "creatures":
            self._cleanup("clear_creature", rows)
            return

        def delete():
            if space == "postal":
                return studio_service.delete_postal_ids([r["postal_id"] for r in rows], charac_no=cno)
            if space == "avatars":
                return studio_service.delete_avatar_ui_ids(cno, uid, [r["ui_id"] for r in rows])
            snapshots = {r["slot"]: r["snapshot"] for r in rows}
            return studio_service.delete_inventory_slots(cno, uid, space, list(snapshots), expected=snapshots)

        label = {"postal": "邮件及附件", "avatars": "装扮", "inventory": "物品"}[space]
        names = "、".join(r["name"] for r in rows[:3]) + ("…" if len(rows) > 3 else "")
        message = f"将永久删除 {len(rows)} 项{label}。\n{names}"
        if space != "postal":
            message += "\n请先退到选择频道。"
        self._confirm_write(f"删除选中{label}", message, delete, self._revision)
