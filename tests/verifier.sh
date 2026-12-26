#!/usr/bin/env bash
# Vérifie un prompteur qui tourne (identifiants essai / Essai*12345) : connexion, textes, pages.
set -euo pipefail
URL="${1:-http://localhost:18097}"
A=(-sf -u 'essai:Essai*12345')
curl -sf "$URL/sante" | grep -q '"ok"'
curl -sf "$URL/connexion" -o /dev/null
# sans identifiants : l'API refuse, les pages renvoient vers la connexion
[ "$(curl -s -o /dev/null -w '%{http_code}' "$URL/api/textes")" = 401 ] || { echo "API sans connexion : 401 attendu"; exit 1; }
[ "$(curl -s -o /dev/null -w '%{http_code}' "$URL/lecture")" = 303 ] || { echo "Page sans connexion : 303 attendu"; exit 1; }
# mauvais mot de passe refusé
curl -s -o /dev/null -D - -X POST -d 'utilisateur=essai&mot_de_passe=faux' "$URL/connexion" | grep -qi 'location: /connexion?erreur=1' \
  || { echo "Mauvais mot de passe accepté"; exit 1; }
# textes : créer, lire, modifier, lister, supprimer
ID=$(curl "${A[@]}" -X POST -H 'Content-Type: application/json' -d '{"titre":"Essai","texte":"Bonjour à tous, ceci est un essai."}' \
  "$URL/api/textes" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl "${A[@]}" "$URL/api/textes/$ID" | grep -q 'Bonjour'
curl "${A[@]}" -X PUT -H 'Content-Type: application/json' -d '{"titre":"Essai 2","texte":"Texte modifié."}' "$URL/api/textes/$ID" | grep -q 'Essai 2'
curl "${A[@]}" "$URL/api/textes" | python3 -c 'import json,sys; assert len(json.load(sys.stdin)) == 1'
# contexte gardé avec le texte, et conservé quand une modification ne l'envoie pas
curl "${A[@]}" -X PUT -H 'Content-Type: application/json' -d '{"titre":"Essai 2","texte":"Texte.","contexte":"Vidéo de 2 minutes"}' "$URL/api/textes/$ID" -o /dev/null
curl "${A[@]}" -X PUT -H 'Content-Type: application/json' -d '{"titre":"Essai 3","texte":"Texte."}' "$URL/api/textes/$ID" -o /dev/null
curl "${A[@]}" "$URL/api/textes/$ID" | python3 -c 'import json,sys; t=json.load(sys.stdin); assert t["contexte"] == "Vidéo de 2 minutes" and t["titre"] == "Essai 3", t'
# sans clé Gemini : l'IA se dit indisponible et répond par une explication (422), pas par une panne
if [ -z "${AVEC_IA:-}" ]; then
  curl "${A[@]}" "$URL/api/ia" | python3 -c 'import json,sys; assert json.load(sys.stdin)["disponible"] is False'
  CODE=$(curl -s -o /dev/null -w '%{http_code}' -u 'essai:Essai*12345' -X POST -H 'Content-Type: application/json' -d '{"contexte":"x"}' "$URL/api/ia/proposer")
  [ "$CODE" = 422 ] || { echo "IA sans clé : 422 attendu, reçu $CODE"; exit 1; }
fi
curl "${A[@]}" -X DELETE "$URL/api/textes/$ID" -o /dev/null
curl "${A[@]}" "$URL/api/textes" | python3 -c 'import json,sys; assert json.load(sys.stdin) == []'
for p in / /lecture /manifest.webmanifest /static/session.js /static/style.css /static/favicon.svg; do curl "${A[@]}" -o /dev/null "$URL$p"; done
echo "Vérifications HTTP : OK"
