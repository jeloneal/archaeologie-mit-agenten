#!/bin/bash
# lauf_danach.sh <Argumente für „archaeologie lauf“> – wartet, bis der Dienst archaeologie-lauf fertig ist, und startet
# dann den nächsten Lauf unter demselben Dienstnamen. Endete der Vorgänger nicht normal (angehalten, Absturz), wird
# nichts gestartet. Aufruf selbst als Dienst:
#   systemd-run --user --unit=archaeologie-danach -E PATH="$PATH" <repo>/werkzeuge/lauf_danach.sh …
set -u
REPO=$(cd "$(dirname "$0")/.." && pwd)
UNIT=${ARCHAEOLOGIE_UNIT:-archaeologie-lauf}
while systemctl --user is-active -q "$UNIT"; do sleep 15; done
if systemctl --user is-failed -q "$UNIT"; then echo "Vorgänger nicht normal beendet, kein neuer Lauf"; exit 1; fi
exec systemd-run --user --unit="$UNIT" --description="Rekonstruktionslauf ($*)" --working-directory="$REPO" \
  -E PATH="$PATH" -E PYTHONUNBUFFERED=1 "$(command -v uv)" run archaeologie lauf "$@"
