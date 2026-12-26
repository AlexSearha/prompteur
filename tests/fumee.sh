#!/usr/bin/env bash
# Lance l'image puis tests/verifier.sh contre elle : s'arrête à la première erreur.
set -euo pipefail
IMAGE="${1:-prompteur:test}"
NOM=prompteur-fumee
docker rm -f $NOM >/dev/null 2>&1 || true
docker run -d --name $NOM -p 18097:8000 -e PROMPTEUR_UTILISATEUR=essai -e PROMPTEUR_MOT_DE_PASSE='Essai*12345' \
  -e PROMPTEUR_DONNEES=/tmp/donnees "$IMAGE" >/dev/null
trap 'docker logs $NOM | tail -40; docker rm -f $NOM >/dev/null' EXIT
for i in $(seq 1 30); do curl -sf -o /dev/null localhost:18097/sante && break; sleep 1; done
bash "$(dirname "$0")/verifier.sh" http://localhost:18097
# la synchronisation passe par le websocket : on le teste depuis l'intérieur du conteneur
docker cp "$(dirname "$0")/ws.py" $NOM:/tmp/ws.py
docker exec $NOM python /tmp/ws.py http://127.0.0.1:8000
echo "Tests de fumée : OK"
