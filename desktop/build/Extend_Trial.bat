@echo off
setlocal
title Easy-Books - Extend Trial
REM Field tool shipped next to Easy-Books.exe (NSIS Setup).
REM Grants another 15-day trial against %APPDATA%\easy-books-desktop
REM (the desktop books folder). Does NOT use %USERPROFILE%\.easy-books
REM (that folder is only the script installer).
REM Password is checked by the bundled easybooks-backend.exe --extend-trial.
REM Stop Easy-Books first. Books are never deleted.

echo ============================================================
echo              EASY BOOKS - EXTEND TRIAL (15 days)
echo ============================================================
echo.
echo This restarts the trial clock from today. Stop Easy-Books first.
echo Your books in %%APPDATA%%\easy-books-desktop are not deleted.
echo A field password is required (typing is hidden).
echo.

set "INSTALL_DIR=%~dp0"
if "%INSTALL_DIR:~-1%"=="\" set "INSTALL_DIR=%INSTALL_DIR:~0,-1%"
set "BACKEND=%INSTALL_DIR%\resources\backend\easybooks-backend.exe"

if not exist "%BACKEND%" (
    echo [ERROR] Bundled backend not found:
    echo         %BACKEND%
    echo         Keep Extend_Trial.bat in the Easy-Books install folder
    echo         (the same folder as Easy-Books.exe^).
    echo.
    pause
    exit /b 1
)

if not defined EB_DATA_DIR set "EB_DATA_DIR=%APPDATA%\easy-books-desktop"
set "EB_STANDALONE=true"
set "APP_ENV=local"

echo Books folder: %EB_DATA_DIR%
echo Install folder: %INSTALL_DIR%
echo.
echo Enter the extend-trial password:
echo.

set "EB_EXTEND_TRIAL_PASSWORD="
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $p = Read-Host 'Password' -AsSecureString; $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($p); $t = [Runtime.InteropServices.Marshal]::PtrToStringAuto($b); [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b); if ([string]::IsNullOrEmpty($t)) { exit 2 }; [Console]::Out.Write($t)"`) do set "EB_EXTEND_TRIAL_PASSWORD=%%P"

if not defined EB_EXTEND_TRIAL_PASSWORD (
    echo.
    echo [ERROR] Password is required.
    echo.
    pause
    exit /b 1
)

"%BACKEND%" --extend-trial
set "EXTEND_RC=%ERRORLEVEL%"
set "EB_EXTEND_TRIAL_PASSWORD="
echo.
if not "%EXTEND_RC%"=="0" (
    echo [ERROR] Trial was not extended. Check the password.
    echo.
    pause
    exit /b 1
)

echo Restart Easy-Books for the new 15-day window to take effect.
echo.
pause
endlocal
exit /b 0
