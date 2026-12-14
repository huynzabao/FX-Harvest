#!/bin/zsh
# Khởi động FX Harvest (bấm đúp hoặc chạy: ./fx_app/run.command)
cd "$(dirname "$0")"
python3 -c "import requests, openpyxl" 2>/dev/null || python3 -m pip install --user requests openpyxl
python3 server.py "$@"
