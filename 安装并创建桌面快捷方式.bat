@echo off
chcp 65001 >nul
setlocal
set "APP_DIR=%~dp0dist\DNFDesktopStudio"
set "EXE_PATH=%APP_DIR%\DNFDesktopStudio.exe"
set "ICON_PATH=%APP_DIR%\assets\app_icon.ico"

if not exist "%EXE_PATH%" (
  echo [提示] 未找到已打包程序，正在先执行打包...
  "%~dp0.venv\Scripts\python.exe" "%~dp0build_exe.py"
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; " ^
  "$lnk = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\DNF Desktop Studio.lnk'); " ^
  "$lnk.TargetPath = '%EXE_PATH%'; " ^
  "$lnk.WorkingDirectory = '%APP_DIR%'; " ^
  "$lnk.IconLocation = '%ICON_PATH%'; " ^
  "$lnk.Description = 'DNF 璀璨85完结版 桌面旗舰控制台'; " ^
  "$lnk.Save()"

echo [完成] 已在桌面创建快捷方式：DNF Desktop Studio.lnk
echo [配置] 配置文件位于：%APP_DIR%\config.json （也可在软件右上角「配置」直接可视化修改）
pause
