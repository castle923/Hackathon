@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title Flowroom - Antigravity
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "roomPython="
call :findPython
if defined roomPython goto launch
echo Flowroom requires Python 3.10 or later. Preparing Python 3.13 for this Windows user.
where winget.exe >nul 2>nul
if errorlevel 1 goto pythonHelp
winget.exe install --id Python.Python.3.13 --exact --source winget --scope user
call :findPython
if not defined roomPython goto pythonHelp

:launch
"%roomPython%" %roomPyArgs% -B -X utf8 antigravity_connect.py %*
set "roomExit=%errorlevel%"
popd
if not "%roomExit%"=="0" pause
exit /b %roomExit%

:findPython
set "roomPyArgs="
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python313\python.exe") do if exist "%%~fP" (
    set "roomPython=%%~fP"
    exit /b 0
)
where py.exe >nul 2>nul
if not errorlevel 1 (
    py.exe -3 -c "import sys;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>nul
    if not errorlevel 1 (
        set "roomPython=py.exe"
        set "roomPyArgs=-3"
        exit /b 0
    )
)
for /f "delims=" %%P in ('where python.exe 2^>nul ^| findstr.exe /v /i "WindowsApps"') do (
    "%%P" -c "import sys;sys.exit(sys.version_info[:2] < (3,10))" >nul 2>nul
    if not errorlevel 1 (
        set "roomPython=%%P"
        exit /b 0
    )
)
exit /b 1

:pythonHelp
echo Install Python 3 for Windows, then double-click this file again.
start "" "https://www.python.org/downloads/windows/"
popd
pause
exit /b 1
