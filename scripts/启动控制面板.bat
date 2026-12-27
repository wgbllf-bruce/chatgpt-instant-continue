@echo off
rem Launch the control panel GUI (detached from the caller)
setlocal
set "PY=C:\Users\71095\AppData\Local\Programs\Python\Python313\pythonw.exe"
if not exist "%PY%" set "PY=C:\Users\71095\.workbuddy\binaries\python\versions\3.13.12.old.32016\pythonw.exe"
set "SCR=%~dp0control_panel.py"
if not exist "%SCR%" set "SCR=C:\Users\71095\.workbuddy\skills\chatgpt-instant-continue\scripts\control_panel.py"
start "" "%PY%" "%SCR%"
exit /b 0
