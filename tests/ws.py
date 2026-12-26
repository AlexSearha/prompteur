"""Se connecte avec le formulaire, ouvre deux écrans sur /ws et vérifie qu'une commande de l'un arrive à l'autre."""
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
    await a.close(); await b.close()
    print("Websocket : OK")


asyncio.run(main())
