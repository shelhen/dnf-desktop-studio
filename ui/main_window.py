"""
DNF Desktop Studio — Main Window Shell (v2.0 Upgraded).
Features:
- Persistent Global Account & Character Switcher right in the Top Header (zero repeated switching!)
- 7 clear top-level tabs: 基础数据 / 超级功能 / 拍卖行发件 / 时装商城 / 角色物品与邮箱 / 任务与刷图助手 / 装备技能工坊
- Real-time MySQL & Channel status pills, one-click DOFLogin launcher, and external config dialog
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QStatusBar,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.components.async_requests import run_for, scope_for
from ui.components.dialogs import show_warning, show_error
from core.config import load_config, save_config
from core.studio_service import studio_service
from ui.tab_bag_mail import BagMailTab
from ui.tab_dashboard import DashboardTab
from ui.tab_mail_catalog import MailCatalogTab
from ui.tab_super_gm import SuperGmTab
from ui.tab_task_assist import TaskAssistTab
from ui.tab_wardrobe import WardrobeTab
from ui.tab_workshop_ops import WorkshopOpsTab
from ui.widgets import AppState, SettingsDialog


class MainWindow(QMainWindow):
    def __init__(self, *, auto_connect: bool = True) -> None:
        super().__init__()
        self.setWindowTitle("DNF Desktop Studio — 璀璨85完结版 桌面旗舰控制台")
        self.resize(1420, 880)
        self.setMinimumSize(1040, 640)
        self._requests_closed = False
        self._db_loading = False
        self._db_reload_pending = False
        self._ops_loading = False

        self.state = AppState()
        self._syncing_combos = False
        self._build_ui()
        self._wire_signals()

        screen = QApplication.primaryScreen()
        if screen:
            available = screen.availableGeometry()
            self.resize(min(1420, available.width() - 32), min(880, available.height() - 64))
        for index in range(7):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{index + 1}"), self)
            shortcut.activated.connect(lambda i=index: self.tabs.setCurrentIndex(i))
        QShortcut(QKeySequence("Ctrl+R"), self, activated=self.reload_accounts_and_status)
        if auto_connect:
            QTimer.singleShot(80, self.reload_accounts_and_status)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Top Header Bar with Global Account + Character Switcher ----
        header = QFrame()
        header.setObjectName("TopHeader")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(14, 8, 14, 8)
        header_layout.setSpacing(6)
        hl = QHBoxLayout()
        hl.setSpacing(10)
        header_layout.addLayout(hl)

        brand_box = QVBoxLayout()
        brand_box.setSpacing(1)
        lbl_title = QLabel("⚔️ DNF Desktop Studio")
        lbl_title.setObjectName("BrandTitle")
        lbl_sub = QLabel("璀璨85完结版 · 旗舰桌面工具")
        lbl_sub.setObjectName("BrandSub")
        brand_box.addWidget(lbl_title)
        brand_box.addWidget(lbl_sub)
        hl.addLayout(brand_box)
        hl.addStretch(1)

        # Global Account + Character Switcher (always visible on every tab!)
        switcher = QFrame()
        switcher.setStyleSheet(
            "QFrame { background-color: #182236; border: 1px solid #2A3B5E; border-radius: 8px; }"
            "QLabel { background: transparent; border: none; color: #93C5FD; font-size: 12px; font-weight: 600; }"
        )
        sl = QHBoxLayout(switcher)
        sl.setContentsMargins(10, 4, 10, 4)
        sl.setSpacing(6)
        sl.addWidget(QLabel("账号:"))
        self.cb_top_account = QComboBox()
        self.cb_top_account.setMinimumWidth(160)
        self.cb_top_account.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cb_top_account.setMinimumContentsLength(14)
        self.cb_top_account.currentIndexChanged.connect(self._on_top_account_changed)
        sl.addWidget(self.cb_top_account, 2)

        sl.addWidget(QLabel("当前角色:"))
        self.cb_top_char = QComboBox()
        self.cb_top_char.setMinimumWidth(220)
        self.cb_top_char.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cb_top_char.setMinimumContentsLength(22)
        self.cb_top_char.currentIndexChanged.connect(self._on_top_char_changed)
        sl.addWidget(self.cb_top_char, 4)

        self.lbl_top_punish = QLabel("")
        self.lbl_top_punish.setStyleSheet("color: #FCA5A5; font-weight: 700;")
        self.lbl_top_punish.setVisible(False)
        sl.addWidget(self.lbl_top_punish)
        header_layout.addWidget(switcher)

        self.pill_mysql = QLabel("MySQL: 检测中")
        self.pill_mysql.setProperty("class", "StatusPill")
        self.pill_server = QLabel("频道: 检测中")
        self.pill_server.setProperty("class", "StatusPill")
        hl.addWidget(self.pill_mysql)
        hl.addWidget(self.pill_server)

        self.btn_refresh = QPushButton("↻ 刷新")
        self.btn_refresh.setToolTip("刷新账号、角色与连接状态（Ctrl+R）")
        self.btn_refresh.clicked.connect(self.reload_accounts_and_status)
        sl.addWidget(self.btn_refresh)

        self.btn_settings = QPushButton("⚙️ 配置")
        self.btn_settings.clicked.connect(self.open_settings_dialog)
        hl.addWidget(self.btn_settings)

        self.btn_dof_login = QPushButton("▶ 启动 DOFLogin")
        self.btn_dof_login.setProperty("variant", "accent")
        self.btn_dof_login.clicked.connect(self.launch_dof_login)
        hl.addWidget(self.btn_dof_login)

        root.addWidget(header)

        # ---- Global Progress Banner ----
        self.progress_wrap = QFrame()
        self.progress_wrap.setStyleSheet("background-color: #16213A; border-bottom: 1px solid #263656;")
        self.progress_wrap.setVisible(False)
        pl = QHBoxLayout(self.progress_wrap)
        pl.setContentsMargins(16, 6, 16, 6)
        self.lbl_progress = QLabel("正在解析 Script.pvf...")
        self.lbl_progress.setStyleSheet("color: #93C5FD; font-size: 12px;")
        self.bar_progress = QProgressBar()
        self.bar_progress.setFixedWidth(280)
        pl.addWidget(self.lbl_progress, 1)
        pl.addWidget(self.bar_progress)
        root.addWidget(self.progress_wrap)

        # ---- Main 7-Tab Workspace ----
        tab_container = QWidget()
        tl = QVBoxLayout(tab_container)
        tl.setContentsMargins(10, 8, 10, 6)
        tl.setSpacing(0)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setExpanding(True)
        self.tab_dashboard = DashboardTab(self.state, self.reload_accounts_and_status)
        self.tab_super_gm = SuperGmTab(self.state, self.reload_accounts_and_status)
        self.tab_mail_catalog = MailCatalogTab(self.state)
        self.tab_wardrobe = WardrobeTab(self.state)
        self.tab_bag_mail = BagMailTab(self.state, self.reload_accounts_and_status)
        self.tab_task_assist = TaskAssistTab(self.state, self.reload_accounts_and_status)
        self.tab_workshop_ops = WorkshopOpsTab(self.state, self.refresh_ops_status, self.start_pvf_reindex)

        self.tabs.addTab(self.tab_dashboard, "📊 基础数据")
        self.tabs.addTab(self.tab_super_gm, "⚡ 超级功能")
        self.tabs.addTab(self.tab_mail_catalog, "🏛️ 拍卖行发件")
        self.tabs.addTab(self.tab_wardrobe, "👗 时装商城")
        self.tabs.addTab(self.tab_bag_mail, "🎒 物品与邮箱")
        self.tabs.addTab(self.tab_task_assist, "🚀 任务助手")
        self.tabs.addTab(self.tab_workshop_ops, "⚒️ 工坊与运维")
        for i in range(self.tabs.count()):
            self.tabs.setTabToolTip(i, f"{self.tabs.tabText(i)} · Ctrl+{i + 1}")

        tl.addWidget(self.tabs, 1)
        root.addWidget(tab_container, 1)

        # ---- Status Bar ----
        self.sb = QStatusBar()
        self.setStatusBar(self.sb)
        st = studio_service.get_catalog_stats()
        self.lbl_sb_right = QLabel(
            f"本地图鉴 {st.get('total_items', 0):,} 件 · 任务 {st.get('quests', 0):,}"
        )
        self.lbl_sb_right.setStyleSheet("padding-right: 10px; color: #7B8FAE;")
        self.lbl_sb_right.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.lbl_sb_right.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_sb_right.setMinimumWidth(260)
        self.lbl_sb_right.setMaximumWidth(480)
        self.sb.addPermanentWidget(self.lbl_sb_right)
        self.sb.showMessage("就绪 — 顶部可随时一键切换账号与角色，全页签自动同步")

    def _wire_signals(self) -> None:
        self.state.accounts_updated.connect(self._on_accounts_updated)
        self.state.selection_changed.connect(self._on_selection_changed)
        self.state.status_message.connect(self._on_status_message)
        self.state.open_workshop_item.connect(self._on_open_workshop_item)
        self.state.try_wardrobe_item.connect(self._on_try_wardrobe_item)
        self.tabs.currentChanged.connect(self._on_tab_changed)

    def _set_pill(self, lbl: QLabel, text: str, status: str) -> None:
        lbl.setText(text)
        lbl.setProperty("status", status)
        lbl.style().unpolish(lbl)
        lbl.style().polish(lbl)

    def _on_accounts_updated(self, accounts: List[Dict[str, Any]], characters: List[Dict[str, Any]], _j: Any, _g: Any) -> None:
        self._syncing_combos = True
        try:
            prev_uid = self.cb_top_account.currentData()
            self.cb_top_account.clear()
            self.cb_top_account.addItem(f"全部账号 ({len(accounts)})", None)
            for a in accounts:
                self.cb_top_account.addItem(f"{a['accountname']} (UID:{a['uid']})", a["uid"])
            if prev_uid is not None:
                idx = self.cb_top_account.findData(prev_uid)
                if idx >= 0:
                    self.cb_top_account.setCurrentIndex(idx)
            self._rebuild_top_char_combo()
        finally:
            self._syncing_combos = False

    def _rebuild_top_char_combo(self) -> None:
        uid_filter = self.cb_top_account.currentData()
        chars = [c for c in self.state.characters if uid_filter is None or c["uid"] == uid_filter]
        cur_cno = self.state.selected_char["charac_no"] if self.state.selected_char else None
        self.cb_top_char.clear()
        for c in chars:
            lbl = f"[{c['charac_no']}] {c['charac_name']} · Lv.{c['lev']} {c.get('grow_name') or c.get('job_name')}"
            self.cb_top_char.addItem(lbl, c["charac_no"])
        if cur_cno is not None:
            idx = self.cb_top_char.findData(cur_cno)
            if idx >= 0:
                self.cb_top_char.setCurrentIndex(idx)

    def _on_top_account_changed(self) -> None:
        if self._syncing_combos:
            return
        self._syncing_combos = True
        try:
            self._rebuild_top_char_combo()
        finally:
            self._syncing_combos = False
        cno = self.cb_top_char.currentData()
        if cno is not None:
            ch = next((c for c in self.state.characters if c["charac_no"] == cno), None)
            if ch:
                self.state.select_character(ch)
        else:
            uid = self.cb_top_account.currentData()
            if uid is not None:
                self.state.select_account(uid)
            else:
                self.state.select_character(None)

    def _on_top_char_changed(self) -> None:
        if self._syncing_combos:
            return
        cno = self.cb_top_char.currentData()
        if cno is None:
            return
        ch = next((c for c in self.state.characters if c["charac_no"] == cno), None)
        if ch and (not self.state.selected_char or self.state.selected_char["charac_no"] != ch["charac_no"]):
            self.state.select_character(ch)

    def _on_selection_changed(self, acc: Optional[Dict[str, Any]], ch: Optional[Dict[str, Any]]) -> None:
        if not ch:
            self.lbl_top_punish.setVisible(False)
            return
        self._syncing_combos = True
        try:
            # Ensure character combo reflects selected char even if changed from Dashboard table
            idx = self.cb_top_char.findData(ch["charac_no"])
            if idx < 0:
                self.cb_top_account.setCurrentIndex(0)  # all accounts
                self._rebuild_top_char_combo()
                idx = self.cb_top_char.findData(ch["charac_no"])
            if idx >= 0:
                self.cb_top_char.setCurrentIndex(idx)
        finally:
            self._syncing_combos = False

        if acc and acc.get("punished"):
            self.lbl_top_punish.setText("⚠️账户受限")
            self.lbl_top_punish.setVisible(True)
        else:
            self.lbl_top_punish.setVisible(False)

        try:
            cfg = load_config()
            cfg.setdefault("ui", {})["last_charac_no"] = ch["charac_no"]
            cfg["ui"]["last_account_uid"] = ch["uid"]
            save_config(cfg)
        except Exception:
            pass

    def _on_status_message(self, msg: str, is_error: bool) -> None:
        if is_error:
            self.sb.setStyleSheet("background-color: #2A1318; color: #FCA5A5; border-top: 1px solid #991B1B;")
            self.sb.showMessage(f"❌ {msg}", 8000)
        else:
            self.sb.setStyleSheet("")
            self.sb.showMessage(f"✅ {msg}", 6000)

    def _on_tab_changed(self, idx: int) -> None:
        w = self.tabs.widget(idx)
        if w is self.tab_bag_mail:
            self.tab_bag_mail.refresh_current()
        elif w is self.tab_task_assist:
            self.tab_task_assist.refresh_current()
        elif w is self.tab_wardrobe:
            self.tab_wardrobe.ensure_initialized()
        elif w is self.tab_workshop_ops:
            self.tab_workshop_ops.refresh_ops()

    def _on_open_workshop_item(self, item_id: int) -> None:
        self.tabs.setCurrentWidget(self.tab_workshop_ops)
        self.tab_workshop_ops.load_equipment_for_design(item_id)

    def _on_try_wardrobe_item(self, item_dict: Dict[str, Any], job_key: str) -> None:
        self.tabs.setCurrentWidget(self.tab_wardrobe)
        self.tab_wardrobe.try_item(item_dict, job_key)

    def reload_accounts_and_status(self) -> None:
        if self._requests_closed:
            return
        if self._db_loading:
            self._db_reload_pending = True
            return
        self._db_loading = True
        self.btn_refresh.setEnabled(False)
        self._set_pill(self.pill_mysql, "MySQL: 连接中...", "warn")

        def _finish():
            self._db_loading = False
            self.btn_refresh.setEnabled(True)
            if self._db_reload_pending:
                self._db_reload_pending = False
                QTimer.singleShot(0, self.reload_accounts_and_status)

        def _load_db():
            return studio_service.list_accounts_and_characters()

        def _done_db(data):
            _finish()
            self.state.set_data(data)
            self._set_pill(self.pill_mysql, f"MySQL: 在线 ({len(data['accounts'])} 账号)", "ok")
            self.state.notify(f"已刷新账号与角色数据（{len(data['characters'])} 个角色）")

        def _err_db(err):
            _finish()
            self._set_pill(self.pill_mysql, "MySQL: 连接失败", "err")
            self.state.notify(f"MySQL 连接失败：{err}", True)

        run_for(self, _load_db, key="accounts", on_done=_done_db, on_error=_err_db)
        self.refresh_ops_status()

    def refresh_ops_status(self) -> None:
        if self._requests_closed or self._ops_loading:
            return
        self._ops_loading = True
        def _check():
            return studio_service.get_server_status()

        def _done(s):
            self._ops_loading = False
            ports = s.get("ports") or {}
            if ports.get("cain01_10011"):
                self._set_pill(self.pill_server, f"频道: 在线 ({s.get('df_processes', 0)} 进程)", "ok")
            elif s.get("vm_running"):
                self._set_pill(self.pill_server, "虚拟机在线 / 频道未开", "warn")
            else:
                self._set_pill(self.pill_server, "虚拟机: 已停止", "err")

        def _error(_):
            self._ops_loading = False
            self._set_pill(self.pill_server, "频道: 检测失败", "err")

        run_for(self, _check, key="ops", on_done=_done, on_error=_error)

    def launch_dof_login(self) -> None:
        run_for(self,
            studio_service.launch_dof_login,
            on_done=lambda msg: self.state.notify(msg),
            on_error=lambda err: show_warning(self, "启动登录器失败", err),
        )

    def open_settings_dialog(self) -> None:
        dlg = SettingsDialog(self)
        if dlg.exec() == SettingsDialog.Accepted:
            new_cfg = dlg.get_updated_config()
            scope_for(self).invalidate("accounts")
            scope_for(self).invalidate("ops")
            self._db_loading = False
            self._ops_loading = False
            self.btn_settings.setEnabled(False)
            def saved(_):
                self.btn_settings.setEnabled(True)
                self.tab_mail_catalog.refresh_assets()
                self.tab_wardrobe.refresh_assets()
                self.state.notify("配置已保存到 config.json，正在重新连接服务器...")
                self.reload_accounts_and_status()

            def failed(err):
                self.btn_settings.setEnabled(True)
                self.state.notify(f"保存配置失败：{err}", True)

            run_for(self, studio_service.reload_config_connections, new_cfg, on_done=saved, on_error=failed)

    def start_pvf_reindex(self) -> None:
        if self.progress_wrap.isVisible():
            self.state.notify("Script.pvf 正在解析中，请稍候...", True)
            return
        self.progress_wrap.setVisible(True)
        self.bar_progress.setValue(2)
        self.lbl_progress.setText("准备解析 Script.pvf...")

        def _prog(pct: int, msg: str) -> None:
            self.bar_progress.setValue(pct)
            self.lbl_progress.setText(msg)

        def _done(msg: str) -> None:
            self.progress_wrap.setVisible(False)
            st = studio_service.get_catalog_stats()
            self.lbl_sb_right.setText(
                f"本地图鉴 {st.get('total_items', 0):,} 件 · 任务 {st.get('quests', 0):,}"
            )
            self.tab_mail_catalog.refresh_categories()
            self.state.notify(msg)

        def _err(err: str) -> None:
            self.progress_wrap.setVisible(False)
            show_error(self, "PVF 解析失败", err)

        run_for(self,
            studio_service.run_full_pvf_index,
            with_progress=True,
            on_progress=_prog,
            on_done=_done,
            on_error=_err,
        )

    def closeEvent(self, event) -> None:
        self._requests_closed = True
        for scope in self.findChildren(type(scope_for(self))):
            scope.close()
        for timer in self.findChildren(QTimer):
            timer.stop()
        # Stop only this console's local key repeater and owned floating widgets.
        from core.repeater_service import repeater_service
        repeater_service.stop()
        for child in self.findChildren(QWidget):
            if child.isWindow():
                child.close()
        super().closeEvent(event)
