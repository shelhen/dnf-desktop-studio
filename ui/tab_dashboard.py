"""
Tab 1: Dashboard — Account/Character Lookup, MySQL Settings, Quick Launcher & Live Info.
Inspired by RY工具's "基础数据" layout, modernized in Fluent Dark.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ui.components.async_requests import RequestScope, run_for
from ui.components.tables import fit_page_content
from core.config import load_config
from core.studio_service import studio_service
from ui.widgets import AppState, confirm_danger


def _make_kv_labels(title: str) -> tuple[QLabel, QLabel]:
    k = QLabel(title)
    k.setStyleSheet("color: #8A9BB8; font-weight: 500; background: transparent;")
    v = QLabel("—")
    v.setTextInteractionFlags(Qt.TextSelectableByMouse)
    v.setStyleSheet("color: #E6EDF7; font-weight: 600; background: transparent;")
    return k, v


class DashboardTab(QWidget):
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

        self._accounts_by_uid: Dict[int, Dict[str, Any]] = {}
        self._visible_chars: List[Dict[str, Any]] = []
        self._syncing_table = False

        self._build_ui()
        fit_page_content(self)
        self._wire_signals()

        # Sync if state already contains data
        if self.state.accounts or self.state.characters:
            self._on_accounts_updated(
                self.state.accounts,
                self.state.characters,
                self.state.jobs,
                self.state.grows,
            )
            self._on_selection_changed(self.state.selected_account, self.state.selected_char)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(10)

        # ==================== Top Area (6 : 4) ====================
        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        # ---- Left: Character Search & Table ----
        gb_list = QGroupBox("查询列表与角色选择")
        lv = QVBoxLayout(gb_list)
        lv.setSpacing(8)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)

        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("输入角色名 / 账号名 / UID / 角色ID")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.returnPressed.connect(self._apply_filter)

        self.cb_search_type = QComboBox()
        self.cb_search_type.addItems(["全部", "按角色名", "按账号名", "按UID"])
        self.cb_search_type.setFixedWidth(104)
        self.cb_search_type.currentIndexChanged.connect(self._apply_filter)

        self.btn_search = QPushButton("🔍 查询")
        self.btn_search.setProperty("variant", "primary")
        self.btn_search.clicked.connect(self._apply_filter)

        self.btn_load_all = QPushButton("加载全服")
        self.btn_load_all.clicked.connect(self._load_all_server)

        filter_row.addWidget(self.ed_search, 1)
        filter_row.addWidget(self.cb_search_type)
        filter_row.addWidget(self.btn_search)
        filter_row.addWidget(self.btn_load_all)
        lv.addLayout(filter_row)

        self.tbl_chars = QTableWidget(0, 6)
        self.tbl_chars.setHorizontalHeaderLabels(["角色编号", "角色名", "等级", "职业/觉醒", "所属账号", "UID"])
        self.tbl_chars.setAlternatingRowColors(True)
        self.tbl_chars.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_chars.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_chars.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_chars.verticalHeader().setVisible(False)
        self.tbl_chars.verticalHeader().setDefaultSectionSize(30)

        hdr = self.tbl_chars.horizontalHeader()
        hdr.setStretchLastSection(True)
        hdr.setSectionResizeMode(QHeaderView.Interactive)
        self.tbl_chars.setColumnWidth(0, 76)
        self.tbl_chars.setColumnWidth(1, 148)
        self.tbl_chars.setColumnWidth(2, 58)
        self.tbl_chars.setColumnWidth(3, 155)
        self.tbl_chars.setColumnWidth(4, 125)

        self.tbl_chars.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.tbl_chars.cellClicked.connect(self._on_table_cell_clicked)
        lv.addWidget(self.tbl_chars, 1)

        top_row.addWidget(gb_list, 6)

        # ---- Right: DB Connection + Quick Launcher & VM ----
        right_col = QVBoxLayout()
        right_col.setSpacing(10)

        gb_db = QGroupBox("数据库连接与服务端设置")
        db_lay = QVBoxLayout(gb_db)
        db_lay.setSpacing(8)

        srv = load_config().get("server", {})
        form = QFormLayout()
        form.setSpacing(7)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.ed_host = QLineEdit(str(srv.get("host", "")))
        self.ed_host.setPlaceholderText("例如 127.0.0.1 或你的服务器地址")

        self.ed_user = QLineEdit(str(srv.get("mysql_user", "game")))

        pwd_wrap = QWidget()
        pwd_lay = QHBoxLayout(pwd_wrap)
        pwd_lay.setContentsMargins(0, 0, 0, 0)
        pwd_lay.setSpacing(6)
        self.ed_pwd = QLineEdit(str(srv.get("mysql_password", "")))
        self.ed_pwd.setEchoMode(QLineEdit.Password)
        self.chk_hide_pwd = QCheckBox("隐藏密码")
        self.chk_hide_pwd.setChecked(True)
        self.chk_hide_pwd.toggled.connect(self._toggle_pwd_echo)
        pwd_lay.addWidget(self.ed_pwd, 1)
        pwd_lay.addWidget(self.chk_hide_pwd)

        self.sp_port = QSpinBox()
        self.sp_port.setRange(1, 65535)
        self.sp_port.setValue(int(srv.get("mysql_port", 3306)))

        form.addRow("IP地址:", self.ed_host)
        form.addRow("用户名:", self.ed_user)
        form.addRow("密码:", pwd_wrap)
        form.addRow("MySQL端口:", self.sp_port)
        db_lay.addLayout(form)

        db_btns = QHBoxLayout()
        db_btns.setSpacing(8)
        self.btn_save_reconnect = QPushButton("🔌 保存并重连")
        self.btn_save_reconnect.setProperty("variant", "primary")
        self.btn_save_reconnect.clicked.connect(self._save_and_reconnect)

        self.btn_test_conn = QPushButton("⚡ 测试连接")
        self.btn_test_conn.clicked.connect(self._test_connection)

        db_btns.addWidget(self.btn_save_reconnect, 1)
        db_btns.addWidget(self.btn_test_conn, 1)
        db_lay.addLayout(db_btns)
        right_col.addWidget(gb_db)

        gb_ctrl = QGroupBox("快捷启动与虚拟机控制")
        ctrl_grid = QGridLayout(gb_ctrl)
        ctrl_grid.setSpacing(8)

        self.btn_launch_dof = QPushButton("▶ 启动 DOFLogin")
        self.btn_launch_dof.setProperty("variant", "accent")
        self.btn_launch_dof.setMinimumHeight(36)
        self.btn_launch_dof.clicked.connect(self._launch_dof)

        self.btn_vm_start = QPushButton("🚀 启动虚拟机")
        self.btn_vm_start.setProperty("variant", "success")
        self.btn_vm_start.setMinimumHeight(36)
        self.btn_vm_start.clicked.connect(self._vm_start)

        self.btn_restart_dnf = QPushButton("🔄 重启 DNF 服务端")
        self.btn_restart_dnf.setProperty("variant", "primary")
        self.btn_restart_dnf.setMinimumHeight(36)
        self.btn_restart_dnf.clicked.connect(self._restart_dnf)

        self.btn_vm_stop = QPushButton("⏹ 软关机虚拟机")
        self.btn_vm_stop.setProperty("variant", "danger")
        self.btn_vm_stop.setMinimumHeight(36)
        self.btn_vm_stop.clicked.connect(self._vm_stop)

        ctrl_grid.addWidget(self.btn_launch_dof, 0, 0)
        ctrl_grid.addWidget(self.btn_vm_start, 0, 1)
        ctrl_grid.addWidget(self.btn_restart_dnf, 1, 0)
        ctrl_grid.addWidget(self.btn_vm_stop, 1, 1)
        right_col.addWidget(gb_ctrl)
        right_col.addStretch(1)

        top_row.addLayout(right_col, 4)
        root.addLayout(top_row, 3)

        # ==================== Bottom Area (5 : 5) ====================
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(10)

        # ---- Left: Account Info ----
        gb_acc = QGroupBox("账号信息")
        acc_grid = QGridLayout(gb_acc)
        acc_grid.setHorizontalSpacing(14)
        acc_grid.setVerticalSpacing(8)

        k_uid, self.lbl_acc_uid = _make_kv_labels("UID:")
        k_user, self.lbl_acc_user = _make_kv_labels("用户名:")
        k_cera, self.lbl_acc_cera = _make_kv_labels("D币余额(点券):")
        k_pt, self.lbl_acc_point = _make_kv_labels("D点余额(代币券):")
        k_vip, self.lbl_acc_vip = _make_kv_labels("VIP状态:")
        k_punish, self.lbl_acc_punish = _make_kv_labels("安全制裁/封停状态:")
        k_online, self.lbl_acc_online = _make_kv_labels("实时在线状态:")

        self.btn_check_online = QPushButton("🔍 检测在线")
        self.btn_check_online.setMinimumHeight(30)
        self.btn_check_online.clicked.connect(self._check_online)

        online_box = QWidget()
        online_box.setStyleSheet("background: transparent;")
        online_hl = QHBoxLayout(online_box)
        online_hl.setContentsMargins(0, 0, 0, 0)
        online_hl.setSpacing(8)
        online_hl.addWidget(self.lbl_acc_online)
        online_hl.addWidget(self.btn_check_online)
        online_hl.addStretch(1)

        acc_grid.addWidget(k_uid, 0, 0)
        acc_grid.addWidget(self.lbl_acc_uid, 0, 1)
        acc_grid.addWidget(k_user, 0, 2)
        acc_grid.addWidget(self.lbl_acc_user, 0, 3)

        acc_grid.addWidget(k_cera, 1, 0)
        acc_grid.addWidget(self.lbl_acc_cera, 1, 1)
        acc_grid.addWidget(k_pt, 1, 2)
        acc_grid.addWidget(self.lbl_acc_point, 1, 3)

        acc_grid.addWidget(k_vip, 2, 0)
        acc_grid.addWidget(self.lbl_acc_vip, 2, 1)
        acc_grid.addWidget(k_punish, 2, 2)
        acc_grid.addWidget(self.lbl_acc_punish, 2, 3)

        acc_grid.addWidget(k_online, 3, 0)
        acc_grid.addWidget(online_box, 3, 1, 1, 3)

        acc_grid.setColumnStretch(1, 1)
        acc_grid.setColumnStretch(3, 1)
        bottom_row.addWidget(gb_acc, 5)

        # ---- Right: Current Character Info ----
        gb_char = QGroupBox("当前角色信息")
        char_grid = QGridLayout(gb_char)
        char_grid.setHorizontalSpacing(14)
        char_grid.setVerticalSpacing(8)

        k_cno, self.lbl_ch_no = _make_kv_labels("角色编号:")
        k_cname, self.lbl_ch_name = _make_kv_labels("角色名:")
        k_lev, self.lbl_ch_lev = _make_kv_labels("等级:")
        k_job, self.lbl_ch_job = _make_kv_labels("基础职业 / 觉醒:")
        k_money, self.lbl_ch_money = _make_kv_labels("金币:")
        k_pts, self.lbl_ch_pts = _make_kv_labels("SP / TP / QP:")
        k_fat, self.lbl_ch_fatigue = _make_kv_labels("疲劳值 (当前/上限):")
        k_expjob, self.lbl_ch_expert = _make_kv_labels("副职业 ID:")

        char_grid.addWidget(k_cno, 0, 0)
        char_grid.addWidget(self.lbl_ch_no, 0, 1)
        char_grid.addWidget(k_cname, 0, 2)
        char_grid.addWidget(self.lbl_ch_name, 0, 3)

        char_grid.addWidget(k_lev, 1, 0)
        char_grid.addWidget(self.lbl_ch_lev, 1, 1)
        char_grid.addWidget(k_job, 1, 2)
        char_grid.addWidget(self.lbl_ch_job, 1, 3)

        char_grid.addWidget(k_money, 2, 0)
        char_grid.addWidget(self.lbl_ch_money, 2, 1)
        char_grid.addWidget(k_pts, 2, 2)
        char_grid.addWidget(self.lbl_ch_pts, 2, 3)

        char_grid.addWidget(k_fat, 3, 0)
        char_grid.addWidget(self.lbl_ch_fatigue, 3, 1)
        char_grid.addWidget(k_expjob, 3, 2)
        char_grid.addWidget(self.lbl_ch_expert, 3, 3)

        char_grid.setColumnStretch(1, 1)
        char_grid.setColumnStretch(3, 1)
        bottom_row.addWidget(gb_char, 5)

        root.addLayout(bottom_row, 1)

    def _wire_signals(self) -> None:
        self.state.accounts_updated.connect(self._on_accounts_updated)
        self.state.selection_changed.connect(self._on_selection_changed)

    # ==================== Table & Filtering ====================

    def _on_accounts_updated(
        self,
        _accounts: List[Dict[str, Any]],
        _characters: List[Dict[str, Any]],
        _jobs: Dict[int, str],
        _grows: Dict[tuple, str],
    ) -> None:
        self._accounts_by_uid = {int(a["uid"]): a for a in self.state.accounts if "uid" in a}
        self._refresh_config_fields()
        self._apply_filter()

    def _refresh_config_fields(self) -> None:
        srv = load_config().get("server", {})
        if not self.ed_host.hasFocus():
            self.ed_host.setText(str(srv.get("host", "")))
        if not self.ed_user.hasFocus():
            self.ed_user.setText(str(srv.get("mysql_user", "game")))
        if not self.ed_pwd.hasFocus():
            self.ed_pwd.setText(str(srv.get("mysql_password", "")))
        if not self.sp_port.hasFocus():
            self.sp_port.setValue(int(srv.get("mysql_port", 3306)))

    def _load_all_server(self) -> None:
        self.ed_search.clear()
        self.cb_search_type.setCurrentIndex(0)
        self.on_reload_all()

    def _apply_filter(self) -> None:
        kw = self.ed_search.text().strip().lower()
        mode = self.cb_search_type.currentText()
        filtered: List[Dict[str, Any]] = []

        for ch in self.state.characters:
            uid = int(ch.get("uid") or 0)
            acc = self._accounts_by_uid.get(uid)
            acc_name = str(acc.get("accountname", "")) if acc else ""
            ch_name = str(ch.get("charac_name", ""))
            ch_no = str(ch.get("charac_no", ""))
            uid_s = str(uid)

            if kw:
                if mode == "按角色名":
                    if kw not in ch_name.lower():
                        continue
                elif mode == "按账号名":
                    if kw not in acc_name.lower():
                        continue
                elif mode == "按UID":
                    if kw not in uid_s:
                        continue
                else:
                    if (
                        kw not in ch_name.lower()
                        and kw not in acc_name.lower()
                        and kw not in uid_s
                        and kw not in ch_no
                    ):
                        continue
            filtered.append(ch)

        self._populate_table(filtered)

    def _populate_table(self, chars: List[Dict[str, Any]]) -> None:
        self._syncing_table = True
        try:
            self._visible_chars = chars
            self.tbl_chars.setRowCount(len(chars))
            sel_cno = self.state.selected_char.get("charac_no") if self.state.selected_char else None
            row_to_select = -1

            for row, ch in enumerate(chars):
                uid = int(ch.get("uid") or 0)
                acc = self._accounts_by_uid.get(uid)
                acc_name = str(acc.get("accountname", "")) if acc else f"UID:{uid}"
                job_str = f"{ch.get('job_name', '')} / {ch.get('grow_name', '')}".strip(" /")

                vals = [
                    str(ch.get("charac_no", "")),
                    str(ch.get("charac_name", "")),
                    f"Lv.{ch.get('lev', 0)}",
                    job_str,
                    acc_name,
                    str(uid),
                ]
                for col, text in enumerate(vals):
                    item = QTableWidgetItem(text)
                    if col in (0, 2, 5):
                        item.setTextAlignment(Qt.AlignCenter)
                    if col == 0:
                        item.setData(Qt.UserRole, ch)
                    self.tbl_chars.setItem(row, col, item)

                if sel_cno is not None and ch.get("charac_no") == sel_cno:
                    row_to_select = row

            if row_to_select >= 0:
                self.tbl_chars.selectRow(row_to_select)
        finally:
            self._syncing_table = False

    def _select_row_char(self, row: int) -> None:
        if self._syncing_table or row < 0 or row >= len(self._visible_chars):
            return
        ch = self._visible_chars[row]
        if self.state.selected_char and self.state.selected_char.get("charac_no") == ch.get("charac_no"):
            return
        self.state.select_character(ch)

    def _on_table_cell_clicked(self, row: int, _col: int) -> None:
        self._select_row_char(row)

    def _on_table_selection_changed(self) -> None:
        if self._syncing_table:
            return
        rows = self.tbl_chars.selectionModel().selectedRows()
        if rows:
            self._select_row_char(rows[0].row())

    # ==================== Selection Info Panels ====================

    def _on_selection_changed(
        self,
        acc: Optional[Dict[str, Any]],
        ch: Optional[Dict[str, Any]],
    ) -> None:
        self._request_scope.invalidate("online")
        self.btn_check_online.setEnabled(True)
        # Highlight matching row in table without re-emitting
        if ch:
            target_cno = ch.get("charac_no")
            self._syncing_table = True
            try:
                for row, item_ch in enumerate(self._visible_chars):
                    if item_ch.get("charac_no") == target_cno:
                        if self.tbl_chars.currentRow() != row:
                            self.tbl_chars.selectRow(row)
                        break
            finally:
                self._syncing_table = False

        # Update Account Info
        if acc:
            self.lbl_acc_uid.setText(str(acc.get("uid", "—")))
            self.lbl_acc_user.setText(str(acc.get("accountname", "—")))

            cera = int(acc.get("cera") or 0)
            cera_pt = int(acc.get("cera_point") or 0)
            self.lbl_acc_cera.setText(f"{cera:,}")
            self.lbl_acc_cera.setStyleSheet("color: #FBBF24; font-weight: 700; background: transparent;")
            self.lbl_acc_point.setText(f"{cera_pt:,}")
            self.lbl_acc_point.setStyleSheet("color: #38BDF8; font-weight: 700; background: transparent;")

            vip_raw = str(acc.get("vip") or "").strip()
            if vip_raw and vip_raw != "0":
                self.lbl_acc_vip.setText(f"👑 VIP {vip_raw}")
                self.lbl_acc_vip.setStyleSheet("color: #FBBF24; font-weight: 700; background: transparent;")
            else:
                self.lbl_acc_vip.setText("普通账号")
                self.lbl_acc_vip.setStyleSheet("color: #94A3B8; font-weight: 600; background: transparent;")

            if acc.get("punished"):
                self.lbl_acc_punish.setText("⚠️ 受限 / 安全制裁中")
                self.lbl_acc_punish.setStyleSheet("color: #F87171; font-weight: 700; background: transparent;")
            else:
                self.lbl_acc_punish.setText("✅ 正常")
                self.lbl_acc_punish.setStyleSheet("color: #4ADE80; font-weight: 700; background: transparent;")

            self.lbl_acc_online.setText("未检测")
            self.lbl_acc_online.setStyleSheet("color: #94A3B8; font-weight: 600; background: transparent;")
        else:
            for lbl in (
                self.lbl_acc_uid,
                self.lbl_acc_user,
                self.lbl_acc_cera,
                self.lbl_acc_point,
                self.lbl_acc_vip,
                self.lbl_acc_punish,
                self.lbl_acc_online,
            ):
                lbl.setText("—")
                lbl.setStyleSheet("color: #94A3B8; font-weight: 600; background: transparent;")

        # Update Character Info
        if ch:
            self.lbl_ch_no.setText(str(ch.get("charac_no", "—")))
            self.lbl_ch_name.setText(str(ch.get("charac_name", "—")))
            self.lbl_ch_lev.setText(f"Lv.{ch.get('lev', 0)}")
            self.lbl_ch_lev.setStyleSheet("color: #93C5FD; font-weight: 700; background: transparent;")

            job_name = ch.get("job_name") or f"职业{ch.get('job', 0)}"
            grow_name = ch.get("grow_name") or "未转职"
            self.lbl_ch_job.setText(f"{job_name} / {grow_name}")

            money = int(ch.get("money") or 0)
            self.lbl_ch_money.setText(f"{money:,}")
            self.lbl_ch_money.setStyleSheet("color: #FBBF24; font-weight: 700; background: transparent;")

            sp = int(ch.get("remain_sp") or 0)
            tp = int(ch.get("remain_tp") or 0)
            qp = int(ch.get("qp") or 0)
            self.lbl_ch_pts.setText(f"{sp:,} / {tp:,} / {qp:,}")

            used_fat = int(ch.get("fatigue") or 0)
            max_fat = int(ch.get("max_fatigue") or 156)
            rem_fat = max(0, max_fat - used_fat)
            self.lbl_ch_fatigue.setText(f"{rem_fat} / {max_fat}")
            self.lbl_ch_fatigue.setToolTip(f"已消耗疲劳: {used_fat} / 上限: {max_fat}")

            exp_job = int(ch.get("expert_job") or 0)
            exp_val = int(ch.get("expert_job_exp") or 0)
            self.lbl_ch_expert.setText(f"{exp_job} (经验 {exp_val:,})" if exp_job else "0 (未学习)")
        else:
            for lbl in (
                self.lbl_ch_no,
                self.lbl_ch_name,
                self.lbl_ch_lev,
                self.lbl_ch_job,
                self.lbl_ch_money,
                self.lbl_ch_pts,
                self.lbl_ch_fatigue,
                self.lbl_ch_expert,
            ):
                lbl.setText("—")
                lbl.setStyleSheet("color: #94A3B8; font-weight: 600; background: transparent;")

    # ==================== Database Settings & Actions ====================

    def _toggle_pwd_echo(self, hide: bool) -> None:
        self.ed_pwd.setEchoMode(QLineEdit.Password if hide else QLineEdit.Normal)

    def _save_and_reconnect(self) -> None:
        host = self.ed_host.text().strip()
        user = self.ed_user.text().strip()
        if not host or not user:
            self.state.notify("IP地址与用户名不能为空", True)
            return

        cfg = load_config()
        cfg["server"]["host"] = host
        cfg["server"]["mysql_user"] = user
        cfg["server"]["mysql_password"] = self.ed_pwd.text()
        cfg["server"]["mysql_port"] = int(self.sp_port.value())

        self.btn_save_reconnect.setEnabled(False)
        self.state.notify("正在保存数据库配置并重连...")

        def _do() -> None:
            studio_service.reload_config_connections(cfg)

        def _done(_: Any) -> None:
            self.btn_save_reconnect.setEnabled(True)
            self.state.notify("配置已保存，正在刷新全服数据...")
            self.on_reload_all()

        def _err(err: str) -> None:
            self.btn_save_reconnect.setEnabled(True)
            self.state.notify(f"保存配置失败：{err}", True)

        run_for(self, _do, on_done=_done, on_error=_err)

    def _test_connection(self) -> None:
        self.btn_test_conn.setEnabled(False)
        self.state.notify("正在测试 MySQL 连接...")

        def _done(res: Dict[str, Any]) -> None:
            self.btn_test_conn.setEnabled(True)
            if res and res.get("ok"):
                self.state.notify(f"MySQL 连接测试成功！当前库中共 {res.get('accounts', 0)} 个账号")
            else:
                err = (res or {}).get("error", "未知错误")
                self.state.notify(f"MySQL 连接测试失败：{err}", True)

        def _err(err: str) -> None:
            self.btn_test_conn.setEnabled(True)
            self.state.notify(f"MySQL 连接测试异常：{err}", True)

        run_for(self, studio_service.test_mysql, key='connection', on_done=_done, on_error=_err)

    # ==================== Online Check ====================

    def _check_online(self) -> None:
        acc = self.state.selected_account
        ch = self.state.selected_char
        uid = int((acc or {}).get("uid") or (ch or {}).get("uid") or 0)
        if not uid:
            self.state.notify("请先选中一个账号或角色再检测在线状态", True)
            return

        self.btn_check_online.setEnabled(False)
        self.lbl_acc_online.setText("检测中...")
        self.lbl_acc_online.setStyleSheet("color: #FBBF24; font-weight: 600; background: transparent;")

        def _done(res: Dict[str, Any]) -> None:
            self.btn_check_online.setEnabled(True)
            cur_uid = int((self.state.selected_account or {}).get("uid") or (self.state.selected_char or {}).get("uid") or 0)
            if cur_uid != uid:
                return
            if res and res.get("known") is False:
                self.lbl_acc_online.setText("状态未知 · 请检查 DP2 连接")
                self.lbl_acc_online.setStyleSheet("color: #FBBF24; font-weight: 600; background: transparent;")
                self.state.notify("在线状态未确认，请检查 DP2 连接后重试", True)
            elif res and res.get("online"):
                cno = int(res.get("charac_no") or 0)
                detail = f"🟢 在线 (角色#{cno})" if cno > 0 else "🟢 在线"
                self.lbl_acc_online.setText(detail)
                self.lbl_acc_online.setStyleSheet("color: #4ADE80; font-weight: 700; background: transparent;")
                self.state.notify(f"账号 UID={uid} 当前{detail}")
            else:
                self.lbl_acc_online.setText("⚪ 离线")
                self.lbl_acc_online.setStyleSheet("color: #94A3B8; font-weight: 600; background: transparent;")
                self.state.notify(f"账号 UID={uid} 当前处于离线或选频道状态")

        def _err(err: str) -> None:
            self.btn_check_online.setEnabled(True)
            self.lbl_acc_online.setText("检测失败")
            self.lbl_acc_online.setStyleSheet("color: #F87171; font-weight: 600; background: transparent;")
            self.state.notify(f"在线状态检测失败：{err}", True)

        run_for(self, studio_service.check_account_online, uid, key='online', on_done=_done, on_error=_err)

    # ==================== Quick Launch & VM Control ====================

    def _run_control_task(
        self,
        btn: QPushButton,
        start_msg: str,
        fn: Callable[..., Any],
        *args: Any,
        reload_after: bool = False,
    ) -> None:
        btn.setEnabled(False)
        self.state.notify(start_msg)

        def _done(msg: Any) -> None:
            btn.setEnabled(True)
            self.state.notify(str(msg or "操作已完成"))
            if reload_after:
                self.on_reload_all()

        def _err(err: str) -> None:
            btn.setEnabled(True)
            self.state.notify(f"操作失败：{err}", True)

        run_for(self, fn, *args, on_done=_done, on_error=_err)

    def _launch_dof(self) -> None:
        self._run_control_task(
            self.btn_launch_dof,
            "正在启动 DOFLogin 登录器...",
            studio_service.launch_dof_login,
        )

    def _vm_start(self) -> None:
        self._run_control_task(
            self.btn_vm_start,
            "正在启动 DNF 服务端虚拟机...",
            studio_service.vm_control,
            "start",
            reload_after=True,
        )

    def _restart_dnf(self) -> None:
        self._run_control_task(
            self.btn_restart_dnf,
            "正在重启 DNF 服务端，请稍候...",
            studio_service.server_control,
            "restart_dnf",
            reload_after=True,
        )

    def _vm_stop(self) -> None:
        if not confirm_danger(
            self,
            "确认软关机虚拟机",
            "确定要向 DNF 服务端虚拟机发送软关机指令吗？\n关机后数据库与游戏频道将停止服务。",
        ):
            return
        self._run_control_task(
            self.btn_vm_stop,
            "正在向虚拟机发送软关机指令...",
            studio_service.vm_control,
            "stop",
            reload_after=True,
        )
