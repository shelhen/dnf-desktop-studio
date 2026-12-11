"""
Shared Desktop UI Widgets & Reactive AppState for DNF Desktop Studio.
"""

from __future__ import annotations

import base64
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.config import load_config
from core.text_format import format_explain_lines, format_explain_plaintext
from core.studio_service import AMPLIFY_OPTION_NAMES
from ui.theme import RARITY_HEX
from ui.components.dialogs import (
    add_dialog_heading, choose_path, confirm_dialog, make_button_box,
    make_scroll_body, style_dialog,
)


def _esc(s: Any) -> str:
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def format_dnf_tooltip_html(item: Dict[str, Any], live: Optional[Dict[str, Any]] = None) -> str:
    """Build an authentic DNF black-gold rich HTML item tooltip for hover preview."""
    if not item:
        return ""
    rarity = int(item.get("rarity") or 0)
    color = RARITY_HEX.get(rarity, "#E8EEF9")
    name = _esc(item.get("name") or f"物品#{item.get('item_id', '')}")
    rname = _esc(item.get("rarity_name") or "")
    cat_path = " / ".join(x for x in (item.get("category"), item.get("group_name"), item.get("subcategory")) if x)
    min_lv = int(item.get("min_level") or 0)
    iid = item.get("item_id", "")

    src = live if live is not None else item
    upg = int(src.get("upgrade") or 0)
    forge = int(src.get("forge") or 0)
    amp_opt = int(src.get("amplify_option") or 0)
    amp_val = int(src.get("amplify_value") or 0)
    endur = src.get("endurance")
    dur_max = int(item.get("durability") or 0)
    cnt = int(src.get("count") or 0)

    prefix = f"<span style='color:#60A5FA'>+{upg} </span>" if upg > 0 else ""
    forge_tag = f" <span style='color:#FBBF24'>(锻造+{forge})</span>" if forge > 0 else ""

    lines = [
        f"<div style='min-width:260px; max-width:380px;'>",
        f"<div style='font-size:14px; font-weight:700; color:{color};'>{prefix}{name}{forge_tag}</div>",
        f"<div style='font-size:11px; color:#94A3B8; margin-top:2px;'>"
        f"ID: {iid} · <span style='color:{color}'>{rname}</span> · {_esc(cat_path)}"
        + (f" · Lv.{min_lv}" if min_lv > 0 else "")
        + "</div>",
    ]

    # Live enhancement / stack / durability block
    live_badges = []
    if amp_opt > 0 and amp_val > 0:
        aname = AMPLIFY_OPTION_NAMES.get(amp_opt, f"红字#{amp_opt}")
        live_badges.append(f"<span style='color:#F472B6; font-weight:700;'>红字增幅：{aname} +{amp_val}</span>")
    if endur is not None and (int(endur) > 0 or dur_max > 0):
        live_badges.append(f"<span style='color:#CBD5E1;'>耐久度：{int(endur)}" + (f" / {dur_max}" if dur_max > 0 else "") + "</span>")
    elif dur_max > 0:
        live_badges.append(f"<span style='color:#CBD5E1;'>满耐久：{dur_max}</span>")
    if cnt > 1:
        live_badges.append(f"<span style='color:#4ADE80; font-weight:700;'>数量：×{cnt:,}</span>")
    if live_badges:
        lines.append("<div style='margin-top:4px;'>" + "<br/>".join(live_badges) + "</div>")

    exp_lines = format_explain_lines(item.get("explain"))
    if exp_lines:
        lines.append("<hr style='border:none; border-top:1px solid #4A3E24; margin:6px 0;'/>")
        formatted_lines = []
        stat_kws = ("攻击力", "力量", "智力", "体力", "精神", "暴击", "速度", "属性强化", "属性攻击", "防御力", "HP", "MP", "抗性", "硬直", "负重")
        for ln in exp_lines:
            esc_ln = _esc(ln)
            if ln.startswith(("附魔", "技能等级", "技能强化", "  •")):
                formatted_lines.append(f"<span style='color:#4ADE80;'>{esc_ln}</span>")
            elif ln.startswith("【"):
                formatted_lines.append(f"<span style='color:#FBBF24;'>{esc_ln}</span>")
            elif any(k in ln for k in stat_kws) and len(ln) <= 36:
                formatted_lines.append(f"<span style='color:#93C5FD;'>{esc_ln}</span>")
            else:
                formatted_lines.append(f"<span style='color:#CBD5E1;'>{esc_ln}</span>")
        lines.append("<div style='line-height:1.45;'>" + "<br/>".join(formatted_lines) + "</div>")

    lines.append("</div>")
    return "".join(lines)


class AppState(QObject):
    """Central reactive store shared across all seven desktop tabs."""

    accounts_updated = Signal(object, object, object, object)  # accounts, characters, jobs, grows
    selection_changed = Signal(object, object)  # selected_account_dict, selected_char_dict
    status_message = Signal(str, bool)  # text, is_error
    cart_changed = Signal(object)
    open_workshop_item = Signal(int)  # item_id to clone/edit in Equipment Designer
    try_wardrobe_item = Signal(object, str)  # item_dict, optional job_key

    def __init__(self) -> None:
        super().__init__()
        self.accounts: List[Dict[str, Any]] = []
        self.characters: List[Dict[str, Any]] = []
        self.jobs: Dict[int, str] = {}
        self.grows: Dict[tuple, str] = {}
        self.selected_account: Optional[Dict[str, Any]] = None
        self.selected_char: Optional[Dict[str, Any]] = None
        self.cart: List[Dict[str, Any]] = []

    def set_data(self, data: Dict[str, Any]) -> None:
        self.accounts = data.get("accounts", [])
        self.characters = data.get("characters", [])
        self.jobs = data.get("jobs", {})
        self.grows = data.get("grows", {})
        self.accounts_updated.emit(self.accounts, self.characters, self.jobs, self.grows)

        # Preserve or restore selected char
        cfg = load_config()
        pref_cno = self.selected_char["charac_no"] if self.selected_char else cfg.get("ui", {}).get("last_charac_no")
        found = next((c for c in self.characters if c["charac_no"] == pref_cno), None)
        if not found and self.characters:
            found = self.characters[0]
        self.select_character(found)

    def select_character(self, char_dict: Optional[Dict[str, Any]]) -> None:
        self.selected_char = char_dict
        if char_dict:
            uid = char_dict.get("uid")
            self.selected_account = next((a for a in self.accounts if a["uid"] == uid), None)
        else:
            self.selected_account = None
        self.selection_changed.emit(self.selected_account, self.selected_char)

    def select_account(self, uid: int) -> None:
        self.selected_account = next((a for a in self.accounts if a["uid"] == uid), None)
        if not self.selected_char or self.selected_char.get("uid") != uid:
            c = next((x for x in self.characters if x["uid"] == uid), None)
            self.selected_char = c
        self.selection_changed.emit(self.selected_account, self.selected_char)

    def add_to_cart(self, item_entry: Dict[str, Any]) -> None:
        self.cart.append(item_entry)
        self.cart_changed.emit(self.cart)
        self.notify(f"已加入批量发件清单：{item_entry.get('name', item_entry.get('item_id'))} ×{item_entry.get('count', 1)}")

    def clear_cart(self) -> None:
        self.cart.clear()
        self.cart_changed.emit(self.cart)

    def remove_cart_index(self, idx: int) -> None:
        if 0 <= idx < len(self.cart):
            self.cart.pop(idx)
            self.cart_changed.emit(self.cart)

    def notify(self, msg: str, is_error: bool = False) -> None:
        self.status_message.emit(msg, is_error)


class SpritePlayerWidget(QFrame):
    """Native crisp pixel-art multi-frame sprite animation viewer."""

    def __init__(self, scale: float = 2.0, min_height: int = 180, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("StageBox")
        self.setMinimumHeight(min_height)
        self._pixmaps: List[QPixmap] = []
        self._idx = 0
        self._scale = scale
        self._playing = True

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        self.img_label = QLabel("暂无动态预览")
        self.img_label.setAlignment(Qt.AlignCenter)
        self.img_label.setWordWrap(True)
        self.img_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.img_label.setStyleSheet("color: #64748B; background: transparent; border: none;")
        lay.addWidget(self.img_label, 1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._next_frame)

    def set_status(self, text: str) -> None:
        self._timer.stop()
        self._pixmaps = []
        self.img_label.setPixmap(QPixmap())
        self.img_label.setText(text)

    def load_payload(self, data: Dict[str, Any]) -> bool:
        self._timer.stop()
        self._pixmaps = []
        if not data or not data.get("ok") or not data.get("frames"):
            self.set_status(data.get("reason", "暂无可渲染贴图") if isinstance(data, dict) else "暂无可渲染贴图")
            return False

        for b64_uri in data["frames"]:
            raw_b64 = b64_uri.split(",", 1)[1] if "," in b64_uri else b64_uri
            pm = QPixmap()
            if pm.loadFromData(base64.b64decode(raw_b64), "PNG"):
                self._pixmaps.append(pm)

        if not self._pixmaps:
            self.set_status("图像解码失败")
            return False

        self._idx = 0
        self._render_current()
        if self._playing and len(self._pixmaps) > 1:
            self._timer.start(int(data.get("delay_ms") or 190))
        return True

    def _render_current(self) -> None:
        if not self._pixmaps:
            return
        pm = self._pixmaps[self._idx]
        w = max(1, int(pm.width() * self._scale))
        h = max(1, int(pm.height() * self._scale))
        scaled = pm.scaled(w, h, Qt.KeepAspectRatio, Qt.FastTransformation)
        self.img_label.setText("")
        self.img_label.setPixmap(scaled)

    def _next_frame(self) -> None:
        if not self._pixmaps:
            return
        self._idx = (self._idx + 1) % len(self._pixmaps)
        self._render_current()

    def set_scale(self, scale: float) -> None:
        self._scale = scale
        self._render_current()

    def toggle_play(self) -> bool:
        if self._timer.isActive():
            self._playing = False
            self._timer.stop()
        else:
            self._playing = True
            if len(self._pixmaps) > 1:
                self._timer.start(190)
        return self._playing


class SettingsDialog(QDialog):
    """GUI dialog for configuring server IP, SSH, MySQL, PVF, ImagePacks2, VMX, and DOFLogin."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("系统设置")
        self.cfg = load_config()

        lay = QVBoxLayout(self)
        add_dialog_heading(lay, "系统设置", "管理服务端连接、客户端目录和本地资源路径", kind="settings")
        scroll, _body, content = make_scroll_body(self)
        lay.addWidget(scroll, 1)
        server_group = QGroupBox("服务端连接")
        form = QFormLayout(server_group)
        form.setSpacing(10)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        content.addWidget(server_group)

        srv = self.cfg["server"]
        paths = self.cfg["paths"]

        self.ed_host = QLineEdit(str(srv.get("host", "")))
        self.sp_mysql_port = QSpinBox()
        self.sp_mysql_port.setRange(1, 65535)
        self.sp_mysql_port.setValue(int(srv.get("mysql_port", 3306)))
        self.ed_mysql_user = QLineEdit(str(srv.get("mysql_user", "game")))
        self.ed_mysql_pwd = QLineEdit(str(srv.get("mysql_password", "")))
        self.ed_mysql_pwd.setEchoMode(QLineEdit.PasswordEchoOnEdit)

        self.sp_ssh_port = QSpinBox()
        self.sp_ssh_port.setRange(1, 65535)
        self.sp_ssh_port.setValue(int(srv.get("ssh_port", 22)))
        self.ed_ssh_user = QLineEdit(str(srv.get("ssh_user", "root")))
        self.ed_ssh_pwd = QLineEdit(str(srv.get("ssh_password", "")))
        self.ed_ssh_pwd.setEchoMode(QLineEdit.PasswordEchoOnEdit)

        form.addRow("服务端 / 虚拟机 IP:", self.ed_host)
        form.addRow("MySQL 端口 / 用户 / 密码:", self._hbox(self.sp_mysql_port, self.ed_mysql_user, self.ed_mysql_pwd))
        form.addRow("SSH 端口 / 用户 / 密码:", self._hbox(self.sp_ssh_port, self.ed_ssh_user, self.ed_ssh_pwd))

        paths_group = QGroupBox("客户端与资源路径")
        path_form = QFormLayout(paths_group)
        path_form.setSpacing(10)
        path_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        content.addWidget(paths_group)

        self.ed_client_dir = QLineEdit(str(paths.get("client_dir", "")))
        self.ed_pvf = QLineEdit(str(paths.get("pvf_path", "")))
        self.ed_ip2 = QLineEdit(str(paths.get("imagepacks2_dir", "")))
        self.ed_vmx = QLineEdit(str(paths.get("vmx_path", "")))
        self.ed_vmrun = QLineEdit(str(paths.get("vmrun_path", "")))
        self.ed_launcher = QLineEdit(str(paths.get("launcher_name", "DOFLogin.exe")))

        path_form.addRow("客户端目录:", self._browse_row(self.ed_client_dir, is_dir=True))
        path_form.addRow("Script.pvf 路径:", self._browse_row(self.ed_pvf, is_dir=False, filt="PVF 文件 (*.pvf);;所有文件 (*)"))
        path_form.addRow("ImagePacks2 目录:", self._browse_row(self.ed_ip2, is_dir=True))
        path_form.addRow("VMware .vmx 文件:", self._browse_row(self.ed_vmx, is_dir=False, filt="虚拟机配置 (*.vmx);;所有文件 (*)"))
        path_form.addRow("vmrun.exe 路径:", self._browse_row(self.ed_vmrun, is_dir=False, filt="应用程序 (*.exe);;所有文件 (*)"))
        path_form.addRow("登录器文件名:", self.ed_launcher)
        content.addStretch(1)

        btns = make_button_box(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel, self,
            labels={QDialogButtonBox.Save: "保存配置并重连"}, default=QDialogButtonBox.Save,
        )
        btns.button(QDialogButtonBox.Save).setProperty("variant", "primary")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        style_dialog(self, preferred=(760, 620), minimum=(500, 360))

    def _hbox(self, *widgets: QWidget) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        for x in widgets:
            h.addWidget(x)
        return w

    def _browse_row(self, edit: QLineEdit, is_dir: bool, filt: str = "") -> QWidget:
        btn = QPushButton("浏览...")
        btn.setFixedWidth(72)

        def pick() -> None:
            p = choose_path(self, "选择目录" if is_dir else "选择文件", edit.text(), is_dir=is_dir, name_filter=filt)
            if p:
                edit.setText(p.replace("/", "\\"))

        btn.clicked.connect(pick)
        return self._hbox(edit, btn)

    def get_updated_config(self) -> Dict[str, Any]:
        self.cfg["server"].update(
            {
                "host": self.ed_host.text().strip(),
                "mysql_port": self.sp_mysql_port.value(),
                "mysql_user": self.ed_mysql_user.text().strip(),
                "mysql_password": self.ed_mysql_pwd.text(),
                "ssh_port": self.sp_ssh_port.value(),
                "ssh_user": self.ed_ssh_user.text().strip(),
                "ssh_password": self.ed_ssh_pwd.text(),
            }
        )
        self.cfg["paths"].update(
            {
                "client_dir": self.ed_client_dir.text().strip(),
                "pvf_path": self.ed_pvf.text().strip(),
                "imagepacks2_dir": self.ed_ip2.text().strip(),
                "vmx_path": self.ed_vmx.text().strip(),
                "vmrun_path": self.ed_vmrun.text().strip(),
                "launcher_name": self.ed_launcher.text().strip() or "DOFLogin.exe",
            }
        )
        return self.cfg


def confirm_danger(parent: QWidget, title: str, text: str) -> bool:
    return confirm_dialog(parent, title, text, danger=True)
