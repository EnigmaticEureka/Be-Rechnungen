#!/bin/bash
cd "$(dirname "$0")"

PYTHON_BIN="$(command -v python3 || true)"
if [ -z "$PYTHON_BIN" ]; then
  echo "Python 3 wurde nicht gefunden."
  read -r -p "Enter zum Schliessen ..."
  exit 1
fi

"$PYTHON_BIN" release.py --install
status=$?
echo
if [ "$status" -eq 0 ]; then
  echo "Der Build wurde erfolgreich abgeschlossen."
else
  echo "Der Build wurde nicht erfolgreich abgeschlossen."
fi
read -r -p "Enter zum Schliessen ..."
exit "$status"
