@echo off
setlocal
pushd "%~dp0" || exit /b 1
py -3 -B -X utf8 managed_auth.py
set "roomResult=%errorlevel%"
popd
exit /b %roomResult%
