@echo off
setlocal
pushd "%~dp0" || exit /b 1
py -3 -B desktop_room.py
set "roomResult=%errorlevel%"
popd
if not "%roomResult%"=="0" pause
exit /b %roomResult%
