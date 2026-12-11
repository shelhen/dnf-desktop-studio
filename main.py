"""
DNF Desktop Studio — Native PySide6 GUI Entrypoint.
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path


def _write_crash_log(text: str) -> Path:
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    log_path = base / "startup_error.log"
    try:
        log_path.write_text(text, encoding="utf-8")
    except Exception:
        pass
    return log_path


def main() -> int:
    if "--smoke-test" in sys.argv:
        from tests.gui_smoke import main as smoke_main
        return smoke_main()
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QFont, QIcon
        from PySide6.QtWidgets import QApplication

        from core.config import PROJECT_ROOT
        from ui.main_window import MainWindow
        from ui.theme import FLUENT_DARK_QSS
        from ui.components.tooltips import install_tooltips
        from ui.components.dialogs import install_dialog_localization, show_error
    except Exception:
        _write_crash_log(traceback.format_exc())
        raise

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName("DNF Desktop Studio")
    app.setOrganizationName("DNFStudio")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(FLUENT_DARK_QSS)
    install_tooltips(app)
    install_dialog_localization(app)
    icon_file = PROJECT_ROOT / "assets" / "app_icon.ico"
    if icon_file.exists():
        app.setWindowIcon(QIcon(str(icon_file)))

    def excepthook(exc_type, exc_val, exc_tb):
        err = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
        _write_crash_log(err)
        show_error(None, "程序异常", f"发生未捕获异常：\n{exc_val}\n\n{err[-800:]}")

    sys.excepthook = excepthook

    try:
        win = MainWindow()
        win.show()
        return app.exec()
    except Exception:
        err = traceback.format_exc()
        _write_crash_log(err)
        show_error(None, "启动失败", f"程序启动失败：\n{err[-800:]}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
