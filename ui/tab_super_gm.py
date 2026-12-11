"""
Tab 2: Super GM — Unified Recharge, Level/Job Awakening, VIP/Security,
One-Click Character Perks, and Safe Data Cleanup.
Inspired by RY工具's "超级功能" 3-row card grid, modernized in Fluent Dark.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ui.components.async_requests import RequestScope, run_for
from ui.components.tables import fit_page_content
from ui.components.dialogs import show_warning
from core.studio_service import studio_service
from ui.widgets import AppState, confirm_danger


class SuperGmTab(QWidget):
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

        self._syncing_job = False

        self._build_ui()
        fit_page_content(self)
        self._wire_signals()

        # Populate immediately if state already has data
        if self.state.jobs or self.state.grows:
            self._populate_jobs(self.state.jobs)
        if self.state.selected_char or self.state.selected_account:
            self._on_selection_changed(self.state.selected_account, self.state.selected_char)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(10)

        # ==================== Row 1: Recharge & Level/Job (1 : 1) ====================
        row1 = QHBoxLayout()
        row1.setSpacing(10)

        # ---- Card 1: Unified Recharge ----
        gb_recharge = QGroupBox("💎 统一充值与数值发放")
        rc_lay = QVBoxLayout(gb_recharge)
        rc_lay.setSpacing(10)

        rc_form = QFormLayout()
        rc_form.setSpacing(8)
        rc_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.cb_recharge_type = QComboBox()
        self.cb_recharge_type.addItem("D币(点券)", "cera")
        self.cb_recharge_type.addItem("D点(代币券)", "cera_point")
        self.cb_recharge_type.addItem("金币", "add_money")
        self.cb_recharge_type.addItem("SP点", "add_sp")
        self.cb_recharge_type.addItem("TP点", "add_tp")
        self.cb_recharge_type.addItem("QP点", "add_qp")

        self.sp_amount = QSpinBox()
        self.sp_amount.setRange(1, 999_999_999)
        self.sp_amount.setValue(100_000)
        self.sp_amount.setSingleStep(10_000)
        self.sp_amount.setGroupSeparatorShown(True)

        rc_form.addRow("发放类型:", self.cb_recharge_type)
        rc_form.addRow("发放数量:", self.sp_amount)
        rc_lay.addLayout(rc_form)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        lbl_preset = QLabel("快捷额度:")
        lbl_preset.setStyleSheet("color: #8A9BB8; background: transparent;")
        preset_row.addWidget(lbl_preset)

        for label, val in (("+1万", 10_000), ("+10万", 100_000), ("+1000万", 10_000_000)):
            b = QPushButton(label)
            b.clicked.connect(lambda _chk=False, v=val: self.sp_amount.setValue(v))
            preset_row.addWidget(b)
        preset_row.addStretch(1)
        rc_lay.addLayout(preset_row)

        self.btn_recharge = QPushButton("⚡ 立即发放")
        self.btn_recharge.setProperty("variant", "primary")
        self.btn_recharge.setMinimumHeight(36)
        self.btn_recharge.clicked.connect(self._do_recharge)
        rc_lay.addWidget(self.btn_recharge)
        rc_lay.addStretch(1)

        row1.addWidget(gb_recharge, 1)

        # ---- Card 2: Level & Job/Awakening ----
        gb_job = QGroupBox("🧙 角色等级与转职 / 觉醒")
        job_lay = QVBoxLayout(gb_job)
        job_lay.setSpacing(10)

        lev_row = QHBoxLayout()
        lev_row.setSpacing(8)
        lbl_lev = QLabel("目标等级:")
        lbl_lev.setStyleSheet("color: #8A9BB8; background: transparent;")
        self.sp_level = QSpinBox()
        self.sp_level.setRange(1, 85)
        self.sp_level.setValue(85)
        self.sp_level.setFixedWidth(96)

        self.btn_set_level = QPushButton("修改等级")
        self.btn_set_level.setProperty("variant", "primary")
        self.btn_set_level.clicked.connect(self._do_set_level)

        lev_row.addWidget(lbl_lev)
        lev_row.addWidget(self.sp_level)
        lev_row.addWidget(self.btn_set_level, 1)
        job_lay.addLayout(lev_row)

        job_form = QFormLayout()
        job_form.setSpacing(8)
        job_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.cb_base_job = QComboBox()
        self.cb_base_job.currentIndexChanged.connect(self._on_base_job_changed)

        self.cb_grow_type = QComboBox()

        job_form.addRow("基础职业:", self.cb_base_job)
        job_form.addRow("转职 / 觉醒:", self.cb_grow_type)
        job_lay.addLayout(job_form)

        self.btn_set_job = QPushButton("应用转职 / 觉醒")
        self.btn_set_job.setProperty("variant", "primary")
        self.btn_set_job.setMinimumHeight(36)
        self.btn_set_job.clicked.connect(self._do_set_job)
        job_lay.addWidget(self.btn_set_job)
        job_lay.addStretch(1)

        row1.addWidget(gb_job, 1)
        root.addLayout(row1, 1)

        # ==================== Row 2: VIP/Security & Growth Perks (1 : 1) ====================
        row2 = QHBoxLayout()
        row2.setSpacing(10)

        # ---- Card 3: VIP & Account Security ----
        gb_sec = QGroupBox("🛡️ VIP 与账号安全管理")
        sec_lay = QVBoxLayout(gb_sec)
        sec_lay.setSpacing(10)

        sec_grid = QGridLayout()
        sec_grid.setSpacing(8)

        self.btn_set_vip = QPushButton("👑 设置 VIP")
        self.btn_set_vip.setMinimumHeight(34)
        self.btn_set_vip.clicked.connect(
            lambda: self._run_gm(self.btn_set_vip, "set_vip", {"vip": "1"}, require_char=False)
        )

        self.btn_revoke_vip = QPushButton("撤销 VIP")
        self.btn_revoke_vip.setMinimumHeight(34)
        self.btn_revoke_vip.clicked.connect(
            lambda: self._run_gm(self.btn_revoke_vip, "revoke_vip", require_char=False)
        )

        self.btn_unlock_punish = QPushButton("🔓 解除账号安全制裁(交易/出售限制)")
        self.btn_unlock_punish.setProperty("variant", "primary")
        self.btn_unlock_punish.setMinimumHeight(34)
        self.btn_unlock_punish.clicked.connect(
            lambda: self._run_gm(self.btn_unlock_punish, "unlock_punish", require_char=False)
        )

        self.btn_unlock_create = QPushButton("解单日创角限制")
        self.btn_unlock_create.setMinimumHeight(34)
        self.btn_unlock_create.clicked.connect(
            lambda: self._run_gm(self.btn_unlock_create, "unlock_char_create", require_char=False)
        )

        sec_grid.addWidget(self.btn_set_vip, 0, 0)
        sec_grid.addWidget(self.btn_revoke_vip, 0, 1)
        sec_grid.addWidget(self.btn_unlock_punish, 1, 0)
        sec_grid.addWidget(self.btn_unlock_create, 1, 1)
        sec_lay.addLayout(sec_grid)

        pwd_row = QHBoxLayout()
        pwd_row.setSpacing(8)
        self.ed_new_pwd = QLineEdit()
        self.ed_new_pwd.setPlaceholderText("输入新登录密码（自动 MD5 加密写入）")
        self.ed_new_pwd.setEchoMode(QLineEdit.PasswordEchoOnEdit)

        self.btn_change_pwd = QPushButton("🔑 修改登录密码")
        self.btn_change_pwd.clicked.connect(self._do_change_password)

        pwd_row.addWidget(self.ed_new_pwd, 1)
        pwd_row.addWidget(self.btn_change_pwd)
        sec_lay.addLayout(pwd_row)
        sec_lay.addStretch(1)

        row2.addWidget(gb_sec, 1)

        # ---- Card 4: One-Click Character Growth Perks (2x3) ----
        gb_perks = QGroupBox("🚀 一键角色成长特权")
        perks_lay = QVBoxLayout(gb_perks)
        perks_lay.setSpacing(8)

        perks_grid = QGridLayout()
        perks_grid.setSpacing(8)

        perk_specs = [
            ("⚡ 满疲劳 (156)", "full_fatigue", {}, None, 0, 0),
            ("🔓 开启左右槽", "open_slots", {"flag": 3}, None, 0, 1),
            ("🎒 无限负重", "unlimited_weight", {}, None, 0, 2),
            ("🧪 副职业满级", "expert_job_full", {}, None, 1, 0),
            ("🛡️ 解除装备穿戴Lv", "max_equip_level", {}, None, 1, 1),
            ("🔥 解锁全图地狱/噩梦", "all_hell", {}, "success", 1, 2),
        ]
        for text, action, payload, variant, r, c in perk_specs:
            btn = QPushButton(text)
            btn.setMinimumHeight(40)
            if variant:
                btn.setProperty("variant", variant)
            btn.clicked.connect(
                lambda _chk=False, b=btn, act=action, pl=payload: self._run_gm(b, act, pl)
            )
            perks_grid.addWidget(btn, r, c)

        perks_lay.addLayout(perks_grid)
        perks_lay.addStretch(1)

        row2.addWidget(gb_perks, 1)
        root.addLayout(row2, 1)

        # ==================== Bottom Compact Notice & Utility ====================
        foot_bar = QHBoxLayout()
        foot_bar.setSpacing(10)
        lbl_tip = QLabel(
            "💡 提示：物品 / 时装 / 宠物 / 邮箱的批量删除与单件编辑（+12 强化、锻造、红字增幅、改数量）已整合至「🎒 角色物品与邮箱」页签。"
            " 修改角色属性前请先在游戏内按 Esc →「选择频道」以防旧缓存覆盖。"
        )
        lbl_tip.setWordWrap(True)
        lbl_tip.setStyleSheet(
            "background-color: rgba(59, 130, 246, 0.10); "
            "border: 1px solid rgba(59, 130, 246, 0.35); "
            "border-radius: 6px; padding: 8px 12px; color: #93C5FD; font-weight: 500;"
        )
        btn_rel_names = QPushButton("🏷️ 释放已删除角色名")
        btn_rel_names.setMinimumHeight(38)
        btn_rel_names.clicked.connect(
            lambda: self._run_cleanup(
                btn_rel_names,
                "release_deleted_names",
                "确认释放已删除角色名",
                "将为全服所有已删除角色（delete_flag=1）自动添加 del_ 前缀以释放原角色名。\n确定执行吗？",
                False,
            )
        )
        foot_bar.addWidget(lbl_tip, 1)
        foot_bar.addWidget(btn_rel_names)
        root.addLayout(foot_bar)

    def _wire_signals(self) -> None:
        self.state.accounts_updated.connect(self._on_accounts_updated)
        self.state.selection_changed.connect(self._on_selection_changed)

    # ==================== State Sync ====================

    def _on_accounts_updated(
        self,
        _accounts: List[Dict[str, Any]],
        _characters: List[Dict[str, Any]],
        _jobs: Dict[int, str],
        _grows: Dict[tuple, str],
    ) -> None:
        self._populate_jobs(self.state.jobs)
        if self.state.selected_char:
            self._sync_char_inputs(self.state.selected_char)

    def _populate_jobs(self, jobs: Dict[int, str]) -> None:
        cur_job = self.cb_base_job.currentData()
        self._syncing_job = True
        try:
            self.cb_base_job.clear()
            for jid in sorted(jobs.keys()):
                self.cb_base_job.addItem(f"{jid} - {jobs[jid]}", int(jid))
            if cur_job is not None:
                idx = self.cb_base_job.findData(int(cur_job))
                if idx >= 0:
                    self.cb_base_job.setCurrentIndex(idx)
        finally:
            self._syncing_job = False
        self._refresh_grow_combo()

    def _refresh_grow_combo(self, preferred_grow: Optional[int] = None) -> None:
        job_data = self.cb_base_job.currentData()
        job_id = int(job_data) if job_data is not None else 0

        self.cb_grow_type.clear()
        self.cb_grow_type.addItem("0 - 未转职", 0)

        matched = sorted(
            ((int(gid), str(gname)) for (jid, gid), gname in self.state.grows.items() if int(jid) == job_id),
            key=lambda x: x[0],
        )
        for gid, gname in matched:
            self.cb_grow_type.addItem(f"{gid} - {gname}", gid)

        if preferred_grow is not None:
            idx = self.cb_grow_type.findData(int(preferred_grow))
            if idx < 0:
                self.cb_grow_type.addItem(f"{preferred_grow} - 转职#{preferred_grow}", int(preferred_grow))
                idx = self.cb_grow_type.count() - 1
            self.cb_grow_type.setCurrentIndex(idx)

    def _on_base_job_changed(self, _idx: int) -> None:
        if self._syncing_job:
            return
        self._refresh_grow_combo(preferred_grow=0)

    def _on_selection_changed(
        self,
        _acc: Optional[Dict[str, Any]],
        ch: Optional[Dict[str, Any]],
    ) -> None:
        if ch:
            self._sync_char_inputs(ch)

    def _sync_char_inputs(self, ch: Dict[str, Any]) -> None:
        lev = max(1, min(85, int(ch.get("lev") or 1)))
        self.sp_level.setValue(lev)

        job_id = int(ch.get("job") or 0)
        grow_id = int(ch.get("grow_type") or 0)

        self._syncing_job = True
        try:
            idx = self.cb_base_job.findData(job_id)
            if idx < 0 and self.cb_base_job.count() > 0:
                self.cb_base_job.addItem(f"{job_id} - {ch.get('job_name', f'职业{job_id}')}", job_id)
                idx = self.cb_base_job.count() - 1
            if idx >= 0:
                self.cb_base_job.setCurrentIndex(idx)
        finally:
            self._syncing_job = False

        self._refresh_grow_combo(preferred_grow=grow_id)

    # ==================== Target Validation & Async Runner ====================

    def _get_target_ids(self, require_char: bool = True, require_account: bool = True) -> Optional[tuple[int, int]]:
        ch = self.state.selected_char
        acc = self.state.selected_account
        charac_no = int(ch["charac_no"]) if ch and ch.get("charac_no") is not None else 0
        uid = int((acc or {}).get("uid") or (ch or {}).get("uid") or 0)

        if require_char and not charac_no:
            self.state.notify("请先在顶部选择目标角色", True)
            return None
        if require_account and not uid:
            self.state.notify("请先在顶部选择目标账号或角色", True)
            return None
        return charac_no, uid

    def _handle_gm_error(self, err: str) -> None:
        first_line = err.splitlines()[0] if err else "操作失败"
        self.state.notify(first_line, True)
        if "\n" in err or "选择频道" in err:
            show_warning(self, "安全防覆盖拦截", err)

    def _run_gm(
        self,
        btn: QPushButton,
        action: str,
        payload: Optional[Dict[str, Any]] = None,
        require_char: bool = True,
        require_account: bool = True,
        on_success: Optional[Callable[[], None]] = None,
    ) -> None:
        ids = self._get_target_ids(require_char=require_char, require_account=require_account)
        if ids is None:
            return
        charac_no, uid = ids

        btn.setEnabled(False)

        def _done(msg: str) -> None:
            btn.setEnabled(True)
            self.state.notify(str(msg or "操作成功"))
            if on_success:
                on_success()
            self.on_reload_all()

        def _err(err: str) -> None:
            btn.setEnabled(True)
            self._handle_gm_error(err)

        run_for(self,
            studio_service.run_gm_action,
            action,
            charac_no,
            uid,
            dict(payload or {}),
            on_done=_done,
            on_error=_err,
        )

    # ==================== Card Handlers ====================

    def _do_recharge(self) -> None:
        key = str(self.cb_recharge_type.currentData() or "cera")
        amount = int(self.sp_amount.value())

        if key in ("cera", "cera_point"):
            ids = self._get_target_ids(require_char=False, require_account=True)
            if ids is None:
                return
            _, uid = ids
            is_point = key == "cera_point"

            self.btn_recharge.setEnabled(False)

            def _done(msg: str) -> None:
                self.btn_recharge.setEnabled(True)
                self.state.notify(str(msg))
                self.on_reload_all()

            def _err(err: str) -> None:
                self.btn_recharge.setEnabled(True)
                self._handle_gm_error(err)

            run_for(self,
                studio_service.recharge_cera,
                uid,
                amount,
                is_point=is_point,
                on_done=_done,
                on_error=_err,
            )
        else:
            self._run_gm(self.btn_recharge, key, {"amount": amount}, require_char=True, require_account=False)

    def _do_set_level(self) -> None:
        lev = int(self.sp_level.value())
        self._run_gm(self.btn_set_level, "set_level", {"level": lev})

    def _do_set_job(self) -> None:
        if self.cb_base_job.count() == 0:
            self.state.notify("职业数据尚未加载，请先刷新数据库", True)
            return
        job_id = int(self.cb_base_job.currentData() or 0)
        grow_id = int(self.cb_grow_type.currentData() or 0)
        self._run_gm(self.btn_set_job, "set_job", {"job": job_id, "grow_type": grow_id})

    def _do_change_password(self) -> None:
        ids = self._get_target_ids(require_char=False, require_account=True)
        if ids is None:
            return
        _, uid = ids
        new_pwd = self.ed_new_pwd.text().strip()
        if not new_pwd:
            self.state.notify("请先输入新的登录密码", True)
            return

        acc_name = (self.state.selected_account or {}).get("accountname") or f"UID={uid}"
        if not confirm_danger(
            self,
            "确认修改登录密码",
            f"确定要修改账号【{acc_name} (UID:{uid})】的登录密码吗？\n修改后需使用新密码登录游戏。",
        ):
            return

        self._run_gm(
            self.btn_change_pwd,
            "change_password",
            {"password": new_pwd},
            require_char=False,
            require_account=True,
            on_success=self.ed_new_pwd.clear,
        )

    def _run_cleanup(
        self,
        btn: QPushButton,
        action: str,
        confirm_title: str,
        confirm_text: str,
        require_char: bool,
    ) -> None:
        if require_char:
            ids = self._get_target_ids(require_char=True, require_account=False)
            if ids is None:
                return
            ch = self.state.selected_char or {}
            cname = ch.get("charac_name", f"#{ids[0]}")
            full_text = f"目标角色：[{ids[0]}] {cname}\n\n{confirm_text}"
        else:
            full_text = confirm_text

        if not confirm_danger(self, confirm_title, full_text):
            return

        self._run_gm(
            btn,
            action,
            {},
            require_char=require_char,
            require_account=False,
        )
