@echo off
rem In-house Studio. Three commands run without Python, the rest uses the Python of ComfyUI.
setlocal
set "PYTHONUTF8=1"
for %%c in (check setup remove help) do if /i "%~1"=="%%c" goto start
if "%~1"=="" goto start
set "STUDIO_PYTHON=%~dp0comfyui\python_embeded\python.exe"
if exist "%~dp0data\python.path" set /p STUDIO_PYTHON=<"%~dp0data\python.path"
if not exist "%STUDIO_PYTHON%" goto start
"%STUDIO_PYTHON%" -s -B "%~dp0studio\cli.py" %*
exit /b %errorlevel%
:start
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0studio.ps1" %*
exit /b %errorlevel%
