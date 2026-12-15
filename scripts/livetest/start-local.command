#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
exec .venv/bin/python -B scripts/livetest/monitor.py --launch-source --no-prompt --wait-gateway
