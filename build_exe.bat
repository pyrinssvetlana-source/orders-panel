@echo off
chcp 65001 >nul

rem --- ищем подходящий Python (нужен 3.8 или новее), старый 3.5 пропускаем ---
set PY=
for %%V in (3.12 3.11 3.10 3.13 3.9 3.8) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info>=(3,8) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY goto nopython
echo Использую:
%PY% --version

echo.
echo === 1/3 Установка основных пакетов ===
%PY% -m pip install --upgrade pip
%PY% -m pip install flask pyinstaller pillow psd-tools cryptography
if errorlevel 1 goto pipfail

echo.
echo === 2/3 Установка pywebview для отдельного окна ===
set HASWEBVIEW=1
%PY% -m pip install pywebview
if errorlevel 1 set HASWEBVIEW=0

echo.
echo === 3/3 Сборка OrdersPanel.exe ===
if "%HASWEBVIEW%"=="1" goto buildwindow
echo pywebview не установился - соберу версию, которая открывается в браузере.
%PY% -m PyInstaller --onefile --collect-all cryptography --name OrdersPanel app.py
goto afterbuild

:buildwindow
%PY% -m PyInstaller --onefile --noconsole --collect-all webview --collect-all cryptography --name OrdersPanel app.py

:afterbuild
if errorlevel 1 goto buildfail
copy /Y config.txt dist\config.txt >nul
copy /Y icon.ico dist\icon.ico >nul
copy /Y icon-192.png dist\icon-192.png >nul
copy /Y icon-512.png dist\icon-512.png >nul
echo.
if "%HASWEBVIEW%"=="1" (echo Готово: dist\OrdersPanel.exe - отдельное окно.) else (echo Готово: dist\OrdersPanel.exe - откроется в браузере. Окно консоли не закрывайте.)
pause
exit /b 0

:nopython
echo.
echo Не найден Python версии 3.8 или новее. Старый Python 3.5 не подходит.
echo Установите Python 3.12 с python.org/downloads. Для Windows 7 - Python 3.8.10.
echo Старый Python удалять не нужно. Потом запустите этот файл снова.
pause
exit /b 1

:pipfail
echo.
echo Не удалось установить flask или pyinstaller. Причина указана выше.
echo Частые причины: нет интернета, прокси или антивирус блокирует pip.
pause
exit /b 1

:buildfail
echo.
echo Сборка не удалась. Пришлите текст ошибки выше.
pause
exit /b 1
