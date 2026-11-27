@echo off
cd /d "%~dp0"
python -m PyInstaller --onefile --windowed --name "AudioConverter" --icon "assets\icon.ico" --add-data "assets\icon.ico;assets" --clean converter.py
