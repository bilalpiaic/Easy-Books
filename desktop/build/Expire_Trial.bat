@echo off
setlocal
title Easy-Books - Force Expire Trial
REM QA / staff tool shipped next to Easy-Books.exe (NSIS Setup).
REM Force-expires the trial against %APPDATA%\easy-books-desktop.
REM Type EXPIRE to confirm. Books are not deleted.

echo ============================================================
echo              EASY BOOKS - FORCE EXPIRE TRIAL
echo ============================================================
echo.
echo This locks the copy as if the 15-day trial had already ended.
echo Your books in %%APPDATA%%\easy-books-desktop are not deleted.
echo If a license file is present the copy stays unlocked.
echo.

set "INSTALL_DIR=%~dp0"
if "%INSTALL_DIR:~-1%"=="\" set "INSTALL_DIR=%INSTALL_DIR:~0,-1%"
set "BACKEND=%INSTALL_DIR%\resources\backend\easybooks-backend.exe"

if not exist "%BACKEND%" (
    echo [ERROR] Bundled backend not found:
    echo         %BACKEND%
    echo         Keep Expire_Trial.bat in the Easy-Books install folder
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
set /p CONFIRM=Type EXPIRE to continue: 
if not "%CONFIRM%"=="EXPIRE" (
    echo.
    echo [ERROR] Not expired (type EXPIRE exactly).
    echo.
    pause
    exit /b 1
)

"%BACKEND%" --expire-trial --yes
set "EXPIRE_RC=%ERRORLEVEL%"
echo.
if not "%EXPIRE_RC%"=="0" (
    echo [ERROR] Trial was not force-expired.
    echo.
    pause
    exit /b 1
)

echo Restart Easy-Books (or refresh the login page) to see Trial ended.
echo.
pause
endlocal
exit /b 0
