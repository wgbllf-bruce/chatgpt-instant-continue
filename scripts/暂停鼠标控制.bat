@echo off
rem ============================================================
rem  Suspend auto mouse/keyboard control  (ASCII only by design)
rem  - the watchdog keeps running and keeps monitoring state
rem  - it will NOT move the cursor, click, or type anything
rem  - click the "resume" script to hand control back
rem ============================================================
setlocal
set "PY=C:\Users\71095\AppData\Local\Programs\Python\Python313\pythonw.exe"
if not exist "%PY%" set "PY=C:\Users\71095\.workbuddy\binaries\python\versions\3.13.12.old.32016\pythonw.exe"
set "SCR=%~dp0mouse_control.py"
if not exist "%SCR%" set "SCR=C:\Users\71095\.workbuddy\skills\chatgpt-instant-continue\scripts\mouse_control.py"
start "" "%PY%" "%SCR%" pause --msg
exit /b 0
