// Connexion à la session partagée, horloge commune avec le serveur, et pédalier : commun à toutes les pages.
'use strict';

const Session = (() => {
  let ws = null, etat = null, decalage = 0, meilleurAllerRetour = Infinity, ecouteurs = [], ecouteursEcrans = [], presentation = null;
  const enLigne = { ok: false };

  function connecter() {
    ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
    ws.onopen = () => {
      enLigne.ok = true; meilleurAllerRetour = Infinity;
      for (let i = 0; i < 6; i++) setTimeout(ping, i * 150);
      if (presentation) envoyer(presentation);
      ecouteurs.forEach((f) => f(etat, { connexion: true }));
    };
    ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.a === 'pong') {
        const recu = performance.timeOrigin + performance.now(), allerRetour = recu - m.c;
        if (allerRetour <= meilleurAllerRetour + 5) { meilleurAllerRetour = Math.min(meilleurAllerRetour, allerRetour); decalage = m.s + allerRetour / 2 - recu; }
      } else if (m.a === 'etat') {
        etat = m.etat;
        ecouteurs.forEach((f) => f(etat, m));
      } else if (m.a === 'ecrans') ecouteursEcrans.forEach((f) => f(m.ecrans));
    };
    ws.onclose = (ev) => {
      enLigne.ok = false;
      ecouteurs.forEach((f) => f(etat, { deconnexion: true }));
      if (ev.code === 4401) { location.href = `/connexion?suite=${encodeURIComponent(location.pathname)}`; return; }
      setTimeout(connecter, 1200);
    };
  }
  function ping() { if (ws && ws.readyState === 1) ws.send(JSON.stringify({ a: 'ping', c: performance.timeOrigin + performance.now() })); }
  setInterval(() => { meilleurAllerRetour += 20; ping(); }, 8000);   // l'estimation se rafraîchit doucement

  function envoyer(c) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(c)); }
  const heureServeur = () => performance.timeOrigin + performance.now() + decalage;

  /** Position (en caractères) maintenant, extrapolée depuis le dernier état reçu. */
  function position() {
    if (!etat) return 0;
    const v = etat.rembobinage ? -etat.vitesse * etat.rembobinage : etat.lecture ? etat.vitesse : 0;
    return Math.max(0, Math.min(etat.longueur, etat.pos + v * (heureServeur() - etat.t) / 1000));
  }

  // vitesse : deux appuis rapides comptent bien pour deux, même avant la réponse du serveur
  let visee = null, viseeT = 0;
  function changerVitesse(delta) {
    if (!etat) return;
    const base = visee !== null && performance.now() - viseeT < 800 ? visee : etat.vitesse;
    visee = Math.max(2, Math.min(60, Math.round((base + delta) * 10) / 10)); viseeT = performance.now();
    envoyer({ a: 'vitesse', v: visee });
  }
  /** Vitesse tapée au clavier, en mots par minute (1 mot ≈ 6 caractères, espace compris). */
  function fixerVitesse(motsMinute) {
    const v = Math.max(2, Math.min(60, Math.round(motsMinute) / 10));
    if (!Number.isFinite(v)) return;
    visee = v; viseeT = performance.now();
    envoyer({ a: 'vitesse', v });
  }

  return {
    demarrer() { connecter(); },
    changerVitesse, fixerVitesse,
    presenter(p) { presentation = { a: 'bonjour', ...p }; envoyer(presentation); },
    envoyer, position, enLigne,
    etat: () => etat,
    surEtat(f) { ecouteurs.push(f); },
    surEcrans(f) { ecouteursEcrans.push(f); },
  };
})();

// ---------------------------------------------------------------- texte : mise en forme et repères
/** Découpe le texte en paragraphes et en mots, en gardant la position de chaque mot dans le texte brut. */
function decouper(texte) {
  const paragraphes = [];
  let debut = 0;
  for (const ligne of texte.split('\n')) {
    const p = { debut, mots: [], titre: /^\s*#/.test(ligne), vide: !ligne.trim() };
    const re = /\[chapitre(?:\s*[:\-]\s*[^\]]*)?\]|\S+/gi; let m;
    while ((m = re.exec(ligne))) {
      const brut = m[0], c = debut + m.index;
      const pause = /^\[pause\]$/i.test(brut);
      const chap = brut.match(/^\[chapitre(?:\s*[:\-]\s*([^\]]*))?\]$/i);
      p.mots.push({ c, fin: c + brut.length, texte: p.titre && m.index === ligne.search(/#/) ? brut.replace(/^#+/, '') : brut, pause,
        chapitre: chap ? (chap[1] || '').trim() || 'chapitre' : null });
    }
    paragraphes.push(p);
    debut += ligne.length + 1;
  }
  return paragraphes;
}

function echapper(s) { return s.replace(/[&<>"]/g, (x) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[x])); }

/** Chapitres du texte (même découpage que le serveur) : avant le premier marqueur, le « Début » s'il contient du texte. */
function chapitresDe(texte) {
  const re = /\[chapitre(?:\s*[:\-]\s*([^\]\n]*))?\]/gi, marques = [...texte.matchAll(re)], res = [];
  if (!marques.length || texte.slice(0, marques[0].index).trim()) res.push({ nom: 'Début', debut: 0, corps: 0, fin: marques.length ? marques[0].index : texte.length });
  marques.forEach((m, i) => res.push({ nom: (m[1] || '').trim() || `Chapitre ${i + 1}`, debut: m.index, corps: m.index + m[0].length, fin: i + 1 < marques.length ? marques[i + 1].index : texte.length }));
  return res;
}

/** HTML du texte : un <span data-c> par mot ; *mots* mis en valeur, # titres de section, [PAUSE] en repère. */
function htmlTexte(texte) {
  let fort = false;
  return decouper(texte).map((p) => {
    if (p.vide) return '<p class="vide">&nbsp;</p>';
    const mots = p.mots.filter((m) => m.texte).map((m) => {
      if (m.pause) return `<span data-c="${m.c}" class="arret">pause</span>`;
      if (m.chapitre) return `<span data-c="${m.c}" class="marque-chapitre">${echapper(m.chapitre)}</span>`;
      let t = m.texte;
      const ouvre = /^[«("'\u2018\u201c]*\*/.test(t), ferme = /[^*\s]\*+[.,;:!?…»)"'\u2019\u201d]*$/.test(t) || (ouvre && /\*.*\*/.test(t));
      t = t.replace(/\*/g, '');
      if (ouvre) fort = true;
      const cl = fort ? ' class="fort"' : '';
      if (ferme) fort = false;
      return `<span data-c="${m.c}"${cl}>${echapper(t)}</span>`;
    }).join(' ');
    return `<p${p.titre ? ' class="section"' : ''}>${mots}</p>`;
  }).join('');
}

// ---------------------------------------------------------------- pédalier et raccourcis
const ACTIONS = {
  bascule: 'Lecture / pause',
  rembobiner: 'Rembobiner',
  plusVite: 'Plus vite',
  moinsVite: 'Moins vite',
  chapitre: 'Retour au chapitre',
};
const TOUCHES_DEFAUT = { bascule: ['Space', 'PageDown', 'ArrowRight', 'Enter'], rembobiner: ['PageUp', 'ArrowLeft', 'Backspace'], plusVite: ['ArrowUp', 'NumpadAdd', 'Equal'], moinsVite: ['ArrowDown', 'NumpadSubtract', 'Minus'], chapitre: ['KeyR', 'Home'] };
const REGLAGES_DEFAUT = { touches: TOUCHES_DEFAUT, modeRembobinage: 'maintenir', facteurRembobinage: 4, reculSecondes: 5, pauseChapitre: true };

function lireReglages(cle, defaut) {
  try {
    const r = { ...defaut, ...JSON.parse(localStorage.getItem(cle) || '{}') };
    if (defaut.touches) {   // une action ajoutée après coup garde ses touches par défaut
      const prises = new Set(Object.values(r.touches || {}).flat());
      r.touches = { ...r.touches };
      Object.entries(defaut.touches).forEach(([a, t]) => { if (!r.touches[a]) r.touches[a] = t.filter((x) => !prises.has(x)); });
    }
    return r;
  } catch { return { ...defaut }; }
}
function ecrireReglages(cle, r) { try { localStorage.setItem(cle, JSON.stringify(r)); } catch { /* stockage indisponible */ } }

/** Branche le pédalier (et le clavier) : appelle `agir(action, enfonce)` ; renvoie une fonction d'association. */
function brancherPedalier(lireR, agir) {
  let associer = null;
  const actionDe = (code) => Object.keys(ACTIONS).find((a) => (lireR().touches[a] || []).includes(code));
  const cleDe = (e) => e.code || e.key;
  window.addEventListener('keydown', (e) => {
    if (associer) { e.preventDefault(); associer(e, 'down'); return; }
    if (e.target.closest('input, textarea, select, [contenteditable]')) return;
    const a = actionDe(cleDe(e));
    if (!a) return;
    e.preventDefault();
    if (e.repeat && a !== 'plusVite' && a !== 'moinsVite') return;
    agir(a, true, e);
  });
  window.addEventListener('keyup', (e) => {
    if (associer) { e.preventDefault(); associer(e, 'up'); return; }
    if (e.target.closest('input, textarea, select, [contenteditable]')) return;
    const a = actionDe(cleDe(e));
    if (a) { e.preventDefault(); agir(a, false, e); }
  });
  /** Écoute le prochain appui pour l'associer à une action ; détecte si la pédale tient la touche enfoncée. */
  return function associerAction(action, fini) {
    let bas = 0, repetitions = 0, code = '';
    const delai = setTimeout(() => { associer = null; fini(null); }, 15000);
    associer = (e, sens) => {
      if (sens === 'down') {
        if (!bas) { bas = performance.now(); code = cleDe(e); } else repetitions++;
        return;
      }
      if (cleDe(e) !== code) return;
      clearTimeout(delai);
      associer = null;
      fini({ code, duree: performance.now() - bas, repetitions, action });
    };
  };
}
