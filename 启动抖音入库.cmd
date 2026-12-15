@echo off
chcp 65001 >nul
pushd "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" goto missing
if "%~1"=="" goto gui
"%PY%" -X utf8 "%~dp0app.py" %*
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%
:gui
if not exist "%~dp0.venv\Scripts\pythonw.exe" goto gui_console
start "" "%~dp0.venv\Scripts\pythonw.exe" -X utf8 "%~dp0app.py"
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%
:gui_console
"%PY%" -X utf8 "%~dp0app.py"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" pause
popd
exit /b %RC%
:missing
echo Missing .venv. Install requirements.txt using Python 3.12; see README.md.
pause
popd
exit /b 1
