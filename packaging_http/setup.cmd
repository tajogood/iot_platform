@echo off
cd /d "%~dp0" || exit /b 1
py -3 install.py || goto error
set "ENV_PATH=%USERPROFILE%\.larix-iot\runtime-@VERSION@"
py -3 -m venv "%ENV_PATH%" || goto error
"%ENV_PATH%\Scripts\python.exe" -m pip install -r requirements.txt || goto error
"%ENV_PATH%\Scripts\python.exe" wizard.py || goto error
exit /b 0
:error
pause
exit /b 1
