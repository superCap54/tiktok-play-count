$ErrorActionPreference = "Stop"

python -m pip install pyinstaller

pyinstaller `
  --noconfirm `
  --clean `
  --windowed `
  --name "TikTokPlayCountTool" `
  --icon "app_icon.ico" `
  --add-data "app_icon.ico;." `
  --add-data "app_icon.png;." `
  main.py

Write-Host ""
Write-Host "Build complete: dist\TikTokPlayCountTool\TikTokPlayCountTool.exe"
