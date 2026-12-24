@echo off
rem DILMUSS Telegram bot. The first time it asks for the key from @BotFather and saves it;
rem after that it starts the try-on program together with the bot.
rem Keep this window open while the bot is in use; close it to stop the bot.
title DILMUSS bot
cd /d "%~dp0"
if not exist "bot_token.txt" (
    ".venv\Scripts\python.exe" -I -X utf8 "app\bot.py" --setup
    if errorlevel 1 goto done
    echo.
)
".venv\Scripts\python.exe" -I -X utf8 "app\server.py"
:done
echo.
echo Bu oynani yopish uchun istalgan tugmani bosing.
pause >nul
