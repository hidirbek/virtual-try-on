@echo off
rem DILMUSS oyna: run once after adding a dress to katalog\catalog.json or changing its "prompt".
rem Close the kiosk first - this needs the graphics card to itself for about half a minute.
title DILMUSS oyna - koylaklar
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" -I -X utf8 "app\prepare_dresses.py"
echo.
echo Bu oynani yopish uchun istalgan tugmani bosing.
pause >nul
