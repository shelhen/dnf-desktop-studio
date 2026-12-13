"""A per-job editor for local BUFF and skill plans, independent of the live game."""

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from core import workshop_service
from core.combat_plans import (
    ADDITIONS, SKILL_RATIOS, PlanStore, default_buffs, default_skill, new_plan,
)
from core.studio_service import studio_service
from ui.components.async_requests import RequestScope, run_for
from ui.widgets import format_explain_plaintext


class _Number(QSpinBox):
    """Keep wheel scrolling on the page and typed values free of unit text."""

    def __init__(self, label, low, high, default):
        super().__init__()
        self.setRange(low, high)
        self.setValue(default)
        self.setAccessibleName(label)
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.selectAll()

    def wheelEvent(self, event):
        event.ignore()


class CombatPlansPage(QScrollArea):
    def __init__(self, state, store=None):
        super().__init__()
        self.state = state
        self.store = store or PlanStore()
        self._request_scope = RequestScope(self)
        self._loaded = self._loading = False
        self._skills = []
        self._load_error = ""
        try:
            self.plans = self.store.load()
        except (OSError, ValueError) as exc:
            self.plans = {}
            self._load_error = f"无法读取本地方案，已禁止覆盖。{exc}"
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(8, 8, 8, 6)
        layout.setSpacing(10)
        self.setWidget(body)
        top = QHBoxLayout()
        top.addWidget(QLabel("职业方案"))
        self.job = QComboBox()
        for key, name, _ in workshop_service.SKILL_JOB_LSTS:
            self.job.addItem(name, key)
        self.job.setMinimumWidth(156)
        top.addWidget(self.job)
        self.notice = QLabel("仅保存在本机，同职业共享。尚未接入游戏，不会改动 PVF。")
        self.notice.setStyleSheet("color:#F6C66B")
        self.notice.setWordWrap(True)
        top.addWidget(self.notice, 1)
        self.status = QLabel("")
        self.status.setStyleSheet("color:#94A3B8")
        top.addWidget(self.status)
        self.save = QPushButton("保存全部方案")
        self.save.setProperty("variant", "primary")
        self.save.clicked.connect(self._save)
        top.addWidget(self.save)
        layout.addLayout(top)
        if self._load_error:
            self.save.setEnabled(False)
            self.notice.setText(self._load_error)
        buffs = QGroupBox("战斗 BUFF    ·    额外加成")
        grid = QGridLayout(buffs)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.fields = {}
        rows = [
            ("strength", "intelligence", "vitality", "spirit"),
            ("damage", "critical"),
            ("attack_speed", "cast_speed", "move_speed"),
        ]
        for row, keys in enumerate(rows):
            for column, key in enumerate(keys):
                name, limit = ADDITIONS[key]
                label = name + ("  %" if row else "")
                box = self.fields[key] = _Number(label, 0, limit, 0)
                grid.addWidget(QLabel(label), row, 2*column)
                grid.addWidget(box, row, 2*column + 1)
                grid.setColumnStretch(2*column + 1, 1)
                box.valueChanged.connect(self._edit_buffs)
        self.armor = QCheckBox("霸体")
        self.armor.toggled.connect(self._edit_buffs)
        grid.addWidget(self.armor, 1, 4, 1, 2)
        reset = QPushButton("清零加成")
        reset.clicked.connect(self._reset_buffs)
        grid.addWidget(reset, 2, 6, 1, 2)
        layout.addWidget(buffs)

        skills = QGroupBox("单个技能    ·    相对原值的百分比")
        form = QVBoxLayout(skills)
        form.setSpacing(10)
        pick = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("技能名或编号，如鬼斩、5")
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self._filter)
        self.skill = QComboBox()
        self.skill.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.skill.currentIndexChanged.connect(self._select_skill)
        self.skill_count = QLabel("")
        self.skill_count.setStyleSheet("color:#94A3B8")
        self.reindex = QPushButton("刷新技能库")
        self.reindex.setToolTip("从本机 PVF 只读重建 Studio 技能索引")
        self.reindex.clicked.connect(self._reindex)
        pick.addWidget(self.query, 2)
        pick.addWidget(self.skill, 3)
        pick.addWidget(self.skill_count)
        pick.addWidget(self.reindex)
        form.addLayout(pick)
        sliders = QHBoxLayout()
        self.ratios = {}
        for key, (name, low, high) in SKILL_RATIOS.items():
            label = name + "  %"
            box = self.ratios[key] = _Number(label, low, high, 100)
            box.setSingleStep(5)
            box.valueChanged.connect(self._edit_skill)
            sliders.addWidget(QLabel(label))
            sliders.addWidget(box, 1)
            sliders.addSpacing(10)
        self.restore = QPushButton("恢复 100%")
        self.restore.clicked.connect(self._reset_skill)
        sliders.addWidget(self.restore)
        form.addLayout(sliders)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.PlainText)
        self.summary.setStyleSheet("color:#93C5FD")
        self.summary.setWordWrap(True)
        form.addWidget(self.summary)
        layout.addWidget(skills)
        layout.addStretch(1)
        self.job.currentIndexChanged.connect(self._change_job)
        self._change_job()
        state.selection_changed.connect(self._match_job)
        self._match_job(None, state.selected_char)

    @property
    def plan(self):
        return self.plans.setdefault(self.job.currentData(), new_plan())

    def _match_job(self, _account, character):
        info = studio_service.get_job_filter_info((character or {}).get("job"))
        if info:
            index = self.job.findData(info["wardrobe_key"])
            if index >= 0:
                self.job.setCurrentIndex(index)

    def _change_job(self):
        self._request_scope.invalidate("skills")
        self._loaded = self._loading = False
        self._skills = []
        self._show_buffs(self.plan["buffs"])
        with QSignalBlocker(self.query):
            self.query.clear()
        self._filter()
        if self.isVisible():
            self.refresh_current()

    def _show_buffs(self, values):
        for key, box in self.fields.items():
            with QSignalBlocker(box):
                box.setValue(values[key])
        with QSignalBlocker(self.armor):
            self.armor.setChecked(values["super_armor"])

    def _edit_buffs(self):
        self.plan["buffs"] = {k: field.value() for k, field in self.fields.items()}
        self.plan["buffs"]["super_armor"] = self.armor.isChecked()
        self.status.setText("有未保存的修改")

    def _reset_buffs(self):
        self._show_buffs(default_buffs())
        self._edit_buffs()

    def refresh_current(self):
        if self._loaded or self._loading or not self.reindex.isEnabled():
            return
        job = self.job.currentData()
        self._loading = True
        self.skill_count.setText("加载中…")

        def loaded(data):
            self._loaded, self._loading = True, False
            self._skills = data.get("skills") or []
            self._filter()

        def failed(err):
            self._loading = False
            self.skill_count.setText("加载失败")
            self.state.notify(f"技能库加载失败，{err}", True)

        run_for(self, workshop_service.list_skills, job_key=job, q="", key="skills",
                on_done=loaded, on_error=failed)

    def _reindex(self):
        self._request_scope.invalidate("skills")
        self._loading = self._loaded = False
        self.reindex.setEnabled(False)
        self.reindex.setText("正在索引…")

        def done(_data):
            self.reindex.setText("刷新技能库")
            self.reindex.setEnabled(True)
            self.refresh_current()

        def failed(err):
            self.state.notify(f"技能库索引失败，{err}", True)
            done(None)

        run_for(self, workshop_service.index_all_skills, on_done=done, on_error=failed)

    def _filter(self):
        q = self.query.text().strip().casefold()
        previous = self.plan["selected"]
        with QSignalBlocker(self.skill):
            self.skill.clear()
            for entry in self._skills:
                sid, title = int(entry["skill_id"]), str(entry["name"])
                if q and q not in title.casefold() and q != str(sid):
                    continue
                self.skill.addItem(f"{title}    ·    Lv.{entry.get('required_level', 0)}    #{sid}", sid)
                tip = format_explain_plaintext(entry.get("explain") or "")
                self.skill.setItemData(self.skill.count()-1, tip, Qt.ToolTipRole)
            count = self.skill.count()
            if count:
                index = self.skill.findData(previous) if previous is not None else -1
                self.skill.setCurrentIndex(max(0, index))
            else:
                self.skill.addItem("无匹配技能" if self._skills else "暂无技能，请刷新技能库", None)
            self.skill.setEnabled(bool(count))
        if not self._loading:
            self.skill_count.setText(f"{count} 个技能")
        self._select_skill()

    def _select_skill(self):
        sid = self.skill.currentData()
        if sid is not None:
            self.plan["selected"] = sid
        values = self.plan["skills"].get(str(sid), default_skill())
        for key, box in self.ratios.items():
            with QSignalBlocker(box):
                box.setEnabled(sid is not None)
                box.setValue(values[key])
        self.restore.setEnabled(sid is not None)
        self._summary()

    def _summary(self):
        if self.skill.currentData() is None:
            self.summary.setText("选择技能后可编辑三项比例。100% 保持原值，冷却 80% 表示用时缩短 20%。")
            return
        values = [f"{SKILL_RATIOS[k][0]} × {box.value()/100:.2f}" for k, box in self.ratios.items()]
        self.summary.setText("方案预览    " + "     ·     ".join(values) + "     ｜     100% 保持原值")

    def _edit_skill(self):
        sid = self.skill.currentData()
        if sid is None:
            return
        self.plan["skills"][str(sid)] = {k: box.value() for k, box in self.ratios.items()}
        self.status.setText("有未保存的修改")
        self._summary()

    def _reset_skill(self):
        for box in self.ratios.values():
            with QSignalBlocker(box):
                box.setValue(100)
        self._edit_skill()

    def _save(self):
        try:
            self.store.save(self.plans)
        except (OSError, ValueError) as exc:
            self.status.setText("保存失败")
            self.state.notify(f"保存方案失败，{exc}", True)
        else:
            self.status.setText("已保存至本机")
            self.state.notify("已保存战斗方案。游戏内属性未更改。")
