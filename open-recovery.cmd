@echo off
rem open-recovery launcher (Windows). Resolves its own directory, then runs the wrapper.
python "%~dp0open_recovery.py" %*
exit /b %ERRORLEVEL%
