@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 用原始碼執行（需要先安裝 Python 和套件：pip install opencv-python numpy rapidocr_onnxruntime==1.2.3 websocket-client cryptography certifi）
start "" pythonw gui.py
