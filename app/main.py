"""Prompteur : une session partagée entre plusieurs écrans (tablette en miroir, écran du PC…), pilotée au pédalier.

Le serveur garde l'état de lecture (texte, position, vitesse, lecture ou pause, rembobinage) et le diffuse à tous les
écrans connectés. Chaque écran calcule lui-même son défilement à partir de cet état et d'une horloge commune : tous
restent alignés sur le même mot, quelle que soit leur taille.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

DONNEES = Path(os.environ.get("PROMPTEUR_DONNEES", "/data"))
TEXTES = DONNEES / "textes"
TEXTES.mkdir(parents=True, exist_ok=True)
STATIQUE = Path(__file__).parent / "static"
UTILISATEUR = os.environ.get("PROMPTEUR_UTILISATEUR", "")
MOT_DE_PASSE = os.environ.get("PROMPTEUR_MOT_DE_PASSE", "")
COOKIE, DUREE_SESSION = "prompteur_session", 30 * 86400
# IA (facultatif) : propositions de texte par Gemini
GEMINI_CLE = os.environ.get("PROMPTEUR_GEMINI_CLE", "")
GEMINI_MODELE = os.environ.get("PROMPTEUR_GEMINI_MODELE", "") or "gemini-flash-latest"
GEMINI_URL = os.environ.get("PROMPTEUR_GEMINI_URL", "") or "https://generativelanguage.googleapis.com/v1beta"

app = FastAPI(title="Prompteur", docs_url=None, redoc_url=None, openapi_url=None)


# ---------------------------------------------------------------- connexion (même principe que Seasons Clips)
def _secret() -> bytes:
    f = DONNEES / ".secret"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    return f.read_text().strip().encode()


SECRET = _secret()
EMPREINTE_MDP = hashlib.sha256(f"{UTILISATEUR}:{MOT_DE_PASSE}".encode()).hexdigest()[:16]
ECHECS: dict[str, list[float]] = {}


def _jeton(expire: int) -> str:
    sig = hmac.new(SECRET, f"{expire}:{EMPREINTE_MDP}".encode(), hashlib.sha256).hexdigest()
    return f"{expire}.{sig}"


def _jeton_valide(j: str | None) -> bool:
    try:
        expire, sig = str(j).split(".", 1)
        return int(expire) > time.time() and hmac.compare_digest(sig, _jeton(int(expire)).split(".", 1)[1])
    except Exception:
        return False


def _identifiants_ok(u: str, p: str) -> bool:
    return bool(UTILISATEUR and MOT_DE_PASSE) and secrets.compare_digest(u.encode(), UTILISATEUR.encode()) \
        and secrets.compare_digest(p.encode(), MOT_DE_PASSE.encode())


def _basic_ok(entete: str) -> bool:
    if not entete.lower().startswith("basic "):
        return False
    try:
        u, _, p = base64.b64decode(entete[6:]).decode().partition(":")
        return _identifiants_ok(u, p)
    except Exception:
        return False


PUBLIC = {"/connexion", "/sante", "/static/style.css", "/static/favicon.svg", "/manifest.webmanifest"}


@app.middleware("http")
async def authentification(request: Request, call_next):
    chemin = request.url.path
    if chemin in PUBLIC:
        return await call_next(request)
    if not UTILISATEUR or not MOT_DE_PASSE:
        return Response("PROMPTEUR_UTILISATEUR et PROMPTEUR_MOT_DE_PASSE doivent être définis dans le .env.", 500)
    if not (_jeton_valide(request.cookies.get(COOKIE)) or _basic_ok(request.headers.get("authorization", ""))):
        if chemin.startswith("/api/"):
            return JSONResponse({"erreur": "Connexion requise"}, 401)
        return RedirectResponse("/connexion?suite=" + urllib.parse.quote(chemin), 303)
    if request.method not in ("GET", "HEAD"):
        origine = request.headers.get("origin")
        if origine and urllib.parse.urlparse(origine).netloc != request.headers.get("host"):
            return JSONResponse({"erreur": "Origine refusée"}, 403)
    return await call_next(request)


@app.get("/connexion", response_class=HTMLResponse)
def page_connexion():
    return HTMLResponse((STATIQUE / "connexion.html").read_text("utf-8"))


@app.post("/connexion")
async def se_connecter(request: Request):
    ip = request.client.host if request.client else "?"
    recents = [t for t in ECHECS.get(ip, []) if t > time.time() - 600]
    champs = urllib.parse.parse_qs((await request.body()).decode("utf-8", "replace"))
    suite = champs.get("suite", ["/"])[0]
    if not suite.startswith("/") or suite.startswith("//"):
        suite = "/"
    if len(recents) >= 6:
        return RedirectResponse("/connexion?erreur=attente&suite=" + urllib.parse.quote(suite), 303)
    if not _identifiants_ok(champs.get("utilisateur", [""])[0], champs.get("mot_de_passe", [""])[0]):
        ECHECS[ip] = recents + [time.time()]
        return RedirectResponse("/connexion?erreur=1&suite=" + urllib.parse.quote(suite), 303)
    ECHECS.pop(ip, None)
    rep = RedirectResponse(suite, 303)
    rep.set_cookie(COOKIE, _jeton(int(time.time()) + DUREE_SESSION), max_age=DUREE_SESSION if "rester" in champs else None,
                   httponly=True, samesite="lax", secure=request.url.scheme == "https", path="/")
    return rep


@app.post("/deconnexion")
def se_deconnecter():
    rep = RedirectResponse("/connexion", 303)
    rep.delete_cookie(COOKIE, path="/")
    return rep


@app.get("/sante")
def sante():
    return {"ok": True}


# ---------------------------------------------------------------- textes
ID = re.compile(r"[0-9a-f]{12}")


def _fichier(tid: str) -> Path:
    if not ID.fullmatch(tid):
        raise HTTPException(404, "Texte introuvable")
    return TEXTES / f"{tid}.json"


def lire_texte(tid: str) -> dict:
    f = _fichier(tid)
    if not f.exists():
        raise HTTPException(404, "Texte introuvable")
    return json.loads(f.read_text("utf-8"))


def ecrire_texte(t: dict) -> None:
    f = _fichier(t["id"])
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(t, ensure_ascii=False), "utf-8")
    tmp.replace(f)


def _propre(v: dict) -> tuple[str, str, str]:
    titre = str(v.get("titre") or "").strip()[:120] or "Sans titre"
    texte = str(v.get("texte") or "").replace("\r\n", "\n")[:200_000]
    contexte = str(v.get("contexte") or "").replace("\r\n", "\n")[:8000]
    return titre, texte, contexte


@app.get("/api/textes")
def liste_textes():
    res = []
    for f in TEXTES.glob("*.json"):
        try:
            t = json.loads(f.read_text("utf-8"))
            res.append({"id": t["id"], "titre": t["titre"], "modifie": t["modifie"], "longueur": len(t["texte"]),
                        "mots": len(t["texte"].split()), "debut": t["texte"][:140]})
        except Exception:
            continue
    return sorted(res, key=lambda x: -x["modifie"])


@app.post("/api/textes")
async def creer_texte(request: Request):
    titre, texte, contexte = _propre(await request.json())
    t = {"id": secrets.token_hex(6), "titre": titre, "texte": texte, "contexte": contexte, "modifie": time.time()}
    ecrire_texte(t)
    return t


@app.get("/api/textes/{tid}")
def un_texte(tid: str):
    t = lire_texte(tid)
    t.setdefault("contexte", "")
    return t


@app.put("/api/textes/{tid}")
async def modifier_texte(tid: str, request: Request):
    t = lire_texte(tid)
    v = await request.json()
    t["titre"], t["texte"], contexte = _propre(v)
    if "contexte" in v:
        t["contexte"] = contexte
    t["modifie"] = time.time()
    ecrire_texte(t)
    if SESSION.etat["texte"] == tid:
        await SESSION.texte_modifie(t)
    return t


@app.delete("/api/textes/{tid}")
async def supprimer_texte(tid: str):
    _fichier(tid).unlink(missing_ok=True)
    if SESSION.etat["texte"] == tid:
        await SESSION.choisir(None)
    return {"ok": True}


# ---------------------------------------------------------------- IA : propositions de texte
CONSIGNES = """Tu écris des textes destinés à être lus à voix haute face caméra, sur un prompteur.
Écris en français, sauf si le contexte demande une autre langue.
Style parlé et naturel : phrases courtes, rythme qui se dit bien, une idée par phrase, vocabulaire simple et précis.
Le texte doit sonner comme une vraie personne qui parle, pas comme un texte généré : pas de formules creuses
(« plongeons dans », « dans un monde où », « il est important de noter », « en somme », « n'hésitez pas »),
pas d'emojis, pas de listes à puces, pas de Markdown.
Seules ces marques sont permises, et seulement quand elles servent :
- une ligne « [chapitre: Nom] » pour ouvrir un chapitre ;
- « # Titre » en début de ligne pour un intertitre ;
- *mots* pour un mot sur lequel insister (avec parcimonie) ;
- [PAUSE] là où l'orateur doit marquer un vrai temps d'arrêt.
N'invente pas de faits précis (chiffres, dates, noms) que le contexte ne donne pas."""


def _gemini(invite: str, schema: dict) -> dict:
    corps = {
        "systemInstruction": {"parts": [{"text": CONSIGNES}]},
        "contents": [{"role": "user", "parts": [{"text": invite}]}],
        "generationConfig": {"temperature": 0.8, "responseMimeType": "application/json", "responseSchema": schema},
    }
    req = urllib.request.Request(f"{GEMINI_URL}/models/{GEMINI_MODELE}:generateContent", json.dumps(corps).encode(),
                                 {"Content-Type": "application/json", "x-goog-api-key": GEMINI_CLE})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            rep = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("error", {}).get("message", "")
        except Exception:
            detail = ""
        raise HTTPException(502, f"Gemini a refusé la demande ({e.code}) {detail}".strip())
    except (urllib.error.URLError, TimeoutError) as e:
        raise HTTPException(502, f"Gemini ne répond pas : {e}")
    try:
        texte = "".join(p.get("text", "") for p in rep["candidates"][0]["content"]["parts"])
        return json.loads(texte)
    except Exception:
        raise HTTPException(502, "Réponse de Gemini illisible, réessaie.")


@app.get("/api/ia")
def etat_ia():
    return {"disponible": bool(GEMINI_CLE), "modele": GEMINI_MODELE}


@app.post("/api/ia/proposer")
async def proposer(request: Request):
    if not GEMINI_CLE:
        raise HTTPException(422, "Ajoute PROMPTEUR_GEMINI_CLE dans le .env de la stack pour utiliser l'IA.")
    v = await request.json()
    titre, texte, contexte = _propre(v)
    consigne = str(v.get("consigne") or "").strip()[:2000]
    if not contexte.strip() and not consigne:
        raise HTTPException(422, "Décris d'abord le contexte du texte.")
    entete = f"Titre : {titre}\n\nContexte (ce que la personne veut dire, à qui, sur quel ton) :\n{contexte or '(non précisé)'}\n"
    if consigne:
        entete += f"\nConsigne pour cette demande :\n{consigne}\n"
    if v.get("mode") == "chapitres":
        liste = chapitres(texte)
        voulus = sorted({int(i) for i in v.get("chapitres") or [] if str(i).lstrip("-").isdigit() and 0 <= int(i) < len(liste)})
        if not voulus:
            raise HTTPException(422, "Coche au moins un chapitre à retravailler.")
        blocs = "\n\n".join(f"<<chapitre {i} : {liste[i]['nom']}>>\n{texte[liste[i]['corps']:liste[i]['fin']].strip()}" for i in voulus)
        invite = (entete + f"\nTexte complet actuel, pour la cohérence :\n<<<\n{texte}\n>>>\n\n"
                  f"Réécris seulement ces chapitres, en gardant leur rôle dans l'ensemble et la continuité avec ceux qui "
                  f"les entourent :\n\n{blocs}\n\n"
                  "Pour chacun, renvoie son numéro et son nouveau contenu, sans la ligne [chapitre: …] qui l'ouvre.")
        schema = {"type": "OBJECT", "properties": {"chapitres": {"type": "ARRAY", "items": {
            "type": "OBJECT", "properties": {"index": {"type": "INTEGER"}, "contenu": {"type": "STRING"}},
            "required": ["index", "contenu"]}}}, "required": ["chapitres"]}
        rep = await asyncio.to_thread(_gemini, invite, schema)
        sortie = []
        for c in rep.get("chapitres") or []:
            try:
                i = int(c["index"])
            except Exception:
                continue
            if i in voulus and str(c.get("contenu", "")).strip():
                sortie.append({"index": i, "nom": liste[i]["nom"], "avant": texte[liste[i]["corps"]:liste[i]["fin"]].strip(),
                               "contenu": CHAPITRE.sub("", str(c["contenu"])).strip()})
        if not sortie:
            raise HTTPException(502, "Gemini n'a renvoyé aucun chapitre, réessaie.")
        return {"mode": "chapitres", "chapitres": sortie}
    invite = entete
    if texte.strip():
        invite += f"\nBrouillon actuel (à reprendre librement) :\n<<<\n{texte}\n>>>\n"
    invite += ("\nÉcris le texte complet. Découpe-le en chapitres, chacun ouvert par une ligne « [chapitre: Nom] » "
               "(un nom court), pour que la personne puisse revenir au début d'un chapitre pendant la lecture.")
    schema = {"type": "OBJECT", "properties": {"texte": {"type": "STRING"}}, "required": ["texte"]}
    rep = await asyncio.to_thread(_gemini, invite, schema)
    nouveau = str(rep.get("texte") or "").replace("\r\n", "\n").strip()
    if not nouveau:
        raise HTTPException(502, "Gemini a renvoyé un texte vide, réessaie.")
    return {"mode": "tout", "texte": nouveau}


# ---------------------------------------------------------------- session partagée
ARRET = re.compile(r"\[pause\]", re.I)
# [chapitre] ou [chapitre: Nom] : repère où revenir avec le bouton « Retour au chapitre »
CHAPITRE = re.compile(r"\[chapitre(?:\s*[:\-]\s*([^\]\n]*))?\]", re.I)


def chapitres(texte: str) -> list[dict]:
    """Découpe le texte aux marqueurs [chapitre] : avant le premier marqueur, le « Début » (s'il contient du texte)."""
    res, marques = [], list(CHAPITRE.finditer(texte))
    if not marques or texte[:marques[0].start()].strip():
        res.append({"nom": "Début", "debut": 0, "corps": 0, "fin": marques[0].start() if marques else len(texte)})
    for i, m in enumerate(marques):
        fin = marques[i + 1].start() if i + 1 < len(marques) else len(texte)
        res.append({"nom": (m.group(1) or "").strip() or f"Chapitre {i + 1}", "debut": m.start(), "corps": m.end(), "fin": fin})
    return res


def maintenant() -> float:
    return time.time() * 1000


class Session:
    """L'état de lecture commun à tous les écrans. Les positions sont des index de caractères dans le texte."""

    def __init__(self):
        self.clients: dict[WebSocket, dict] = {}
        self.etat = {"texte": None, "titre": "", "version": 0, "longueur": 0, "pos": 0.0, "vitesse": 14.0,
                     "lecture": False, "rembobinage": 0.0, "t": maintenant()}
        self.arrets: list[int] = []
        self.marques: list[int] = []
        self.minuteur: asyncio.Task | None = None
        self.verrou = asyncio.Lock()
        f = DONNEES / "session.json"
        if f.exists():
            try:
                sauve = json.loads(f.read_text())
                if sauve.get("texte") and (TEXTES / f"{sauve['texte']}.json").exists():
                    t = lire_texte(sauve["texte"])
                    self._charger(t)
                    self.etat["pos"] = min(float(sauve.get("pos", 0)), self.etat["longueur"])
                self.etat["vitesse"] = float(sauve.get("vitesse", 14.0))
            except Exception:
                pass

    def _charger(self, t: dict | None):
        self.etat.update(texte=t["id"] if t else None, titre=t["titre"] if t else "", longueur=len(t["texte"]) if t else 0,
                         version=self.etat["version"] + 1)
        self.arrets = [m.start() for m in ARRET.finditer(t["texte"])] if t else []
        self.marques = [m.start() for m in CHAPITRE.finditer(t["texte"])] if t else []

    def vitesse_effective(self) -> float:
        if self.etat["rembobinage"]:
            return -self.etat["vitesse"] * self.etat["rembobinage"]
        return self.etat["vitesse"] if self.etat["lecture"] else 0.0

    def position(self) -> float:
        p = self.etat["pos"] + self.vitesse_effective() * (maintenant() - self.etat["t"]) / 1000
        return max(0.0, min(float(self.etat["longueur"]), p))

    def _figer(self):
        """Fixe la position actuelle comme nouveau point de départ (avant tout changement)."""
        self.etat["pos"], self.etat["t"] = self.position(), maintenant()

    def _sauver(self):
        try:
            (DONNEES / "session.json").write_text(json.dumps({k: self.etat[k] for k in ("texte", "pos", "vitesse")}))
        except OSError:
            pass

    async def diffuser(self, extra: dict | None = None):
        msg = json.dumps({"a": "etat", "etat": self.etat, "serveur": maintenant(), **(extra or {})})
        morts = []
        for ws in list(self.clients):
            try:
                await ws.send_text(msg)
            except Exception:
                morts.append(ws)
        for ws in morts:
            self.clients.pop(ws, None)
        self._planifier()

    async def diffuser_ecrans(self):
        liste = [c for c in self.clients.values() if c.get("nom")]
        msg = json.dumps({"a": "ecrans", "ecrans": liste})
        for ws in list(self.clients):
            try:
                await ws.send_text(msg)
            except Exception:
                pass

    def _planifier(self):
        """Pendant la lecture, s'arrête tout seul au prochain [PAUSE]."""
        if self.minuteur:
            self.minuteur.cancel()
            self.minuteur = None
        if not self.etat["lecture"] or self.etat["rembobinage"] or self.etat["vitesse"] <= 0:
            return
        pos = self.position()
        suivant = next((a for a in self.arrets if a > pos + 0.5), None)
        if suivant is None:
            return
        attente = (suivant - pos) / self.etat["vitesse"]
        version = self.etat["t"]

        async def arreter():
            await asyncio.sleep(attente)
            if self.etat["t"] != version or not self.etat["lecture"]:
                return
            self.etat.update(pos=float(suivant), t=maintenant(), lecture=False)
            await self.diffuser({"info": "Pause marquée dans le texte"})

        self.minuteur = asyncio.create_task(arreter())

    async def choisir(self, tid: str | None):
        t = lire_texte(tid) if tid else None
        self._charger(t)
        self.etat.update(pos=0.0, lecture=False, rembobinage=0.0, t=maintenant())
        self._sauver()
        await self.diffuser()

    async def texte_modifie(self, t: dict):
        self._figer()
        self._charger(t)
        self.etat["pos"] = min(self.etat["pos"], float(self.etat["longueur"]))
        await self.diffuser()

    async def commande(self, c: dict):
        a = c.get("a")
        async with self.verrou:
            self._figer()
            e = self.etat
            if a == "lecture":
                if e["pos"] >= e["longueur"] - 1:
                    e["pos"] = 0.0
                e["lecture"] = True
            elif a == "pause":
                e["lecture"] = False
            elif a == "bascule":
                if not e["lecture"] and e["pos"] >= e["longueur"] - 1:
                    e["pos"] = 0.0
                e["lecture"] = not e["lecture"]
            elif a == "aller":
                e["pos"] = max(0.0, min(float(e["longueur"]), float(c.get("pos", 0))))
            elif a == "vitesse":
                e["vitesse"] = max(2.0, min(60.0, float(c.get("v", e["vitesse"]))))
            elif a == "rembobiner":
                e["rembobinage"] = max(1.0, min(20.0, float(c.get("facteur", 4)))) if c.get("actif") else 0.0
            elif a == "reculer":
                e["pos"] = max(0.0, e["pos"] - e["vitesse"] * max(0.0, min(60.0, float(c.get("secondes", 5)))))
            elif a == "debut":
                e["pos"], e["lecture"] = 0.0, False
            elif a == "chapitre":
                # retour au début du chapitre en cours ; si on vient d'y passer (moins de 2 s), au chapitre d'avant
                pos, seuil = e["pos"], max(8.0, e["vitesse"] * 2)
                avant = [m for m in self.marques if m <= pos + 0.5]
                cible = avant[-1] if avant else 0
                if pos - cible < seuil:
                    cible = avant[-2] if len(avant) >= 2 else 0
                e["pos"], e["rembobinage"] = float(cible), 0.0
                if c.get("pause", True):
                    e["lecture"] = False
            elif a == "texte":
                await self.choisir(c.get("id"))
                return
            else:
                return
            e["t"] = maintenant()
            self._sauver()
            await self.diffuser()


SESSION = Session()


@app.websocket("/ws")
async def flux(ws: WebSocket):
    if not _jeton_valide(ws.cookies.get(COOKIE)):
        await ws.close(code=4401)
        return
    await ws.accept()
    SESSION.clients[ws] = {"id": secrets.token_hex(3)}
    await ws.send_text(json.dumps({"a": "etat", "etat": SESSION.etat, "serveur": maintenant()}))
    try:
        while True:
            c = json.loads(await ws.receive_text())
            if c.get("a") == "ping":            # horloge commune : l'écran mesure son décalage avec le serveur
                await ws.send_text(json.dumps({"a": "pong", "c": c.get("c"), "s": maintenant()}))
            elif c.get("a") == "bonjour":       # nom de l'écran (« Tablette miroir », « PC »…)
                SESSION.clients[ws].update(nom=str(c.get("nom", ""))[:40], role=str(c.get("role", ""))[:20], miroir=bool(c.get("miroir")))
                await SESSION.diffuser_ecrans()
            else:
                if c.get("a") == "rembobiner":
                    SESSION.clients[ws]["rembobine"] = bool(c.get("actif"))
                await SESSION.commande(c)
    except (WebSocketDisconnect, json.JSONDecodeError, RuntimeError):
        pass
    finally:
        info = SESSION.clients.pop(ws, None)
        # un écran qui rembobinait et se déconnecte ne laisse pas la session rembobiner indéfiniment
        if info and info.get("rembobine") and SESSION.etat["rembobinage"]:
            await SESSION.commande({"a": "rembobiner", "actif": False})
        await SESSION.diffuser_ecrans()


# ---------------------------------------------------------------- pages
@app.get("/")
def accueil():
    return FileResponse(STATIQUE / "index.html")


@app.get("/lecture")
def lecture():
    return FileResponse(STATIQUE / "lecture.html")


@app.get("/manifest.webmanifest")
def manifeste():
    return JSONResponse({"name": "Prompteur", "short_name": "Prompteur", "start_url": "/lecture", "display": "fullscreen",
                         "orientation": "any", "background_color": "#000000", "theme_color": "#000000",
                         "icons": [{"src": "/static/favicon.svg", "sizes": "any", "type": "image/svg+xml"}]},
                        media_type="application/manifest+json")


@app.get("/static/{nom}")
def statique(nom: str):
    f = STATIQUE / nom
    if "/" in nom or not f.exists():
        raise HTTPException(404)
    return FileResponse(f, headers={"Cache-Control": "no-cache"})
