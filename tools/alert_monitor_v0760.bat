@echo off
REM alert_monitor_v0760.bat - layered monitor wrapper (A5: repo-relative paths + heartbeat)
REM Uses pythonw.exe (no console) spawned hidden via PowerShell Start-Process.

setlocal

set "TOOLS_DIR=%~dp0"
set "SCRIPT=%TOOLS_DIR%alert_monitor_v0760.py"
set "CONFIG=%TOOLS_DIR%alert_monitor_config.json"
set "LOGFILE=%TOOLS_DIR%alert_monitor_v0760.log"
set "HEARTBEAT=%TOOLS_DIR%alert_monitor_heartbeat.json"

set "PY_EXE=pythonw"
where pythonw >nul 2>&1
if errorlevel 1 set "PY_EXE=python"

powershell -NoProfile -Command "Start-Process -FilePath '%PY_EXE%' -ArgumentList @('%SCRIPT%', '--config', '%CONFIG%', '--log-file', '%LOGFILE%', '--heartbeat-path', '%HEARTBEAT%', '--check-now') -WindowStyle Hidden -Wait"

endlocal
exit /b %ERRORLEVEL%
