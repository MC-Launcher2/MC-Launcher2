@echo off
chcp 65001 >nul
echo Удаляются ярлыки MC Launcher…
powershell -NoProfile -ExecutionPolicy Bypass -Command "$n='MC Launcher'; @([Environment]::GetFolderPath('Desktop'),[Environment]::GetFolderPath('Programs')) | ForEach-Object { $p=Join-Path $_ ($n + '.lnk'); if (Test-Path $p) { Remove-Item $p -Force } }"
echo Папка лаунчера: %~dp0
echo Удалите её вручную, чтобы освободить место.
pause
