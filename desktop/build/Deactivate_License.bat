@echo off
setlocal
title Easy-Books - Deactivate License
REM Field tool shipped next to Easy-Books.exe (NSIS Setup).
REM Removes %APPDATA%\easy-books-desktop\.easy-books-license.
REM The script-installer bat under docs\ removes a different folder.
REM Type DEACTIVATE to confirm. Books are not deleted.

echo ============================================================
echo             EASY BOOKS - DEACTIVATE LICENSE
echo ============================================================
echo.
echo This removes the signed license from THIS PC.
echo Your books in %%APPDATA%%\easy-books-desktop are not deleted.
echo If the 15-day trial has already ended, the copy will lock again.
echo.

set "INSTALL_DIR=%~dp0"
if "%INSTALL_DIR:~-1%"=="\" set "INSTALL_DIR=%INSTALL_DIR:~0,-1%"
set "BACKEND=%INSTALL_DIR%\resources\backend\easybooks-backend.exe"

if not exist "%BACKEND%" (
    echo [ERROR] Bundled backend not found:
    echo         %BACKEND%
    echo         Keep Deactivate_License.bat in the Easy-Books install folder
    echo         (the same folder as Easy-Books.exe^).
    echo.
    pause
    exit /b 1
)

if not defined EB_DATA_DIR set "EB_DATA_DIR=%APPDATA%\easy-books-desktop"
set "EB_STANDALONE=true"
set "APP_ENV=local"

echo Books folder: %EB_DATA_DIR%
echo.

set "CONFIRM="
set /p CONFIRM=Type DEACTIVATE to continue: 
if not "%CONFIRM%"=="DEACTIVATE" (
    echo.
    echo [ERROR] Not deactivated (type DEACTIVATE exactly).
    echo.
    pause
    exit /b 1
)

"%BACKEND%" --deactivate-license --yes
set "DEACT_RC=%ERRORLEVEL%"
echo.
if not "%DEACT_RC%"=="0" (
    echo [ERROR] License was not deactivated.
    echo.
    pause
    exit /b 1
)

echo Restart Easy-Books. If the trial has ended you will see Trial ended.
echo.
pause
endlocal
exit /b 0
