"""Se connecte avec le formulaire, ouvre deux écrans sur /ws, vérifie qu'une commande de l'un arrive à l'autre,
puis le retour au chapitre sur un texte à marqueurs."""
import asyncio, json, sys, urllib.parse, urllib.request
import websockets

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"


class SansRedirection(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def cookie() -> str:
    donnees = urllib.parse.urlencode({"utilisateur": "essai", "mot_de_passe": "Essai*12345", "suite": "/"}).encode()
    try:
        urllib.request.build_opener(SansRedirection).open(URL + "/connexion", donnees)
    except urllib.error.HTTPError as e:
        assert e.code == 303, e.code
        return e.headers["set-cookie"].split(";")[0]
    raise SystemExit("La connexion n'a pas renvoyé de cookie")


async def recevoir(ws, action):
    while True:
        m = json.loads(await asyncio.wait_for(ws.recv(), 5))
        if m.get("a") == action:
            return m


async def main():
    c = cookie()
    adresse = URL.replace("http", "ws", 1) + "/ws"
    try:
        async with websockets.connect(adresse) as ws:
            await ws.recv()
            raise SystemExit("Websocket accepté sans connexion")
    except (websockets.exceptions.ConnectionClosed, websockets.exceptions.InvalidHandshake):
        pass  # refusé : c'est ce qu'on attend
    entete = {"Cookie": c}
    try:
        a = await websockets.connect(adresse, additional_headers=entete)
        b = await websockets.connect(adresse, additional_headers=entete)
    except TypeError:  # anciennes versions de websockets
        a = await websockets.connect(adresse, extra_headers=entete)
        b = await websockets.connect(adresse, extra_headers=entete)
    await recevoir(a, "etat")
    await recevoir(b, "etat")
    await a.send(json.dumps({"a": "ping", "c": 1}))
    assert (await recevoir(a, "pong"))["c"] == 1
    await a.send(json.dumps({"a": "bonjour", "nom": "Tablette", "role": "lecture", "miroir": True}))
    ecrans = await recevoir(b, "ecrans")
    assert any(e.get("nom") == "Tablette" for e in ecrans.get("ecrans", [])), ecrans
    # retour au chapitre : texte avec deux marqueurs
    texte = "Intro du texte.\n[chapitre: Un]\nPremier chapitre assez long pour avancer.\n[chapitre]\nSecond chapitre, encore du texte ici."
    req = urllib.request.Request(URL + "/api/textes", json.dumps({"titre": "Chapitres", "texte": texte}).encode(),
                                 {"Content-Type": "application/json", "Cookie": c})
    tid = json.loads(urllib.request.urlopen(req).read())["id"]
    m1, m2 = texte.index("[chapitre: Un]"), texte.index("[chapitre]")
    await a.send(json.dumps({"a": "texte", "id": tid}))
    await recevoir(b, "etat")
    await a.send(json.dumps({"a": "aller", "pos": m2 + 30}))
    await recevoir(b, "etat")
    await a.send(json.dumps({"a": "lecture"}))
    await recevoir(b, "etat")
    await a.send(json.dumps({"a": "chapitre", "pause": True}))
    e = (await recevoir(b, "etat"))["etat"]
    assert e["pos"] == m2 and e["lecture"] is False, e
    await a.send(json.dumps({"a": "chapitre"}))            # second appui juste après : chapitre d'avant
    e = (await recevoir(b, "etat"))["etat"]
    assert e["pos"] == m1, e
    await a.send(json.dumps({"a": "chapitre"}))            # avant le premier marqueur : début du texte
    assert (await recevoir(b, "etat"))["etat"]["pos"] == 0
    await a.send(json.dumps({"a": "vitesse", "v": 23.5}))  # vitesse tapée : 235 mots/min
    assert (await recevoir(b, "etat"))["etat"]["vitesse"] == 23.5
    await a.close(); await b.close()
    print("Websocket : OK")


asyncio.run(main())
