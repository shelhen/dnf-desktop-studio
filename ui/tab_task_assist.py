"""
Tab: Task Control (DP2 Live Memory) + Dungeon Assist (Win32 Combo Repeater, Floating Window,
DNF.toml Client Switches, Buff Potions, One-Click Buff Title Generator, Skill-to-Skill Swap).
"""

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
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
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

from core import pvf_writer, quest_service, workshop_service
from ui.components.async_requests import RequestScope, run_for
from ui.components.tables import fit_page_content
from ui.components.tables import readonly_item as _ro_item, configure_table as _configure_quest_table
from core.pvf_schema_editor import (
    BUFF_TITLE_ITEM_ID,
    stage_dungeon_buff_title,
    stage_skill_swap_patch,
)
from core.repeater_service import (
    read_dnf_toml_assist,
    repeater_service,
    save_dnf_toml_assist,
)
from core.studio_service import BUFF_POTION_PRESETS, studio_service
from ui.widgets import AppState, confirm_danger, format_explain_plaintext

REPEATER_KEYS: List[str] = [
    "X", "Z", "C",
    "A", "S", "D", "F", "G", "H",
    "Q", "W", "E", "R", "T", "Y",
]

HOTKEY_OPTIONS: List[str] = ["F9", "F10", "PAUSE"]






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

        self.chk_pickup = QCheckBox("🧲 急速自动拾取脉冲 (连按 X)")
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

        if enabled:
            self.btn_repeater.setText(f"⏹ 连发运行中 ({hk} 切换)")
            self.btn_repeater.setProperty("variant", "danger")
        else:
            self.btn_repeater.setText(f"▶ 开启技能连发 ({hk} 切换)")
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
    """Top-level tab combining DP2 Live Quest Control + Dungeon Assist / Repeater / Buffs / Skill-Swap."""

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
        self._key_checks: Dict[str, QCheckBox] = {}
        self._potion_checks: List[tuple[QCheckBox, Dict[str, Any]]] = []
        self._floating_win: Optional[FloatingAssistWindow] = None

        self._job_skills: List[Dict[str, Any]] = []
        self._skills_loaded: bool = False
        self._toml_loaded: bool = False
        self._publishing_title: bool = False
        self._title_poll_timer = QTimer(self)
        self._title_poll_timer.setInterval(300)
        self._title_poll_timer.timeout.connect(self._poll_title_publish_state)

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
        self._title_poll_timer.stop()

    # ==================== UI Construction ====================

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self.sub_tabs = QTabWidget()
        self.sub_tabs.setObjectName("SubTabs")
        self.sub_tabs.addTab(self._build_quest_subtab(), "📜 DP2 任务管理")
        self.sub_tabs.addTab(self._build_repeater_subtab(), "⌨️ 连发、聚物拾取与客户端助手")
        self.sub_tabs.addTab(self._build_buff_skill_subtab(), "🔥 角色战斗 BUFF、秒杀与技能改技能")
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

        # ---- Card A: Real-time Combo Repeater ----
        card_a = QGroupBox("⌨️ 实时技能连发工具（Win32 硬件扫描码 · 严格仅对 DNF.exe 生效）")
        cal = QVBoxLayout(card_a)
        cal.setSpacing(10)

        top_ctrl = QHBoxLayout()
        top_ctrl.setSpacing(12)

        self.btn_repeater_master = QPushButton("▶ 开启技能连发 (仅对 DNF.exe 生效)")
        self.btn_repeater_master.setProperty("variant", "success")
        self.btn_repeater_master.setMinimumHeight(40)
        self.btn_repeater_master.setMinimumWidth(280)
        self.btn_repeater_master.clicked.connect(self._on_toggle_repeater_master)
        top_ctrl.addWidget(self.btn_repeater_master)

        top_ctrl.addWidget(QLabel("全局开关热键:"))
        self.cb_hotkey = QComboBox()
        for hk in HOTKEY_OPTIONS:
            self.cb_hotkey.addItem(hk, hk)
        self.cb_hotkey.setFixedWidth(96)
        self.cb_hotkey.currentTextChanged.connect(self._push_repeater_config)
        top_ctrl.addWidget(self.cb_hotkey)

        top_ctrl.addStretch(1)

        self.btn_open_float = QPushButton("🪟 弹出独立置顶悬浮工具窗")
        self.btn_open_float.setProperty("variant", "accent")
        self.btn_open_float.setMinimumHeight(36)
        self.btn_open_float.clicked.connect(self._on_open_floating_window)
        top_ctrl.addWidget(self.btn_open_float)
        cal.addLayout(top_ctrl)

        # Interval slider
        spd_row = QHBoxLayout()
        spd_row.setSpacing(10)
        spd_row.addWidget(QLabel("连发触发间隔:"))
        self.sld_interval = QSlider(Qt.Horizontal)
        self.sld_interval.setRange(25, 180)
        self.sld_interval.setValue(45)
        self.sld_interval.setTickPosition(QSlider.TicksBelow)
        self.sld_interval.setTickInterval(15)
        self.sld_interval.valueChanged.connect(self._on_interval_changed)
        spd_row.addWidget(self.sld_interval, 1)

        self.lbl_interval = QLabel("45 ms（约 22 次/秒）")
        self.lbl_interval.setStyleSheet("color: #93C5FD; font-weight: 700; min-width: 145px;")
        spd_row.addWidget(self.lbl_interval)
        cal.addLayout(spd_row)

        # Key checkboxes grid
        key_frame = QFrame()
        key_frame.setStyleSheet("background-color: #0E1523; border: 1px solid #22304A; border-radius: 7px;")
        kl = QVBoxLayout(key_frame)
        kl.setContentsMargins(10, 8, 10, 8)
        kl.setSpacing(6)

        khdr = QHBoxLayout()
        lbl_keys = QLabel("勾选需要连发的按键（游戏内按住对应键自动高速连点）：")
        lbl_keys.setStyleSheet("color: #CBD5E1; font-size: 12px; font-weight: 600; border: none;")
        khdr.addWidget(lbl_keys, 1)

        btn_k_default = QPushButton("仅选 X")
        btn_k_default.setMinimumHeight(30)
        btn_k_default.clicked.connect(lambda: self._select_repeater_keys(["X"]))
        khdr.addWidget(btn_k_default)

        btn_k_common = QPushButton("常用 X/Z/A/S/D/F")
        btn_k_common.setMinimumHeight(30)
        btn_k_common.clicked.connect(lambda: self._select_repeater_keys(["X", "Z", "A", "S", "D", "F"]))
        khdr.addWidget(btn_k_common)
        kl.addLayout(khdr)

        grid = QGridLayout()
        grid.setSpacing(8)
        for idx, k in enumerate(REPEATER_KEYS):
            chk = QCheckBox(k)
            chk.setStyleSheet("border: none; font-weight: 600;")
            chk.setChecked(k == "X")
            chk.toggled.connect(self._push_repeater_config)
            self._key_checks[k] = chk
            grid.addWidget(chk, idx // 8, idx % 8)
        kl.addLayout(grid)
        cal.addWidget(key_frame)

        # Auto pickup pulse checkbox
        pulse_row = QHBoxLayout()
        pulse_row.setSpacing(10)
        self.chk_pickup_pulse = QCheckBox("🧲 急速自动拾取脉冲 (按住/开启自动连按 X 拾取，配合客户端自动拾取或聚物更爽)")
        self.chk_pickup_pulse.setStyleSheet("color: #FBBF24; font-weight: 600;")
        self.chk_pickup_pulse.toggled.connect(self._on_pickup_pulse_toggled)
        pulse_row.addWidget(self.chk_pickup_pulse, 1)

        self.lbl_repeater_status = QLabel("状态：已待命")
        self.lbl_repeater_status.setStyleSheet("color: #94A3B8; font-size: 12px;")
        pulse_row.addWidget(self.lbl_repeater_status)
        cal.addLayout(pulse_row)

        lay.addWidget(card_a)

        # ---- Card B: DNF.toml Native Client Assist ----
        card_b = QGroupBox("⚙️ 客户端 DNF.toml 原生刷图开关（修改后重启游戏客户端生效）")
        cbl = QVBoxLayout(card_b)
        cbl.setSpacing(10)

        toml_hdr = QHBoxLayout()
        self.lbl_toml_path = QLabel("正在读取 DNF.toml ...")
        self.lbl_toml_path.setStyleSheet("color: #94A3B8; font-size: 12px;")
        toml_hdr.addWidget(self.lbl_toml_path, 1)

        self.btn_reload_toml = QPushButton("↻ 重新读取")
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

        self.ed_toml_keys = QLineEdit("X")
        self.ed_toml_keys.setPlaceholderText("例如：X, Z, A（逗号或空格分隔）")
        self.ed_toml_keys.setMaximumWidth(320)
        form.addRow("客户端内置连发键:", self.ed_toml_keys)

        cbl.addLayout(form)

        save_row = QHBoxLayout()
        save_row.addStretch(1)
        self.btn_save_toml = QPushButton("💾 保存到 DNF.toml")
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

    # ==================== Sub-tab 3: Buff Potions, Buff Title & Skill-Swap ====================

    def _build_buff_skill_subtab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(8, 8, 8, 12)
        lay.setSpacing(12)

        # ---- Card A: One-Click Buff Potions Pack ----
        card_pot = QGroupBox("🧪 一键发放全套刷图 BUFF 药剂（邮箱直达）")
        cpl = QVBoxLayout(card_pot)
        cpl.setSpacing(8)

        pot_grid = QGridLayout()
        pot_grid.setSpacing(8)
        self._potion_checks.clear()
        for idx, preset in enumerate(BUFF_POTION_PRESETS):
            txt = f"{preset['name']} ×{preset['count']}  （{preset['desc']}）"
            chk = QCheckBox(txt)
            chk.setChecked(True)
            chk.setToolTip(f"物品ID: {preset['item_id']} · 数量: {preset['count']}")
            self._potion_checks.append((chk, preset))
            pot_grid.addWidget(chk, idx // 2, idx % 2)
        cpl.addLayout(pot_grid)

        pot_bar = QHBoxLayout()
        pot_bar.setSpacing(8)
        btn_pot_all = QPushButton("全选")
        btn_pot_all.clicked.connect(lambda: [c.setChecked(True) for c, _ in self._potion_checks])
        pot_bar.addWidget(btn_pot_all)

        btn_pot_none = QPushButton("全不选")
        btn_pot_none.clicked.connect(lambda: [c.setChecked(False) for c, _ in self._potion_checks])
        pot_bar.addWidget(btn_pot_none)

        pot_bar.addStretch(1)

        self.btn_send_potions = QPushButton("📦 一键发送到当前角色邮箱")
        self.btn_send_potions.setProperty("variant", "success")
        self.btn_send_potions.setMinimumHeight(34)
        self.btn_send_potions.clicked.connect(self._on_send_buff_potions)
        pot_bar.addWidget(self.btn_send_potions)
        cpl.addLayout(pot_bar)

        lay.addWidget(card_pot)

        # ---- Card B: Dungeon Assist Buff Title Generator ----
        card_title = QGroupBox(f"👑 单机刷图辅助 BUFF 称号定制（戴上生效 · 摘下还原 · 固定ID #{BUFF_TITLE_ITEM_ID}）")
        ctl = QVBoxLayout(card_title)
        ctl.setSpacing(10)

        tform = QFormLayout()
        tform.setSpacing(9)

        self.ed_title_name = QLineEdit("单机刷图助手 · 极速神佑")
        self.ed_title_name.setMaximumWidth(360)
        tform.addRow("称号名称:", self.ed_title_name)

        # Damage % slider + spinbox + quick presets
        dmg_w = QWidget()
        dmgl = QHBoxLayout(dmg_w)
        dmgl.setContentsMargins(0, 0, 0, 0)
        dmgl.setSpacing(8)

        self.sld_dmg_pct = QSlider(Qt.Horizontal)
        self.sld_dmg_pct.setRange(0, 5000)
        self.sld_dmg_pct.setSingleStep(50)
        self.sld_dmg_pct.setValue(500)
        dmgl.addWidget(self.sld_dmg_pct, 1)

        self.sp_dmg_pct = QSpinBox()
        self.sp_dmg_pct.setRange(0, 5000)
        self.sp_dmg_pct.setSingleStep(100)
        self.sp_dmg_pct.setSuffix("%")
        self.sp_dmg_pct.setValue(500)
        self.sp_dmg_pct.setFixedWidth(96)
        dmgl.addWidget(self.sp_dmg_pct)

        self.sld_dmg_pct.valueChanged.connect(self.sp_dmg_pct.setValue)
        self.sp_dmg_pct.valueChanged.connect(self.sld_dmg_pct.setValue)

        for lbl, val in [("关闭", 0), ("+300%", 300), ("+1000%", 1000), ("+5000%秒杀", 5000)]:
            b = QPushButton(lbl)
            b.setMinimumHeight(30)
            if val == 5000:
                b.setProperty("variant", "accent")
            b.clicked.connect(lambda _=False, v=val: self.sp_dmg_pct.setValue(v))
            dmgl.addWidget(b)
        tform.addRow("秒杀与倍攻 (白字附加):", dmg_w)

        self.chk_god_mode = QCheckBox("开启无敌 / 锁血 / 减伤（HP+300,000 / 双防99999 / 每秒回血 / 全抗性+200）")
        self.chk_god_mode.setChecked(True)
        self.chk_god_mode.setStyleSheet("color: #4ADE80; font-weight: 600;")
        tform.addRow("生存保护:", self.chk_god_mode)

        # Speed row
        spd_w = QWidget()
        spdl = QHBoxLayout(spd_w)
        spdl.setContentsMargins(0, 0, 0, 0)
        spdl.setSpacing(10)
        spdl.addWidget(QLabel("攻速/移速/施放:"))
        self.sp_speed_pct = QSpinBox()
        self.sp_speed_pct.setRange(0, 150)
        self.sp_speed_pct.setSuffix("%")
        self.sp_speed_pct.setValue(60)
        self.sp_speed_pct.setFixedWidth(90)
        spdl.addWidget(self.sp_speed_pct)

        spdl.addWidget(QLabel("城镇移速:"))
        self.sp_town_spd = QSpinBox()
        self.sp_town_spd.setRange(0, 200)
        self.sp_town_spd.setSuffix("%")
        self.sp_town_spd.setValue(100)
        self.sp_town_spd.setFixedWidth(90)
        spdl.addWidget(self.sp_town_spd)
        spdl.addStretch(1)
        tform.addRow("极速跑图三速:", spd_w)

        # Panel stats row
        stat_w = QWidget()
        statl = QHBoxLayout(stat_w)
        statl.setContentsMargins(0, 0, 0, 0)
        statl.setSpacing(10)

        statl.addWidget(QLabel("四维/三攻:"))
        self.sp_panel_stat = QSpinBox()
        self.sp_panel_stat.setRange(0, 50000)
        self.sp_panel_stat.setSingleStep(100)
        self.sp_panel_stat.setValue(500)
        self.sp_panel_stat.setFixedWidth(95)
        statl.addWidget(self.sp_panel_stat)

        statl.addWidget(QLabel("双暴:"))
        self.sp_crit_pct = QSpinBox()
        self.sp_crit_pct.setRange(0, 100)
        self.sp_crit_pct.setSuffix("%")
        self.sp_crit_pct.setValue(50)
        self.sp_crit_pct.setFixedWidth(82)
        statl.addWidget(self.sp_crit_pct)

        statl.addWidget(QLabel("全属强:"))
        self.sp_elem_all = QSpinBox()
        self.sp_elem_all.setRange(0, 2000)
        self.sp_elem_all.setSingleStep(20)
        self.sp_elem_all.setValue(100)
        self.sp_elem_all.setFixedWidth(86)
        statl.addWidget(self.sp_elem_all)
        statl.addStretch(1)
        tform.addRow("面板属性加成:", stat_w)

        ctl.addLayout(tform)

        # Progress bar + buttons
        prog_row = QHBoxLayout()
        prog_row.setSpacing(10)
        self.bar_title_pub = QProgressBar()
        self.bar_title_pub.setRange(0, 100)
        self.bar_title_pub.setValue(0)
        self.bar_title_pub.setFixedHeight(18)
        self.bar_title_pub.setVisible(False)
        prog_row.addWidget(self.bar_title_pub, 1)

        self.lbl_title_status = QLabel("提示：称号可随时穿戴或摘下，不影响原版角色数据。")
        self.lbl_title_status.setStyleSheet("color: #94A3B8; font-size: 12px;")
        prog_row.addWidget(self.lbl_title_status, 1)
        ctl.addLayout(prog_row)

        tbtn_row = QHBoxLayout()
        tbtn_row.setSpacing(10)
        tbtn_row.addStretch(1)

        self.btn_stage_title = QPushButton("⚡ 一键生成并加入待发布队列")
        self.btn_stage_title.setProperty("variant", "primary")
        self.btn_stage_title.setMinimumHeight(36)
        self.btn_stage_title.clicked.connect(self._on_stage_buff_title)
        tbtn_row.addWidget(self.btn_stage_title)

        self.btn_publish_mail_title = QPushButton("🚀 立即打包同步并发送到当前角色邮箱")
        self.btn_publish_mail_title.setProperty("variant", "success")
        self.btn_publish_mail_title.setMinimumHeight(36)
        self.btn_publish_mail_title.clicked.connect(self._on_publish_and_mail_buff_title)
        tbtn_row.addWidget(self.btn_publish_mail_title)
        ctl.addLayout(tbtn_row)

        lay.addWidget(card_title)

        # ---- Card C: Skill-to-Skill Quick Swap ----
        card_swap = QGroupBox("🔮 技能改技能 / 小技能变大招快捷魔改（把强力大技能移植到低级小技能上）")
        csl = QVBoxLayout(card_swap)
        csl.setSpacing(10)

        job_row = QHBoxLayout()
        job_row.setSpacing(8)
        job_row.addWidget(QLabel("选择职业:"))
        self.cb_skill_job = QComboBox()
        self.cb_skill_job.setMinimumWidth(170)
        for jkey, jname, _lst in workshop_service.SKILL_JOB_LSTS:
            self.cb_skill_job.addItem(jname, jkey)
        self.cb_skill_job.addItem("全部职业（混合搜索）", "")
        self.cb_skill_job.currentIndexChanged.connect(self._on_skill_job_changed)
        job_row.addWidget(self.cb_skill_job)

        self.lbl_skill_index_stat = QLabel("技能库未加载")
        self.lbl_skill_index_stat.setStyleSheet("color: #94A3B8; font-size: 12px;")
        job_row.addWidget(self.lbl_skill_index_stat, 1)

        self.btn_index_skills = QPushButton("↻ 索引/刷新技能库")
        self.btn_index_skills.clicked.connect(self._on_reindex_skills)
        job_row.addWidget(self.btn_index_skills)
        csl.addLayout(job_row)

        # Two pickers: Source skill & Target skill
        pick_grid = QGridLayout()
        pick_grid.setSpacing(8)

        pick_grid.addWidget(QLabel("源技能（被替换的小技能）:"), 0, 0)
        self.ed_src_skill_q = QLineEdit()
        self.ed_src_skill_q.setPlaceholderText("筛选源技能名称或ID（如：上挑 / 鬼斩）...")
        self.ed_src_skill_q.textChanged.connect(self._filter_src_skill_combo)
        pick_grid.addWidget(self.ed_src_skill_q, 0, 1)

        self.cb_src_skill = QComboBox()
        self.cb_src_skill.setMinimumWidth(260)
        pick_grid.addWidget(self.cb_src_skill, 0, 2)

        pick_grid.addWidget(QLabel("目标技能（移植的大招效果）:"), 1, 0)
        self.ed_dst_skill_q = QLineEdit()
        self.ed_dst_skill_q.setPlaceholderText("筛选目标大技能名称或ID（如：幻影剑舞 / 血爆）...")
        self.ed_dst_skill_q.textChanged.connect(self._filter_dst_skill_combo)
        pick_grid.addWidget(self.ed_dst_skill_q, 1, 1)

        self.cb_dst_skill = QComboBox()
        self.cb_dst_skill.setMinimumWidth(260)
        pick_grid.addWidget(self.cb_dst_skill, 1, 2)

        pick_grid.setColumnStretch(1, 1)
        pick_grid.setColumnStretch(2, 2)
        csl.addLayout(pick_grid)

        # Parameters row
        param_row = QHBoxLayout()
        param_row.setSpacing(12)

        param_row.addWidget(QLabel("固定冷却(CD):"))
        self.sp_swap_cd = QDoubleSpinBox()
        self.sp_swap_cd.setRange(0.0, 120.0)
        self.sp_swap_cd.setDecimals(1)
        self.sp_swap_cd.setSingleStep(0.5)
        self.sp_swap_cd.setSuffix(" 秒")
        self.sp_swap_cd.setValue(1.0)
        self.sp_swap_cd.setFixedWidth(96)
        param_row.addWidget(self.sp_swap_cd)

        param_row.addWidget(QLabel("伤害倍率:"))
        self.sp_swap_dmg = QDoubleSpinBox()
        self.sp_swap_dmg.setRange(1.0, 20.0)
        self.sp_swap_dmg.setDecimals(1)
        self.sp_swap_dmg.setSingleStep(0.5)
        self.sp_swap_dmg.setSuffix("x")
        self.sp_swap_dmg.setValue(2.0)
        self.sp_swap_dmg.setFixedWidth(88)
        param_row.addWidget(self.sp_swap_dmg)

        self.chk_swap_zero_cost = QCheckBox("零 MP 消耗 & 免无色小晶块")
        self.chk_swap_zero_cost.setChecked(True)
        param_row.addWidget(self.chk_swap_zero_cost)

        param_row.addStretch(1)

        self.btn_stage_swap = QPushButton("🔮 生成「技能改技能」补丁并加入待发布队列")
        self.btn_stage_swap.setProperty("variant", "accent")
        self.btn_stage_swap.setMinimumHeight(36)
        self.btn_stage_swap.clicked.connect(self._on_stage_skill_swap)
        param_row.addWidget(self.btn_stage_swap)
        csl.addLayout(param_row)

        lay.addWidget(card_swap)
        lay.addStretch(1)

        scroll.setWidget(body)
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
            if not self._skills_loaded:
                self._load_skills_for_current_job()

    def _on_subtab_changed(self, _idx: int) -> None:
        self.refresh_current()

    def _on_selection_changed(self, _acc: Optional[Dict[str, Any]], ch: Optional[Dict[str, Any]]) -> None:
        self._request_scope.invalidate("quests")
        self._clear_quest_views()
        self.btn_refresh_quests.setEnabled(True)
        if not ch:
            return
        # Auto-match skill job combo to selected character's job if possible
        jinfo = studio_service.get_job_filter_info(ch.get("job"))
        if jinfo:
            wkey = jinfo.get("wardrobe_key", "")
            idx = self.cb_skill_job.findData(wkey)
            if idx >= 0 and idx != self.cb_skill_job.currentIndex():
                self.cb_skill_job.setCurrentIndex(idx)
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

    def _sync_repeater_ui_from_service(self) -> None:
        st = repeater_service.status()
        enabled = bool(st.get("enabled"))
        hk = str(st.get("hotkey", "F9"))
        ms = int(st.get("interval_ms", 45))
        keys = set(st.get("keys") or ["X"])
        pickup = bool(st.get("auto_pickup_pulse"))

        if enabled:
            self.btn_repeater_master.setText(f"⏹ 连发运行中（按 {hk} 随时暂停）")
            self.btn_repeater_master.setProperty("variant", "danger")
            self.lbl_repeater_status.setText("状态：🟢 监听 DNF.exe 前台连发中")
            self.lbl_repeater_status.setStyleSheet("color: #4ADE80; font-size: 12px; font-weight: 600;")
        else:
            self.btn_repeater_master.setText(f"▶ 开启技能连发 (仅对 DNF.exe 生效 · {hk})")
            self.btn_repeater_master.setProperty("variant", "success")
            self.lbl_repeater_status.setText("状态：已待命")
            self.lbl_repeater_status.setStyleSheet("color: #94A3B8; font-size: 12px;")
        _repolish(self.btn_repeater_master)

        self.cb_hotkey.blockSignals(True)
        idx = self.cb_hotkey.findText(hk)
        if idx >= 0:
            self.cb_hotkey.setCurrentIndex(idx)
        self.cb_hotkey.blockSignals(False)

        self.sld_interval.blockSignals(True)
        self.sld_interval.setValue(max(25, min(180, ms)))
        self.sld_interval.blockSignals(False)
        cps = round(1000.0 / max(1, ms))
        self.lbl_interval.setText(f"{ms} ms（约 {cps} 次/秒）")

        for k, chk in self._key_checks.items():
            chk.blockSignals(True)
            chk.setChecked(k in keys)
            chk.blockSignals(False)

        self.chk_pickup_pulse.blockSignals(True)
        self.chk_pickup_pulse.setChecked(pickup)
        self.chk_pickup_pulse.blockSignals(False)

        if self._floating_win is not None:
            self._floating_win.sync_from_service()

    def _on_repeater_state_synced(self, enabled: bool) -> None:
        self._sync_repeater_ui_from_service()
        self.state.notify("技能连发已通过快捷键开启（仅对 DNF.exe 生效）" if enabled else "技能连发已通过快捷键暂停")

    def _on_toggle_repeater_master(self) -> None:
        cur = bool(repeater_service.status().get("enabled"))
        self._push_repeater_config(enabled_override=not cur)
        self._sync_repeater_ui_from_service()
        new_on = not cur
        self.state.notify("技能连发已开启（切回 DNF.exe 按住已选按键生效）" if new_on else "技能连发已关闭")

    def _on_interval_changed(self, val: int) -> None:
        cps = round(1000.0 / max(1, val))
        self.lbl_interval.setText(f"{val} ms（约 {cps} 次/秒）")
        self._push_repeater_config()

    def _select_repeater_keys(self, target_keys: List[str]) -> None:
        tset = set(target_keys)
        for k, chk in self._key_checks.items():
            chk.blockSignals(True)
            chk.setChecked(k in tset)
            chk.blockSignals(False)
        self._push_repeater_config()

    def _on_pickup_pulse_toggled(self, checked: bool) -> None:
        repeater_service.configure(auto_pickup_pulse=checked)
        if self._floating_win is not None:
            self._floating_win.sync_from_service()
        self.state.notify("已开启急速自动拾取脉冲（切回 DNF.exe 自动连按 X）" if checked else "已关闭急速自动拾取脉冲")

    def _push_repeater_config(self, *_args: Any, enabled_override: Optional[bool] = None) -> None:
        keys = [k for k, chk in self._key_checks.items() if chk.isChecked()]
        repeater_service.configure(
            enabled=enabled_override,
            keys=keys,
            interval_ms=self.sld_interval.value(),
            hotkey=self.cb_hotkey.currentText(),
            auto_pickup_pulse=self.chk_pickup_pulse.isChecked(),
        )
        if self._floating_win is not None:
            self._floating_win.sync_from_service()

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

            rkeys = data.get("client_repeater_keys") or ["X"]
            self.ed_toml_keys.setText(", ".join(str(k) for k in rkeys))

        def _err(err: str) -> None:
            self.btn_reload_toml.setEnabled(True)
            self.lbl_toml_path.setText(f"读取 DNF.toml 失败：{err}")
            self.lbl_toml_path.setStyleSheet("color: #F87171; font-size: 12px;")

        run_for(self, _read, key='toml', on_done=_done, on_error=_err)

    def _on_save_dnf_toml(self) -> None:
        raw_keys = self.ed_toml_keys.text().strip()
        klist = [k.strip().upper() for k in re.split(r"[,，\s]+", raw_keys) if k.strip()]
        if not klist:
            klist = ["X"]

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

        def _save() -> str:
            return save_dnf_toml_assist(opts)

        def _done(msg: str) -> None:
            self.btn_save_toml.setEnabled(True)
            self.state.notify(msg)

        def _err(err: str) -> None:
            self.btn_save_toml.setEnabled(True)
            self.state.notify(f"保存 DNF.toml 失败：{err}", True)

        run_for(self, _save, on_done=_done, on_error=_err)

    # ==================== Buff Potions, Buff Title & Skill-Swap Logic (Sub-tab 3) ====================

    def _on_send_buff_potions(self) -> None:
        ch = self._require_char()
        if not ch:
            return
        selected = [dict(p) for chk, p in self._potion_checks if chk.isChecked()]
        if not selected:
            self.state.notify("请至少勾选一种 BUFF 药剂", True)
            return

        cno = int(ch["charac_no"])
        cname = str(ch.get("charac_name", cno))
        self.btn_send_potions.setEnabled(False)

        def _send() -> str:
            return studio_service.send_batch_mail(
                charac_no=cno,
                charac_name=cname,
                items=selected,
                letter_text="刷图全套 BUFF 药剂补给",
            )

        def _done(msg: str) -> None:
            self.btn_send_potions.setEnabled(True)
            self.state.notify(msg)

        def _err(err: str) -> None:
            self.btn_send_potions.setEnabled(True)
            self.state.notify(f"发放 BUFF 药剂失败：{err}", True)

        run_for(self, _send, on_done=_done, on_error=_err)

    def _collect_buff_title_opts(self) -> Dict[str, Any]:
        return {
            "name": self.ed_title_name.text().strip() or "单机刷图助手 · 极速神佑",
            "dmg_pct": self.sp_dmg_pct.value(),
            "god_mode": self.chk_god_mode.isChecked(),
            "speed_pct": self.sp_speed_pct.value(),
            "town_spd": self.sp_town_spd.value(),
            "panel_stat": self.sp_panel_stat.value(),
            "crit_pct": self.sp_crit_pct.value(),
            "elem_all": self.sp_elem_all.value(),
        }

    def _on_stage_buff_title(self) -> None:
        if self._publishing_title:
            self.state.notify("正在打包同步中，请稍候...", True)
            return
        opts = self._collect_buff_title_opts()
        self.btn_stage_title.setEnabled(False)
        self.lbl_title_status.setText("正在生成 BUFF 称号脚本并加入待发布队列...")
        self.lbl_title_status.setStyleSheet("color: #93C5FD; font-size: 12px;")

        def _go() -> Dict[str, Any]:
            return stage_dungeon_buff_title(opts)

        def _done(ent: Dict[str, Any]) -> None:
            self.btn_stage_title.setEnabled(True)
            msg = f"已加入待发布队列：{ent.get('title', opts['name'])}（可在工坊页统一打包，或直接点右侧一键打包发放）"
            self.lbl_title_status.setText(f"✅ {msg}")
            self.lbl_title_status.setStyleSheet("color: #4ADE80; font-size: 12px;")
            self.state.notify(msg)

        def _err(err: str) -> None:
            self.btn_stage_title.setEnabled(True)
            self.lbl_title_status.setText(f"❌ 生成失败：{err}")
            self.lbl_title_status.setStyleSheet("color: #F87171; font-size: 12px;")
            self.state.notify(f"生成 BUFF 称号失败：{err}", True)

        run_for(self, _go, on_done=_done, on_error=_err)

    def _on_publish_and_mail_buff_title(self) -> None:
        if self._publishing_title:
            self.state.notify("正在打包同步中，请稍候...", True)
            return
        ch = self._require_char()
        if not ch:
            return
        opts = self._collect_buff_title_opts()
        cno = int(ch["charac_no"])
        cname = str(ch.get("charac_name", cno))
        title_name = opts["name"]

        if not confirm_danger(
            self,
            "确认一键打包、双端同步并邮寄称号",
            f"即将生成称号【{title_name}】(#{BUFF_TITLE_ITEM_ID}) 并执行：\n"
            f"1. 自动备份并重打包本地 Script.pvf\n"
            f"2. 通过 SFTP 同步至 CentOS 虚拟机并重启服务端 (/root/run)\n"
            f"3. 自动将称号发送到角色【{cname}】邮箱\n\n确认立即执行吗？",
        ):
            return

        self._publishing_title = True
        self.btn_stage_title.setEnabled(False)
        self.btn_publish_mail_title.setEnabled(False)
        self.bar_title_pub.setVisible(True)
        self.bar_title_pub.setValue(3)
        self.lbl_title_status.setText("正在生成称号并启动 Script.pvf 打包...")
        self.lbl_title_status.setStyleSheet("color: #93C5FD; font-size: 12px;")
        self._title_poll_timer.start()

        def _pipeline() -> str:
            stage_dungeon_buff_title(opts)
            pvf_writer.publish_staged_patches(sync_to_server=True, restart_server=True)
            st = pvf_writer.get_publish_state()
            if st.get("error"):
                raise RuntimeError(str(st["error"]))
            mail_msg = studio_service.send_single_mail(
                charac_no=cno,
                charac_name=cname,
                item_id=BUFF_TITLE_ITEM_ID,
                item_name=title_name,
                count=1,
                grade="superior_100",
                endurance=0,
                letter_text=f"单机刷图辅助 BUFF 称号：{title_name}",
            )
            return f"PVF 已打包并双端同步重启！{mail_msg}（约 40~60 秒服务端启动后重启客户端领取穿戴）"

        def _done(msg: str) -> None:
            self._title_poll_timer.stop()
            self._publishing_title = False
            self.btn_stage_title.setEnabled(True)
            self.btn_publish_mail_title.setEnabled(True)
            self.bar_title_pub.setValue(100)
            self.lbl_title_status.setText(f"✅ {msg}")
            self.lbl_title_status.setStyleSheet("color: #4ADE80; font-size: 12px;")
            self.state.notify(msg)

        def _err(err: str) -> None:
            self._title_poll_timer.stop()
            self._publishing_title = False
            self.btn_stage_title.setEnabled(True)
            self.btn_publish_mail_title.setEnabled(True)
            self.lbl_title_status.setText(f"❌ 打包或发放失败：{err}")
            self.lbl_title_status.setStyleSheet("color: #F87171; font-size: 12px;")
            self.state.notify(f"一键打包发送 BUFF 称号失败：{err}", True)

        run_for(self, _pipeline, on_done=_done, on_error=_err)

    def _poll_title_publish_state(self) -> None:
        st = pvf_writer.get_publish_state()
        pct = int(st.get("progress") or 0)
        detail = str(st.get("detail") or "")
        self.bar_title_pub.setValue(max(0, min(98, pct)))
        if detail:
            self.lbl_title_status.setText(detail)

    # ---- Skill-to-Skill Swap ----

    def _on_skill_job_changed(self) -> None:
        self._skills_loaded = False
        self._request_scope.invalidate("job_skills")
        self._job_skills = []
        self._filter_src_skill_combo()
        self._filter_dst_skill_combo()
        if self.isVisible() and self.sub_tabs.currentIndex() == 2:
            self._load_skills_for_current_job()

    def _load_skills_for_current_job(self) -> None:
        job_key = str(self.cb_skill_job.currentData() or "")
        self._skills_loaded = False
        self._job_skills = []
        self._filter_src_skill_combo()
        self._filter_dst_skill_combo()
        self.lbl_skill_index_stat.setText("正在加载技能列表...")

        def _fetch() -> Dict[str, Any]:
            return workshop_service.list_skills(job_key=job_key, q="")

        def _done(res: Dict[str, Any]) -> None:
            self._skills_loaded = True
            total = int(res.get("indexed_total") or 0)
            self._job_skills = res.get("skills") or []
            if total == 0:
                self.lbl_skill_index_stat.setText("本地技能库为空，请点击右侧「索引/刷新技能库」从 Script.pvf 建库")
                self.lbl_skill_index_stat.setStyleSheet("color: #FBBF24; font-size: 12px;")
            else:
                self.lbl_skill_index_stat.setText(
                    f"已索引全职业技能 {total:,} 个 ｜ 当前可选 {len(self._job_skills)} 个"
                )
                self.lbl_skill_index_stat.setStyleSheet("color: #94A3B8; font-size: 12px;")
            self._filter_src_skill_combo()
            self._filter_dst_skill_combo()

        def _err(err: str) -> None:
            self.lbl_skill_index_stat.setText(f"加载技能失败：{err}")
            self.lbl_skill_index_stat.setStyleSheet("color: #F87171; font-size: 12px;")

        run_for(self, _fetch, key='job_skills', on_done=_done, on_error=_err)

    def _on_reindex_skills(self) -> None:
        self.btn_index_skills.setEnabled(False)
        self.lbl_skill_index_stat.setText("正在扫描 Script.pvf 全职业技能表，请稍候...")
        self.lbl_skill_index_stat.setStyleSheet("color: #93C5FD; font-size: 12px;")

        def _go() -> Dict[str, Any]:
            return workshop_service.index_all_skills()

        def _done(res: Dict[str, Any]) -> None:
            self.btn_index_skills.setEnabled(True)
            self.state.notify(f"技能库索引完成：共 {res.get('count', 0)} 个技能（{res.get('jobs', 0)} 个职业表）")
            self._load_skills_for_current_job()

        def _err(err: str) -> None:
            self.btn_index_skills.setEnabled(True)
            self.lbl_skill_index_stat.setText(f"索引失败：{err}")
            self.lbl_skill_index_stat.setStyleSheet("color: #F87171; font-size: 12px;")
            self.state.notify(f"索引技能库失败：{err}", True)

        run_for(self, _go, on_done=_done, on_error=_err)

    def _populate_skill_combo(self, combo: QComboBox, kw: str) -> None:
        prev_path = combo.currentData()
        q = kw.strip().lower()
        filtered = [
            sk
            for sk in self._job_skills
            if not q
            or q in str(sk.get("name", "")).lower()
            or q in str(sk.get("skill_id", "")).lower()
            or q in str(sk.get("explain", "")).lower()
        ]
        combo.blockSignals(True)
        combo.clear()
        sel_idx = 0
        for idx, sk in enumerate(filtered):
            lv = int(sk.get("required_level") or 0)
            sid = int(sk.get("skill_id") or 0)
            name = str(sk.get("name") or f"技能#{sid}")
            jname = str(sk.get("job_name") or "")
            pvf_path = str(sk.get("pvf_path") or "")
            label = f"[Lv.{lv}] {name} (#{sid})"
            if not self.cb_skill_job.currentData():
                label = f"{jname} · {label}"
            combo.addItem(label, pvf_path)
            tip_txt = format_explain_plaintext(sk.get("explain", ""))
            combo.setItemData(idx, f"{pvf_path}\n{tip_txt}" if tip_txt else pvf_path, Qt.ToolTipRole)
            if prev_path and pvf_path == prev_path:
                sel_idx = idx
        if filtered:
            combo.setCurrentIndex(sel_idx)
        else:
            combo.addItem("（无匹配技能）", "")
        combo.blockSignals(False)

    def _filter_src_skill_combo(self) -> None:
        self._populate_skill_combo(self.cb_src_skill, self.ed_src_skill_q.text())

    def _filter_dst_skill_combo(self) -> None:
        self._populate_skill_combo(self.cb_dst_skill, self.ed_dst_skill_q.text())

    def _on_stage_skill_swap(self) -> None:
        src_path = str(self.cb_src_skill.currentData() or "")
        dst_path = str(self.cb_dst_skill.currentData() or "")
        if not src_path or not dst_path:
            self.state.notify("请先分别选择「源技能」和「目标技能」（若列表为空请先点击索引技能库）", True)
            return
        if src_path == dst_path:
            self.state.notify("源技能与目标技能不能是同一个技能，请选择不同的技能进行移植", True)
            return

        cd_sec = float(self.sp_swap_cd.value())
        dmg_scale = float(self.sp_swap_dmg.value())
        zero_cost = self.chk_swap_zero_cost.isChecked()

        self.btn_stage_swap.setEnabled(False)

        def _go() -> Dict[str, Any]:
            return stage_skill_swap_patch(
                src_pvf_path=src_path,
                dst_pvf_path=dst_path,
                cd_fixed_sec=cd_sec,
                damage_scale=dmg_scale,
                zero_cost=zero_cost,
            )

        def _done(ent: Dict[str, Any]) -> None:
            self.btn_stage_swap.setEnabled(True)
            self.state.notify(
                f"已生成技能魔改补丁并加入待发布队列：{ent.get('title')}（前往工坊打包同步即可生效）"
            )

        def _err(err: str) -> None:
            self.btn_stage_swap.setEnabled(True)
            self.state.notify(f"生成技能改技能补丁失败：{err}", True)

        run_for(self, _go, on_done=_done, on_error=_err)
