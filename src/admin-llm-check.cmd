@echo off
setlocal
pushd "%~dp0" || exit /b 1
chcp 65001 >nul
title Flowroom - Admin LLM Check
if exist "%USERPROFILE%\MCP\.venv\Scripts\python.exe" (
    "%USERPROFILE%\MCP\.venv\Scripts\python.exe" -B -X utf8 admin_llm_check.py
) else (
    py -3 -B -X utf8 admin_llm_check.py
)
set "roomResult=%errorlevel%"
popd
pause
exit /b %roomResult%
