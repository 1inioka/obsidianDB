#!/bin/sh
set -e
python sync.py
exec uvicorn api:app --host 0.0.0.0 --port 8000
