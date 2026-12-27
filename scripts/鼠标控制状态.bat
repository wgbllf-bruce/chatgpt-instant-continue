@echo off
rem ============================================================
rem  Show current auto mouse/keyboard control state  (ASCII only)
rem  - does not change anything, just reports
rem ============================================================
setlocal
set "PY=C:\Users\71095\AppData\Local\Programs\Python\Python313\pythonw.exe"
if not exist "%PY%" set "PY=C:\Users\71095\.workbuddy\binaries\python\versions\3.13.12.old.32016\pythonw.exe"
set "SCR=%~dp0mouse_control.py"
if not exist "%SCR%" set "SCR=C:\Users\71095\.workbuddy\skills\chatgpt-instant-continue\scripts\mouse_control.py"
start "" "%PY%" "%SCR%" status --msg
exit /b 0
