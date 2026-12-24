@echo off
rem DILMUSS oyna: starts the try-on kiosk and opens it in the browser.
rem Keep this window open while the kiosk is in use; close it to stop the kiosk.
title DILMUSS oyna
cd /d "%~dp0"
".venv\Scripts\python.exe" -I -X utf8 "app\server.py" --open
echo.
echo Bu oynani yopish uchun istalgan tugmani bosing.
pause >nul
