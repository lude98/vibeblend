@echo off
rem VibeBlend CLI wrapper (Windows)
set "ROOT=%~dp0..\..\.."
set "PYTHONPATH=%ROOT%\src;%PYTHONPATH%"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 -m vibeblend %*
) else (
  python -m vibeblend %*
)
