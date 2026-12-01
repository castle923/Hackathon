@echo off
setlocal
title Flowroom - Host
pushd "%~dp0" || exit /b 1
chcp 65001 >nul
where py.exe >/dev/null 2>&1
if errorlevel 1 (
    echo Python 3 launcher required. Install Python for Windows from https://www.python.org/downloads/windows/
    popd
    pause
    exit /b 1
)
py -3 -B -X utf8 host_start.py %*
set "hostExit=%errorlevel%"
popd
if not "%hostExit%"=="0" pause
exit /b %hostExit%
