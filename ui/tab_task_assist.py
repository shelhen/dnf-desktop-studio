"""DP2 tasks, foreground key repeat and offline combat plans."""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIntValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core import quest_service
from ui.components.combat_plans import CombatPlansPage
from ui.components.async_requests import RequestScope, run_for
from ui.components.tables import fit_page_content
from ui.components.tables import readonly_item as _ro_item, configure_table as _configure_quest_table
from core.repeater_service import (
    HOTKEYS,
    KEY_ROWS,
    read_dnf_toml_assist,
    repeater_service,
    save_dnf_toml_assist,
)
from core.studio_service import studio_service
from ui.widgets import AppState, confirm_danger

def _repeater_status(st: Dict[str, Any]) -> str:
    if st["error"]:
        return f"已暂停 · {st['error']}"
    if not st["enabled"] and not st["auto_pickup_pulse"]:
        return "已暂停" if st["keys"] else "请先选择连发键"
    if not st["foreground"]:
        return "等待 DNF.exe 回到前台"
    if st["held_count"]:
        return f"正在连发 · 按住 {st['held_count']} 个键"
    if st["auto_pickup_pulse"]:
        return "自动拾取中"
    return "游戏已就绪 · 按住所选键"


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class FloatingAssistWindow(QDialog):
    """Compact always-on-top DNF Dungeon Assist floating toolbar."""

    def __init__(
        self,
        *,
        state: AppState,
        on_toggle_repeater: Callable[[], None],
        on_toggle_pickup: Callable[[bool], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._request_scope = RequestScope(self)
        self.state = state
        self._on_toggle_repeater = on_toggle_repeater
        self._on_toggle_pickup = on_toggle_pickup

        self.setWindowTitle("DNF 刷图悬浮助手")
        self.setWindowFlags(
            Qt.Dialog
            | Qt.WindowStaysOnTopHint
            | Qt.WindowCloseButtonHint
            | Qt.WindowTitleHint
        )
        self.setFixedWidth(280)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(8)

        hdr = QLabel("⚡ DNF 快捷悬浮工具窗（置顶）")
        hdr.setStyleSheet("font-weight: 700; color: #93C5FD; font-size: 13px;")
        lay.addWidget(hdr)

        self.btn_repeater = QPushButton("▶ 开启技能连发")
        self.btn_repeater.setMinimumHeight(34)
        self.btn_repeater.setProperty("variant", "success")
        self.btn_repeater.clicked.connect(self._on_toggle_repeater)
        lay.addWidget(self.btn_repeater)

        self.lbl_live = QLabel()
        self.lbl_live.setWordWrap(True)
        self.lbl_live.setStyleSheet("color: #93C5FD; font-size: 12px;")
        lay.addWidget(self.lbl_live)

        self.chk_pickup = QCheckBox("自动拾取 · 松手后仍会连按 X")
        self.chk_pickup.toggled.connect(self._handle_pickup_toggled)
        lay.addWidget(self.chk_pickup)

        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet("color: #24314A;")
        lay.addWidget(sep)

        lbl_gm = QLabel("快捷复制本地 GM 指令（聊天框粘贴）：")
        lbl_gm.setStyleSheet("color: #94A3B8; font-size: 11.5px;")
        lay.addWidget(lbl_gm)

        gm_row = QHBoxLayout()
        gm_row.setSpacing(6)
        for cmd, desc in [
            ("//cleardungeon", "一键清图"),
            ("//god", "本地无敌"),
            ("//fullhp", "回满状态"),
        ]:
            b = QPushButton(cmd)
            b.setToolTip(f"点击复制 {cmd}（{desc}）")
            b.setStyleSheet("padding: 5px 6px; font-size: 11.5px;")
            b.clicked.connect(lambda _=False, c=cmd, d=desc: self._copy_gm_cmd(c, d))
            gm_row.addWidget(b)
        lay.addLayout(gm_row)

        self.lbl_toast = QLabel("仅在前台窗口为 DNF.exe 时生效")
        self.lbl_toast.setStyleSheet("color: #64748B; font-size: 11px;")
        lay.addWidget(self.lbl_toast)

        self.btn_launch = QPushButton("🚀 启动 DOFLogin 登录器")
        self.btn_launch.setProperty("variant", "primary")
        self.btn_launch.clicked.connect(self._on_launch_dof)
        lay.addWidget(self.btn_launch)

        self.sync_from_service()

    def _handle_pickup_toggled(self, checked: bool) -> None:
        self._on_toggle_pickup(checked)

    def sync_from_service(self) -> None:
        st = repeater_service.status()
        enabled = bool(st.get("enabled"))
        pickup = bool(st.get("auto_pickup_pulse"))
        hk = str(st.get("hotkey", "F9"))

        self.btn_repeater.setEnabled(bool(st["keys"]))
        self.lbl_live.setText(f"{_repeater_status(st)} · 已发 {st['sent_count']} 次")
        if enabled:
            self.btn_repeater.setText(f"暂停连发与拾取（{hk}）")
            self.btn_repeater.setProperty("variant", "danger")
        else:
            self.btn_repeater.setText("开启技能连发")
            self.btn_repeater.setProperty("variant", "success")
        _repolish(self.btn_repeater)

        self.chk_pickup.blockSignals(True)
        self.chk_pickup.setChecked(pickup)
        self.chk_pickup.blockSignals(False)

    def _copy_gm_cmd(self, cmd: str, desc: str) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(cmd)
        self.lbl_toast.setText(f"✓ 已复制 {cmd}（{desc}）")
        self.lbl_toast.setStyleSheet("color: #4ADE80; font-size: 11.5px; font-weight: 600;")
        self.state.notify(f"已复制本地 GM 指令：{cmd}（{desc}）")

    def _on_launch_dof(self) -> None:
        self.btn_launch.setEnabled(False)
        self.lbl_toast.setText("正在启动 DOFLogin...")

        def _run() -> str:
            return studio_service.launch_dof_login()

        def _done(msg: str) -> None:
            self.btn_launch.setEnabled(True)
            self.lbl_toast.setText("✓ 登录器已启动")
            self.lbl_toast.setStyleSheet("color: #4ADE80; font-size: 11.5px;")
            self.state.notify(msg)

        def _err(err: str) -> None:
            self.btn_launch.setEnabled(True)
            self.lbl_toast.setText(f"启动失败：{err}")
            self.lbl_toast.setStyleSheet("color: #F87171; font-size: 11.5px;")
            self.state.notify(f"启动登录器失败：{err}", True)

        run_for(self, _run, on_done=_done, on_error=_err)


class TaskAssistTab(QWidget):
    """Top-level tab combining DP2 Live Quest Control + Dungeon Assist / Repeater / Combat plans."""

    _repeater_toggled_signal = Signal(bool)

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

        self._quests_data: List[Dict[str, Any]] = []
        self._quests_charac_no: Optional[int] = None
        self._quest_mode: str = "offline"
        self._quest_mutation_busy = False
        self._quest_step_target: Optional[tuple[int, int, int]] = None
        self._quest_step_token: Optional[str] = None
        self._key_checks: Dict[str, QPushButton] = {}
        self._floating_win: Optional[FloatingAssistWindow] = None

        self._toml_loaded: bool = False
        self._build_ui()
        fit_page_content(self)

        # Thread-safe hotkey toggle bridge from Win32 background thread -> Qt main thread
        self._repeater_toggled_signal.connect(self._on_repeater_state_synced, Qt.QueuedConnection)
        repeater_service.set_toggle_callback(self._emit_repeater_toggled)
        self.destroyed.connect(self._on_destroyed)

        self.state.selection_changed.connect(self._on_selection_changed)

        # Client files and skills load on first entry into their own workflow.

    def _emit_repeater_toggled(self, enabled: bool) -> None:
        try:
            self._repeater_toggled_signal.emit(bool(enabled))
        except RuntimeError:
            pass

    def _on_destroyed(self) -> None:
        repeater_service.set_toggle_callback(None)

    # ==================== UI Construction ====================

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self.sub_tabs = QTabWidget()
        self.sub_tabs.setObjectName("SubTabs")
        self.sub_tabs.addTab(self._build_quest_subtab(), "📜 DP2 任务管理")
        self.sub_tabs.addTab(self._build_repeater_subtab(), "⌨️ 连发与自动拾取")
        self.combat_plans = CombatPlansPage(self.state)
        self.sub_tabs.addTab(self.combat_plans, "战斗 BUFF 与技能方案")
        self.sub_tabs.currentChanged.connect(self._on_subtab_changed)

        root.addWidget(self.sub_tabs, 1)

    # ==================== Sub-tab 1: DP2 Live Quest Control ====================

    def _build_quest_subtab(self) -> QWidget:
        page = QWidget()
        self._quest_page = page
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 8, 6, 6)
        lay.setSpacing(8)

        # Primary bar
        top_bar = QFrame()
        top_bar.setProperty("class", "Card")
        tl = QHBoxLayout(top_bar)
        tl.setContentsMargins(10, 8, 10, 8)
        tl.setSpacing(10)

        self.pill_quest_mode = QLabel("○ 未检测任务状态")
        self.pill_quest_mode.setProperty("class", "StatusPill")
        tl.addWidget(self.pill_quest_mode)

        self.lbl_quest_count = QLabel("进行中任务：0")
        self.lbl_quest_count.setStyleSheet("color: #94A3B8; font-size: 12px;")
        tl.addWidget(self.lbl_quest_count, 1)

        self.btn_refresh_quests = QPushButton("↻ 刷新任务")
        self.btn_refresh_quests.clicked.connect(self.refresh_quests)
        tl.addWidget(self.btn_refresh_quests)

        self.btn_ready_all_quests = QPushButton("✓ 全部置为可交付(保留奖励)")
        self.btn_ready_all_quests.setProperty("variant", "primary")
        self.btn_ready_all_quests.clicked.connect(self._on_quest_ready_all)
        tl.addWidget(self.btn_ready_all_quests)
        lay.addWidget(top_bar)

        # Secondary bar: Batch skip by type + Restore by quest ID
        sec_bar = QFrame()
        sec_bar.setProperty("class", "Card")
        sl = QHBoxLayout(sec_bar)
        sl.setContentsMargins(10, 7, 10, 7)
        sl.setSpacing(8)

        lbl_skip = QLabel("按类型批量跳过(无奖励)：")
        lbl_skip.setStyleSheet("color: #CBD5E1; font-weight: 600;")
        sl.addWidget(lbl_skip)

        for label, qtype in [
            ("跳主线", 0),
            ("跳普通", 1),
            ("跳每日", 2),
            ("跳成就", 3),
        ]:
            btn = QPushButton(label)
            btn.setProperty("variant", "danger")
            btn.clicked.connect(lambda _=False, qt=qtype, lb=label: self._on_quest_clear_by_type(qt, lb))
            sl.addWidget(btn)

        sl.addStretch(1)

        sl.addWidget(QLabel("任务ID:"))
        self.ed_restore_qid = QLineEdit()
        self.ed_restore_qid.setFixedWidth(115)
        self.ed_restore_qid.setPlaceholderText("输入任务ID")
        self.ed_restore_qid.setValidator(QIntValidator(1, 999999999, self))
        self.ed_restore_qid.returnPressed.connect(self._on_quest_restore)
        sl.addWidget(self.ed_restore_qid)

        self.btn_restore_quest = QPushButton("↺ 恢复/强制接取")
        self.btn_restore_quest.setProperty("variant", "success")
        self.btn_restore_quest.clicked.connect(self._on_quest_restore)
        sl.addWidget(self.btn_restore_quest)
        lay.addWidget(sec_bar)

        # Active quests table
        self.tbl_quests = QTableWidget()
        _configure_quest_table(
            self.tbl_quests,
            ["槽位", "任务ID", "任务名称", "等级", "类型", "状态/计数", "所需材料"],
        )
        self.tbl_quests.setColumnWidth(0, 65)
        self.tbl_quests.setColumnWidth(1, 95)
        self.tbl_quests.setColumnWidth(2, 270)
        self.tbl_quests.setColumnWidth(3, 65)
        self.tbl_quests.setColumnWidth(4, 120)
        self.tbl_quests.setColumnWidth(5, 145)
        self.tbl_quests.itemSelectionChanged.connect(self._update_selected_quest_info)
        lay.addWidget(self.tbl_quests, 1)

        # Bottom selected quest bar
        act_bar = QFrame()
        act_bar.setProperty("class", "Card")
        al = QVBoxLayout(act_bar)
        al.setContentsMargins(10, 8, 10, 8)
        al.setSpacing(8)

        self.lbl_selected_quest = QLabel("请在上方列表点击选中一条任务")
        self.lbl_selected_quest.setWordWrap(True)
        self.lbl_selected_quest.setStyleSheet("color: #93C5FD; font-weight: 600;")
        al.addWidget(self.lbl_selected_quest)

        self.lbl_quest_step_status = QLabel("选择任务后验证材料条件和单项完成接口。每次只处理一个任务 ID，不发奖励、不自动接取下一项。")
        self.lbl_quest_step_status.setWordWrap(True)
        self.lbl_quest_step_status.setStyleSheet("color: #94A3B8; font-size: 12px;")
        al.addWidget(self.lbl_quest_step_status)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_quest_complete_one = QPushButton("完成当前一项（无奖励）")
        self.btn_quest_complete_one.setProperty("variant", "primary")
        self.btn_quest_complete_one.setEnabled(False)
        self.btn_quest_complete_one.clicked.connect(self._on_quest_complete_one)
        actions.addWidget(self.btn_quest_complete_one)

        self.btn_quest_ready = QPushButton("置为可交付")
        self.btn_quest_ready.clicked.connect(self._on_quest_ready_selected)
        actions.addWidget(self.btn_quest_ready)

        self.btn_quest_send_req = QPushButton("📦 补发任务所需材料")
        self.btn_quest_send_req.clicked.connect(self._on_quest_send_req_items)
        actions.addWidget(self.btn_quest_send_req)

        self.btn_quest_skip = QPushButton("跳过此任务")
        self.btn_quest_skip.setProperty("variant", "danger")
        self.btn_quest_skip.clicked.connect(self._on_quest_skip_selected)
        actions.addWidget(self.btn_quest_skip)
        actions.addStretch(1)
        al.addLayout(actions)

        lay.addWidget(act_bar)
        return page

    # ==================== Sub-tab 2: Repeater, Pickup & DNF.toml ====================

    def _build_repeater_subtab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(8, 8, 8, 12)
        lay.setSpacing(12)

        card_a = QGroupBox("按住连发 · 仅在 DNF.exe 前台生效")
        cal = QVBoxLayout(card_a)
        cal.setSpacing(8)
        top_ctrl = QHBoxLayout()
        self.btn_repeater_master = QPushButton()
        self.btn_repeater_master.setMinimumWidth(185)
        self.btn_repeater_master.setMinimumHeight(36)
        self.btn_repeater_master.clicked.connect(self._on_toggle_repeater_master)
        top_ctrl.addWidget(self.btn_repeater_master)
        top_ctrl.addWidget(QLabel("快捷键"))
        self.cb_hotkey = QComboBox()
        self.cb_hotkey.addItems(list(HOTKEYS))
        self.cb_hotkey.setMinimumWidth(96)
        self.cb_hotkey.currentTextChanged.connect(self._push_repeater_config)
        top_ctrl.addWidget(self.cb_hotkey)
        top_ctrl.addStretch(1)
        self.btn_open_float = QPushButton("显示悬浮窗")
        self.btn_open_float.clicked.connect(self._on_open_floating_window)
        top_ctrl.addWidget(self.btn_open_float)
        cal.addLayout(top_ctrl)

        hint = QLabel("在游戏内按快捷键开启，任意窗口按快捷键暂停连发和拾取。聊天前请先暂停。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #9DAEC8; font-size: 12px;")
        cal.addWidget(hint)

        spd_row = QHBoxLayout()
        spd_row.addWidget(QLabel("按键间隔"))
        self.sld_interval = QSlider(Qt.Horizontal)
        self.sld_interval.setRange(25, 180)
        self.sld_interval.valueChanged.connect(self._on_interval_changed)
        spd_row.addWidget(self.sld_interval, 1)
        self.spin_interval = QSpinBox()
        self.spin_interval.setRange(25, 180)
        self.spin_interval.setSuffix(" ms")
        self.spin_interval.setMinimumWidth(106)
        self.spin_interval.setKeyboardTracking(False)
        self.spin_interval.valueChanged.connect(self.sld_interval.setValue)
        spd_row.addWidget(self.spin_interval)
        self.lbl_interval = QLabel()
        self.lbl_interval.setMinimumWidth(95)
        self.lbl_interval.setStyleSheet("color: #93C5FD; font-weight: 600;")
        spd_row.addWidget(self.lbl_interval)
        cal.addLayout(spd_row)

        key_frame = QFrame()
        key_frame.setObjectName("RepeatKeys")
        key_frame.setStyleSheet("""
            #RepeatKeys { background-color: #0E1523; border: 1px solid #263957; border-radius: 7px; }
            #RepeatKeys QPushButton[checkable="true"] {
                min-height: 22px; padding: 2px; border-radius: 5px;
                background: #162338; border: 1px solid #2B3D57; color: #B4C5DC;
            }
            #RepeatKeys QPushButton[checkable="true"]:hover { border-color: #73ACF1; }
            #RepeatKeys QPushButton[checkable="true"]:checked {
                background: #124142; color: #9CF8E3; border-color: #32BFA5; font-weight: 700;
            }
        """)
        kl = QVBoxLayout(key_frame)
        kl.setContentsMargins(12, 8, 12, 10)
        khdr = QHBoxLayout()
        self.lbl_key_count = QLabel()
        khdr.addWidget(self.lbl_key_count, 1)
        for title, keys in [("仅 X", ["X"]), ("常用 X/Z/A/S/D/F", list("XZASDF")), ("清空", [])]:
            btn = QPushButton(title)
            btn.clicked.connect(lambda _=False, preset=keys: self._select_repeater_keys(preset))
            khdr.addWidget(btn)
        kl.addLayout(khdr)
        grid = QGridLayout()
        grid.setSpacing(5)
        for col in range(20):
            grid.setColumnStretch(col, 1)
        for row, names in enumerate((*KEY_ROWS, ("SPACE",))):
            for col, k in enumerate(names):
                chk = QPushButton(k if k != "SPACE" else "空格")
                chk.setCheckable(True)
                chk.toggled.connect(self._push_repeater_config)
                self._key_checks[k] = chk
                start, span = (5, 10) if k == "SPACE" else (row + 2 * col, 2)
                grid.addWidget(chk, row, start, 1, span)
        kl.addLayout(grid)
        cal.addWidget(key_frame)

        pulse_row = QHBoxLayout()
        self.chk_pickup_pulse = QCheckBox("自动拾取 · 松手后仍会连按 X")
        self.chk_pickup_pulse.toggled.connect(self._on_pickup_pulse_toggled)
        pulse_row.addWidget(self.chk_pickup_pulse)
        pulse_row.addStretch(1)
        self.lbl_repeater_status = QLabel()
        self.lbl_repeater_status.setMinimumWidth(240)
        self.lbl_repeater_status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_repeater_status.setWordWrap(True)
        pulse_row.addWidget(self.lbl_repeater_status)
        self.lbl_sent = QLabel()
        self.lbl_sent.setToolTip("仅统计 Windows 接收的连发和拾取次数，不代表游戏实际响应次数。")
        pulse_row.addWidget(self.lbl_sent)
        cal.addLayout(pulse_row)
        self._repeater_timer = QTimer(self)
        self._repeater_timer.setInterval(250)
        self._repeater_timer.timeout.connect(self._refresh_repeater_status)
        lay.addWidget(card_a)

        # ---- Card B: DNF.toml Native Client Assist ----
        card_b = QGroupBox("⚙️ 客户端 DNF.toml 原生刷图开关（修改后重启游戏客户端生效）")
        cbl = QVBoxLayout(card_b)
        cbl.setSpacing(10)

        toml_hdr = QHBoxLayout()
        self.lbl_toml_path = QLabel("正在读取 DNF.toml ...")
        self.lbl_toml_path.setStyleSheet("color: #94A3B8; font-size: 12px;")
        toml_hdr.addWidget(self.lbl_toml_path, 1)

        self.btn_reload_toml = QPushButton("重新读取")
        self.btn_reload_toml.clicked.connect(self._load_dnf_toml)
        toml_hdr.addWidget(self.btn_reload_toml)
        cbl.addLayout(toml_hdr)

        form = QFormLayout()
        form.setSpacing(10)

        self.cb_pickup_mode = QComboBox()
        self.cb_pickup_mode.addItem("0 = 关闭自动拾取", 0)
        self.cb_pickup_mode.addItem("1 = 全自动拾取（推荐单机刷图）", 1)
        self.cb_pickup_mode.addItem("2 = 自定义代码拾取", 2)
        self.cb_pickup_mode.setMaximumWidth(320)
        form.addRow("自动拾取模式:", self.cb_pickup_mode)

        chk_grid_w = QWidget()
        cg = QGridLayout(chk_grid_w)
        cg.setContentsMargins(0, 0, 0, 0)
        cg.setSpacing(12)
        self.chk_sss_score = QCheckBox("自动 SSS 评分")
        self.chk_local_gm = QCheckBox("本地 GM 开关（支持 //cleardungeon 等）")
        self.chk_epic_flash = QCheckBox("史诗掉落闪光特效")
        self.chk_flip_top = QCheckBox("通关自动翻牌（上排免费）")
        self.chk_flip_bottom = QCheckBox("通关自动翻牌（下排付费）")

        cg.addWidget(self.chk_sss_score, 0, 0)
        cg.addWidget(self.chk_local_gm, 0, 1)
        cg.addWidget(self.chk_epic_flash, 0, 2)
        cg.addWidget(self.chk_flip_top, 1, 0)
        cg.addWidget(self.chk_flip_bottom, 1, 1)
        form.addRow("原生开关项:", chk_grid_w)

        self.ed_toml_keys = QLineEdit()
        self.ed_toml_keys.setPlaceholderText("例如 X, Z, A。留空可清空内置键组")
        self.ed_toml_keys.setToolTip("客户端内置连发与 Studio 各自独立，建议避免重复设置同一个键。")
        self.ed_toml_keys.setMaximumWidth(320)
        form.addRow("客户端内置连发键:", self.ed_toml_keys)

        cbl.addLayout(form)

        save_row = QHBoxLayout()
        save_row.addStretch(1)
        self.btn_save_toml = QPushButton("💾 保存到 DNF.toml")
        self.btn_save_toml.setEnabled(False)
        self.btn_save_toml.setProperty("variant", "primary")
        self.btn_save_toml.setMinimumHeight(34)
        self.btn_save_toml.clicked.connect(self._on_save_dnf_toml)
        save_row.addWidget(self.btn_save_toml)
        cbl.addLayout(save_row)

        lay.addWidget(card_b)
        lay.addStretch(1)

        scroll.setWidget(body)
        self._sync_repeater_ui_from_service()
        return scroll

    # ==================== Public & Navigation Hooks ====================

    def refresh_current(self) -> None:
        idx = self.sub_tabs.currentIndex()
        if idx == 0:
            self.refresh_quests()
        elif idx == 1:
            self._sync_repeater_ui_from_service()
            if not self._toml_loaded:
                self._load_dnf_toml()
        else:
            self.combat_plans.refresh_current()

    def _on_subtab_changed(self, _idx: int) -> None:
        self.refresh_current()

    def _on_selection_changed(self, _acc: Optional[Dict[str, Any]], ch: Optional[Dict[str, Any]]) -> None:
        self._request_scope.invalidate("quests")
        self._clear_quest_views()
        self.btn_refresh_quests.setEnabled(True)
        if not ch:
            return
        if self.isVisible() and self.sub_tabs.currentIndex() == 0:
            self.refresh_quests()

    def _require_char(self) -> Optional[Dict[str, Any]]:
        ch = self.state.selected_char
        if not ch:
            self.state.notify("请先在顶部选择目标角色", True)
            return None
        return ch

    def _set_pill(self, lbl: QLabel, text: str, status: str) -> None:
        lbl.setText(text)
        lbl.setProperty("status", status)
        _repolish(lbl)

    # ==================== Quest Logic (Sub-tab 1) ====================

    def _clear_quest_views(self) -> None:
        self._reset_quest_step()
        self._quests_charac_no = None
        self._quests_data = []
        self.tbl_quests.setRowCount(0)
        self._set_pill(self.pill_quest_mode, "○ 未选中角色", "")
        self.lbl_quest_count.setText("进行中任务：0")
        self.lbl_selected_quest.setText("请先选中角色并刷新任务列表")

    def refresh_quests(self) -> None:
        ch = self._require_char()
        if not ch:
            self._clear_quest_views()
            return
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)
        self._reset_quest_step()
        self.tbl_quests.clearSelection()
        self.btn_refresh_quests.setEnabled(False)
        self._set_pill(self.pill_quest_mode, "◌ 正在检测角色在线与任务...", "warn")

        def _fetch() -> Dict[str, Any]:
            return studio_service.list_character_quests(cno, uid)

        def _done(data: Dict[str, Any]) -> None:
            self.btn_refresh_quests.setEnabled(True)
            self._quests_charac_no = cno
            self._populate_quests(data)

        def _err(err: str) -> None:
            self.btn_refresh_quests.setEnabled(True)
            self._set_pill(self.pill_quest_mode, "× 任务读取失败", "err")
            self.state.notify(f"刷新任务列表失败：{err}", True)

        run_for(self, _fetch, key='quests', on_done=_done, on_error=_err)

    def _populate_quests(self, data: Dict[str, Any]) -> None:
        mode = str(data.get("mode") or "offline")
        quests = data.get("quests") or []
        self._quest_mode = mode
        self._quests_data = quests

        if mode == "online":
            self._set_pill(self.pill_quest_mode, "● 角色在线 · DP2 任务管理", "ok")
        else:
            self._set_pill(self.pill_quest_mode, "○ 角色离线 · 数据库模式", "warn")

        self.lbl_quest_count.setText(f"进行中任务：{len(quests)} 条")
        self.tbl_quests.setRowCount(len(quests))

        for r, q in enumerate(quests):
            slot = int(q.get("slot", 0))
            qid = int(q.get("quest_id", 0))
            qname = str(q.get("name", f"任务 #{qid}"))
            level = int(q.get("level") or 0)
            qtype = str(q.get("qtype") or "")
            grade = str(q.get("grade") or "")
            type_disp = f"{qtype} · {grade}" if (qtype and grade and grade != qtype) else (qtype or grade or "-")

            is_ready = bool(q.get("is_ready", False))
            trig = int(q.get("trigger", 0))
            status_txt = "✓ 可交付 (已达成)" if is_ready else f"进行中 (计数:{trig})"

            req_items = q.get("req_items") or []
            req_txt = " / ".join(f"{it['name']}×{it['count']}" for it in req_items) if req_items else "待服务端验证"

            it_slot = _ro_item(str(slot), Qt.AlignCenter)
            it_slot.setData(Qt.UserRole, r)
            it_qid = _ro_item(str(qid), Qt.AlignCenter)
            it_name = _ro_item(qname)
            it_name.setForeground(QColor("#E2E8F0"))
            it_lv = _ro_item(f"Lv.{level}" if level > 0 else "-", Qt.AlignCenter)
            it_type = _ro_item(type_disp, Qt.AlignCenter)
            it_stat = _ro_item(status_txt, Qt.AlignCenter)
            it_stat.setForeground(QColor("#4ADE80") if is_ready else QColor("#FBBF24"))
            it_req = _ro_item(req_txt)
            if req_items:
                it_req.setForeground(QColor("#93C5FD"))

            self.tbl_quests.setItem(r, 0, it_slot)
            self.tbl_quests.setItem(r, 1, it_qid)
            self.tbl_quests.setItem(r, 2, it_name)
            self.tbl_quests.setItem(r, 3, it_lv)
            self.tbl_quests.setItem(r, 4, it_type)
            self.tbl_quests.setItem(r, 5, it_stat)
            self.tbl_quests.setItem(r, 6, it_req)

        self._update_selected_quest_info()

    def _get_selected_quest(self) -> Optional[Dict[str, Any]]:
        ch = self.state.selected_char
        if not ch or self._quests_charac_no != int(ch["charac_no"]):
            return None
        rows = self.tbl_quests.selectionModel().selectedRows()
        if not rows:
            return None
        r = rows[0].row()
        if 0 <= r < len(self._quests_data):
            return self._quests_data[r]
        return None

    def _update_selected_quest_info(self) -> None:
        self._reset_quest_step()
        q = self._get_selected_quest()
        if not q:
            self.lbl_selected_quest.setText("请在上方列表点击选中一条任务")
            return
        self._set_selected_quest_label(q)
        if not self._quest_mutation_busy:
            self._preview_quest_step(q)

    def _set_selected_quest_label(self, q: Dict[str, Any], *, verified: bool = False) -> None:
        req_cnt = len(q.get("req_items") or [])
        req_hint = " · 无需材料（已验证）" if verified else (f" · 需材料 {req_cnt} 种" if req_cnt else " · 材料条件待验证")
        self.lbl_selected_quest.setText(
            f"已选中：[槽位 {q.get('slot', 0)}] #{q['quest_id']} {q.get('name', '')}{req_hint}"
        )

    def _reset_quest_step(self) -> None:
        self._request_scope.invalidate("quest_step_preview")
        previous = self._quest_step_target
        if previous and self._quests_charac_no == previous[0]:
            for row, quest in enumerate(self._quests_data):
                if int(quest.get("quest_id") or 0) == previous[2]:
                    item = self.tbl_quests.item(row, 6)
                    if item is not None:
                        requirements = quest.get("req_items") or []
                        item.setText(" / ".join(f"{entry['name']}×{entry['count']}" for entry in requirements) if requirements else "待服务端验证")
                    break
            selected = self._get_selected_quest()
            if selected:
                self._set_selected_quest_label(selected)
        self._quest_step_target = None
        self._quest_step_token = None
        self.btn_quest_complete_one.setEnabled(False)
        self.lbl_quest_step_status.setText("选择任务后验证材料条件和单项完成接口。每次只处理一个任务 ID，不发奖励、不自动接取下一项。")

    def _preview_quest_step(self, quest: Dict[str, Any]) -> None:
        ch = self.state.selected_char
        if not ch:
            return
        target = (int(ch["charac_no"]), int(ch.get("uid") or 0), int(quest["quest_id"]))
        self.lbl_quest_step_status.setText("正在验证当前角色、任务材料条件和单项完成接口…")

        def _done(result: Dict[str, Any]) -> None:
            if self._quest_mutation_busy:
                return
            allowed = result.get("allowed") is True and bool(result.get("step_token"))
            self._quest_step_target = target if allowed else None
            self._quest_step_token = result.get("step_token") if allowed else None
            self.btn_quest_complete_one.setEnabled(allowed)
            if allowed:
                selected = self._get_selected_quest()
                if selected:
                    self._set_selected_quest_label(selected, verified=True)
                    row = self.tbl_quests.selectionModel().selectedRows()[0].row()
                    item = self.tbl_quests.item(row, 6)
                    if item is not None:
                        item.setText("无需材料（已验证）")
            self.lbl_quest_step_status.setText(
                "已验证可单项完成；只处理当前任务 ID，不发奖励、不自动接取下一项。"
                if allowed else str(result.get("reason") or "材料条件或接口能力尚未确认，暂不可执行。")
            )

        def _err(error: str) -> None:
            self.lbl_quest_step_status.setText(f"未能验证，暂不可执行：{error}")

        run_for(self, lambda: quest_service.preview_one(*target), key="quest_step_preview", on_done=_done, on_error=_err)

    def _run_quest_write(self, fn: Callable, *, on_done: Callable, on_error: Callable) -> None:
        """Serialize task writes in this page; a role switch never cancels a submitted write."""
        if self._quest_mutation_busy:
            return
        self._quest_mutation_busy = True
        self._reset_quest_step()
        self._quest_page.setEnabled(False)

        def _release(callback: Callable, result: Any) -> None:
            self._quest_mutation_busy = False
            self._quest_page.setEnabled(True)
            callback(result)

        run_for(self, fn, on_done=lambda result: _release(on_done, result), on_error=lambda error: _release(on_error, error))

    def _on_quest_complete_one(self) -> None:
        if self._quest_mutation_busy:
            return
        ch = self.state.selected_char
        quest = self._get_selected_quest()
        if not ch or not quest:
            return
        target = (int(ch["charac_no"]), int(ch.get("uid") or 0), int(quest["quest_id"]))
        token = self._quest_step_token
        if target != self._quest_step_target or not token:
            self.state.notify("请先选中任务并等待材料条件与接口验证通过。", True)
            return

        def _refresh_original() -> None:
            self._reset_quest_step()
            self.tbl_quests.clearSelection()
            current = self.state.selected_char
            if current and (int(current["charac_no"]), int(current.get("uid") or 0)) == target[:2]:
                self.refresh_quests()

        def _done(_result: Dict[str, Any]) -> None:
            self.state.notify(f"角色 #{target[0]} 已完成当前一项任务 #{target[2]}（无奖励）。游戏内请重新选人刷新；未自动接取或处理下一项。")
            _refresh_original()

        def _err(error: str) -> None:
            self.state.notify(f"角色 #{target[0]} 的任务 #{target[2]}：{error}。未自动重试；请核对刷新结果后重新选择。", True)
            _refresh_original()

        self._run_quest_write(lambda: quest_service.complete_one(*target, step_token=token), on_done=_done, on_error=_err)

    def _on_quest_ready_selected(self) -> None:
        if self._quest_mutation_busy:
            return
        ch = self._require_char()
        if not ch:
            return
        q = self._get_selected_quest()
        if not q:
            self.state.notify("请先在任务列表中选中一条任务", True)
            return
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)
        qid = int(q["quest_id"])
        slot = int(q.get("slot", 0))
        self.btn_quest_ready.setEnabled(False)

        def _run() -> str:
            return studio_service.quest_ready(cno, uid, qid, slot)

        def _done(msg: str) -> None:
            self.btn_quest_ready.setEnabled(True)
            self.state.notify(msg)
            self.refresh_quests()

        def _err(err: str) -> None:
            self.btn_quest_ready.setEnabled(True)
            self.state.notify(err, True)

        self._run_quest_write(_run, on_done=_done, on_error=_err)

    def _on_quest_ready_all(self) -> None:
        if self._quest_mutation_busy:
            return
        ch = self._require_char()
        if not ch:
            return
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)
        self.btn_ready_all_quests.setEnabled(False)

        def _run() -> str:
            return studio_service.quest_ready_all(cno, uid)

        def _done(msg: str) -> None:
            self.btn_ready_all_quests.setEnabled(True)
            self.state.notify(msg)
            self.refresh_quests()

        def _err(err: str) -> None:
            self.btn_ready_all_quests.setEnabled(True)
            self.state.notify(err, True)

        self._run_quest_write(_run, on_done=_done, on_error=_err)

    def _on_quest_send_req_items(self) -> None:
        if self._quest_mutation_busy:
            return
        ch = self._require_char()
        if not ch:
            return
        q = self._get_selected_quest()
        if not q:
            self.state.notify("请先选中一条任务", True)
            return
        req_items = q.get("req_items") or []
        if not req_items:
            self.state.notify("本地图鉴未列出可补发材料；这不代表任务已验证为无需材料。", True)
            return
        cno = int(ch["charac_no"])
        cname = str(ch.get("charac_name", cno))
        qname = str(q.get("name", f"任务#{q['quest_id']}"))
        self.btn_quest_send_req.setEnabled(False)

        def _run() -> str:
            return studio_service.send_batch_mail(
                charac_no=cno,
                charac_name=cname,
                items=req_items,
                letter_text=f"任务材料补发：{qname}",
            )

        def _done(msg: str) -> None:
            self.btn_quest_send_req.setEnabled(True)
            self.state.notify(msg)

        def _err(err: str) -> None:
            self.btn_quest_send_req.setEnabled(True)
            self.state.notify(f"补发材料失败：{err}", True)

        self._run_quest_write(_run, on_done=_done, on_error=_err)

    def _on_quest_skip_selected(self) -> None:
        if self._quest_mutation_busy:
            return
        ch = self._require_char()
        if not ch:
            return
        q = self._get_selected_quest()
        if not q:
            self.state.notify("请先选中一条要跳过的任务", True)
            return
        qid = int(q["quest_id"])
        qname = str(q.get("name", f"任务 #{qid}"))
        if not confirm_danger(
            self,
            "确认跳过任务(无奖励)",
            f"确定直接跳过任务【#{qid} {qname}】吗？\n\n注意：跳过任务不会获得任务奖励，且需要角色当前在线。",
        ):
            return
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)
        self.btn_quest_skip.setEnabled(False)

        def _run() -> str:
            return studio_service.quest_skip(uid, qid, charac_no=cno)

        def _done(msg: str) -> None:
            self.btn_quest_skip.setEnabled(True)
            self.state.notify(msg)
            self.refresh_quests()

        def _err(err: str) -> None:
            self.btn_quest_skip.setEnabled(True)
            self.state.notify(err, True)

        self._run_quest_write(_run, on_done=_done, on_error=_err)

    def _on_quest_clear_by_type(self, quest_type: int, label: str) -> None:
        if self._quest_mutation_busy:
            return
        ch = self._require_char()
        if not ch:
            return
        cname = str(ch.get("charac_name", ch["charac_no"]))
        if not confirm_danger(
            self,
            f"确认批量跳过（{label}）",
            f"确定对在线角色【{cname}】执行「{label}」批量跳过吗？\n\n注意：批量跳过不发放任务奖励，且需角色当前在城镇在线。",
        ):
            return
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)

        def _run() -> str:
            return studio_service.quest_clear_by_type(uid, quest_type, charac_no=cno)

        def _done(msg: str) -> None:
            self.state.notify(msg)
            self.refresh_quests()

        def _err(err: str) -> None:
            self.state.notify(err, True)

        self._run_quest_write(_run, on_done=_done, on_error=_err)

    def _on_quest_restore(self) -> None:
        if self._quest_mutation_busy:
            return
        ch = self._require_char()
        if not ch:
            return
        qid_txt = self.ed_restore_qid.text().strip()
        if not qid_txt.isdigit():
            self.state.notify("请输入有效的数字任务 ID", True)
            self.ed_restore_qid.setFocus()
            return
        qid = int(qid_txt)
        cno = int(ch["charac_no"])
        uid = int(ch.get("uid") or 0)
        self.btn_restore_quest.setEnabled(False)

        def _run() -> str:
            return studio_service.quest_restore(uid, qid, charac_no=cno)

        def _done(msg: str) -> None:
            self.btn_restore_quest.setEnabled(True)
            self.state.notify(msg)
            self.refresh_quests()

        def _err(err: str) -> None:
            self.btn_restore_quest.setEnabled(True)
            self.state.notify(err, True)

        self._run_quest_write(_run, on_done=_done, on_error=_err)

    # ==================== Repeater & DNF.toml Logic (Sub-tab 2) ====================

    def _refresh_repeater_status(self) -> None:
        st = repeater_service.status()
        message = _repeater_status(st)
        if self.lbl_repeater_status.text() != message:
            self.lbl_repeater_status.setText(message)
            color = "#FCA5A5" if st["error"] else "#71DCC5" if st["foreground"] else "#A8BED9"
            self.lbl_repeater_status.setStyleSheet(f"color: {color}; font-size: 12px;")
        self.lbl_sent.setText(f"已发 {st['sent_count']} 次")
        if self._floating_win is not None:
            self._floating_win.lbl_live.setText(f"{message} · 已发 {st['sent_count']} 次")

    def _sync_repeater_ui_from_service(self) -> None:
        st = repeater_service.status()
        enabled = bool(st["enabled"])
        ms = int(st["interval_ms"])
        keys = set(st["keys"])
        pickup = bool(st["auto_pickup_pulse"])
        self.btn_repeater_master.setEnabled(bool(keys))
        self.btn_repeater_master.setText("暂停连发与拾取" if enabled else "开启技能连发")
        self.btn_repeater_master.setProperty("variant", "danger" if enabled else "success")
        _repolish(self.btn_repeater_master)
        self.lbl_key_count.setText(f"已选 {len(keys)} 键 · 按住触发，松开停止")

        self.cb_hotkey.blockSignals(True)
        self.cb_hotkey.setCurrentText(str(st["hotkey"]))
        self.cb_hotkey.blockSignals(False)
        self.sld_interval.blockSignals(True)
        self.sld_interval.setValue(ms)
        self.spin_interval.setValue(ms)
        self.sld_interval.blockSignals(False)
        self.lbl_interval.setText(f"约 {round(1000 / ms)} 次/秒")

        for k, chk in self._key_checks.items():
            chk.blockSignals(True)
            chk.setChecked(k in keys)
            chk.blockSignals(False)
        self.chk_pickup_pulse.blockSignals(True)
        self.chk_pickup_pulse.setChecked(pickup)
        self.chk_pickup_pulse.blockSignals(False)
        if enabled or pickup:
            if not self._repeater_timer.isActive():
                self._repeater_timer.start()
        else:
            self._repeater_timer.stop()
        self._refresh_repeater_status()
        if self._floating_win is not None:
            self._floating_win.sync_from_service()

    def _on_repeater_state_synced(self, _enabled: bool) -> None:
        self._sync_repeater_ui_from_service()
        st = repeater_service.status()
        if st["error"]:
            self.state.notify(f"连发已暂停 · {st['error']}", True)
        else:
            self.state.notify("请在游戏内按住所选键" if st["enabled"] else "连发和自动拾取已暂停")

    def _on_toggle_repeater_master(self) -> None:
        if repeater_service.status()["enabled"]:
            repeater_service.configure(enabled=False, auto_pickup_pulse=False)
        else:
            repeater_service.configure(enabled=True)
        self._on_repeater_state_synced(bool(repeater_service.status()["enabled"]))

    def _on_interval_changed(self, val: int) -> None:
        self.spin_interval.setValue(val)
        self.lbl_interval.setText(f"约 {round(1000 / val)} 次/秒")
        repeater_service.configure(interval_ms=val)

    def _select_repeater_keys(self, target_keys: List[str]) -> None:
        repeater_service.configure(keys=target_keys)
        self._sync_repeater_ui_from_service()

    def _on_pickup_pulse_toggled(self, checked: bool) -> None:
        repeater_service.configure(auto_pickup_pulse=checked)
        self._sync_repeater_ui_from_service()
        self.state.notify("已开启自动拾取，游戏在前台时自动连按 X" if checked else "已关闭自动拾取")

    def _push_repeater_config(self, *_args: Any) -> None:
        keys = [k for k, chk in self._key_checks.items() if chk.isChecked()]
        repeater_service.configure(keys=keys, hotkey=self.cb_hotkey.currentText())
        self._sync_repeater_ui_from_service()

    def _on_open_floating_window(self) -> None:
        if self._floating_win is None:
            self._floating_win = FloatingAssistWindow(
                state=self.state,
                on_toggle_repeater=self._on_toggle_repeater_master,
                on_toggle_pickup=self._on_floating_pickup_changed,
                parent=self,
            )
            self._floating_win.finished.connect(self._on_floating_closed)
        self._floating_win.sync_from_service()
        self._floating_win.show()
        self._floating_win.raise_()
        self._floating_win.activateWindow()

    def _on_floating_pickup_changed(self, checked: bool) -> None:
        self.chk_pickup_pulse.setChecked(checked)

    def _on_floating_closed(self) -> None:
        self._floating_win = None

    def _load_dnf_toml(self) -> None:
        self.btn_reload_toml.setEnabled(False)
        self.btn_save_toml.setEnabled(False)

        def _read() -> Dict[str, Any]:
            return read_dnf_toml_assist()

        def _done(data: Dict[str, Any]) -> None:
            self.btn_reload_toml.setEnabled(True)
            self._toml_loaded = True
            if not data or not data.get("exists"):
                self.lbl_toml_path.setText("未在客户端目录检测到 DNF.toml（请检查系统路径设置）")
                self.lbl_toml_path.setStyleSheet("color: #FBBF24; font-size: 12px;")
                return
            self.lbl_toml_path.setText(f"配置文件：{data.get('path')}")
            self.lbl_toml_path.setStyleSheet("color: #94A3B8; font-size: 12px;")

            pm = int(data.get("pickup_mode", 0))
            pidx = self.cb_pickup_mode.findData(pm)
            self.cb_pickup_mode.setCurrentIndex(pidx if pidx >= 0 else 0)

            self.chk_sss_score.setChecked(bool(data.get("sss_score", 0)))
            self.chk_local_gm.setChecked(bool(data.get("local_gm", 0)))
            self.chk_epic_flash.setChecked(bool(data.get("epic_flash", 0)))
            self.chk_flip_top.setChecked(bool(data.get("auto_flip_top", 0)))
            self.chk_flip_bottom.setChecked(bool(data.get("auto_flip_bottom", 0)))

            rkeys = data.get("client_repeater_keys") or []
            self.ed_toml_keys.setText(", ".join(str(k) for k in rkeys))
            self.btn_save_toml.setEnabled(True)

        def _err(err: str) -> None:
            self.btn_reload_toml.setEnabled(True)
            self.lbl_toml_path.setText(f"读取 DNF.toml 失败：{err}")
            self.lbl_toml_path.setStyleSheet("color: #F87171; font-size: 12px;")

        run_for(self, _read, key='toml', on_done=_done, on_error=_err)

    def _on_save_dnf_toml(self) -> None:
        raw_keys = self.ed_toml_keys.text().strip()
        klist = [k.strip().upper() for k in re.split(r"[,，\s]+", raw_keys) if k.strip()]
        opts = {
            "pickup_mode": int(self.cb_pickup_mode.currentData() or 0),
            "sss_score": 1 if self.chk_sss_score.isChecked() else 0,
            "local_gm": 1 if self.chk_local_gm.isChecked() else 0,
            "epic_flash": 1 if self.chk_epic_flash.isChecked() else 0,
            "auto_flip_top": 1 if self.chk_flip_top.isChecked() else 0,
            "auto_flip_bottom": 1 if self.chk_flip_bottom.isChecked() else 0,
            "client_repeater_keys": klist,
        }
        self.btn_save_toml.setEnabled(False)
        self.btn_reload_toml.setEnabled(False)

        def _save() -> str:
            return save_dnf_toml_assist(opts)

        def _done(msg: str) -> None:
            self.btn_save_toml.setEnabled(True)
            self.btn_reload_toml.setEnabled(True)
            self.state.notify(msg)

        def _err(err: str) -> None:
            self.btn_save_toml.setEnabled(True)
            self.btn_reload_toml.setEnabled(True)
            self.state.notify(f"保存 DNF.toml 失败：{err}", True)

        run_for(self, _save, on_done=_done, on_error=_err)
