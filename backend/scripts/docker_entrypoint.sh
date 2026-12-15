#!/bin/sh
set -e

# Seed the synthetic demo data once (no-op when data already exists).
python seed/seed.py --if-empty

exec uvicorn app.main:app --host 0.0.0.0 --port 8000
