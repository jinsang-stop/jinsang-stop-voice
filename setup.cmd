@echo off
rem Jinsang-stop: one-time setup (deps, llama.cpp, 22GB model, voice models). Safe to re-run.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup.ps1" %*
pause
