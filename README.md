# Prompteur

Une session partagée entre plusieurs écrans : la tablette du prompteur (en miroir) et l'écran du PC (à l'endroit) défilent ensemble, au mot près. Le pédalier marche sur n'importe quel écran : appuyer sur le PC fait défiler la tablette, et inversement.

Serveur FastAPI (Python 3.12), pages sans étape de construction (`app/static`), synchronisation par websocket.

## Comment une version arrive sur le NAS

1. Envoi sur `main` : GitHub construit l'image, lance `tests/fumee.sh` dedans et publie `ghcr.io/<compte>/prompteur:main` (pour essayer).
2. Une étiquette `v1.0.0` publie `ghcr.io/<compte>/prompteur:1.0.0` et `:latest`.
3. Dans Dockge, stack `prompteur`, panneau `.env` : `PROMPTEUR_IMAGE_VERSION=1.0.0`, puis **Update**. Pour revenir en arrière, remets l'ancien numéro, puis **Update**.

Pour publier une nouvelle version, depuis le dossier du dépôt :

```
git am "Prompteur 1.1.0.patch"
git tag v1.1.0
git push
git push origin v1.1.0
```

(`git push --follow-tags` n'envoie pas une étiquette créée par `git tag v…` : il faut `git push origin v…`.)

## Première mise en ligne

### 1. Le dépôt GitHub

Crée sur github.com un dépôt **vide** nommé `prompteur` (sans README, ni .gitignore, ni licence), puis :

```
cd prompteur
git remote add origin https://github.com/<compte>/prompteur.git
git push -u origin main
git tag v1.0.0
git push origin v1.0.0
```

Dans l'onglet **Actions**, attends que l'étape « Image Docker » soit verte (2 minutes environ).

Si le NAS n'arrive pas à télécharger l'image (`denied` ou `unauthorized`), fais comme pour Atelier : sur GitHub, **ton profil → Packages → prompteur → Package settings → Change visibility → Public**. L'image ne contient aucun secret : les identifiants restent dans le `.env`.

### 2. La stack Dockge

**Tu as déjà la stack `prompteur`** (l'ancienne version avec tout le code dans le compose) :

1. Ouvre la stack, **Edit**, puis remplace tout le compose par `deploiement/compose.yaml`.
2. Dans le panneau **.env**, garde tes deux lignes `PROMPTEUR_UTILISATEUR` et `PROMPTEUR_MOT_DE_PASSE`, et ajoute :
   ```
   GITHUB_COMPTE=ton-compte-github-en-minuscules
   PROMPTEUR_IMAGE_VERSION=1.0.0
   ```
3. **Deploy**. Le port (8097), le dossier `/mnt/vol1/prompteur` et tes textes ne changent pas, et les écrans restent connectés : le secret des sessions est gardé dans ce dossier.
4. Facultatif : supprime l'ancienne image `prompteur:local`, qui ne sert plus (`docker image rm prompteur:local`).

**Nouvelle installation** : Dockge → **+ Compose**, nom `prompteur`, colle `deploiement/compose.yaml`, remplis le `.env` d'après `deploiement/env.exemple` (mot de passe dans Passbolt), puis **Deploy**. Le dossier de données est créé tout seul.

### 3. Le sous-domaine dans Nginx Proxy Manager

1. **Proxy Hosts** → **Add Proxy Host** : `prompteur.alexsearhahub.fr` → `http://192.168.1.29:8097`.
2. Coche **Websockets Support**. C'est indispensable : c'est par là que les écrans restent synchronisés.
3. Onglet **SSL** : certificat Let's Encrypt, **Force SSL**. Le HTTPS est aussi nécessaire pour que la tablette garde l'écran allumé.

## Sur chaque écran

- Ouvre `https://prompteur.alexsearhahub.fr/lecture` et connecte-toi une fois (« Rester connecté 30 jours »).
- **Roue dentée** (réglages de cet écran) :
  - **Nom** (Tablette, PC…), visible dans la bibliothèque ;
  - **Miroir horizontal** sur la tablette posée sous la vitre ; laisse-le décoché sur le PC ;
  - taille du texte, largeur de colonne, interligne, hauteur du repère de lecture, police ;
  - ces réglages restent propres à chaque appareil.
- **Tablette Android (Chrome)** : menu ⋮ → **Ajouter à l'écran d'accueil**. Le prompteur s'ouvre alors en plein écran, comme une appli.

## Le pédalier

1. Connecte-le en Bluetooth à l'appareil de ton choix (PC ou tablette). Les deux marchent, et les autres écrans suivent.
2. Sur cet appareil : roue dentée → **Pédalier et clavier** → **Associer** à côté de « Lecture / pause », puis appuie sur le bouton de gauche (par exemple).
3. **Associer** à côté de « Rembobiner », puis appuie sur l'autre bouton et **garde-le enfoncé 2 secondes**. Le prompteur détecte comment ta pédale se comporte :
   - si elle tient la touche enfoncée : le texte remonte **tant que tu appuies**, à la vitesse réglée (× 4 par défaut) ;
   - si elle n'envoie que des appuis courts (fréquent sur les tourne-pages) : **chaque appui recule de 5 s**. Tu peux choisir à la place « un appui démarre, un autre arrête ».
4. La vitesse du rembobinage et le recul par appui se règlent juste en dessous.

Beaucoup de tourne-pages ont plusieurs modes (flèches, Page précédente / suivante…), qu'on change en maintenant un bouton ou un interrupteur. Si rien ne se passe à l'association, change de mode : le prompteur accepte n'importe quelle touche.

Au clavier du PC : **Espace** pour lecture / pause, **flèche gauche** pour rembobiner, **flèches haut / bas** pour la vitesse. La molette déplace le texte à la main.

## Les textes

La page d'accueil (`/`) sert de **bibliothèque** et de **télécommande** :
- crée, modifie ou cherche un texte (enregistrement automatique) ;
- **Mettre ce texte sur les écrans** l'envoie à tous les écrans ouverts ;
- la colonne de droite affiche la télécommande et la liste des écrans connectés. Depuis ton téléphone, ça fait une télécommande de secours.

Dans le texte :
- `# Titre` en début de ligne : une section, affichée en petit ;
- `*mots*` : mis en valeur en doré ;
- `[chapitre: Nom]` (ou simplement `[chapitre]`) : un repère de chapitre, affiché en petit sur les écrans. Le bouton **Retour au chapitre** (barre de l’affichage, télécommande, touche `R` ou une pédale associée) ramène au dernier repère passé ; un second appui dans les 2 secondes remonte au chapitre d’avant. Par défaut la lecture se met en pause (réglable par écran) ;
- `[PAUSE]` : la lecture **s'arrête toute seule** à cet endroit ; le pédalier relance.

La vitesse se règle avec − et +, ou en tapant directement le nombre de mots par minute (de 20 à 600) puis Entrée, sur l'affichage comme sur la télécommande.

## L'IA (facultatif)

Au-dessus de chaque texte, le bloc **Contexte et proposition par l'IA** :
- **Contexte du texte** : de quoi tu parles, pour qui, sur quel ton, la durée visée. Il est gardé avec le texte.
- **Proposer tout le texte** : l'IA écrit le texte complet, déjà découpé en `[chapitre: …]`. Tu le relis, puis *Remplacer mon texte*, *Ajouter à la fin* ou *Ignorer*.
- **Retravailler des chapitres** : coche un ou plusieurs chapitres ; l'IA ne réécrit que ceux-là, en tenant compte du reste. Chaque proposition s'applique ou s'ignore séparément.
- Une **consigne** facultative précise la demande (« plus court », « accroche plus directe »…), et **Annuler la dernière modification de l'IA** revient en arrière, une modification à la fois.

Il faut une clé Gemini dans le `.env` de la stack (`PROMPTEUR_GEMINI_CLE`, la même que pour Atelier convient ; elle reste dans Passbolt). Sans clé, le bloc reste visible mais le bouton est désactivé. Le titre, le contexte et le texte sont envoyés à Google (Gemini) au moment de la demande, et seulement à ce moment-là.

Un texte modifié pendant qu'il est affiché se met à jour sur les écrans sans perdre la position.

## Arborescence

- `app/main.py` : serveur (connexion, textes, session partagée, websocket `/ws`).
- `app/static/` : pages (bibliothèque et télécommande, lecture, connexion) et `session.js` (horloge commune et synchronisation).
- `Dockerfile`, `requirements.txt` : l'image.
- `deploiement/` : compose Dockge et modèle de `.env`.
- `tests/fumee.sh` : lance l'image et passe `verifier.sh` (connexion, textes, pages) et `ws.py` (deux écrans synchronisés) ; lancé par GitHub avant chaque publication.
- `.github/workflows/image.yml` : construction, tests et publication de l'image.

Réglages lus dans l'environnement : `PROMPTEUR_UTILISATEUR`, `PROMPTEUR_MOT_DE_PASSE`, `PROMPTEUR_DONNEES` (`/data` par défaut), `PROMPTEUR_GEMINI_CLE` et `PROMPTEUR_GEMINI_MODELE` (`gemini-flash-latest` par défaut).
