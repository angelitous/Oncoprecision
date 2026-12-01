@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
py -3 "%SCRIPT_DIR%acquire_mammo_mx.py" %*
set "EXIT_CODE=%ERRORLEVEL%"
echo.
if not "%EXIT_CODE%"=="0" (
  echo Mammo-MX acquisition did not complete. See the error above.
)
pause
exit /b %EXIT_CODE%
