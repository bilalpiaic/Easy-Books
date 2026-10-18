@echo off
setlocal
title Easy-Books - Activate License
REM Field tool shipped next to Easy-Books.exe (NSIS Setup).
REM Writes %APPDATA%\easy-books-desktop\.easy-books-license
REM (the desktop books folder). The script-installer bat under docs\
REM writes a different folder and will not unlock Setup.exe.
REM The EB1 token is passed in EB_LICENSE_TOKEN so cmd does not split it.
REM Stop Easy-Books first. Books are never deleted.

echo ============================================================
echo              EASY BOOKS - ACTIVATE LICENSE
echo ============================================================
echo.
echo This unlocks this installation with a signed license token.
echo Stop Easy-Books first. Your books in %%APPDATA%%\easy-books-desktop
echo are not deleted.
echo.

set "INSTALL_DIR=%~dp0"
if "%INSTALL_DIR:~-1%"=="\" set "INSTALL_DIR=%INSTALL_DIR:~0,-1%"
set "BACKEND=%INSTALL_DIR%\resources\backend\easybooks-backend.exe"

if not exist "%BACKEND%" (
    echo [ERROR] Bundled backend not found:
    echo         %BACKEND%
    echo         Keep Activate_License.bat in the Easy-Books install folder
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
echo Paste the license token ^(EB1.…^):
echo.

set "EB_LICENSE_TOKEN="
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $t = Read-Host 'License token'; if ([string]::IsNullOrEmpty($t)) { exit 2 }; [Console]::Out.Write($t)"`) do set "EB_LICENSE_TOKEN=%%P"

if not defined EB_LICENSE_TOKEN (
    echo.
    echo [ERROR] License token is required.
    echo.
    pause
    exit /b 1
)

echo.
echo Select the client category this license is for.
echo If the token names a category, choose that same one.
echo   1) Basic
echo   2) Pro
echo   3) Enterprise
echo.

set "PLAN_CHOICE="
set "EB_LICENSE_PLAN="
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $t = Read-Host 'Category [1/2/3]'; if ([string]::IsNullOrEmpty($t)) { exit 2 }; [Console]::Out.Write($t)"`) do set "PLAN_CHOICE=%%P"
if /I "%PLAN_CHOICE%"=="1" set "EB_LICENSE_PLAN=starter"
if /I "%PLAN_CHOICE%"=="basic" set "EB_LICENSE_PLAN=starter"
if /I "%PLAN_CHOICE%"=="starter" set "EB_LICENSE_PLAN=starter"
if /I "%PLAN_CHOICE%"=="2" set "EB_LICENSE_PLAN=pro"
if /I "%PLAN_CHOICE%"=="pro" set "EB_LICENSE_PLAN=pro"
if /I "%PLAN_CHOICE%"=="3" set "EB_LICENSE_PLAN=enterprise"
if /I "%PLAN_CHOICE%"=="enterprise" set "EB_LICENSE_PLAN=enterprise"
if not defined EB_LICENSE_PLAN (
    echo.
    echo [ERROR] Select 1^) Basic, 2^) Pro, or 3^) Enterprise.
    echo.
    pause
    exit /b 1
)

"%BACKEND%" --activate-license
set "ACTIVATE_RC=%ERRORLEVEL%"
set "EB_LICENSE_TOKEN="
echo.
if not "%ACTIVATE_RC%"=="0" (
    echo [ERROR] License was not activated. Check the token and category.
    echo.
    pause
    exit /b 1
)

echo Restart Easy-Books for the license to take effect.
echo.
pause
endlocal
exit /b 0
