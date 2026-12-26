#!/bin/bash
# Double-click on a Mac (or run: bash start.command). The key is not saved anywhere.
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null; then
  echo "Python 3 is not installed. Install it from https://www.python.org/downloads/ and try again."
  read -r -p "Press Enter to close."
  exit 1
fi
if [ -z "$SARVAM_API_KEY" ] && ! grep -q '^SARVAM_API_KEY=.' .env 2>/dev/null; then
  read -r -s -p "Paste your Sarvam key and press Enter (or just Enter for demo mode): " SARVAM_API_KEY
  echo
  export SARVAM_API_KEY
fi
python3 run_local.py --open
