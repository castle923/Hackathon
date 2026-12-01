@echo off
setlocal
pushd "%~dp0" || exit /b 1
chcp 65001 >nul
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B -X utf8 team_lan.py --windows-firewall %*
) else if exist "%USERPROFILE%\MCP\.venv\Scripts\python.exe" (
    "%USERPROFILE%\MCP\.venv\Scripts\python.exe" -B -X utf8 team_lan.py --windows-firewall %*
) else (
    py -3 -B -X utf8 team_lan.py --windows-firewall %*
)
set "roomResult=%errorlevel%"
popd
pause
exit /b %roomResult%
