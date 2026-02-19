#!/bin/bash
set -e

cd "$(dirname "$0")"

echo "Building frontend..."
cd frontend
npm run build
cd ..

echo "Starting Cat Cam server..."
cd backend
uvicorn main:app --host 0.0.0.0 --port 8000
