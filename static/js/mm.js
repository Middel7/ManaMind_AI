/**
 * ManaMind — socle applicatif partage par toutes les pages.
 *
 * Fournit : client API, session, coquille de navigation, formatage,
 * composants (toast, modale, autocompletion de cartes) et helpers d'images.
 *
 * Usage minimal dans une page :
 *   <div id="page"> ...contenu... </div>
 *   <script src="/static/js/mm.js"></script>
 *   <script>MM.boot({ title: 'Ma collection', nav: 'collection' });</script>
 */
(function (global) {
  'use strict';

  const MM = {};

  /* ══ Utilitaires ═══════════════════════════════════════════════════════ */

  const esc = (value) => String(value ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

  const el = (sel, root) => (root || document).querySelector(sel);
  const els = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function node(html) {
    const tpl = document.createElement('template');
    tpl.innerHTML = html.trim();
    return tpl.content.firstElementChild;
  }

  function debounce(fn, wait) {
    let timer;
    return function (...args) {
      clearTimeout(timer);
      timer = setTimeout(() => fn.apply(this, args), wait);
    };
  }

  MM.esc = esc;
  MM.el = el;
  MM.els = els;
  MM.node = node;
  MM.debounce = debounce;

  /* ══ Client API ════════════════════════════════════════════════════════ */

  /** Message lisible a partir d'un corps d'erreur.
   *  FastAPI renvoie ses erreurs de validation sous forme de liste d'objets :
   *  passee telle quelle a Error(), elle s'affichait « [object Object] ». */
  function errorText(data) {
    if (!data) return '';
    const detail = data.error ?? data.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      return detail.map((item) => {
        if (typeof item === 'string') return item;
        const field = Array.isArray(item.loc) ? item.loc.slice(1).join('.') : '';
        return field ? `${field} : ${item.msg}` : (item.msg || '');
      }).filter(Boolean).join(' · ');
    }
    if (detail && typeof detail === 'object') return detail.msg || JSON.stringify(detail);
    return '';
  }

  /** Passe par la connexion et revient ici ensuite. L'ancre est gardee : c'est
   *  elle qui designe l'onglet ouvert. */
  let leaving = false;
  function askLogin() {
    leaving = true;
    sessionStorage.removeItem('_mm_user');
    location.href = '/login?next='
      + encodeURIComponent(location.pathname + location.search + location.hash);
  }

  /* Ce qui change la collection, un deck ou la Buylist. Une page rendue telle
     quelle par « Precedent » montre des quantites d'avant ces changements : la
     marque, commune aux onglets du navigateur, lui dit de se relire. */
  const CHANGES = new RegExp('^/api/(v2/(collection|decks|buylist|themes|cards/.+/printing)|precons'
    + '|moxfield-decks|deck-rename|deck-card|opened-sets|import/confirm)');
  const NEUTRAL = /^\/api\/v2\/decks\/last$/;
  const STAMP_KEY = 'mm_changed';
  const stamp = () => {
    try { return localStorage.getItem(STAMP_KEY); } catch { return null; }
  };

  /** Une erreur que l'ecran peut distinguer : `status` est le code du serveur,
   *  absent quand il n'a pas repondu. */
  const refusal = (message, status) => Object.assign(new Error(message), { status });

  async function request(method, url, body) {
    const options = { method, headers: {}, credentials: 'same-origin' };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }

    let response;
    try {
      response = await fetch(url, options);
    } catch (err) {
      throw new Error('Connexion au serveur impossible.');
    }

    if (response.status === 401) {
      askLogin();
      throw refusal('Session expirée', 401);
    }

    let data = null;
    const type = response.headers.get('content-type') || '';
    if (type.includes('application/json')) {
      data = await response.json().catch(() => null);
    }

    // 405 : la page date d'avant la version du serveur, ou l'inverse.
    if (response.status === 405) {
      throw refusal('Cette action n’est plus disponible telle quelle. Rechargez la page.', 405);
    }

    if (!response.ok) {
      throw refusal(errorText(data) || (response.status >= 500
        ? `Le serveur n’a pas pu répondre (erreur ${response.status}). Réessayez dans un instant.`
        : `Demande refusée par le serveur (erreur ${response.status}).`), response.status);
    }
    if (method !== 'GET' && CHANGES.test(url) && !NEUTRAL.test(url)) {
      try { localStorage.setItem(STAMP_KEY, String(Date.now())); } catch { /* sans stockage */ }
    }
    return data;
  }

  MM.api = {
    get: (url) => request('GET', url),
    post: (url, body) => request('POST', url, body ?? {}),
    put: (url, body) => request('PUT', url, body ?? {}),
    patch: (url, body) => request('PATCH', url, body ?? {}),
    // Le corps reste facultatif : une suppression sensible y repete l'adresse
    // du compte pour confirmation.
    del: (url, body) => request('DELETE', url, body),

    /** Construit une querystring en omettant les valeurs vides. */
    qs(params) {
      const search = new URLSearchParams();
      Object.entries(params || {}).forEach(([key, value]) => {
        if (value === undefined || value === null || value === '') return;
        if (Array.isArray(value)) {
          if (value.length) search.set(key, value.join(','));
        } else {
          search.set(key, value);
        }
      });
      const out = search.toString();
      return out ? '?' + out : '';
    },
  };

  /* ══ Session ═══════════════════════════════════════════════════════════ */

  const USER_KEY = '_mm_user';

  MM.session = {
    cached() {
      try { return JSON.parse(sessionStorage.getItem(USER_KEY)); } catch { return null; }
    },

    async load() {
      const data = await MM.api.get('/auth/me');
      if (!data || !data.authenticated) {
        askLogin();
        return null;
      }
      sessionStorage.setItem(USER_KEY, JSON.stringify(data.user));
      return data.user;
    },

    async logout() {
      sessionStorage.removeItem(USER_KEY);
      try { await MM.api.post('/auth/logout'); } catch { /* deconnexion locale suffit */ }
      location.href = '/login';
    },
  };

  /* ══ Formatage ═════════════════════════════════════════════════════════ */

  const nfInt = new Intl.NumberFormat('fr-FR');
  const nfEur = new Intl.NumberFormat('fr-FR', {
    style: 'currency', currency: 'EUR', maximumFractionDigits: 2,
  });

  MM.fmt = {
    int: (value) => nfInt.format(Math.round(Number(value) || 0)),

    /** Un nombre a virgule, ecrit a la francaise. */
    dec(value, digits = 2) {
      const amount = Number(value);
      if (!isFinite(amount)) return '—';
      return amount.toLocaleString('fr-FR', {
        minimumFractionDigits: digits, maximumFractionDigits: digits,
      });
    },

    eur(value, { compact = false } = {}) {
      if (value === null || value === undefined) return '—';
      const amount = Number(value);
      if (compact && amount >= 1000) {
        return nfEur.format(Math.round(amount)).replace(/,00/, '');
      }
      return nfEur.format(amount);
    },

    /** Pourcentage a la francaise : virgule decimale, et pas de decimale
     *  inutile. toFixed() ecrivait « 0.0 % » au milieu d'une page en francais.
     *  L'espace est insecable : « 20 » finissait une ligne, « % » ouvrait l'autre. */
    pct(value, digits = 1) {
      const amount = Number(value);
      if (!isFinite(amount)) return '—';
      const rounded = Number(amount.toFixed(digits));
      return `${rounded.toLocaleString('fr-FR', { maximumFractionDigits: digits })}\u00a0%`;
    },

    /** Part des decks qui jouent une carte. Sous 1 %, un arrondi a zero
     *  laisserait croire que personne ne la joue. */
    rate(value) {
      if (!value) return 'dans aucun deck';
      return value < 1 ? 'moins de 1\u00a0% des decks' : `${nfInt.format(Math.round(value))}\u00a0% des decks`;
    },

    /** "il y a 3 jours", "aujourd'hui", "il y a 2 mois" */
    since(iso) {
      if (!iso) return null;
      const then = new Date(iso);
      if (isNaN(then)) return null;
      // Des jours du calendrier, et non des tranches de 24 heures : a midi, hier
      // soir se lisait « aujourd’hui ».
      const day = (value) => new Date(value.getFullYear(), value.getMonth(), value.getDate());
      const days = Math.round((day(new Date()) - day(then)) / 86400000);
      if (days <= 0) return 'aujourd’hui';
      if (days === 1) return 'hier';
      if (days < 30) return `il y a ${days} jours`;
      const months = Math.floor(days / 30);
      if (months < 12) return `il y a ${months} mois`;
      const years = Math.floor(months / 12);
      return years === 1 ? 'il y a un an' : `il y a ${years} ans`;
    },

    date(iso) {
      if (!iso) return '—';
      const value = new Date(iso);
      if (isNaN(value)) return '—';
      return value.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short', year: 'numeric' });
    },

    /** « de » devant un nom propre, elide devant une voyelle : « d’Atraxa ». */
    of: (name) => (/^[aeiouàâäéèêëîïôöûüœæ]/i.test(name) ? `d’${name}` : `de ${name}`),

    /** Accorde un nom commun sur son nombre. */
    plural: (count, one, many) => `${nfInt.format(count)} ${count > 1 ? (many || one + 's') : one}`,

    finish(value) {
      return { foil: 'Foil', etched: 'Gravée' }[value] || null;
    },

    rarity(value) {
      return {
        common: 'Commune', uncommon: 'Peu commune',
        rare: 'Rare', mythic: 'Mythique', special: 'Spéciale', bonus: 'Bonus',
      }[value] || value || '';
    },

    /** Couleur de Magic, ecrite en entier. */
    color(value) {
      return { W: 'blanc', U: 'bleu', B: 'noir', R: 'rouge', G: 'vert',
               C: 'incolore' }[value] || value || '';
    },

    /** Type de carte, tel qu'il s'imprime en francais. */
    type(value) {
      return {
        Creature: 'Créature', Land: 'Terrain', Artifact: 'Artefact',
        Enchantment: 'Enchantement', Instant: 'Éphémère', Sorcery: 'Rituel',
        Planeswalker: 'Planeswalker', Battle: 'Bataille',
      }[value] || value || '';
    },
  };

  /* ══ Images de cartes ══════════════════════════════════════════════════ */

  const GC_HINT = 'Game Changer : carte de la liste officielle, prise en compte par le bracket';
  const GC_SHORT = '<span aria-hidden="true">GC</span><span class="sr-only">Game Changer</span>';

  /** La pastille d'un Game Changer, vide pour une autre carte. Deux lettres : en
   *  entier, le mot couvrait la moitie d'une vignette de telephone. La fiche de la
   *  carte l'ecrit (`full`). */
  MM.gameChanger = (card, { full = false } = {}) => (card.game_changer
    ? `<span class="badge badge--gc" title="${GC_HINT}">${full ? 'Game Changer' : GC_SHORT}</span>`
    : '');

  MM.img = {
    /** L'illustration seule, cadrage panoramique — pour les visuels de fond. */
    art(item) {
      const src = item && (item.image_normal || item.image_small);
      if (!src) return null;
      return src.replace('/normal/', '/art_crop/').replace('/small/', '/art_crop/');
    },

    /**
     * L'image que Scryfall sert pour une carte sans passer par notre
     * catalogue. Elle repond a un identifiant d'impression, sinon a un nom
     * exact. C'est la seule voie qui reste quand le catalogue ignore une carte
     * ou n'en connait qu'une impression sans visuel — le cas des sorties
     * recentes, dont la copie du catalogue n'a pas encore toutes les lignes.
     */
    scryfall(item, size = 'normal') {
      if (!item) return null;
      const version = size === 'small' ? 'small' : 'normal';
      if (item.scryfall_id) {
        return `https://api.scryfall.com/cards/${encodeURIComponent(item.scryfall_id)}`
             + `?format=image&version=${version}`;
      }
      // Le nom peut ne citer que la face avant d'une recto-verso : Scryfall
      // accepte les deux formes.
      const name = (item.card_name || item.name || '').split(' // ')[0].trim();
      if (!name) return null;
      return `https://api.scryfall.com/cards/named?exact=${encodeURIComponent(name)}`
           + `&format=image&version=${version}`;
    },

    card(item, size) {
      if (!item) return null;
      const stored = size === 'small'
        ? (item.image_small || item.image_normal)
        : (item.image_normal || item.image_small);
      return stored || MM.img.scryfall(item, size) || null;
    },

    /** Vignette de carte, avec repli lisible quand l'image manque. La pastille d'un
     *  Game Changer vient avec l'image : aucun ecran n'a a y penser. */
    frame(item, { size = 'normal', lazy = true } = {}) {
      const src = MM.img.card(item, size);
      const mark = MM.gameChanger(item);
      if (src) {
        // `data-card` porte de quoi retenter ailleurs : une URL enregistree
        // peut ne plus repondre, et le filet de MM.boot s'en sert.
        return `<img src="${esc(src)}" alt="${esc(item.card_name || '')}"
                  data-card="${esc(item.card_name || '')}"
                  ${item.scryfall_id ? `data-scryfall="${esc(item.scryfall_id)}"` : ''}
                  ${lazy ? 'loading="lazy" decoding="async"' : ''}>${mark}`;
      }
      return `<div class="mtg-card__fallback">
                <span class="strong">${esc(item.card_name || 'Carte inconnue')}</span>
                <span class="xs dim">Illustration indisponible</span>
              </div>${mark}`;
    },

    pips(colors) {
      const list = (colors && colors.length) ? colors : ['C'];
      const names = list.map((c) => MM.fmt.color(c)).join(', ');
      return `<span class="pips" role="img" aria-label="Identité de couleur : ${esc(names)}"
        title="${esc(names)}">${list
        .map((c) => `<span class="pip pip--${esc(c)}"></span>`)
        .join('')}</span>`;
    },
  };

  /* ══ Notifications ═════════════════════════════════════════════════════ */

  function toastHost() {
    let host = el('.toasts');
    if (!host) {
      // Sans role d'annonce : c'est MM.announce qui parle, une seule fois.
      host = node('<div class="toasts" role="region" aria-label="Notifications" data-mm-live></div>');
      document.body.appendChild(host);
    }
    return host;
  }

  /** Dit un message aux lecteurs d'ecran sans rien afficher : un compte qui
   *  change, des resultats filtres, un chargement qui aboutit. */
  MM.announce = function (message, { urgent = false } = {}) {
    const host = liveHost(urgent);
    // Deux messages du meme instant se disent l'un apres l'autre : une
    // confirmation suivie d'un compte se perdait, remplacee avant d'etre lue.
    host._mmPending = [...(host._mmPending || []), message];
    clearTimeout(host._mmTimer);
    // Vide d'abord : deux fois de suite le meme texte ne serait dit qu'une fois.
    host.textContent = '';
    host._mmTimer = setTimeout(() => {
      host.textContent = host._mmPending.join(' ');
      host._mmPending = [];
      // Un message perime ne doit pas se relire en parcourant la fin de page.
      host._mmTimer = setTimeout(() => { host.textContent = ''; }, 8000);
    }, 60);
  };

  /** Les deux zones d'annonce, posees des l'ouverture de la page : un lecteur
   *  d'ecran ignore souvent une zone creee en meme temps que son texte. */
  function liveHost(urgent) {
    const id = urgent ? 'mmAlert' : 'mmLive';
    let host = el(`#${id}`);
    if (!host) {
      host = node(`<div class="sr-only" id="${id}" role="${urgent ? 'alert' : 'status'}" data-mm-live></div>`);
      document.body.appendChild(host);
    }
    return host;
  }

  /** Une erreur (ms a 0) reste jusqu'a ce qu'on la ferme : cinq secondes ne
   *  suffisent pas a lire une phrase a la loupe ou en synthese vocale. Le
   *  message suivant la chasse : la reussite d'un second essai s'affichait sous
   *  l'echec du premier. */
  MM.toast = function (message, kind = 'info', ms = 5000) {
    const now = performance.now();
    els('.toast', toastHost()).forEach((other) => {
      // Deux echecs du meme instant n'ont pas la meme cause : ils se lisent tous
      // les deux, sauf s'ils disent la meme chose.
      const together = now - other._mmSince < 1000;
      if (other._mmText === message || (other.matches('.toast--error') && !together)) other.remove();
    });
    const item = node(`<div class="toast toast--${esc(kind)}">
        <span class="toast__mark"></span><span class="grow">${esc(message)}</span>
        <button class="btn btn--ghost btn--icon btn--sm" type="button"
                aria-label="Fermer la notification">${MM.icons.close}</button>
      </div>`);
    item._mmSince = now;
    item._mmText = message;
    let timer = null;
    const leave = () => {
      item.classList.add('toast--leaving');
      setTimeout(() => item.remove(), 250);
    };
    const arm = () => { if (ms) timer = setTimeout(leave, ms); };
    el('button', item).addEventListener('click', leave);
    ['pointerenter', 'focusin'].forEach((type) => item.addEventListener(type, () => clearTimeout(timer)));
    ['pointerleave', 'focusout'].forEach((type) => item.addEventListener(type, arm));
    toastHost().appendChild(item);
    arm();
    // Une erreur interrompt la lecture en cours ; une confirmation attend.
    MM.announce(message, { urgent: kind === 'error' });
    return item;
  };

  MM.toast.ok = (message) => MM.toast(message, 'ok');
  MM.toast.error = (message) => MM.toast(message, 'error', 0);

  /* ══ Double appui ══════════════════════════════════════════════════════ */

  /* Une ligne retiree fait remonter la suivante, une fenetre se referme sur la
     barre d'onglets : le second temps d'un double appui tombait sur ce qui venait
     de prendre la place, retirait une autre carte ou changeait de page. Il ne
     compte que s'il vise encore la meme chose, redessinee ou non. */
  const DOUBLE_MS = 500;     // la duree d'un double-clic sous Windows
  const PRESSABLE = 'a, button, input, select, textarea, label, summary, [data-pick]';
  const PRESS_KEY = 'mm_press';
  let press = lastPress();   // le dernier appui : ce qu'il visait, quand et ou
  let stray = false;         // l'appui en cours vise autre chose que le precedent
  let presses = 0;           // ceux que cette page a vus

  /** Celui de la page d'avant : elle s'est ouverte sous le doigt. */
  function lastPress() {
    try {
      const [at, x, y] = JSON.parse(sessionStorage.getItem(PRESS_KEY));
      return { at: at - performance.timeOrigin, x, y };
    } catch { return null; }
  }

  window.addEventListener('pagehide', () => {
    if (!press) return;
    try {
      sessionStorage.setItem(PRESS_KEY,
        JSON.stringify([press.at + performance.timeOrigin, press.x, press.y]));
    } catch { /* sans stockage */ }
  });

  /** Ce qui reste d'un element quand la page l'a redessine. */
  function pressed(item) {
    const { busy, ...data } = item.dataset;
    const card = item.closest('.mtg-card');
    return JSON.stringify([item.tagName, item.id, data, item.title,
      item.getAttribute('aria-label') || item.textContent.trim().slice(0, 80),
      card && [card.dataset.name, card.dataset.id]]);
  }

  window.addEventListener('pointerdown', (event) => {
    if (!event.isPrimary || event.button || !(event.target instanceof HTMLElement
        || event.target instanceof SVGElement)) return;
    presses += 1;
    const item = event.target.closest(PRESSABLE) || event.target;
    const near = press && event.timeStamp - press.at < DOUBLE_MS
      && Math.hypot(event.clientX - press.x, event.clientY - press.y)
        < (event.pointerType === 'mouse' ? 8 : 24);
    stray = Boolean(near && item !== press.item && pressed(item) !== press.what);
    if (stray) return;
    press = { item, what: pressed(item), at: event.timeStamp, x: event.clientX, y: event.clientY };
  }, true);

  /** La page vient de changer sous le doigt, parfois bien apres l'appui : le meme
   *  delai repart. */
  function settle() { if (press) press.at = performance.now(); }

  // Un doigt qui fait defiler la page n'a rien vise.
  window.addEventListener('pointercancel', () => { press = null; }, true);

  // `detail` compte les clics d'affilee ; il est nul au clavier ou depuis un
  // script. Un second clic sans premier : celui-ci est tombe sur la page d'avant.
  window.addEventListener('click', (event) => {
    if (!event.detail || !(stray || (event.detail > 1 && presses < 2))) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);

  /* ══ Modale ════════════════════════════════════════════════════════════ */

  /* Ce qu'un Tab peut atteindre a l'interieur d'une modale ou d'un tiroir. */
  const FOCUSABLE = ['a[href]', 'button:not([disabled])', 'input:not([disabled])',
    'select:not([disabled])', 'textarea:not([disabled])', '[tabindex]']
    .map((selector) => `${selector}:not([tabindex="-1"])`).join(', ');

  function focusables(root) {
    return els(FOCUSABLE, root).filter((item) => item.offsetParent !== null
      || item === document.activeElement);
  }

  /**
   * Enferme la tabulation dans un element et la rend au declencheur a la
   * fermeture. Sans cela, Tab sortait de la modale et parcourait la page
   * derriere elle — qu'un lecteur d'ecran annonce alors qu'elle est masquee —
   * et le focus retombait sur le corps du document une fois la modale fermee.
   *
   * @returns {Function} a appeler pour tout rendre en l'etat
   */
  const traps = [];

  /** L'element qui en remplace un autre apres un nouveau dessin : meme id, ou
   *  memes data-* dans la vignette de la meme carte. Une carte qui a quitte la
   *  liste passe la main a sa voisine. Null s'il n'y en a pas. */
  function twin(old) {
    // La page montre souvent la meme carte derriere une fenetre, hors d'atteinte.
    const scope = traps[traps.length - 1] || document;
    const cards = els('.mtg-card', scope);
    const card = old.closest('.mtg-card');
    const name = card && card.dataset.name;
    // Le bouton actionne porte encore sa marque d'attente ; son remplacant, non.
    const same = Object.entries(old.dataset).filter(([key]) => key !== 'busy').map(([key, value]) =>
      `[data-${key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)}="${
        CSS.escape(value)}"]`).join('');
    // Une carte a parfois plusieurs vignettes, une par deck, par edition ou par ligne
    // de la collection : celle du meme groupe d'abord, et du meme rang.
    const group = (item) => (item.closest('[data-group]') || item).dataset.group;
    const alike = name ? cards.filter((item) => item.dataset.name === name) : [];
    const close = alike.filter((item) => group(item) === group(card));
    const root = name ? close.find((item) => item.dataset.index === card.dataset.index
      && item.dataset.id === card.dataset.id) || close[0] || alike[0] : scope;
    return (old.id && document.getElementById(old.id))
      || (root && same && el(`${same}:not(:disabled)`, root))
      || (root && name && el('.mtg-card__name', root))
      || (!root && neighbour(card, cards)) || null;
  }

  /** La carte la plus proche, encore dans la liste, de celle qui l'a quittee : la
   *  suivante d'abord. L'ancienne liste se relit entiere, son groupe a pu se vider. */
  function neighbour(card, cards) {
    const row = els('.mtg-card', card.getRootNode());
    const at = row.indexOf(card);
    const near = [...row.slice(at + 1), ...row.slice(0, at).reverse()]
      .find((item) => cards.some((other) => other.dataset.name === item.dataset.name));
    return near && twin(near);
  }

  function trapFocus(container) {
    const previous = document.activeElement;
    traps.push(container);

    function onTab(event) {
      // Une fenetre ouverte par-dessus garde la main sur Tab.
      if (event.key !== 'Tab' || traps[traps.length - 1] !== container) return;
      const list = focusables(container);
      if (!list.length) { event.preventDefault(); return; }
      const first = list[0];
      const last = list[list.length - 1];
      const active = document.activeElement;
      // Dehors : un contenu redessine a rendu le focus au corps du document.
      // Sur la boite elle-meme (tabindex="-1") : elle n'est pas dans la liste,
      // et Maj+Tab en sortait par le haut.
      const outside = !container.contains(active);
      const onBox = !outside && !list.includes(active) && active.contains(first);
      if (event.shiftKey && (outside || onBox || active === first)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (outside || active === last)) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener('keydown', onTab, true);
    // `rendre` a false quand la page s'apprete a changer : rendre le focus a un
    // element qu'on quitte ne sert a rien et rouvre parfois ce qu'on ferme.
    return function release(rendre = true) {
      document.removeEventListener('keydown', onTab, true);
      traps.splice(traps.indexOf(container), 1);
      if (!rendre) return;
      // Le declencheur a pu etre redessine pendant que la fenetre etait ouverte.
      const back = previous && previous !== document.body
        && (previous.isConnected ? previous : twin(previous));
      // Sa carte a pu changer de place : on ne la suit pas a l'autre bout de la liste.
      if (back) back.focus({ preventScroll: back !== previous });
      // Il a disparu avec sa liste : la page reprend la main plutot que de
      // renvoyer Tab tout en haut du document.
      else if (el('#page')) {
        el('#page').setAttribute('tabindex', '-1');
        el('#page').focus({ preventScroll: true });
      }
    };
  }

  /* Le fond ne defile plus tant qu'une couche est ouverte : sur telephone, le
     geste traversait la modale et emportait la page en dessous. Un compteur,
     parce qu'une fiche de carte peut s'ouvrir depuis une autre fenetre. */
  let couchesOuvertes = 0;
  function bloquerFond() {
    couchesOuvertes += 1;
    document.body.style.overflow = 'hidden';
  }
  function libererFond() {
    couchesOuvertes = Math.max(0, couchesOuvertes - 1);
    if (!couchesOuvertes) document.body.style.overflow = '';
  }

  let modalSeq = 0;
  // Les fenetres ouvertes, la plus recente en dernier : Echap ne ferme que
  // celle-la. Chacune ecoutait la touche pour elle, et une fiche ouverte depuis
  // une autre fenetre les fermait toutes les deux.
  const modals = [];

  /* aria-modal ne suffit pas a tous les lecteurs d'ecran : la page sous la
     fenetre devient inerte. Le coin du zoom reste actif, il regle aussi les
     cartes d'une fiche. Une marque evite de lever un inert pose ailleurs. */
  function freezeBehind() {
    const top = modals[modals.length - 1];
    Array.from(document.body.children).forEach((item) => {
      if (item.matches('script, #mmCorner, [data-mm-live]')) return;
      if (top && item !== top) {
        if (!item.inert) { item.inert = true; item.dataset.mmFrozen = ''; }
      } else if ('mmFrozen' in item.dataset) {
        item.inert = false;
        delete item.dataset.mmFrozen;
      }
    });
  }

  MM.modal = function ({ title, body, footer, wide = false, focusBox = false, onClose }) {
    if (openMenu) openMenu.close(true);
    const titleId = `mmModalTitle${(modalSeq += 1)}`;
    const overlay = node(`
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="${titleId}">
        <div class="modal__box ${wide === 'xl' ? 'modal__box--wide modal__box--xl'
          : wide ? 'modal__box--wide' : ''}" tabindex="-1">
          <div class="modal__head">
            <h2 class="h3" id="${titleId}">${esc(title || '')}</h2>
            <button class="btn btn--ghost btn--icon" data-close aria-label="Fermer">
              ${MM.icons.close}
            </button>
          </div>
          <div class="modal__body"></div>
          ${footer ? '<div class="modal__foot"></div>' : ''}
        </div>
      </div>`);

    const bodyHost = el('.modal__body', overlay);
    if (typeof body === 'string') bodyHost.innerHTML = body;
    else if (body) bodyHost.appendChild(body);

    if (footer) {
      const footHost = el('.modal__foot', overlay);
      if (typeof footer === 'string') footHost.innerHTML = footer;
      else footHost.appendChild(footer);
    }

    let release = null;
    let ferme = false;

    function close() {
      if (ferme) return;
      ferme = true;
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('popstate', close);
      modals.splice(modals.indexOf(overlay), 1);
      overlay.remove();
      // Avant de rendre le focus : un element inerte ne le prend pas.
      freezeBehind();
      libererFond();
      if (release) release();
      if (onClose) onClose();
    }

    // defaultPrevented : une liste de completion ouverte dans la fenetre prend
    // Echap pour elle ; la fenetre attend le suivant.
    function onKey(event) {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (modals[modals.length - 1] === overlay) close();
    }

    // Le second clic d'un double clic tombe sur le voile : il refermait la
    // fenetre que le premier venait d'ouvrir.
    overlay.addEventListener('click', (event) => {
      if ((event.target === overlay && event.detail < 2)
          || event.target.closest('[data-close]')) close();
    });
    document.addEventListener('keydown', onKey);
    // « Precedent » change l'ecran dessous : la fenetre parlait encore de
    // l'ancien, et les filtres restaient ouverts sur une vue qui n'en a pas.
    window.addEventListener('popstate', close);
    document.body.appendChild(overlay);
    modals.push(overlay);
    bloquerFond();
    release = trapFocus(overlay);
    freezeBehind();

    // Un champ de saisie d'abord, sinon la boite elle-meme : le lecteur
    // d'ecran annonce alors le titre de la fenetre plutot que de rester sur la
    // page qu'elle recouvre. `focusBox` va droit a la boite : viser un champ
    // ouvrirait le clavier d'un telephone sur une fenetre qu'on ne fait que lire.
    const focusable = (!focusBox && overlay.querySelector('input, select, textarea'))
      || el('.modal__box', overlay);
    if (focusable) focusable.focus();

    return { root: overlay, body: bodyHost, close };
  };

  MM.confirm = function ({ title, text, confirmLabel = 'Confirmer', danger = false }) {
    return new Promise((resolve) => {
      let settled = false;
      const dialog = MM.modal({
        title,
        body: `<p class="muted">${esc(text)}</p>`,
        footer: `
          <button class="btn" data-cancel>Annuler</button>
          <button class="btn ${danger ? 'btn--danger' : 'btn--primary'}" data-ok>
            ${esc(confirmLabel)}
          </button>`,
        onClose: () => { if (!settled) { settled = true; resolve(false); } },
      });
      dialog.root.addEventListener('click', (event) => {
        if (event.target.closest('[data-ok]')) { settled = true; resolve(true); dialog.close(); }
        if (event.target.closest('[data-cancel]')) { settled = true; resolve(false); dialog.close(); }
      });
    });
  };

  // Fenetre de retour, ouverte depuis le profil. Le message part avec le compte
  // connecte : rien a saisir d'autre que le texte, et l'ecran d'administration
  // sait de qui il vient.
  MM.feedbackForm = function () {
    const dialog = MM.modal({
      title: 'Donner mon avis',
      body: `
        <div class="stack">
          <p class="muted small">Ce qui vous manque, ce qui vous gêne, ce que vous
            aimeriez voir&nbsp;: écrivez-le ici, je le lis.</p>
          <label class="field">
            <span class="sr-only">Votre message</span>
            <textarea class="textarea textarea--prose" id="mmFeedbackText" rows="6"
              maxlength="4000"
              placeholder="Par exemple : j’aimerais pouvoir trier ma collection par extension."></textarea>
          </label>
        </div>`,
      footer: `
        <button class="btn" data-close>Annuler</button>
        <button class="btn btn--primary" data-send>Envoyer</button>`,
    });

    const champ = el('#mmFeedbackText', dialog.root);
    const bouton = el('[data-send]', dialog.root);
    champ.focus();

    bouton.addEventListener('click', async () => {
      const message = champ.value.trim();
      if (!message) { champ.focus(); return MM.toast.error('Écrivez quelque chose avant d’envoyer.'); }
      // Le bouton se verrouille le temps de l'envoi : un double clic creerait
      // deux fois le meme retour.
      bouton.disabled = true;
      try {
        await MM.api.post('/api/feedback', { message });
        dialog.close();
        MM.toast.ok('Merci, votre message est bien arrivé.');
      } catch (error) {
        bouton.disabled = false;
        MM.toast.error(error.message || 'Envoi impossible.');
      }
    });
  };

  /* ══ Icones ════════════════════════════════════════════════════════════ */

  const svg = (paths, extra = '') => `<svg aria-hidden="true" focusable="false" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" ${extra}>${paths}</svg>`;

  MM.icons = {
    home: svg('<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/>'),
    collection: svg('<rect x="3" y="3" width="7" height="9" rx="1.4"/><rect x="14" y="3" width="7" height="9" rx="1.4"/><rect x="3" y="15" width="7" height="6" rx="1.4"/><rect x="14" y="15" width="7" height="6" rx="1.4"/>'),
    decks: svg('<rect x="7" y="3" width="12" height="16" rx="2"/><path d="M4 6v13a2 2 0 0 0 2 2h10"/>'),
    plus: svg('<path d="M12 5v14M5 12h14"/>'),
    minus: svg('<path d="M5 12h14"/>'),
    search: svg('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/>'),
    upload: svg('<path d="M12 16V4"/><path d="m7 9 5-5 5 5"/><path d="M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/>'),
    booster: svg('<path d="M4 7h16l-1.2 13.2a1 1 0 0 1-1 .8H6.2a1 1 0 0 1-1-.8Z"/><path d="M9 7V4.5A2.5 2.5 0 0 1 11.5 2h1A2.5 2.5 0 0 1 15 4.5V7"/>'),
    sparkle: svg('<path d="m12 3 1.9 5.6L19.5 10l-5.6 1.9L12 17.5l-1.9-5.6L4.5 10l5.6-1.4Z"/><path d="M18.5 16.5 19 18l1.5.5L19 19l-.5 1.5L18 19l-1.5-.5L18 18Z"/>'),
    swap: svg('<path d="M4 8h13l-3-3"/><path d="M20 16H7l3 3"/>'),
    move: svg('<path d="M12 3v18M3 12h18"/><path d="m8 7 4-4 4 4M8 17l4 4 4-4M7 8l-4 4 4 4M17 8l4 4-4 4"/>'),
    chart: svg('<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>'),
    crown: svg('<path d="M3 8l3.5 3L12 4l5.5 7L21 8l-2 11H5Z"/>'),
    user: svg('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),
    close: svg('<path d="M6 6l12 12M18 6 6 18"/>'),
    menu: svg('<path d="M4 7h16M4 12h16M4 17h16"/>'),
    check: svg('<path d="m4 12 5 5L20 6"/>'),
    chevron: svg('<path d="m9 6 6 6-6 6"/>'),
    back: svg('<path d="m15 6-6 6 6 6"/>'),
    trash: svg('<path d="M4 7h16"/><path d="M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/><path d="M6 7l1 13a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-13"/>'),
    edit: svg('<path d="M4 20h4l10-10-4-4L4 16Z"/><path d="m13.5 6.5 4 4"/>'),
    external: svg('<path d="M14 4h6v6"/><path d="M20 4 10 14"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>'),
    logout: svg('<path d="M9 21H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/>'),
    refresh: svg('<path d="M20 11a8 8 0 1 0-1.6 5.6"/><path d="M20 5v6h-6"/>'),
    history: svg('<path d="M3.5 12a8.5 8.5 0 1 0 2.5-6"/><path d="M3 4v4h4"/><path d="M12 8v4l3 2"/>'),
    warning: svg('<path d="M12 4 2.5 20h19Z"/><path d="M12 10v4"/><path d="M12 17.2v.1"/>'),
    box: svg('<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9Z"/><path d="M12 21v-9"/><path d="m4 7.5 8 4.5 8-4.5"/>'),
    shield: svg('<path d="M12 3 5 6v6c0 4.2 2.9 7.6 7 9 4.1-1.4 7-4.8 7-9V6Z"/>'),
    info: svg('<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 8v.1"/>'),
    eye: svg('<path d="M2 12s3.6-6 10-6 10 6 10 6-3.6 6-10 6-10-6-10-6Z"/><circle cx="12" cy="12" r="2.6"/>'),
    tag: svg('<path d="M3 12V4h8l9 9-8 8Z"/><path d="M7.5 7.5v.1"/>'),
    coin: svg('<circle cx="12" cy="12" r="9"/><path d="M15 9.5A3 3 0 0 0 9 11c0 2.5 6 1.5 6 4a3 3 0 0 1-6-1.5"/>'),
    chat: svg('<path d="M20 15a2 2 0 0 1-2 2H8l-4 4V5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2Z"/>'),
    layers: svg('<path d="m12 3 9 5-9 5-9-5Z"/><path d="m3 13 9 5 9-5"/>'),
    help: svg('<circle cx="12" cy="12" r="9"/><path d="M9.4 9.3a2.7 2.7 0 0 1 5.2.9c0 1.8-2.6 2.1-2.6 3.7"/><path d="M12 17v.1"/>'),
    absent: svg('<circle cx="12" cy="12" r="8.5" stroke-dasharray="3.2 3.5"/>'),
    more: svg('<g fill="currentColor" stroke="none"><circle cx="5" cy="12" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="19" cy="12" r="1.7"/></g>'),
    filter: svg('<path d="M4 6h16M7 12h10M10 18h4"/>'),
    cart: svg('<path d="M3 4h2.2l2.3 11h10L20 8H6.2"/><circle cx="9" cy="19.4" r="1.3"/><circle cx="16.4" cy="19.4" r="1.3"/>'),
    compass: svg('<circle cx="12" cy="12" r="9"/><path d="m15.6 8.4-2.1 5.1-5.1 2.1 2.1-5.1Z"/>'),
  };

  /* ══ Coquille de navigation ════════════════════════════════════════════ */

  /* Cinq destinations, puis ce qui aide a decouvrir. Un outil n'est pas une
     entree de menu : c'est une vue de la rubrique qu'il concerne (SECTIONS),
     affichee en tete de page. Le menu en alignait onze, dont plusieurs
     menaient a deux facons de faire la meme chose. */
  const NAV_GROUPS = [
    {
      items: [
        { key: 'home', label: 'Accueil', href: '/', icon: 'home' },
        { key: 'collection', label: 'Ma collection', href: '/collection', icon: 'collection' },
        { key: 'decks', label: 'Mes decks', href: '/decks', icon: 'decks' },
        { key: 'improve', label: 'Améliorer', href: '/analyse', icon: 'chart' },
        { key: 'buy', label: 'Buylist', href: '/collection/buylist', icon: 'cart' },
      ],
    },
    {
      label: 'Découvrir',
      items: [
        { key: 'build', label: 'Construire avec ma collection',
          href: '/collection/commandants', icon: 'sparkle' },
        { key: 'commander', label: 'Trouver un commandant pour une carte',
          href: '/cartes/commandant', icon: 'crown' },
        { key: 'unused', label: 'Explorer mes cartes inutilisées',
          href: '/collection/inutilisees', icon: 'compass' },
      ],
    },
  ];

  /** Les vues d'une rubrique, en tete de ses pages. `admin` : reservee. */
  const SECTIONS = {
    collection: {
      label: 'Ma collection',
      items: [
        { key: 'browse', label: 'Consulter', href: '/collection' },
        { key: 'add', label: 'Ajouter des cartes', href: '/collection/ajout' },
        { key: 'import', label: 'Importer', href: '/collection/import' },
        { key: 'themes', label: 'Collections à thème', href: '/collection/themes', admin: true },
      ],
    },
    decks: {
      label: 'Mes decks',
      items: [
        { key: 'browse', label: 'Consulter', href: '/decks' },
        { key: 'new', label: 'Créer', href: '/decks/nouveau' },
        { key: 'import', label: 'Importer', href: '/collection/import?type=deck' },
        { key: 'precons', label: 'Decks préconstruits', href: '/decks/precons' },
      ],
    },
    improve: {
      label: 'Améliorer un deck',
      items: [
        { key: 'analyse', label: 'Analyse', href: '/analyse#analyse' },
        { key: 'ajouter', label: 'Cartes à ajouter', href: '/analyse#ajouter' },
        { key: 'retirer', label: 'Cartes à retirer', href: '/analyse#retirer' },
        { key: 'nouveautes', label: 'Nouveautés', href: '/analyse#nouveautes' },
        { key: 'deplacements', label: 'Optimiser entre mes decks', href: '/decks/deplacements' },
      ],
    },
    commander: {
      label: 'Trouver un commandant',
      items: [
        { key: 'card', label: 'Pour une carte', href: '/cartes/commandant' },
        { key: 'collection', label: 'Avec ma collection', href: '/collection/commandants' },
        { key: 'swap', label: 'Pour remplacer un commandant', href: '/decks/commandant' },
      ],
    },
  };

  /* Sur telephone, l'amelioration d'un deck occupe la place centrale : c'est
     ce que l'application fait de plus que ranger des cartes. Le profil a rejoint
     l'en-tete, ou son avatar se reconnait. */
  const TABS = [
    { key: 'home', label: 'Accueil', href: '/', icon: 'home' },
    { key: 'collection', label: 'Collection', href: '/collection', icon: 'collection' },
    { key: 'improve', label: 'Améliorer', href: '/analyse', icon: 'chart', primary: true },
    { key: 'decks', label: 'Decks', href: '/decks', icon: 'decks' },
    { key: 'buy', label: 'Buylist', href: '/collection/buylist', icon: 'cart' },
  ];

  const isAdmin = (user) => Boolean(user && user.role === 'admin');

  /** « page » quand l'entree est la page ouverte, « true » quand on est dans
   *  une de ses vues : un lecteur d'ecran fait la difference. */
  const current = (href, active) => (!active ? ''
    : `aria-current="${href === location.pathname ? 'page' : 'true'}"`);

  function renderSidebar(active, user) {
    const groups = NAV_GROUPS.map((group) => `
      <div class="nav__group">
        ${group.label ? `<div class="nav__label">${esc(group.label)}</div>` : ''}
        ${group.items.map((item) => `
          <a class="nav__item" href="${item.href}" ${current(item.href, item.key === active)}>
            ${MM.icons[item.icon]}<span>${esc(item.label)}</span>
          </a>`).join('')}
      </div>`).join('');

    return `
      <a class="brand" href="/">
        <img class="brand__mark" src="/static/img/logo-emblem.webp" alt=""
             width="62" height="62">
        <span class="brand__name">ManaMind</span>
      </a>
      <nav class="nav" aria-label="Navigation principale">${groups}</nav>
      <div class="sidebar__foot">
        <a class="user-chip" href="/profil" ${current('/profil', active === 'profile')}>
          <span class="avatar" data-avatar>${esc(initials(user))}</span>
          <span class="grow truncate">
            <span class="small strong truncate" style="display:block">
              ${esc((user && (user.display_name || user.email)) || '')}
            </span>
            <span class="xs dim">Mon profil</span>
          </span>
        </a>
        ${isAdmin(user)
          ? `<a class="nav__item" href="/admin" ${current('/admin', active === 'admin')}
               >${MM.icons.shield}<span>Administration</span></a>`
          : ''}
        <button class="nav__item" id="mmLogout" type="button">
          ${MM.icons.logout}<span>Déconnexion</span>
        </button>
        <a class="sidebar__legal xs dim" href="/mentions-legales">Mentions légales</a>
      </div>`;
  }

  const initials = (user) => ((user && (user.display_name || user.email)) || '?')
    .trim().slice(0, 2).toUpperCase();

  function renderTabs(active) {
    return TABS.map((tab) => `
      <a class="tab ${tab.primary ? 'tab--primary' : ''}" href="${tab.href}"
         ${current(tab.href, tab.key === active)}>
        <span class="tab__icon">${MM.icons[tab.icon]}</span>
        <span class="tab__label">${esc(tab.label)}</span>
      </a>`).join('');
  }

  /** Les vues de la rubrique, en tete de page. La page peut intercepter le
   *  clic d'une vue qu'elle porte elle-meme : `data-sub` la nomme. */
  function renderSubnav(section, active, user) {
    const { label, items } = SECTIONS[section];
    return `
      <nav class="subnav" id="mmSubnav" aria-label="${esc(label)}">
        ${items.filter((item) => !item.admin || isAdmin(user)).map((item) => `
          <a class="subnav__item" href="${item.href}" data-sub="${item.key}"
             ${item.key === active ? 'aria-current="page"' : ''}>${esc(item.label)}</a>`).join('')}
      </nav>`;
  }

  /** Designe la vue affichee, sur les ecrans qui en portent plusieurs. */
  MM.setSubnav = function (key) {
    els('#mmSubnav .subnav__item').forEach((item) => {
      if (item.dataset.sub === key) {
        item.setAttribute('aria-current', 'page');
        showInRow(item);
      } else item.removeAttribute('aria-current');
    });
  };

  /** Amene un element dans la partie visible de sa rangee, sans toucher au
   *  defilement vertical de la page, que scrollIntoView emporterait. */
  function showInRow(item) {
    const row = item.parentElement;
    const left = item.offsetLeft - row.offsetLeft;
    if (left < row.scrollLeft || left + item.offsetWidth > row.scrollLeft + row.clientWidth) {
      row.scrollLeft = left - (row.clientWidth - item.offsetWidth) / 2;
    }
  }

  function showCurrentView() {
    const item = el('#mmSubnav [aria-current]');
    if (item) showInRow(item);
  }

  /**
   * Filet pose une fois par page : une illustration de carte qui n'arrive pas
   * est redemandee a Scryfall, qui la sert a partir de l'identifiant de
   * l'impression ou du nom exact.
   *
   * Il ne suffit pas de bien choisir l'URL au moment du rendu : celle que
   * porte le catalogue peut ne plus repondre, et les pages ne passent pas
   * toutes par MM.img. En capture sur le document, l'evenement `error` d'une
   * image est attrape d'ou qu'elle vienne. Deux reprises au plus, comptees sur
   * l'element : sans ce compteur, une URL durablement morte tournerait en
   * boucle.
   */
  function watchBrokenCardImages() {
    if (document.body.dataset.mmImgWatch === '1') return;
    document.body.dataset.mmImgWatch = '1';

    document.addEventListener('error', (event) => {
      const img = event.target;
      if (!img || img.tagName !== 'IMG') return;

      // L'identifiant se lit sur l'element quand MM.img a pose la vignette,
      // sinon dans l'URL du catalogue : .../normal/front/a/b/<id>.jpg
      const url = img.getAttribute('src') || '';
      const parDefaut = url.match(
        /cards\.scryfall\.io\/[^/]+\/[^/]+\/[^/]+\/[^/]+\/([0-9a-f-]{36})/i);
      const item = {
        scryfall_id: img.dataset.scryfall || (parDefaut ? parDefaut[1] : null),
        card_name: img.dataset.card || img.getAttribute('alt') || '',
      };
      const taille = url.includes('/small/') ? 'small' : 'normal';
      // Deux chances, dans cet ordre : l'impression exacte, puis le nom. Un
      // identifiant peut avoir disparu du cote de Scryfall alors que la carte,
      // elle, existe toujours.
      const etapes = [
        { scryfall_id: item.scryfall_id, card_name: '' },
        { scryfall_id: null, card_name: item.card_name },
      ];
      const deja = img.dataset.mmRetried ? Number(img.dataset.mmRetried) : 0;
      for (let etape = deja; etape < etapes.length; etape += 1) {
        const secours = MM.img.scryfall(etapes[etape], taille);
        if (!secours || secours === url) continue;
        img.dataset.mmRetried = String(etape + 1);
        img.src = secours;
        return;
      }
    }, true);
  }

  /**
   * Construit la coquille autour de #page et charge la session.
   *
   * @param {object} options
   *   title   nom de l'ecran, pour l'onglet et pour les lecteurs d'ecran
   *   nav     entree active du menu (cle de NAV_GROUPS, « profile » ou « admin »)
   *   section rubrique dont les vues s'affichent en tete ; celle de `nav` par
   *           defaut, « commander » pour une page de « Construire avec ma collection »
   *   sub     vue active de cette rubrique
   *   actions boutons d'ecran, en HTML
   *   back    page dont on vient, pour le bouton « Retour »
   * @returns {Promise<object|null>} l'utilisateur connecte
   */
  MM.boot = async function ({ title = '', nav = '', section = nav, sub = '',
                              actions = '', back = null } = {}) {
    const page = el('#page');
    if (!page) throw new Error('MM.boot : #page introuvable');

    watchBrokenCardImages();
    // Safari n'applique `:active` au doigt que si la page ecoute le toucher :
    // sans cela, une tuile que l'on touche n'y repondait pas.
    document.body.addEventListener('touchstart', () => {}, { passive: true });

    if (title && !document.title) document.title = `ManaMind — ${title}`;

    const user = MM.session.cached();

    const shell = node(`
      <div class="app">
        <aside class="sidebar" id="mmSidebar" aria-label="Menu"></aside>
        <div class="main">
          <header class="topbar">
            <button class="btn btn--ghost topbar__burger" id="mmBurger" type="button">
              ${MM.icons.menu}<span>Menu</span></button>
            <a class="topbar__profile" href="/profil" aria-label="Mon profil"
               ${current('/profil', nav === 'profile')}>
              <span class="avatar" data-avatar>${esc(initials(user))}</span></a>
          </header>
        </div>
      </div>`);

    document.body.insertBefore(shell, page);
    el('.main', shell).appendChild(page);
    page.classList.add('content');
    page.setAttribute('role', 'main');
    page.setAttribute('tabindex', '-1');
    liveHost(false);
    liveHost(true);

    // Au clavier, chaque page commencait par une dizaine de liens de menu.
    document.body.insertAdjacentHTML('afterbegin',
      '<a class="skip-link" href="#page">Aller au contenu</a>');
    // Suivre l'ancre ajoutait une entree d'historique : l'analyse d'un deck
    // changeait de vue, l'import perdait son etape, et « Retour » ne defaisait
    // que l'ancre.
    el('.skip-link').addEventListener('click', (event) => {
      event.preventDefault();
      page.focus();
    });

    // Le retour et les actions d'ecran vivent dans le contenu, ce qui permet a
    // la barre du haut de disparaitre partout sur grand ecran.
    if (back || actions) {
      page.insertAdjacentHTML('afterbegin', `
        <div class="page-head">
          ${back ? `<a class="btn btn--ghost btn--icon" href="${esc(back)}" id="mmBack"
                       aria-label="Retour">${MM.icons.back}</a>` : ''}
          <div class="topbar__actions" id="mmTopActions">${actions}</div>
        </div>`);
    }
    // Revenir par le bouton de la page rend la liste telle qu'on l'a quittee,
    // filtres et position compris, au lieu de la rouvrir a neuf.
    const backLink = el('#mmBack', page);
    if (backLink) {
      backLink.addEventListener('click', (event) => {
        let from = null;
        try { from = new URL(document.referrer); } catch { /* arrivee directe */ }
        if (from && from.origin === location.origin && from.pathname === backLink.pathname
            && history.length > 1) {
          event.preventDefault();
          history.back();
        }
      });
    }
    if (SECTIONS[section]) {
      page.insertAdjacentHTML('afterbegin', renderSubnav(section, sub, user));
      showCurrentView();
      // La police du site, plus large que celle d'attente, pousse la vue
      // designee hors de la rangee.
      document.fonts.ready.then(showCurrentView);
    }
    // Un titre de niveau 1 par page : c'est par lui qu'un lecteur d'ecran sait
    // ou il est. Les ecrans qui n'en montrent pas en gardent un invisible.
    if (title && !el('h1', page)) {
      page.insertAdjacentHTML('afterbegin', `<h1 class="sr-only">${esc(title)}</h1>`);
    }

    const bottombar = node(`<nav class="bottombar" aria-label="Navigation">${renderTabs(nav)}</nav>`);
    document.body.appendChild(bottombar);

    const sidebar = el('#mmSidebar', shell);
    sidebar.innerHTML = renderSidebar(nav, user);
    MM.cardZoom.mount(sidebar);

    // ── Tiroir sur petit ecran ────────────────────────────────────────────
    //
    // Sous 860 px la barre laterale sort de l'ecran par une transformation.
    // Elle reste pourtant dans le document : au clavier, Tab y entrait et
    // parcourait une dizaine de liens invisibles avant de revenir a la page, et
    // les lecteurs d'ecran les annoncaient tous. `inert` la retire des deux
    // tant qu'elle est fermee — et seulement dans cet etat, puisque au-dessus
    // de 860 px c'est la navigation principale.
    const burger = el('#mmBurger', shell);
    const petitEcran = window.matchMedia('(max-width: 860px)');
    let scrim = null;
    let relacherTiroir = null;

    function ajusterInert() {
      const ferme = sidebar.dataset.open !== 'true';
      if (petitEcran.matches && ferme) sidebar.setAttribute('inert', '');
      else sidebar.removeAttribute('inert');
    }

    const closeDrawer = (rendreLeFocus = true) => {
      if (sidebar.dataset.open !== 'true') return;
      sidebar.dataset.open = 'false';
      if (scrim) { scrim.remove(); scrim = null; }
      libererFond();
      if (relacherTiroir) {
        // Le focus ne revient au burger que si l'on ferme sur place : quand on
        // suit un lien du menu, la page change et le rendre n'a pas de sens.
        relacherTiroir(rendreLeFocus);
        relacherTiroir = null;
      }
      ajusterInert();
      burger.setAttribute('aria-expanded', 'false');
    };

    const openDrawer = () => {
      sidebar.dataset.open = 'true';
      ajusterInert();
      burger.setAttribute('aria-expanded', 'true');
      scrim = node('<div class="scrim"></div>');
      scrim.addEventListener('click', () => closeDrawer());
      document.body.appendChild(scrim);
      bloquerFond();
      relacherTiroir = trapFocus(sidebar);
      const premier = focusables(sidebar)[0];
      if (premier) premier.focus();
    };

    burger.setAttribute('aria-controls', 'mmSidebar');
    burger.setAttribute('aria-expanded', 'false');
    burger.addEventListener('click', () => {
      if (sidebar.dataset.open === 'true') closeDrawer();
      else openDrawer();
    });

    // Suivre un lien ferme le tiroir : sur un lien qui ramene a la page
    // courante, il serait sinon reste ouvert par-dessus.
    sidebar.addEventListener('click', (event) => {
      if (event.target.closest('a[href], button:not(.zoom__btn)')) closeDrawer(false);
    });

    petitEcran.addEventListener('change', () => {
      // Elargir la fenetre rend la barre visible en place : le tiroir n'a plus
      // lieu d'etre, et son voile resterait sur un ecran qui n'en veut plus.
      if (!petitEcran.matches) closeDrawer(false);
      ajusterInert();
    });
    ajusterInert();

    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDrawer(); });

    const bindLogout = () => {
      const button = el('#mmLogout');
      if (button) button.addEventListener('click', () => MM.session.logout());
    };
    bindLogout();

    // Verification reseau : rafraichit l'affichage si la session a change
    let fresh = null;
    try {
      fresh = await MM.session.load();
    } catch (error) {
      if (leaving) return null;
      // La session en memoire suffit a ouvrir la page : chaque route verifie la
      // vraie. Sans elle, il n'y a rien a montrer, et il faut le dire plutot
      // que de rester sur des formes grises.
      if (user) return user;
      els(':scope > :not(#mmSubnav, h1.sr-only)', page).forEach((item) => item.remove());
      page.insertAdjacentHTML('beforeend', MM.failure(error.message));
      el('[data-act="retry"]', page).addEventListener('click', () => location.reload());
      return null;
    }
    if (fresh && (!user || fresh.display_name !== user.display_name || fresh.role !== user.role)) {
      sidebar.innerHTML = renderSidebar(nav, fresh);
      els('[data-avatar]').forEach((avatar) => { avatar.textContent = initials(fresh); });
      if (SECTIONS[section]) {
        const active = el('#mmSubnav [aria-current]');
        el('#mmSubnav').outerHTML = renderSubnav(section, active ? active.dataset.sub : sub, fresh);
        showCurrentView();
      }
      bindLogout();
      MM.cardZoom.mount(sidebar);
    }
    if (fresh) MM.decorateAvatar();
    return fresh;
  };

  /** Nomme l'ecran d'apres ce qu'il montre — un deck, un commandant — une fois
   *  ses donnees arrivees. */
  MM.setTitle = function (title) {
    document.title = `ManaMind — ${title}`;
    const heading = el('#page > h1.sr-only');
    if (heading) heading.textContent = title;
  };

  /* ══ Filtres ═══════════════════════════════════════════════════════════ */

  /**
   * Filtres d'une liste : en place sur grand ecran, dans une feuille au bas de
   * l'ecran sur telephone, ou ils repoussaient la liste hors de vue.
   *
   * La page garde ses groupes de filtres et leurs ecoutes : ce composant les
   * deplace dans la feuille et les remet en place. Il ajoute ce que chaque
   * ecran n'avait pas ou refaisait a sa facon — le nombre de filtres actifs,
   * leur rappel en pastilles qu'on retire une a une, la remise a zero, et le
   * nombre de resultats avant de refermer.
   *
   * @param {object} options
   *   panel   {HTMLElement} les groupes de filtres, dans la page
   *   trigger {HTMLElement} le bouton « Filtres », deja dans la page
   *   recap   {HTMLElement} ou rappeler les filtres actifs
   *   list    {HTMLElement} la liste filtree, ramenee en vue si elle a change
   *   fold    {boolean}     sur grand ecran, le bouton replie le panneau
   *   title   {string}      titre de la feuille
   *   active  {() => Array<{label: string, clear: Function}>}
   *   reset   {() => void}  leve tous les filtres
   *   count   {() => number|null} resultats, ou null tant qu'on l'ignore
   *   unit    {string[]}    ce que l'on filtre, au singulier et au pluriel
   * @returns {{refresh: Function}} a appeler apres chaque changement
   */
  MM.filters = function ({ panel, trigger, recap, list = null, fold = false,
                           title = 'Filtres', active, reset, count = () => null,
                           unit = ['carte', 'cartes'] }) {
    const small = window.matchMedia('(max-width: 860px)');
    const anchor = document.createComment('filtres');
    let sheet = null;
    let changed = false;
    let shownChips = null;

    panel.classList.add('filters-panel');
    trigger.classList.add('filters-open');
    trigger.classList.toggle('filters-open--small', !fold);
    trigger.innerHTML = `${MM.icons.filter}<span>Filtres</span>
      <span class="filters-open__count" hidden></span>`;
    trigger.setAttribute('aria-expanded', 'false');
    if (fold) panel.hidden = true;
    recap.classList.add('filters-recap');

    function openSheet() {
      changed = false;
      panel.before(anchor);
      panel.hidden = false;
      trigger.setAttribute('aria-expanded', 'true');
      sheet = MM.modal({
        title, body: panel, focusBox: true,
        footer: `<button class="btn" type="button" data-filters-reset>Réinitialiser</button>
          <button class="btn btn--primary" type="button" data-close data-filters-show></button>`,
        onClose() {
          sheet = null;
          anchor.replaceWith(panel);
          panel.hidden = fold;
          trigger.setAttribute('aria-expanded', 'false');
          // La liste a change sous la feuille : on en montre le debut. Sinon,
          // la page n'a pas bouge.
          if (changed && list && list.getBoundingClientRect().top < 0) {
            list.scrollIntoView({ block: 'start' });
          }
        },
      });
      el('[data-filters-reset]', sheet.root).addEventListener('click', reset);
      refresh();
      changed = false;
    }

    trigger.addEventListener('click', () => {
      if (small.matches) { openSheet(); return; }
      if (!fold) return;
      panel.hidden = !panel.hidden;
      trigger.setAttribute('aria-expanded', String(!panel.hidden));
    });

    // Le bouton « Filtres » n'existe pas sur grand ecran : la lecture reprend
    // alors au premier reglage, plutot que d'etre renvoyee en haut de page.
    const leaveRecap = () => (trigger.offsetParent ? trigger
      : el('button, select, input', panel) || trigger).focus();

    recap.addEventListener('click', (event) => {
      if (event.target.closest('[data-filters-reset]')) {
        reset();
        leaveRecap();
        return;
      }
      const chip = event.target.closest('[data-clear]');
      if (!chip) return;
      const at = Number(chip.dataset.clear);
      const found = active()[at];
      if (found) found.clear();
      // La pastille cliquee n'existe plus : le focus passe a sa voisine.
      const next = els('[data-clear]', recap);
      if (next.length) next[Math.min(at, next.length - 1)].focus();
      else leaveRecap();
    });

    // Elargir la fenetre rend les filtres a la page : la feuille n'a plus lieu
    // d'etre.
    small.addEventListener('change', () => { if (!small.matches && sheet) sheet.close(); });

    function refresh() {
      changed = true;
      const filters = active();
      const badge = el('.filters-open__count', trigger);
      badge.hidden = !filters.length;
      badge.textContent = filters.length;
      trigger.setAttribute('aria-label', filters.length
        ? `Filtres, ${MM.fmt.plural(filters.length, 'actif', 'actifs')}` : 'Filtres');

      recap.hidden = !filters.length;
      const chips = filters.map((filter, index) => `
        <button class="chip" type="button" data-clear="${index}"
                aria-label="Retirer le filtre ${esc(filter.label)}"
          >${esc(filter.label)}${MM.icons.close}</button>`).join('')
        + (filters.length > 1 ? `<button class="btn btn--ghost btn--sm" type="button"
             data-filters-reset>Tout effacer</button>` : '');
      // Identique, le rappel n'est pas reecrit : la pastille qui a le focus le
      // perdait a l'arrivee de la liste.
      if (chips !== shownChips) recap.innerHTML = chips;
      shownChips = chips;

      if (!sheet) return;
      const total = count();
      el('[data-filters-show]', sheet.root).textContent = total == null
        ? 'Afficher les résultats'
        : (total ? `Afficher ${MM.fmt.plural(total, ...unit)}` : 'Aucun résultat');
    }

    refresh();
    changed = false;
    return { refresh };
  };

  /* ══ Onglets ═══════════════════════════════════════════════════════════ */

  /**
   * Rangee d'onglets : les fleches passent de l'un a l'autre, Tab va droit au
   * contenu, et le panneau dit quel onglet le commande.
   *
   *   <div class="view-tabs" role="tablist" aria-label="Vues">
   *     <button class="view-tab" type="button" data-tab="owned">Possedees</button>
   *   </div>
   *
   * @param {HTMLElement} host la rangee ; chaque onglet porte data-tab
   * @param {object} options
   *   panel    {HTMLElement} ce que montrent les onglets
   *   onSelect {(key: string) => void}
   * @returns {{select: Function}} select(key, { focus }) change d'onglet
   */
  MM.tabs = function (host, { panel, onSelect }) {
    const tabs = () => els('[data-tab]', host);
    host.setAttribute('role', 'tablist');
    tabs().forEach((tab) => {
      tab.setAttribute('role', 'tab');
      if (!tab.id) tab.id = `tab-${tab.dataset.tab}`;
      if (panel) {
        if (!panel.id) panel.id = 'tabPanel';
        tab.setAttribute('aria-controls', panel.id);
      }
    });
    if (panel) panel.setAttribute('role', 'tabpanel');

    function select(key, { focus = false } = {}) {
      const chosen = tabs().find((tab) => tab.dataset.tab === key) || tabs()[0];
      tabs().forEach((tab) => {
        tab.setAttribute('aria-selected', String(tab === chosen));
        tab.tabIndex = tab === chosen ? 0 : -1;
      });
      showInRow(chosen);
      if (panel) panel.setAttribute('aria-labelledby', chosen.id);
      if (focus) chosen.focus();
      onSelect(chosen.dataset.tab);
    }

    host.addEventListener('click', (event) => {
      const tab = event.target.closest('[data-tab]');
      if (tab) select(tab.dataset.tab);
    });
    host.addEventListener('keydown', (event) => {
      const list = tabs();
      const at = list.indexOf(document.activeElement);
      const next = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: -1 }[event.key];
      if (at < 0 || next === undefined) return;
      event.preventDefault();
      select(list[(next + list.length) % list.length].dataset.tab, { focus: true });
    });
    return { select };
  };

  /* Le clavier virtuel recouvre le bas de l'ecran sans reduire la fenetre : une
     feuille calee en bas y perdait son bouton. La hauteur qu'il mange est
     donnee aux styles. Un zoom a deux doigts reduit aussi la zone visible, sans
     rien recouvrir : il est ecarte. */
  if (window.visualViewport) {
    const view = window.visualViewport;
    const follow = () => {
      const hidden = view.scale > 1.01 ? 0
        : Math.max(0, window.innerHeight - view.height - view.offsetTop);
      document.documentElement.style.setProperty('--keyboard', `${Math.round(hidden)}px`);
    };
    view.addEventListener('resize', follow);
    view.addEventListener('scroll', follow);
  }

  /* ══ Adresse d'un ecran ════════════════════════════════════════════════ */

  /**
   * Les reglages d'un ecran, lus et ecrits dans son adresse : un retour, un
   * rechargement ou un lien partage retrouvent la meme liste.
   *
   *   const DEFAULTS = { sort: 'name', colors: [] };
   *   const state = MM.urlState.read(DEFAULTS);
   *   MM.urlState.write(state, DEFAULTS);   // apres chaque changement
   *
   * Une valeur vide ou egale a son defaut n'encombre pas l'adresse. L'ancre et
   * les parametres que l'ecran ne declare pas sont laisses tels quels.
   */
  MM.urlState = {
    read(defaults) {
      const params = new URLSearchParams(location.search);
      return Object.fromEntries(Object.entries(defaults).map(([key, initial]) => {
        const raw = params.get(key);
        if (Array.isArray(initial)) {
          return [key, raw === null ? [...initial] : raw.split(',').filter(Boolean)];
        }
        return [key, raw === null ? initial : raw];
      }));
    },
    write(values, defaults) {
      const url = new URL(location.href);
      Object.entries(defaults).forEach(([key, initial]) => {
        const shown = [].concat(values[key] ?? '').join(',');
        if (shown && shown !== [].concat(initial).join(',')) url.searchParams.set(key, shown);
        else url.searchParams.delete(key);
      });
      history.replaceState(history.state, '', url);
    },
  };

  /* ══ Position de lecture ═══════════════════════════════════════════════ */

  const REFRESHED_KEY = 'mm_refreshed';
  /** Retient la position de l'ecran, s'il en a une a retrouver (MM.place). */
  let keepPlace = () => null;

  /* « Precedent » rend souvent la page telle qu'on l'a quittee, sans la
     recharger : ses filtres et sa position sont justes, ses quantites datent
     d'avant ce qui a ete change ailleurs. On ne la relit que dans ce cas, et a
     la meme place. */
  let seen = stamp();
  window.addEventListener('pagehide', () => { seen = stamp(); });
  window.addEventListener('pageshow', (event) => {
    if (!event.persisted || stamp() === seen) return;
    const key = keepPlace();
    try { if (key) sessionStorage.setItem(REFRESHED_KEY, key); } catch { /* sans stockage */ }
    location.reload();
  });

  /**
   * Retrouve une liste telle qu'on l'a quittee quand on y revient par
   * « Precedent ». Le navigateur ne le peut pas : au moment ou il replace la
   * page, la liste n'est pas encore chargee.
   *
   *   const place = MM.place(() => ({ count: state.offset }));
   *   ... charger place.saved?.count elements ...
   *   place.restore();
   *
   * @param {() => object} extra ce que la page veut retrouver en plus de la position
   */
  MM.place = function (extra = () => ({})) {
    const key = () => `mm_place:${location.pathname}${location.search}`;
    let saved = null;
    const entry = performance.getEntriesByType('navigation')[0];
    let back = Boolean(entry && entry.type === 'back_forward');
    try {
      back = back || sessionStorage.getItem(REFRESHED_KEY) === key();
      sessionStorage.removeItem(REFRESHED_KEY);
      if (back) saved = JSON.parse(sessionStorage.getItem(key()));
    } catch { /* stockage refuse ou illisible : la page s'ouvre en haut */ }
    keepPlace = () => {
      try {
        sessionStorage.setItem(key(), JSON.stringify({ ...extra(), y: window.scrollY }));
        return key();
      } catch { return null; /* sans stockage, la page s'ouvre en haut */ }
    };
    window.addEventListener('pagehide', keepPlace);
    return {
      // Ne vaut que pour la premiere liste : la suivante repart d'une page.
      get saved() { return saved; },
      restore() {
        if (saved && saved.y) window.scrollTo(0, saved.y);
        saved = null;
      },
    };
  };

  /** Coin haut droit de la fenetre, ou se tient le zoom des cartes. */
  function corner() {
    let host = el('#mmCorner');
    if (!host) {
      host = node('<div class="corner" id="mmCorner" role="region" aria-label="Affichage"></div>');
      document.body.appendChild(host);
    }
    return host;
  }

  /* ══ Zoom des cartes ═══════════════════════════════════════════════════ */

  // Le reglage agrandit ou reduit les vignettes de toutes les grilles de
  // cartes, par la variable --card-zoom. Il est retenu dans le profil, et
  // recopie sur l'appareil : la page s'affiche d'emblee a la bonne taille,
  // sans attendre la reponse du serveur.
  const ZOOM_KEY = '_mm_card_zoom';
  const ZOOM_MIN = 50;
  const ZOOM_MAX = 200;
  const ZOOM_STEP = 10;
  let zoomSave = null;

  MM.cardZoom = {
    value: 100,

    apply(value) {
      const zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN,
        Math.round((Number(value) || 100) / ZOOM_STEP) * ZOOM_STEP));
      this.value = zoom;
      document.documentElement.style.setProperty('--card-zoom', String(zoom / 100));
      try { localStorage.setItem(ZOOM_KEY, String(zoom)); } catch { /* sans stockage */ }
      document.querySelectorAll('[data-zoom-value]').forEach((label) => {
        label.textContent = `Zoom ${zoom} %`;
      });
      // data-zoom nomme aussi les miniatures a agrandir (« Dans quel
      // commandant ») : seuls les boutons du reglage sont vises.
      document.querySelectorAll('.zoom__btn[data-zoom]').forEach((button) => {
        button.disabled = button.dataset.zoom === '-' ? zoom <= ZOOM_MIN : zoom >= ZOOM_MAX;
      });
      return zoom;
    },

    /** Un cran de plus ou de moins, enregistre apres une courte pause : une
     *  rafale de clics ne part qu'en une seule ecriture. */
    step(direction) {
      const zoom = this.apply(this.value + direction * ZOOM_STEP);
      clearTimeout(zoomSave);
      zoomSave = setTimeout(() => {
        MM.api.put('/api/profile/card-zoom', { zoom })
          .catch((err) => MM.toast.error(err.message));
      }, 400);
    },

    control() {
      return `<div class="zoom" role="group" aria-label="Taille des cartes">
        <button class="zoom__btn" type="button" data-zoom="-"
                aria-label="Réduire les cartes">−</button>
        <span class="zoom__label" data-zoom-value aria-live="polite">Zoom ${this.value} %</span>
        <button class="zoom__btn" type="button" data-zoom="+"
                aria-label="Agrandir les cartes">+</button>
      </div>`;
    },

    /** Pose le reglage dans le coin haut droit et dans le menu lateral, puis
     *  reprend la valeur du profil, qui fait foi d'un appareil a l'autre. */
    mount(sidebar) {
      const host = corner();
      if (!el('.zoom', host)) host.insertAdjacentHTML('afterbegin', this.control());
      if (sidebar && !el('.zoom', sidebar)) {
        el('.sidebar__foot', sidebar)?.insertAdjacentHTML('afterbegin', this.control());
      }
      if (!this.bound) {
        this.bound = true;
        document.addEventListener('click', (event) => {
          const button = event.target.closest('.zoom__btn[data-zoom]');
          if (button) this.step(button.dataset.zoom === '+' ? 1 : -1);
        });
      }
      this.apply(this.value);
      MM.api.get('/api/profile/card-zoom')
        .then((data) => { if (!zoomSave) this.apply(data.zoom); })
        .catch(() => { /* la valeur de l'appareil reste */ });
    },
  };

  try {
    MM.cardZoom.apply(localStorage.getItem(ZOOM_KEY) || 100);
  } catch { MM.cardZoom.apply(100); }

  /** Remplace les initiales par la carte fetiche du profil, si elle existe. */
  MM.decorateAvatar = async function () {
    try {
      const data = await MM.api.get('/api/profile');
      const art = data.profile && data.profile.avatar_scryfall_id;
      if (art) {
        els('[data-avatar]').forEach((avatar) => {
          avatar.innerHTML = `<img src="${esc(MM.scryfallArt(art))}" alt="">`;
        });
      }
      MM.profile = data.profile;
    } catch { /* l'avatar en initiales reste valable */ }
  };

  /** URL de l'illustration a partir d'un identifiant Scryfall. */
  MM.scryfallArt = function (scryfallId, kind = 'art_crop') {
    if (!scryfallId) return '';
    const a = scryfallId[0];
    const b = scryfallId[1];
    return `https://cards.scryfall.io/${kind}/front/${a}/${b}/${scryfallId}.jpg`;
  };

  /* ══ Autocompletion de cartes ══════════════════════════════════════════ */

  /**
   * Attache une autocompletion de noms de cartes a un champ texte.
   * @param {HTMLInputElement} input
   * @param {(card:object)=>void} onPick
   */
  let autocompleteSeq = 0;

  MM.autocomplete = function (input, onPick, { minChars = 2 } = {}) {
    const wrap = input.closest('.autocomplete') || input.parentElement;
    wrap.classList.add('autocomplete');
    let list = null;
    let items = [];
    let cursor = -1;

    // Le champ se declare comme une liste a completer : sans ces attributs, un
    // lecteur d'ecran ne signale ni l'ouverture de la liste, ni la proposition
    // en cours — le clavier la parcourt sans que rien ne soit annonce.
    const listId = `mmAcList${(autocompleteSeq += 1)}`;
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-expanded', 'false');
    input.setAttribute('aria-controls', listId);
    // Une completion se valide a la main : la correction automatique du
    // telephone reecrivait les noms de cartes anglais pendant la frappe.
    if (!input.hasAttribute('autocapitalize')) input.setAttribute('autocapitalize', 'off');
    if (!input.hasAttribute('autocorrect')) input.setAttribute('autocorrect', 'off');
    if (!input.hasAttribute('spellcheck')) input.setAttribute('spellcheck', 'false');

    function close() {
      // Une recherche en attente ou en route ne doit pas rouvrir la liste
      // refermee : Entree validee avant elle la laissait reparaitre.
      lastQuery += 1;
      if (list) { list.remove(); list = null; }
      items = []; cursor = -1;
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
    }

    function open(results) {
      close();
      if (!results.length) return;
      items = results;
      list = node(`<div class="autocomplete__list" role="listbox" id="${listId}"></div>`);
      results.forEach((card, index) => {
        const image = card.image_small || card.image_normal;
        const button = node(`
          <button type="button" class="autocomplete__item" role="option" tabindex="-1"
                  id="${listId}o${index}" data-index="${index}" aria-selected="false">
            ${image ? `<img src="${esc(image)}" alt="" loading="lazy">` : ''}
            <span class="grow truncate">${esc(card.name || card.card_name)}${
              card.printed_name && card.printed_name !== card.name
                ? ` <span class="dim">${esc(card.printed_name)}</span>` : ''}</span>
            ${MM.gameChanger(card)}
            ${card.set_code ? `<span class="xs dim">${esc(String(card.set_code).toUpperCase())}</span>` : ''}
          </button>`);
        button.addEventListener('click', () => {
          onPick(card);
          close();
          MM.recall.save(card.name || card.card_name);
        });
        list.appendChild(button);
      });
      wrap.appendChild(list);
      // Le rappel des recherches a pu designer sa propre liste entre-temps.
      input.setAttribute('aria-controls', listId);
      input.setAttribute('aria-expanded', 'true');
    }

    function highlight(next) {
      if (!list) return;
      const options = els('.autocomplete__item', list);
      if (!options.length) return;
      cursor = (next + options.length) % options.length;
      options.forEach((option, index) =>
        option.setAttribute('aria-selected', index === cursor ? 'true' : 'false'));
      options[cursor].scrollIntoView({ block: 'nearest' });
      // Le focus reste dans le champ : c'est cet attribut qui dit au lecteur
      // d'ecran quelle proposition est sous le curseur.
      input.setAttribute('aria-activedescendant', options[cursor].id);
    }

    // Numero de la derniere recherche lancee. Les reponses n'arrivent pas
    // dans l'ordre : celle d'un debut de saisie (« tor ») peut revenir apres
    // celle du mot entier et la remplacer, montrant des cartes sans rapport
    // avec ce qui est tape. Seule la derniere a le droit de s'afficher.
    let lastQuery = 0;

    const search = debounce(async (term, query) => {
      if (query !== lastQuery) return;
      try {
        const data = await MM.api.get(
          `/api/v2/cards/suggest?q=${encodeURIComponent(term)}&limit=8`);
        if (query !== lastQuery || input.value.trim() !== term) return;
        open((data && data.cards) || []);
      } catch {
        if (query === lastQuery) close();
      }
    }, 180);

    input.addEventListener('input', () => {
      const term = input.value.trim();
      if (term.length < minChars) {
        // Une reponse encore en route ne doit pas rouvrir la liste.
        lastQuery += 1;
        return close();
      }
      search(term, (lastQuery += 1));
    });

    input.addEventListener('keydown', (event) => {
      if (!list) return;
      if (event.key === 'ArrowDown') { event.preventDefault(); highlight(cursor + 1); }
      else if (event.key === 'ArrowUp') { event.preventDefault(); highlight(cursor - 1); }
      else if (event.key === 'Enter' && cursor >= 0) {
        event.preventDefault();
        MM.recall.save(items[cursor].name || items[cursor].card_name);
        onPick(items[cursor]);
        close();
      } else if (event.key === 'Escape') {
        event.preventDefault();
        close();
      } else if (event.key === 'Tab') close();
    });

    document.addEventListener('click', (event) => {
      if (!wrap.contains(event.target)) close();
    });

    return { close };
  };

  /* ══ Recherches recentes ══════════════════════════════════════════════ */

  /* Les cinq dernieres recherches, communes a tout le site, proposees quand on
     entre dans un champ de recherche vide. Elles suivent le profil d'un
     appareil a l'autre ; la copie locale les montre sans attendre le serveur.
     Un champ de recherche se reconnait a type="search", ou a data-recall pour
     ceux qui gardent type="text" (le navigateur ajoute sinon sa croix). */
  const RECALL_KEY = '_mm_recent_searches';
  const RECALL_MAX = 5;
  const RECALL_FIELDS = 'input[type="search"], input[data-recall]';
  let recallList = null;
  let recallInput = null;
  let recallCursor = -1;

  MM.recall = {
    terms: (() => {
      try { return JSON.parse(localStorage.getItem(RECALL_KEY)) || []; } catch { return []; }
    })(),
    loaded: false,

    keep(terms) {
      this.terms = terms.slice(0, RECALL_MAX);
      try { localStorage.setItem(RECALL_KEY, JSON.stringify(this.terms)); } catch { /* sans stockage */ }
    },

    load() {
      if (this.loaded) return;
      this.loaded = true;
      MM.api.get('/api/profile/recent-searches')
        .then((data) => {
          this.keep(data.searches || []);
          // Arrivee apres le clic, sur un appareil neuf : le champ encore
          // vise montre la liste qu'il n'avait pas pu montrer.
          const input = recallField(document.activeElement);
          if (input && !recallList) showRecall(input, true);
        })
        .catch(() => { /* la copie locale reste */ });
    },

    hide: () => hideRecall(),

    save(term) {
      const value = String(term || '').replace(/\s+/g, ' ').trim();
      if (value.length < 2) return;
      const key = value.toLowerCase();
      this.keep([value, ...this.terms.filter((t) => t.toLowerCase() !== key)]);
      MM.api.post('/api/profile/recent-searches', { term: value })
        .then((data) => this.keep(data.searches || this.terms))
        .catch(() => { /* retenue sur cet appareil, faute de mieux */ });
    },
  };

  function hideRecall() {
    if (recallList) recallList.remove();
    if (recallInput) {
      recallInput.setAttribute('aria-expanded', 'false');
      recallInput.removeAttribute('aria-activedescendant');
    }
    recallList = null;
    recallInput = null;
    recallCursor = -1;
  }

  /** Fleches haut et bas : le focus reste dans le champ, comme pour la
   *  completion d'une carte. */
  function moveRecall(step) {
    const options = els('.autocomplete__item', recallList);
    recallCursor = recallCursor < 0 && step < 0
      ? options.length - 1
      : (recallCursor + step + options.length) % options.length;
    options.forEach((option, index) =>
      option.setAttribute('aria-selected', String(index === recallCursor)));
    options[recallCursor].scrollIntoView({ block: 'nearest' });
    recallInput.setAttribute('aria-activedescendant', options[recallCursor].id);
  }

  /** typed : appel venu de la frappe, qui ferme la liste des qu'il y a du
   *  texte. Au clic, la liste s'ouvre meme sur un champ rempli, sans repeter
   *  ce qu'il contient deja. */
  function showRecall(input, typed = false) {
    const current = input.value.trim().toLowerCase();
    const terms = MM.recall.terms.filter((term) => term.toLowerCase() !== current);
    if ((typed && current) || !terms.length) return hideRecall();
    // La liste de completion d'une carte a la priorite : elle repond a la frappe.
    const wrap = input.closest('.autocomplete') || input.parentElement;
    if (el('.autocomplete__list:not(.recall)', wrap)) return hideRecall();
    if (recallInput === input && recallList) return;
    hideRecall();
    wrap.classList.add('autocomplete');
    recallInput = input;
    recallList = node(`
      <div class="autocomplete__list recall" role="listbox" id="mmRecall"
           aria-label="Recherches récentes">
        <p class="recall__head" role="presentation">Recherches récentes</p>
        ${terms.map((term, index) => `
          <button type="button" class="autocomplete__item" role="option" tabindex="-1"
                  id="mmRecallO${index}" aria-selected="false"
                  data-recall-term="${esc(term)}" title="Relancer « ${esc(term)} »">
            <span class="recall__icon">${MM.icons.history}</span>
            <span class="grow truncate">${esc(term)}</span>
          </button>`).join('')}
      </div>`);
    // Le clic ne doit pas faire perdre le champ avant d'etre lu.
    recallList.addEventListener('mousedown', (event) => event.preventDefault());
    recallList.addEventListener('click', (event) => {
      const item = event.target.closest('[data-recall-term]');
      if (!item) return;
      const term = item.dataset.recallTerm;
      hideRecall();
      input.value = term;
      input.focus();
      // Rejouer la saisie puis Entree : les filtres a la frappe repondent a
      // la premiere, les recherches lancees au clavier a la seconde.
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
      MM.recall.save(term);
    });
    wrap.appendChild(recallList);
    // Un champ de recherche simple n'annonce pas de liste : il lui faut ce role.
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', 'mmRecall');
    input.setAttribute('aria-expanded', 'true');
  }

  const recallField = (target) =>
    target instanceof HTMLInputElement && target.matches(RECALL_FIELDS) ? target : null;

  document.addEventListener('focusin', (event) => {
    const input = recallField(event.target);
    if (!input) return;
    // L'historique du navigateur doublerait le notre, dans un autre style.
    if (!input.hasAttribute('autocomplete')) input.setAttribute('autocomplete', 'off');
    MM.recall.load();
    showRecall(input);
  });
  document.addEventListener('click', (event) => {
    const input = recallField(event.target);
    if (input) { showRecall(input); return; }
    if (recallList && !recallList.contains(event.target)) hideRecall();
  });
  document.addEventListener('focusout', (event) => {
    if (recallField(event.target) === recallInput) hideRecall();
  });
  document.addEventListener('input', (event) => {
    const input = recallField(event.target);
    if (input) showRecall(input, true);
  });
  // Entree et la sortie d'un champ modifie valent recherche faite : un filtre
  // a la frappe n'a pas d'autre fin que de quitter le champ.
  document.addEventListener('keydown', (event) => {
    const input = recallField(event.target);
    if (!input) return;
    if (recallList && recallInput === input) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        moveRecall(event.key === 'ArrowDown' ? 1 : -1);
        return;
      }
      if (event.key === 'Enter' && recallCursor >= 0) {
        // Avant la page, qui lancerait sa recherche sur l'ancien texte.
        event.preventDefault();
        event.stopPropagation();
        els('.autocomplete__item', recallList)[recallCursor].click();
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault();
        hideRecall();
        return;
      }
    }
    if (event.key === 'Enter' && event.isTrusted) MM.recall.save(input.value);
  }, true);
  document.addEventListener('change', (event) => {
    const input = recallField(event.target);
    if (input) MM.recall.save(input.value);
  });

  /* ══ Liens marchands ═══════════════════════════════════════════════════ */

  MM.market = {
    /** RELIC-TRADE : proposer la carte a la vente. */
    sell: (name) =>
      'https://relictrade.gg/en/recherche?q=' + encodeURIComponent(name || ''),

    /** Cardmarket : offres d'achat. Aucune URL de fiche n'est stockee en base,
     *  la recherche par nom est donc le seul lien qui ne casse jamais. */
    buy: (name) =>
      'https://www.cardmarket.com/fr/Magic/Products/Search?searchString='
      + encodeURIComponent(name || ''),

    /** Cardmarket : la fiche d'une edition precise, par son numero de produit
     *  — le lien que Scryfall emploie. Sans numero, la recherche par nom. */
    buyEdition: (productId, name) => (productId
      ? `https://www.cardmarket.com/fr/Magic/Products?idProduct=${encodeURIComponent(productId)}`
      : MM.market.buy(name)),
  };

  /* ══ Disponibilite ═════════════════════════════════════════════════════
   *
   * Le statut d'une carte se decide une seule fois, cote serveur
   * (src/manamind/disponibilite.py). Ce bloc lui donne ses mots, son
   * pictogramme et sa couleur, les memes sur tous les ecrans.
   *
   * Deux regles :
   *   - une reponse sans statut n'affiche rien : ecrire « Non possedee » la ou
   *     l'on n'en sait rien serait une fausse information ;
   *   - la couleur ne porte jamais le sens a elle seule : chaque repere a son
   *     pictogramme et son libelle.
   */

  const AVAILABILITY = {
    free: { label: 'Disponible', icon: 'check', tone: 'ok',
      hint: 'Il vous en reste au moins un exemplaire qu’aucun deck n’utilise.' },
    taken: { label: 'Déjà utilisée', icon: 'layers', tone: 'info',
      hint: 'Vous la possédez, mais vos decks utilisent tous vos exemplaires.' },
    assumed: { label: 'À vérifier', icon: 'help', tone: 'warn',
      hint: 'Supposée disponible : elle sort en commune ou peu commune dans une extension '
        + 'que vous avez ouverte. Elle n’est pas enregistrée dans votre collection.' },
    missing: { label: 'Non possédée', icon: 'absent', tone: 'muted',
      hint: 'Aucun exemplaire dans votre collection.' },
    unknown: { label: 'Collection non renseignée', icon: 'info', tone: 'muted',
      hint: 'Votre collection est vide : impossible de dire si vous possédez cette carte.' },
    deck: { label: 'Dans ce deck', icon: 'decks', tone: 'deck',
      hint: 'Cette carte est dans le deck que vous consultez.' },
    partial: { label: 'Exemplaires insuffisants', icon: 'warning', tone: 'warn',
      hint: 'Vous en possédez moins que ce que ce deck en demande.' },
    edition: { label: 'Édition à préciser', icon: 'warning', tone: 'warn',
      hint: 'Vous possédez cette carte, mais son édition n’est pas enregistrée. '
        + 'L’illustration et le prix montrés sont ceux d’une autre édition.' },
  };

  /** Ce qu'une API peut nommer de plusieurs facons, ramene a un seul jeu de
   *  champs. `price` distingue l'absence d'information (undefined : l'ecran
   *  n'en parle pas) d'une carte sans cote (null : l'ecran le dit). */
  function cardFacts(item) {
    const owned = Number(item.owned ?? item.quantity ?? item.copies_owned ?? 0) || 0;
    const used = Number(item.used
      ?? (item.in_decks ? item.in_decks.length : undefined)
      ?? item.copies_used ?? 0) || 0;
    const priced = 'unit_price' in item || 'low_price' in item;
    return {
      name: item.card_name || item.name || '',
      owned,
      used,
      free: item.free != null ? Number(item.free) : Math.max(0, owned - used),
      status: AVAILABILITY[item.status] ? item.status : null,
      price: item.unit_price ?? item.low_price ?? (priced ? null : undefined),
      decks: item.in_decks || [],
    };
  }

  /* Personne n'enregistre ses cent vingt Plaines : annoncer qu'il en manque cent
     a ses decks n'apprend rien et noie les vrais manques. */
  const BASIC_LAND = /^(snow-covered )?(plains|island|swamp|mountain|forest|wastes)$/i;

  /** « 3 possedees · 2 utilisees · 1 disponible » */
  function countSentence({ name, owned, used, free }) {
    const s = (count) => (count > 1 ? 's' : '');
    const taken = Math.min(used, owned);
    const parts = [
      `${MM.fmt.int(owned)} possédée${s(owned)}`,
      `${MM.fmt.int(taken)} utilisée${s(taken)}`,
      `${MM.fmt.int(free)} disponible${s(free)}`,
    ];
    // Un seul exemplaire cite par deux decks : c'est ce qui manque qu'il faut
    // savoir, pas un nombre d'utilisations superieur a ce que l'on possede.
    if (used > owned && !BASIC_LAND.test(name)) {
      parts.push(`il en manque ${MM.fmt.int(used - owned)} à vos decks`);
    }
    return parts.join(' · ');
  }

  MM.availability = {
    kinds: AVAILABILITY,

    /**
     * Ce qu'il faut dire d'une carte sur l'ecran courant.
     *
     * @param {object} item  carte servie par l'API, avec son statut
     * @param {number} deckQty exemplaires dans le deck affiche. Une carte du
     *   deck y est engagee par definition : dire qu'elle est « utilisee » ne
     *   servirait a rien. On dit si l'exemplaire est vraiment la pour ce deck,
     *   pris par un autre, ou s'il en manque.
     * @returns {{kind: string, label: string, hint: string}|null}
     */
    of(item, { deckQty = 0 } = {}) {
      const facts = cardFacts(item);
      const { owned, used, free, status } = facts;
      if (!status || status === 'unknown') return null;
      const say = (kind, label, hint) => ({
        kind, label: label || AVAILABILITY[kind].label, hint: hint || AVAILABILITY[kind].hint });

      if (status === 'missing') return say('missing');
      if (status === 'assumed') return say('assumed');

      const sentence = countSentence(facts);
      if (deckQty > 0) {
        const left = owned - Math.max(0, used - deckQty);
        if (left >= deckQty) return say('free', 'Possédée', sentence);
        if (BASIC_LAND.test(facts.name)) return null;
        if (owned >= deckQty) return say('taken', 'Déjà utilisée ailleurs', sentence);
        return say('partial', `${MM.fmt.int(owned)} possédée${owned > 1 ? 's' : ''} sur `
          + MM.fmt.int(deckQty), sentence);
      }
      if (status === 'taken') {
        return say('taken', owned > 1 ? `${MM.fmt.int(owned)} déjà utilisées` : null, sentence);
      }
      const count = `${MM.fmt.int(free)} disponible${free > 1 ? 's' : ''}`;
      if (used) return say('free', `${count} sur ${MM.fmt.int(owned)}`, sentence);
      return say('free', owned > 1 ? count : null, sentence);
    },

    /** Un repere : pictogramme et libelle. */
    chip(kind, { label, hint } = {}) {
      const def = AVAILABILITY[kind];
      if (!def) return '';
      return `<span class="avail avail--${def.tone}" title="${esc(hint || def.hint)}"
        >${MM.icons[def.icon]}<span>${esc(label || def.label)}</span></span>`;
    },

    /** Le repere d'une carte, ou rien quand le serveur n'en dit rien. */
    html(item, options) {
      const found = this.of(item, options);
      return found ? this.chip(found.kind, found) : '';
    },

    /** La phrase complete, pour la fiche d'une carte. */
    sentence(item) {
      const facts = cardFacts(item);
      if (facts.owned) return countSentence(facts);
      return facts.status ? AVAILABILITY[facts.status].hint : '';
    },

    /** Legende de lecture : les memes reperes, expliques une fois par ecran. */
    legend(kinds = ['free', 'taken', 'assumed', 'missing']) {
      return `
        <div class="legend">
          ${kinds.map((kind) => `
            <span class="legend__item">${this.chip(kind)}
              <span>${esc(AVAILABILITY[kind].hint)}</span></span>`).join('')}
        </div>`;
    },

    /** Une collection vide ne dit rien de ce que l'utilisateur possede : on le
     *  dit une fois, en tete d'ecran, plutot que sur chaque vignette. */
    emptyNote(cards) {
      if (!cards.length || !cards.every((card) => card.status === 'unknown')) return '';
      return `<p class="note"><b>Votre collection n’est pas renseignée.</b>
        Impossible de dire quelles cartes vous possédez déjà.
        <a class="accent" href="/collection/import">Importer mes cartes</a></p>`;
    },
  };

  /* ══ Menu contextuel ═══════════════════════════════════════════════════ */

  let openMenu = null;

  /**
   * Ouvre un menu d'actions sous son bouton, ou en feuille inferieure sur
   * petit ecran.
   *
   * Le menu s'insere dans `host` — la vignette — et non au bout du document :
   * ses clics remontent aux ecoutes de la page, qui lisent data-act et
   * data-card sans avoir a savoir d'ou ils viennent. La couche superieure du
   * navigateur (popover) le sort des zones rognees et passe au-dessus des
   * modales sans jouer des z-index.
   *
   * @param {HTMLElement} trigger bouton qui l'ouvre, et qui reprend le focus
   * @param {object} options
   *   title {string} ce sur quoi portent les actions
   *   items {Array}  { label, icon, hint, href, external, act, card, danger }
   *   host  {HTMLElement} element qui recoit le menu
   */
  MM.menu = function (trigger, { title = '', items = [], host = trigger.parentElement } = {}) {
    if (openMenu) {
      const same = openMenu.trigger === trigger;
      openMenu.close(same);
      if (same) return;
    }
    if (!items.length) return;

    const entry = (item) => {
      const inside = `${MM.icons[item.icon] || '<span></span>'}
        <span class="menu__text">${esc(item.label)}${item.hint
          ? ` <span class="menu__hint">${esc(item.hint)}</span>` : ''}</span>
        ${item.external ? `${MM.icons.external}<span class="sr-only">(nouvel onglet)</span>` : ''}`;
      const attrs = `class="menu__item ${item.danger ? 'menu__item--danger' : ''}"
        role="menuitem" tabindex="-1"`;
      return item.href
        ? `<a ${attrs} href="${esc(item.href)}"
              ${item.external ? 'target="_blank" rel="noopener"' : ''}>${inside}</a>`
        : `<button ${attrs} type="button" data-card="${esc(item.card || '')}"
              ${item.detail ? `data-card-detail="${esc(item.card)}"`
                : `data-act="${esc(item.act || '')}"`}>${inside}</button>`;
    };

    const menu = node(`
      <div class="menu" popover="manual">
        <div class="menu__box">
          <div class="menu__head">
            <p class="menu__title">${esc(title)}</p>
            <button class="btn btn--ghost btn--icon" type="button" data-menu-close
                    aria-label="Fermer le menu">${MM.icons.close}</button>
          </div>
          <div class="menu__list" role="menu" aria-label="${esc(title || 'Actions')}">
            ${items.map(entry).join('')}
          </div>
        </div>
      </div>`);
    const box = el('.menu__box', menu);
    const sheet = window.matchMedia('(max-width: 860px)').matches;

    els('.menu[hidden]').forEach((closed) => closed.remove());
    if (sheet) {
      // Sur telephone, la page derriere la feuille ne doit pas se parcourir.
      box.setAttribute('role', 'dialog');
      box.setAttribute('aria-modal', 'true');
      box.setAttribute('aria-label', title || 'Actions');
    }
    host.appendChild(menu);
    if (menu.showPopover) menu.showPopover();
    trigger.setAttribute('aria-expanded', 'true');
    // Le defilement d'une page continue un instant apres le geste : seul un
    // vrai deplacement du bouton referme le menu cale dessous.
    const openedAt = trigger.getBoundingClientRect().top;

    if (sheet) {
      bloquerFond();
    } else {
      // Sous le bouton, cale sur son bord droit ; au-dessus quand la place
      // manque. Les bords de la fenetre gardent 8 px de marge.
      const at = trigger.getBoundingClientRect();
      const { offsetWidth: width, offsetHeight: height } = box;
      const left = Math.min(Math.max(at.right - width, 8), window.innerWidth - width - 8);
      const below = at.bottom + 4;
      const top = below + height + 8 <= window.innerHeight
        ? below : Math.max(8, at.top - height - 4);
      box.style.left = `${left}px`;
      box.style.top = `${top}px`;
    }

    const options = els('[role="menuitem"]', menu);
    const move = (index) => options[(index + options.length) % options.length].focus();

    function close(giveFocusBack) {
      if (openMenu !== handle) return;
      openMenu = null;
      window.removeEventListener('resize', onLeave);
      window.removeEventListener('popstate', onLeave);
      if (sheet) libererFond();
      else {
        document.removeEventListener('pointerdown', onOutside, true);
        window.removeEventListener('scroll', onLeave, true);
      }
      trigger.setAttribute('aria-expanded', 'false');
      if (giveFocusBack && trigger.isConnected) trigger.focus();
      // Masque, et retire a la prochaine ouverture : une page qui attend la
      // reponse du serveur remonte encore du bouton choisi a sa vignette.
      if (menu.isConnected && menu.hidePopover) menu.hidePopover();
      menu.hidden = true;
    }
    function onLeave(event) {
      if (event.type === 'scroll' && (menu.contains(event.target)
          || Math.abs(trigger.getBoundingClientRect().top - openedAt) < 8)) return;
      close(false);
    }
    function onOutside(event) {
      if (box.contains(event.target) || trigger.contains(event.target)) return;
      close(false);
    }

    menu.addEventListener('keydown', (event) => {
      const at = options.indexOf(document.activeElement);
      if (event.key === 'ArrowDown') move(at + 1);
      else if (event.key === 'ArrowUp') move(at < 0 ? -1 : at - 1);
      else if (event.key === 'Home') move(0);
      else if (event.key === 'End') move(-1);
      else if (event.key === 'Escape') close(true);
      // Tab quitte le menu en repartant de son bouton : le navigateur
      // poursuit alors vers l'element suivant de la page.
      else if (event.key === 'Tab') { close(true); return; }
      else return;
      event.preventDefault();
      // Une modale ouverte dessous fermerait sur la meme touche.
      event.stopPropagation();
    });
    // Fermer apres coup : retirer le menu pendant que le clic remonte
    // priverait la page de la vignette d'ou il vient.
    menu.addEventListener('click', (event) => {
      if (event.target === menu
          || event.target.closest('[role="menuitem"], [data-menu-close]')) {
        setTimeout(() => close(true), 0);
      }
    });
    window.addEventListener('resize', onLeave);
    window.addEventListener('popstate', onLeave);
    if (!sheet) {
      document.addEventListener('pointerdown', onOutside, true);
      window.addEventListener('scroll', onLeave, true);
    }

    const handle = { trigger, close };
    openMenu = handle;
    move(0);
  };

  /* ══ Reglage de quantite ═══════════════════════════════════════════════ */

  /* « + » et « − » reglent tantot la collection, tantot un deck. Le confondre
     fausse l'une ou l'autre : la cible est donc ecrite au-dessus des boutons,
     avec son pictogramme et sa teinte — neutre pour la collection, doree pour
     le deck — et pas seulement dite aux lecteurs d'ecran. */
  const TARGETS = {
    coll: { label: 'Ma collection', icon: 'collection', from: 'de votre collection',
            to: 'à votre collection' },
    deck: { label: 'Ce deck', icon: 'decks', from: 'de ce deck', to: 'à ce deck' },
  };

  /**
   * Reglage « − n + », etiquete de ce qu'il modifie.
   * @param {'coll'|'deck'} target
   * @param {object} options { name, value, itemId, label, min } — `label` nomme
   *   la cible quand l'ecran en regle plusieurs : le nom d'un deck, par exemple ;
   *   `min` est le nombre sous lequel « − » ne descend pas
   */
  MM.quantity = function (target, { name, value = 0, itemId = null, label = '', min = 0 }) {
    const aim = TARGETS[target];
    const shown = label || aim.label;
    const from = label ? `de « ${label} »` : aim.from;
    const to = label ? `à « ${label} »` : aim.to;
    const button = (way, icon, text) => `
      <button type="button" data-mm="${target}-${way}" data-card="${esc(name)}"
              ${itemId ? `data-item="${esc(itemId)}"` : ''}
              ${way === 'dec' && !(value > min) ? 'disabled' : ''}
              aria-label="${esc(text)}">${MM.icons[icon]}</button>`;
    return `<div class="qty qty--${target}" role="group" aria-label="${esc(shown)} : ${esc(name)}"
      ><span class="qty__label">${MM.icons[aim.icon]}<span>${esc(shown)}</span></span
      ><span class="stepper">${button('dec', 'minus', `Retirer un exemplaire de ${name} ${from}`)
      }<span class="stepper__value">${MM.fmt.int(value)}</span>${
        button('inc', 'plus', `Ajouter un exemplaire de ${name} ${to}`)}</span></div>`;
  };

  /* ══ Vignette de carte ═════════════════════════════════════════════════
   *
   * Une seule vignette pour tout le projet, declinee selon ce que l'ecran
   * permet d'en faire. Chaque variante a une action dominante ; le reste est
   * dans le menu « … ».
   *
   *   collection  le reglage « Ma collection »
   *   deck        le reglage « Ce deck »
   *   analysis    « Ajouter au deck » ou « Retirer du deck », puis le reglage
   *   buy         « Acheter »
   *   discover    l'exploration : trouver un commandant pour la carte
   *
   * Partout, un clic sur l'illustration ou sur le nom ouvre la fiche.
   */

  const VARIANTS = {
    collection: { target: 'coll', menu: ['buy', 'sell', 'commander'] },
    deck: { target: 'deck', menu: ['buy', 'sell', 'commander'] },
    analysis: { target: 'deck', menu: ['buylist', 'buy', 'sell', 'commander'] },
    buy: { primary: 'buy', menu: ['manage', 'sell', 'commander'] },
    discover: { primary: 'commander', menu: ['manage', 'buy', 'sell'] },
  };

  /** Actions communes, nommees par leur cle dans `primary`, `menu` et `without`. */
  const ACTIONS = {
    buy: ({ name }) => ({ label: 'Acheter', hint: 'sur Cardmarket', icon: 'cart',
      href: MM.market.buy(name), external: true }),
    // On ne vend que ce que l'on a. Sans information, l'action reste offerte.
    sell: ({ name, mine }) => (mine === false ? null : {
      label: 'Vendre', hint: 'sur RELIC-TRADE', icon: 'coin',
      href: MM.market.sell(name), external: true }),
    // La ou la vignette ne regle pas la collection, sa fiche le fait : edition
    // par edition, a l'ajout comme au retrait.
    manage: ({ name, mine }) => ({
      label: mine ? 'Gérer mes exemplaires' : 'Ajouter à ma collection',
      icon: 'collection', detail: true, card: name }),
    commander: ({ name }) => ({ label: 'Trouver un commandant', icon: 'crown',
      href: `/cartes/commandant?card=${encodeURIComponent(name)}` }),
    // Ne se propose que la ou l'ecran sait si la carte est deja dans la liste.
    buylist: ({ options }) => (options.buylist == null ? null : {
      label: options.buylist ? 'Retirer de ma buylist' : 'Ajouter à ma buylist',
      icon: options.buylist ? 'check' : 'cart', act: 'buylist' }),
  };

  /** Deck vise par les reglages « Ce deck ». Pose par les ecrans de deck. */
  MM.deckContext = null;

  /* Chaque vignette garde de quoi se redessiner : apres un reglage, toutes les
     vignettes de la meme carte montrent les nouveaux comptes, sans recharger
     la liste ni perdre la position de lecture. */
  const tiles = new Map();
  let tileSeq = 0;

  /** La cle du serveur (disponibilite.cle) : sans accents, sans casse, face
   *  avant. « A » et « A // B » designent la meme carte : comparer deux noms
   *  par egalite en manquait quinze sur les decks d'une seule collection. */
  const cardKey = (name) => String(name || '').normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .split(' // ')[0].split(' / ')[0].trim();
  MM.cardKey = cardKey;

  function tileAction(entry, action) {
    const { name, owned, status } = entry.facts;
    // Une carte supposee n'est pas enregistree : elle ne se vend ni ne se gere.
    // Une collection vide, elle, n'apprend rien.
    const mine = status && status !== 'unknown' ? owned > 0 : undefined;
    const made = typeof action === 'string'
      ? ACTIONS[action]({ name, mine, options: entry.options }) : action;
    return made && { card: name, ...made };
  }

  function tileMenu(entry) {
    const { options, facts, variant } = entry;
    const own = [...(options.menu || [])];
    // Une action deja en tete du menu, ou en bouton, ne s'y repete pas.
    const hidden = new Set([...(options.without || []), options.primary, variant.primary, ...own]);
    if (entry.item.printing_unknown) {
      own.unshift({ label: 'Préciser l’édition', icon: 'edit', detail: true, card: facts.name });
    }
    return [...own, ...variant.menu.filter((key) => !hidden.has(key))]
      .map((action) => tileAction(entry, action)).filter(Boolean);
  }

  /** Ce que l'illustration signale : une carte supposee, a verifier ou qu'elle
   *  paraisse, et, la ou l'on compose un deck, celle que l'on n'a pas. Une carte
   *  que l'on a ne porte rien, libre ou prise ailleurs : ecrit sous chacune, son
   *  statut allongeait la vignette pour dire, le plus souvent, que tout va bien.
   *  Sa fiche le garde. */
  function tileGap({ item, options, variant, facts }) {
    const found = MM.availability.of(item, options);
    if (!found || found.kind === 'assumed') return found;
    if (variant.target !== 'deck' || options.gap === false || BASIC_LAND.test(facts.name)) return null;
    return ['missing', 'partial'].includes(found.kind) ? found : null;
  }

  /* Les parties d'une vignette. Chacune rend son HTML, ou une chaine vide :
     c'est ce qui permet de n'en redessiner qu'une apres un reglage. */
  const TILE_PARTS = {
    badges(entry) {
      const { options } = entry;
      const badges = [];
      const gap = tileGap(entry);
      if (gap) {
        badges.push(`<span class="badge ${gap.kind === 'missing' ? '' : 'badge--warn'}"
          title="${esc(gap.hint)}">${esc(gap.label)}</span>`);
      }
      if (options.flag) {
        badges.push(`<span class="badge badge--ok"
          ${options.flagTitle ? `title="${esc(options.flagTitle)}"` : ''}
          >${esc(options.flag)}</span>`);
      }
      return badges.join('');
    },

    meta({ item, options, facts }) {
      const finish = MM.fmt.finish(item.finish);
      const parts = [];
      // Sans edition connue, le code affiche serait celui de l'illustration
      // montree par defaut : on dit ce qui manque plutot qu'une fausse edition.
      if (item.printing_unknown) parts.push(MM.availability.chip('edition'));
      else if (item.set_code) parts.push(`<span>${esc(String(item.set_code).toUpperCase())}</span>`);
      if (finish) parts.push(`<span class="accent">${esc(finish)}</span>`);
      if (options.note) parts.push(`<span class="mtg-card__note">${options.note}</span>`);
      if (facts.price !== undefined) {
        parts.push(facts.price === null
          ? '<span class="mtg-card__price dim">sans prix</span>'
          : `<span class="mtg-card__price">${MM.fmt.eur(facts.price)}</span>`);
      }
      return parts.join('');
    },

    reason({ options, facts }) {
      if (!options.reason && !options.why) return '';
      return `${options.reason ? `<span>${esc(options.reason)}</span>` : ''}${options.why
        ? `<button class="mtg-card__why" type="button" data-act="why"
                   data-card="${esc(facts.name)}">Pourquoi cette carte ?</button>` : ''}`;
    },

    control(entry) {
      const { item, options, facts, variant } = entry;
      const primary = options.primary
        || ((options.without || []).includes(variant.primary) ? null : variant.primary);
      if (!primary && !variant.target) return '';
      if (primary) {
        const action = tileAction(entry, primary);
        const inside = `${MM.icons[action.icon] || ''}<span>${esc(action.label)}</span>`;
        return action.href
          ? `<a class="btn btn--sm btn--block btn--outline" href="${esc(action.href)}"
                ${action.external ? 'target="_blank" rel="noopener"' : ''}
                aria-label="${esc(action.label)} : ${esc(facts.name)}${
                  action.external ? ' (nouvel onglet)' : ''}">${inside}</a>`
          : `<button class="btn btn--sm btn--block btn--outline ${action.done ? 'is-done' : ''}"
                type="button" data-act="${esc(action.act)}" data-card="${esc(facts.name)}"
                aria-label="${esc(action.label)} : ${esc(facts.name)}">${inside}</button>`;
      }

      if (variant.target === 'coll') {
        // Une ligne de collection n'est qu'une partie des exemplaires quand la
        // carte existe en plusieurs editions : le reglage le dit.
        const line = item.id != null && item.quantity != null;
        const partial = line && facts.owned > item.quantity;
        return MM.quantity('coll', {
          name: facts.name, itemId: item.id, value: line ? item.quantity : facts.owned,
          label: partial ? 'Cette édition' : '' });
      }

      const deckQty = options.deckQty || 0;
      const button = (way, icon, label, kind) => `
        <button class="btn btn--sm btn--block ${kind}" type="button" data-mm="deck-${way}"
                data-card="${esc(facts.name)}" aria-label="${esc(label)} : ${esc(facts.name)}"
          >${MM.icons[icon]}<span>${esc(label)}</span></button>`;
      if (options.move === 'add' && !deckQty) {
        return button('inc', 'plus', 'Ajouter au deck', 'btn--outline');
      }
      if (options.move === 'cut' && deckQty <= 1) {
        return deckQty
          ? button('dec', 'minus', 'Retirer du deck', 'btn--danger')
          : button('inc', 'refresh', 'Remettre dans le deck', '');
      }
      return MM.quantity('deck', { name: facts.name, value: deckQty, min: options.deckMin });
    },
  };

  /**
   * Vignette de carte, unique pour tout le projet.
   *
   * @param {object} item     carte, sous n'importe quelle forme d'API
   * @param {object} options
   *   variant {string}   collection, deck, analysis, buy ou discover
   *   deckQty {number}   exemplaires dans le deck courant
   *   deckMin {number}   ce que le deck en garde au moins : un, pour son commandant
   *   move    {string}   « add » ou « cut » : l'analyse propose l'un ou l'autre
   *   note    {string}   mention courte de l'ecran, HTML deja echappe
   *   reason  {string}   justification courte, en texte
   *   why     {boolean}  proposer « Pourquoi cette carte ? » (data-act="why")
   *   flag, flagTitle    repere pose sur l'illustration
   *   gap     {boolean}  faux quand l'ecran dit deja que ces cartes ne sont pas
   *     possedees : l'illustration ne le repete pas
   *   muted   {boolean}  vignette grisee
   *   primary {string|object} remplace l'action dominante de la variante
   *   menu    {Array}    actions propres a l'ecran, en tete du menu
   *   without {Array}    actions communes a ne pas proposer ici
   *   buylist {boolean|null} la carte est-elle dans la Buylist ; null : inconnu
   *   deck    {object}   { deck_id, name } : celui pour lequel la carte est proposee,
   *     sur une page qui en montre plusieurs ; sa fiche s'ouvre alors pour lui
   *   data    {object}   attributs data-* poses sur la vignette
   *
   * Une action s'ecrit { label, act, icon, hint, href, external, danger } ;
   * `act` revient a la page dans data-act, avec le nom dans data-card.
   */
  MM.cardTile = function (item, options = {}) {
    if (!VARIANTS[options.variant]) {
      // Un ecran qui oublie sa variante reglerait la collection au lieu du deck.
      throw new Error(`Vignette sans variante connue : ${options.variant}`);
    }
    const variant = VARIANTS[options.variant];
    const entry = { item, variant, facts: cardFacts(item), html: {},
      // Un reglage de deck part de zero quand la page ne dit rien : c'est ce
      // compte que la reponse du serveur vient ensuite remplacer.
      options: { ...options, ...(variant.target === 'deck'
        ? { deckQty: options.deckQty ?? 0 } : {}) } };
    const id = (tileSeq += 1);
    entry.key = cardKey(entry.facts.name);
    tiles.set(id, entry);
    if (tiles.size > 4000) purgeTiles();

    const { name } = entry.facts;
    const part = (key, tag = 'div') => {
      entry.html[key] = TILE_PARTS[key](entry);
      return `<${tag} class="mtg-card__${key}" data-part="${key}">${entry.html[key]}</${tag}>`;
    };
    const data = Object.entries(options.data || {})
      .map(([key, value]) => `data-${key}="${esc(value)}"`).join(' ');

    return `
      <article class="mtg-card ${options.muted ? 'mtg-card--muted' : ''}" data-tile="${id}"
               data-id="${esc(item.id ?? '')}" data-name="${esc(name)}" ${data}>
        <div class="mtg-card__frame" title="Ouvrir la fiche de ${esc(name)}">
          ${MM.img.frame({ ...item, card_name: name })}
          ${part('badges')}
        </div>
        <div class="mtg-card__foot">
          <div class="mtg-card__head">
            <button class="mtg-card__name" type="button" title="${esc(name)}"
              ><span class="clamp-2">${esc(name)}</span>${MM.gameChanger(item)}</button>
            ${tileMenu(entry).length ? `
              <button class="mtg-card__more" type="button" data-tile-menu
                      aria-haspopup="menu" aria-expanded="false"
                      aria-label="Autres actions pour ${esc(name)}">${MM.icons.more}</button>` : ''}
          </div>
          ${part('meta')}
          ${part('reason', 'p')}
          ${part('control')}
        </div>
      </article>`;
  };

  /** Oublie les vignettes qui ne sont plus a l'ecran. Les mille dernieres sont
   *  gardees : une page peut les avoir rendues sans les avoir encore posees. */
  function purgeTiles() {
    const alive = new Set(els('[data-tile]').map((tile) => Number(tile.dataset.tile)));
    tiles.forEach((_, id) => {
      if (id < tileSeq - 1000 && !alive.has(id)) tiles.delete(id);
    });
  }

  function redrawTile(id, entry) {
    const article = el(`[data-tile="${id}"]`);
    if (!article) return;
    entry.facts = cardFacts(entry.item);
    const active = article.contains(document.activeElement) ? document.activeElement : null;
    const gesture = active && active.dataset.mm;
    Object.keys(TILE_PARTS).forEach((key) => {
      const html = TILE_PARTS[key](entry);
      if (entry.html[key] === html) return;
      entry.html[key] = html;
      el(`[data-part="${key}"]`, article).innerHTML = html;
    });
    article.classList.toggle('mtg-card--muted', Boolean(entry.options.muted));
    // Au clavier, le bouton presse vient d'etre redessine : le focus revient
    // sur son remplacant, sinon Tab repartirait du haut de la page.
    if (active && !active.isConnected) {
      const next = (gesture && el(`[data-mm="${gesture}"]:not(:disabled)`, article))
        || el('[data-part="control"] :is(a, button):not(:disabled)', article)
        || el('.mtg-card__name', article);
      if (next) next.focus();
    }
  }

  /**
   * Redessine une partie d'ecran sans perdre le focus : au clavier, un filtre
   * ou un reglage qui reconstruit la liste renvoyait en haut de la page.
   *
   *   MM.keepFocus(() => { host.innerHTML = liste(); });
   *
   * Le focus revient sur l'element qui porte le meme id ou les memes data-*,
   * dans la vignette de la meme carte s'il y en avait une.
   *
   * @param {() => void} draw
   * @param {Element} old l'element actionne, quand il a pu perdre le focus avant
   *   le dessin : un champ desactive le temps d'un enregistrement le rend aussitot
   */
  MM.keepFocus = function (draw, old = document.activeElement) {
    const result = draw();
    // Un menu part avec la vignette qui le porte. Au telephone, personne ne
    // rendait alors son defilement a la page.
    if (openMenu && !openMenu.trigger.isConnected) openMenu.close(false);
    // Le focus parti ailleurs entre-temps n'est pas repris.
    const lost = !document.activeElement || document.activeElement === document.body;
    if (old && old !== document.body && !old.isConnected && lost) {
      const next = twin(old);
      if (next) next.focus({ preventScroll: true });
    }
    return result;
  };

  /** Change la carte ou les options d'une vignette deja affichee.
   *  @param {HTMLElement} target la vignette, ou un element qu'elle contient */
  MM.updateTile = function (target, { item, options } = {}) {
    const article = target && target.closest('[data-tile]');
    const entry = article && tiles.get(Number(article.dataset.tile));
    if (!entry) return;
    Object.assign(entry.item, item);
    Object.assign(entry.options, options);
    redrawTile(Number(article.dataset.tile), entry);
  };

  const FACT_FIELDS = ['owned', 'used', 'free', 'unknown_printing', 'deck_count', 'status'];

  /** Reporte la reponse d'un reglage sur toutes les vignettes de la carte. */
  function spreadFacts(name, result, target, itemId) {
    const key = cardKey(name);
    const facts = {};
    FACT_FIELDS.forEach((field) => { if (field in result) facts[field] = result[field]; });
    tiles.forEach((entry, id) => {
      if (entry.key !== key) return;
      Object.assign(entry.item, facts);
      if (target === 'deck' && entry.options.deckQty != null) {
        entry.options.deckQty = result.deck_quantity;
        entry.item.deck_quantity = result.deck_quantity;
      }
      if (target === 'coll' && itemId && Number(entry.item.id) === itemId) {
        entry.item.quantity = result.quantity;
      }
      redrawTile(id, entry);
    });
  }

  document.addEventListener('click', (event) => {
    const trigger = event.target.closest('[data-tile-menu]');
    if (!trigger) return;
    event.preventDefault();
    event.stopPropagation();
    const article = trigger.closest('[data-tile]');
    const entry = article && tiles.get(Number(article.dataset.tile));
    if (entry) MM.menu(trigger, { title: entry.facts.name, items: tileMenu(entry), host: article });
  }, true);

  // La ligne de collection que le dernier reglage d'une carte a touchee : « − »
  // puis « + » changeait un exemplaire d'edition.
  const touched = new Map();
  // Les cartes que « + » vient de faire entrer par leur seul nom : leur exemplaire
  // n'a encore ni edition, ni etat, ni note, et se retire sans question.
  const fresh = new Set();

  /* Reglages de quantite : une seule ecoute pour tout le projet. Les vignettes
     de la carte se mettent a jour d'elles-memes ; la page n'ecoute l'evenement
     emis que pour ce qui lui est propre, un total ou un ordre de liste. */
  document.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-mm]');
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    // Un bouton desactive perd le focus : pendant l'envoi, il reste actif et
    // les appuis suivants sont ignores. De meme juste apres un ajout ou un
    // retrait : le bouton vient de ceder la place a un autre, et le second
    // temps d'un double-clic ajoutait un exemplaire de trop, ou defaisait le
    // geste.
    const article = button.closest('[data-tile]');
    if (button.dataset.busy || (article && performance.now() < article._mmReady)) return;

    const [target, way] = button.dataset.mm.split('-');
    const name = button.dataset.card;
    const delta = way === 'inc' ? 1 : -1;
    const itemId = button.dataset.item ? Number(button.dataset.item) : null;
    button.dataset.busy = '1';

    try {
      // Le dernier exemplaire emporte sa ligne : edition, etat, note, rangement.
      if (target === 'coll' && delta < 0 && (itemId || !fresh.has(name))
          && el('.stepper__value', button.closest('.stepper')).textContent.trim() === '1'
          && !await MM.confirm({
            title: 'Retirer cette carte ?', confirmLabel: 'Retirer', danger: true,
            text: `C’est votre dernier exemplaire de ${name}${itemId ? ' dans cette édition' : ''}. `
              + 'Il sera supprimé de votre collection, avec son état, sa note et son rangement.',
          })) return;
      let result;
      if (target === 'coll') {
        result = await MM.api.post('/api/v2/collection/adjust', {
          card_name: name, delta,
          // La ligne visee, quand la vignette en designe une : une carte peut
          // exister en plusieurs editions dans la collection.
          id: itemId || undefined,
          line: touched.get(name),
        });
        touched.set(name, result.line);
        if (delta > 0 && result.owned === 1) fresh.add(name);
      } else {
        const deck = MM.deckContext;
        if (!deck) throw new Error('Aucun deck sélectionné.');
        result = await MM.api.post(delta > 0 ? '/api/deck-card/add' : '/api/deck-card/remove',
          { deck_id: deck.deck_id, commander: deck.commander, card_name: name });
      }
      const count = target === 'coll' ? result.quantity : result.deck_quantity;
      // Un reglage hors vignette — une ligne de liste — met a jour son nombre.
      const stepper = button.closest('.stepper');
      if (stepper && !button.closest('[data-tile]')) {
        el('.stepper__value', stepper).textContent = MM.fmt.int(count);
        const less = el('[data-mm$="-dec"]', stepper);
        // Un bouton qui s'eteint sous le doigt perd le focus : son voisin le reprend.
        if (!(count > 0) && less === document.activeElement) {
          el('[data-mm$="-inc"]', stepper).focus({ preventScroll: true });
        }
        less.disabled = !(count > 0);
      }
      // 500 ms : la duree d'un double-clic sous Windows.
      if (article && !stepper) article._mmReady = performance.now() + 500;
      spreadFacts(name, result, target, itemId);
      // `count` est celui de l'edition reglee ; la collection peut en avoir d'autres.
      MM.announce(target === 'coll'
        ? `${name} : ${MM.fmt.int(result.owned ?? count)} dans votre collection.`
        : `${name} : ${MM.fmt.int(count)} dans ce deck.`);
      document.dispatchEvent(new CustomEvent('mm:card-change', {
        detail: { card_name: name, scope: target, delta, id: itemId, count, result },
      }));
    } catch (error) {
      MM.toast.error(error.message);
    } finally {
      delete button.dataset.busy;
    }
  }, true);

  /* ══ Ajout a la Buylist ════════════════════════════════════════════════ */

  /** La carte est-elle dans la Buylist, pour ce deck s'il y en a un ?
   *  @param {string[]|null} decks ceux pour lesquels elle y a ete mise : vide, elle
   *    vaut pour tous ; null, elle n'y est pas */
  MM.inBuylist = (decks, deck = MM.deckContext) => Boolean(decks)
    && (!deck || !decks.length || decks.includes(deck.deck_id));

  /**
   * Ajoute une carte a la Buylist, ou l'en retire : un seul geste pour la fiche d'une
   * carte et les menus. Depuis un deck, il ne vaut que pour lui ; un autre qui l'attend
   * la garde. Un ecran qui montre la Buylist se met a jour en ecoutant
   * « mm:buylist-change ».
   *
   * @param {string} name
   * @param {boolean} listed elle y est deja : le geste l'en retire
   * @param {{deck_id: string, name: string}|null} deck sans son nom, c'est « ce deck »
   * @returns {Promise<string[]|null>} les decks pour lesquels elle y est desormais
   */
  MM.toggleBuylist = async function (name, listed, deck = MM.deckContext) {
    const target = { card_name: name, deck_id: deck ? deck.deck_id : null };
    const { decks } = listed
      ? await MM.api.del('/api/v2/buylist/pinned' + MM.api.qs(target))
      : await MM.api.post('/api/v2/buylist/pinned', target);
    // Sortie de la Buylist, la carte n'y est plus pour aucun deck.
    const aim = deck && decks ? ` pour ${deck.name ? `«\u00a0${deck.name}\u00a0»` : 'ce deck'}` : '';
    MM.toast.ok(`${name} ${listed ? 'retirée de' : 'ajoutée à'} votre buylist${aim}.`);
    // Le menu des vignettes de la carte propose desormais le geste inverse.
    const key = cardKey(name);
    tiles.forEach(({ key: own, options }) => {
      if (own === key && options.buylist != null) options.buylist = MM.inBuylist(decks, options.deck);
    });
    document.dispatchEvent(new CustomEvent('mm:buylist-change', {
      detail: { card_name: name, decks } }));
    return decks;
  };

  /** Langues d'un exemplaire, avec les codes de Scryfall. */
  const LANGUAGES = {
    en: 'Anglais', fr: 'Français', de: 'Allemand', it: 'Italien',
    es: 'Espagnol', pt: 'Portugais', ja: 'Japonais', ko: 'Coréen',
    ru: 'Russe', zhs: 'Chinois simplifié', zht: 'Chinois traditionnel',
  };
  // Les collections a theme proposent les memes langues que les exemplaires.
  MM.languages = Object.entries(LANGUAGES);
  const FINISH_LABELS = { nonfoil: 'Normale', foil: 'Foil', etched: 'Gravée' };
  // Les sigles sont ceux du marche ; seuls, ils ne parlent qu'aux vendeurs.
  const CONDITIONS = { NM: 'NM — quasi neuve', EX: 'EX — excellente', GD: 'GD — bonne',
                       LP: 'LP — peu jouée', PL: 'PL — jouée', PO: 'PO — abîmée' };

  /**
   * Fenetre de detail d'une carte : son texte, les exemplaires que l'on en
   * possede, et toutes ses editions cotees. Ouverte depuis le titre d'une
   * carte, sur n'importe quel ecran — d'ou le simple nom en entree.
   *
   * Deux choix d'edition y vivent, separes :
   *   - l'edition d'un exemplaire, ce qu'on a dans ses boites — elle fait
   *     l'illustration et la valeur de cet exemplaire dans la collection ;
   *   - l'edition affichee, ce qu'on veut voir la ou la carte n'est pas un
   *     exemplaire identifie : decks, analyses, buylist.
   *
   * @param {string} name
   * @param {object} options
   *   itemId {number} ligne de collection d'ou la fiche est ouverte : la
   *     fiche s'ouvre alors sur le choix de l'edition de cet exemplaire
   *   deck {{deck_id: string, name: string}} deck pour lequel la carte etait
   *     proposee ; a defaut, celui que la page regle
   */
  /** Regroupe des impressions par illustration, dans l'ordre ou chaque
   *  illustration apparait pour la premiere fois. Une impression sans
   *  illustration_id (inconnue) forme un groupe a elle seule.
   *  @param {Array<{illustration_id?: string}>} printings
   *  @returns {Array<Array>} */
  MM.illustrationGroups = function (printings) {
    const groups = [];
    const byId = new Map();
    (printings || []).forEach((p) => {
      const id = p.illustration_id;
      if (id && byId.has(id)) { byId.get(id).push(p); return; }
      const group = [p];
      groups.push(group);
      if (id) byId.set(id, group);
    });
    return groups;
  };

  MM.cardDetail = async function (name, options = {}) {
    fresh.delete(name);   // sa fiche permet d'en preciser l'edition et l'etat
    const dialog = MM.modal({
      title: name, wide: 'xl',
      body: '<p class="muted">Chargement…</p>',
    });
    // Celui de la vignette d'abord : l'accueil et les nouveautes en visent plusieurs.
    const deck = options.deck || MM.deckContext;

    let data;
    async function load() {
      data = await MM.api.get(`/api/v2/cards/${encodeURIComponent(name)}/detail`);
    }
    try {
      await load();
    } catch (error) {
      dialog.body.innerHTML = MM.empty({
        icon: 'warning', title: 'Carte introuvable', text: error.message });
      return;
    }

    // Exemplaire dont on choisit l'edition, et combien de ses exemplaires
    // changent. Sans lui, un clic sur une edition la retient pour l'affichage.
    let picking = null;
    let pickQty = 1;
    function startPicking(id) {
      const line = (data.items || []).find((entry) => entry.id === id);
      picking = line ? id : null;
      pickQty = line ? line.quantity : 1;
    }
    if (options.itemId) startPicking(options.itemId);

    const editionKey = (set, number) => `${String(set || '').toUpperCase()}#${number || ''}`;
    // Editions rangees par illustration, ou a plat par date. Le choix suit
    // l'utilisateur d'une fiche a l'autre.
    let byArt = true;
    try { byArt = localStorage.getItem('mm.editions.flat') !== '1'; } catch { /* stockage refuse */ }
    // Prix de reference du projet : la tendance Cardmarket, la meilleure offre
    // a defaut. L'edition la moins chere ainsi cotee porte un repere.
    const refPrice = (p) => (p.trend_price > 0 ? p.trend_price
      : (p.low_price > 0 ? p.low_price : null));

    function render() {
      const card = data.card;
      const printings = data.printings || [];
      const items = data.items || [];
      const preferred = data.preferred_printing || null;
      const line = items.find((entry) => entry.id === picking) || null;
      if (!line) picking = null;

      const priced = printings.filter((p) => refPrice(p) != null);
      const cheapest = priced.length
        ? priced.reduce((best, p) => (refPrice(p) < refPrice(best) ? p : best))
        : null;

      // Exemplaires par edition : une edition possedee dans une autre langue
      // compte aussi, d'ou la cle extension + numero.
      const owned = new Map();
      items.forEach((entry) => {
        if (!entry.scryfall_id) return;
        const key = editionKey(entry.set_code, entry.collector_number);
        owned.set(key, (owned.get(key) || 0) + entry.quantity);
      });
      const printingOf = (entry) => printings.find((p) =>
        editionKey(p.set_code, p.collector_number)
          === editionKey(entry.set_code, entry.collector_number));

      // L'illustration de tete : l'exemplaire dont on choisit l'edition, sinon
      // l'edition affichee, sinon la moins chere hors Secret Lair et Marvel —
      // leur illustration ne represente pas la carte.
      const usual = printings.filter((p) => !p.alt_art);
      const usualCheapest = usual.filter((p) => refPrice(p) != null)
        .reduce((best, p) => (!best || refPrice(p) < refPrice(best) ? p : best), null);
      const chosen = printings.find((p) => p.scryfall_id === preferred);
      const shown = (line && line.image_normal ? line : null)
        || chosen || usualCheapest || usual[0] || cheapest || printings[0] || {};

      // Exemplaires dans le deck affiche, quand la fiche s'ouvre depuis lui.
      const inDeck = deck && data.decks.find((d) => d.deck_id === deck.deck_id);
      const here = inDeck ? inDeck.quantity || 1 : 0;
      const listed = MM.inBuylist(data.buylist, deck);

      const stats = [];
      if (card.power != null) stats.push(`${esc(card.power)}/${esc(card.toughness)}`);
      if (card.loyalty != null) stats.push(`Loyauté ${esc(card.loyalty)}`);
      if (card.defense != null) stats.push(`Défense ${esc(card.defense)}`);

      const tags = [];
      if (card.can_lead) tags.push('<span class="badge">Peut être commandant</span>');
      if (card.game_changer) tags.push(MM.gameChanger(card, { full: true }));
      if (card.popularity_rank) {
        tags.push(`<span class="badge badge--info"
          title="Rang de popularité dans les decks publics, du plus joué au moins joué"
          >Popularité nº ${MM.fmt.int(card.popularity_rank)}</span>`);
      }

      const choices = (values, current, labels) => values.map((value) => `
        <option value="${esc(value)}" ${value === current ? 'selected' : ''}
          >${esc(labels[value] || value)}</option>`).join('');

      const copies = items.length ? `
        <div class="card-detail__copies">
          <p class="label">Vos exemplaires</p>
          <div class="rows">
            ${items.map((entry) => {
              const printing = printingOf(entry);
              // Seules les finitions de l'edition se proposent ; celle qui est
              // enregistree reste, meme hors liste, pour ne pas la masquer.
              const offered = printing ? printing.finishes : Object.keys(FINISH_LABELS);
              const finishes = offered.includes(entry.finish)
                ? offered : [entry.finish, ...offered];
              const languages = entry.language in LANGUAGES
                ? Object.keys(LANGUAGES) : [entry.language, ...Object.keys(LANGUAGES)];
              return `
              <div class="row ${entry.id === picking ? 'is-picking' : ''}" data-line="${entry.id}">
                ${entry.image_small
                  ? `<img class="row__thumb" src="${esc(entry.image_small)}" alt="">`
                  : '<span class="row__thumb"></span>'}
                <div class="row__main">
                  <p class="row__title">${entry.scryfall_id
                    ? `${esc(entry.set_name || entry.set_code)}
                       <span class="dim">${esc(entry.set_code)}${entry.collector_number
                         ? ` #${esc(entry.collector_number)}` : ''}</span>`
                    : MM.availability.chip('edition')}</p>
                  <div class="cluster card-detail__fields">
                    <select class="select" id="mmCopy${entry.id}-finish" data-field="finish"
                      aria-label="Finition">
                      ${choices(finishes, entry.finish, FINISH_LABELS)}</select>
                    <select class="select" id="mmCopy${entry.id}-language" data-field="language"
                      aria-label="Langue">
                      ${choices(languages, entry.language, LANGUAGES)}</select>
                    <select class="select" id="mmCopy${entry.id}-condition" data-field="condition"
                      aria-label="État">
                      <option value="" ${entry.condition ? '' : 'selected'}>État non précisé</option>
                      ${choices(Object.keys(CONDITIONS), entry.condition, CONDITIONS)}</select>
                  </div>
                </div>
                <div class="row__aside">
                  <span class="num">×${MM.fmt.int(entry.quantity)}</span>
                  <span class="num strong">${entry.unit_price != null
                    ? MM.fmt.eur(entry.unit_price) : '—'}</span>
                  <button class="btn btn--sm ${entry.id === picking ? 'btn--primary' : ''}"
                          type="button" data-change="${entry.id}">
                    ${entry.id === picking ? 'Choisissez ci-dessous' : 'Changer l’édition'}</button>
                </div>
              </div>`;
            }).join('')}
          </div>
        </div>` : '';

      const guide = line ? `
        <div class="card-detail__pick cluster">
          <span class="small">Choisissez l’édition de
            ${line.quantity > 1 ? `
              <select class="select" data-pick-qty aria-label="Exemplaires concernés">
                ${Array.from({ length: line.quantity }, (_, i) => i + 1).map((n) => `
                  <option value="${n}" ${n === pickQty ? 'selected' : ''}>${n === line.quantity
                    ? `vos ${MM.fmt.int(n)} exemplaires` : MM.fmt.plural(n, 'exemplaire')}</option>`)
                  .join('')}
              </select>` : 'votre exemplaire'}
            ${line.scryfall_id ? `<span class="dim">— aujourd’hui ${esc(line.set_code)}${
              line.collector_number ? ` #${esc(line.collector_number)}` : ''}</span>` : ''}</span>
          <span class="grow"></span>
          <button class="btn btn--sm btn--ghost" type="button" data-pick-cancel>Annuler</button>
        </div>` : `
        <p class="xs dim card-detail__hint">L’édition choisie se montre partout où cette
          carte n’est pas un exemplaire de votre collection : decks, analyses, buylist.
          ${preferred ? `<button class="btn btn--sm btn--ghost" type="button" data-pref-reset
            >Revenir au choix automatique</button>` : ''}</p>`;

      dialog.body.innerHTML = `
        <div class="card-detail">
          <div class="card-detail__art">
            <img src="${esc(MM.img.card(shown) || '')}" alt="${esc(card.name)}">
            <p class="xs dim">${shown.set_name
              ? `${esc(shown.set_name)} · ${esc(shown.set_code || '')}` : ''}</p>
          </div>

          <div class="card-detail__info">
            <div class="card-detail__head">
              <p class="h3">${esc(card.name)}</p>
              <span class="grow"></span>
              ${MM.mana.cost(card.mana_cost)}
            </div>
            <p class="small dim">${MM.img.pips(card.color_identity)} ${esc(card.type_line)}
              ${stats.length ? `· <span class="strong">${stats.join(' · ')}</span>` : ''}</p>

            ${card.oracle_text
              ? `<p class="card-detail__oracle">${esc(card.oracle_text).replace(/\n/g, '<br>')}</p>`
              : ''}

            ${tags.length ? `<div class="card-detail__tags">${tags.join('')}</div>` : ''}

            <div class="card-detail__mine">
              <p class="cluster-2">
                ${here ? MM.availability.chip('deck') : ''}
                ${MM.availability.html(data, { deckQty: here })}
                ${data.unknown_printing ? MM.availability.chip('edition', {
                  label: data.unknown_printing > 1
                    ? `Édition à préciser sur ${MM.fmt.int(data.unknown_printing)} exemplaires`
                    : 'Édition à préciser' }) : ''}</p>
              <p>${esc(MM.availability.sentence(data))}</p>
              ${data.decks.length ? `
                <p>Jouée dans ${data.decks.map((d) =>
                  `<a href="/decks/${encodeURIComponent(d.deck_id)}">${esc(d.name)}</a>${
                    d.quantity > 1 ? ` (×${MM.fmt.int(d.quantity)})` : ''}`)
                  .join(', ')}</p>` : ''}
            </div>

            <div class="card-detail__market">
              <button class="btn btn--sm btn--outline" type="button" data-buylist
                >${listed ? `${MM.icons.check}<span>Retirer de ma buylist</span>`
                  : `${MM.icons.plus}<span>Ajouter à ma buylist</span>`}</button>
              <a class="btn btn--sm" target="_blank" rel="noopener"
                 href="${esc(MM.market.buy(card.name))}"
                >Acheter<span class="sr-only"> sur Cardmarket (nouvel onglet)</span></a>
              <a class="btn btn--sm" target="_blank" rel="noopener"
                 href="${esc(MM.market.sell(card.name))}"
                >Vendre<span class="sr-only"> sur RELIC-TRADE (nouvel onglet)</span></a>
              <a class="btn btn--sm"
                 href="/cartes/commandant?card=${encodeURIComponent(card.name)}"
                >Trouver un commandant</a>
            </div>
          </div>
        </div>

        ${copies}

        <div class="card-detail__editions">
          <p class="label">${MM.fmt.plural(printings.length, 'édition')}
            ${priced.length < printings.length
              ? `<span class="dim">· ${MM.fmt.int(printings.length - priced.length)} sans cote</span>`
              : ''}</p>
          ${guide}
          ${editionsHtml(printings, tile)}
        </div>`;

      function tile(p) {
        const count = owned.get(editionKey(p.set_code, p.collector_number)) || 0;
        const marks = [];
        if (count) marks.push(`<span class="badge badge--ok">Possédée ×${MM.fmt.int(count)}</span>`);
        if (p.scryfall_id === preferred) marks.push('<span class="badge badge--info">Affichée</span>');
        else if (p === cheapest && !count) {
          marks.push('<span class="badge badge--info" title="Prix de référence du projet">La moins chère</span>');
        }
        const edition = p.set_name || p.set_code || '—';
        const gesture = line ? 'Choisir cette édition pour votre exemplaire'
          : 'Montrer cette carte dans cette édition sur les autres écrans';
        return `
        <article class="mtg-card ${p === cheapest ? 'is-cheapest' : ''} ${count ? 'is-mine' : ''}"
                 data-pick="${esc(p.scryfall_id)}" title="${gesture}">
          <div class="mtg-card__frame" data-no-detail>
            ${MM.img.frame({
              card_name: card.name,
              image_normal: p.image_normal, image_small: p.image_small,
            })}
          </div>
          <div class="mtg-card__foot">
            <button class="mtg-card__name" type="button" data-no-detail
                    data-edition="${esc(p.scryfall_id)}" aria-label="${gesture} : ${esc(edition)}"
              ><span class="clamp-2">${esc(edition)}</span></button>
            <span class="mtg-card__meta">
              <span>${esc(p.set_code || '')}${p.collector_number
                ? ` #${esc(p.collector_number)}` : ''}</span>
              <span class="dim">${esc(MM.fmt.rarity(p.rarity))}</span>
              ${refPrice(p) != null
                ? `<span class="mtg-card__price">${MM.fmt.eur(refPrice(p))}</span>`
                : '<span class="dim">non cotée</span>'}
            </span>
            <span class="mtg-card__meta">
              <span class="dim">${MM.fmt.date(p.released_at)}</span>
              ${(p.foil_trend || p.foil_low) != null
                ? `<span class="dim">foil ${MM.fmt.eur(p.foil_trend || p.foil_low)}</span>` : ''}
            </span>
            <span class="mtg-card__meta">
              <span class="cluster">${marks.join('')}</span>
              <button class="btn btn--sm btn--ghost" type="button"
                      data-add="${esc(p.scryfall_id)}"
                      title="Ajouter un exemplaire de cette édition à votre collection"
                      aria-label="Ajouter à ma collection : ${esc(edition)}"
                >${MM.icons.plus}<span>Ma collection</span></button>
            </span>
          </div>
        </article>`;
      }
    }

    /** La grille des editions. Celles qui reprennent la meme illustration se
     *  suivent sous un titre commun : choisir entre elles, c'est choisir un
     *  cadre, une finition ou un prix, pas une image. Les illustrations
     *  propres a une seule edition passent en tete, a la demande de
     *  l'utilisateur. Une edition dont l'illustration est inconnue reste seule. */
    function editionsHtml(printings, tile) {
      const groups = MM.illustrationGroups(printings);
      const shared = groups.filter((group) => group.length > 1);
      const grid = (list) => `<div class="card-grid card-grid--lg">${list.map(tile).join('')}</div>`;
      if (!shared.length) return `<div class="editions">${grid(printings)}</div>`;

      const toggle = `
        <label class="switch editions__toggle">
          <input type="checkbox" data-by-art ${byArt ? 'checked' : ''}>
          <span class="switch__track"></span>
          <span class="small">Regrouper les éditions qui partagent une illustration</span>
        </label>`;
      if (!byArt) return `<div class="editions">${toggle}${grid(printings)}</div>`;

      const single = groups.filter((group) => group.length === 1).flat();
      const artists = (group) => [...new Set(group.map((p) => p.artist).filter(Boolean))].join(', ');
      return `
        <div class="editions">
          ${toggle}
          ${single.length ? `
            <section class="editions__group">
              <p class="small"><span class="strong">Illustration propre à une seule édition</span>
                <span class="dim">· ${MM.fmt.plural(single.length, 'édition')}</span></p>
              ${grid(single)}
            </section>` : ''}
          ${shared.map((group) => `
            <section class="editions__group">
              <p class="small"><span class="strong">Même illustration</span>
                <span class="dim">· ${MM.fmt.plural(group.length, 'édition')}${
                  artists(group) ? ` · ${esc(artists(group))}` : ''}</span></p>
              ${grid(group)}
            </section>`).join('')}
        </div>`;
    }

    /** Redessine sans perdre la position de lecture : la liste des editions
     *  defile a part, et la fenetre elle-meme peut defiler.
     *  @param {Element} from le controle actionne, qui reprend le focus */
    function redraw(from) {
      const grid = el('.editions', dialog.body);
      const gridTop = grid ? grid.scrollTop : 0;
      const bodyTop = dialog.body.scrollTop;
      MM.keepFocus(render, from);
      // Le controle a pu disparaitre avec son geste (« Annuler ») : la fenetre
      // garde le focus, sans quoi Tab repartirait de son premier bouton.
      if (dialog.root.isConnected && document.activeElement === document.body) {
        el('.modal__box', dialog.root).focus({ preventScroll: true });
      }
      const fresh = el('.editions', dialog.body);
      if (fresh) fresh.scrollTop = gridTop;
      dialog.body.scrollTop = bodyTop;
      settle();
    }

    /** Relit la fiche apres un changement, et previent l'ecran en dessous. */
    async function refresh(from) {
      await load();
      redraw(from);
      // Sans quoi la vignette disait encore « Non possedee » d'une carte qu'on
      // vient d'ajouter, et l'ajout semblait perdu.
      spreadFacts(data.card.name, data);
      document.dispatchEvent(new CustomEvent('mm:card-change', {
        detail: { card_name: data.card.name, scope: 'printing', delta: 0, id: null },
      }));
    }

    render();

    dialog.body.addEventListener('change', async (event) => {
      const art = event.target.closest('[data-by-art]');
      if (art) {
        byArt = art.checked;
        try { localStorage.setItem('mm.editions.flat', byArt ? '0' : '1'); } catch { /* stockage refuse */ }
        redraw(art);
        return;
      }
      const qty = event.target.closest('[data-pick-qty]');
      if (qty) { pickQty = Number(qty.value); return; }

      const field = event.target.closest('[data-field]');
      if (!field) return;
      const lineId = Number(field.closest('[data-line]').dataset.line);
      field.disabled = true;
      try {
        const result = await MM.api.patch(`/api/v2/collection/items/${lineId}`,
          { [field.dataset.field]: field.value });
        MM.toast.ok(result.merged
          ? 'Exemplaire regroupé avec ceux qui avaient déjà cette description.'
          : 'Exemplaire mis à jour.');
        if (picking === lineId) picking = result.id;
        await refresh(field);
      } catch (error) {
        MM.toast.error(error.message);
        field.disabled = false;
      }
    });

    // Chaque edition porte deux gestes : l'ajouter, ou la choisir. Le second temps
    // d'un double appui sur le premier ajoutait un exemplaire de plus. Le delai part
    // de l'appui, et non de la reponse : quatre ajouts voulus en comptent quatre.
    let writing = false;
    let ready = 0;
    async function write(gesture) {
      if (writing || performance.now() < ready) return;
      writing = true;
      ready = performance.now() + DOUBLE_MS;
      try {
        await gesture();
      } catch (error) {
        MM.toast.error(error.message);
      } finally {
        writing = false;
      }
    }

    dialog.body.addEventListener('click', (event) => {
      const change = event.target.closest('[data-change]');
      if (change) {
        const id = Number(change.dataset.change);
        if (picking === id) picking = null; else startPicking(id);
        redraw(change);
        const guide = el('.card-detail__pick', dialog.body);
        if (guide) {
          guide.scrollIntoView({ block: 'nearest',
            behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
        }
        return;
      }

      const cancel = event.target.closest('[data-pick-cancel]');
      if (cancel) {
        const line = picking;
        picking = null;
        redraw(cancel);
        // Le bouton qui avait ouvert ce choix.
        const opener = el(`[data-change="${line}"]`, dialog.body);
        if (opener) opener.focus({ preventScroll: true });
        return;
      }

      if (event.target.closest('[data-pick-qty]')) return;

      const reset = event.target.closest('[data-pref-reset]');
      if (reset) {
        write(async () => {
          await MM.api.del(`/api/v2/cards/${encodeURIComponent(data.card.name)}/printing`);
          MM.toast.ok('L’édition affichée est de nouveau choisie automatiquement.');
          await refresh(reset);
        });
        return;
      }

      const buylist = event.target.closest('[data-buylist]');
      if (buylist) {
        write(async () => {
          data.buylist = await MM.toggleBuylist(data.card.name,
            MM.inBuylist(data.buylist, deck), deck);
          redraw(buylist);
        });
        return;
      }

      const add = event.target.closest('[data-add]');
      if (add) {
        const printing = data.printings.find((p) => p.scryfall_id === add.dataset.add);
        if (!printing) return;
        write(async () => {
          await MM.api.post('/api/v2/collection/items', {
            card_name: data.card.name, quantity: 1,
            set_code: printing.set_code, collector_number: printing.collector_number,
            // Une edition toute foil ne s'ajoute pas en non foil.
            finish: printing.finishes.includes('nonfoil') ? 'nonfoil' : printing.finishes[0],
          });
          MM.toast.ok(`Exemplaire ${printing.set_code} ajouté à votre collection.`);
          await refresh(add);
        });
        return;
      }

      const picked = event.target.closest('[data-pick]');
      if (!picked) return;
      const printing = picked.dataset.pick;
      write(async () => {
        if (picking) {
          await MM.api.post(`/api/v2/collection/items/${picking}/printing`,
            { scryfall_id: printing, quantity: pickQty });
          MM.toast.ok('Édition de l’exemplaire enregistrée.');
          picking = null;
        } else {
          await MM.api.post(
            `/api/v2/cards/${encodeURIComponent(data.card.name)}/printing`,
            { scryfall_id: printing });
          MM.toast.ok('Édition affichée enregistrée.');
        }
        await refresh(el('[data-edition]', picked));
      });
    });
  };

  // L'illustration et le titre d'une carte ouvrent sa fiche, sur tous les
  // ecrans sans exception. Deux d'entre eux envoyaient ailleurs le clic sur
  // l'illustration — vers la recherche de commandant — et l'on ne savait plus
  // d'un ecran a l'autre ce qu'un clic sur une carte allait faire. Cette
  // recherche a desormais son bouton, sous chaque vignette.
  // En phase de capture : la vignette entiere est souvent cliquable pour autre
  // chose.
  document.addEventListener('click', (event) => {
    const label = event.target.closest(
      '[data-card-detail], .mtg-card__name, .mtg-card__frame, .deck-line__name');
    if (!label || label.hasAttribute('data-no-detail')) return;

    const tile = label.closest('.mtg-card');
    const itemId = tile && tile.dataset.id ? Number(tile.dataset.id) : null;
    const { deck } = (tile && tiles.get(Number(tile.dataset.tile)) || {}).options || {};
    const name = label.dataset.cardDetail
      || (label.classList.contains('mtg-card__frame')
        ? (tile && tile.dataset.name)
        : (label.getAttribute('title') || label.textContent.trim()));
    if (!name) return;
    event.preventDefault();
    event.stopPropagation();
    MM.cardDetail(name, { itemId, deck });
  }, true);

  /** Squelettes de chargement pour une grille de cartes. */
  MM.cardSkeletons = function (count = 12) {
    return Array.from({ length: count }, () => `
      <div class="mtg-card">
        <div class="skeleton skeleton--card"></div>
        <div class="skeleton skeleton--text" style="width:70%;margin-top:8px"></div>
      </div>`).join('');
  };

  /**
   * Fenetre « Ajouter une carte au deck » : un nom a chercher, les resultats
   * en grille, et le reglage « dans le deck » de chaque vignette pour ajouter.
   *
   * La recherche part sur Entree, pas a chaque frappe : les resultats
   * s'affichent assez grands pour reconnaitre une carte a son illustration
   * avant de l'ajouter. La fenetre ne se ferme pas apres un ajout — on enchaine
   * les cartes — et, a la souris ou au clavier, rend la main au champ.
   *
   * Le deck vise est celui de MM.deckContext ; l'ecran qui l'ouvre se met a
   * jour en ecoutant « mm:card-change ».
   *
   * @param {object} options
   *   title   {string} titre de la fenetre
   *   deckQty {(name:string)=>number} exemplaires deja dans le deck, pour que
   *     le reglage d'une carte deja presente ne reparte pas d'un zero trompeur
   *   ready   {()=>Promise} attendue avant d'afficher des quantites : le
   *     contenu du deck peut arriver apres l'ouverture de la fenetre
   *   basics  {boolean} proposer d'emblee les terrains de base, qu'on ajoute
   *     et retire par dizaines sans avoir a les chercher
   *   onClose {()=>void} une fois la fenetre refermee
   * @returns {object} la fenetre { root, body, close }
   */
  /** Les terrains de base, Wastes compris pour les decks incolores. */
  const BASIC_LANDS = ['Plains', 'Island', 'Swamp', 'Mountain', 'Forest', 'Wastes'];

  MM.addCardDialog = function ({ title = 'Ajouter une carte au deck',
                                 deckQty = () => 0,
                                 ready = () => Promise.resolve(),
                                 basics = false, onClose = null } = {}) {
    const dialog = MM.modal({
      title,
      wide: true,
      body: `<div class="stack">
               ${basics ? `
                 <div class="stack-2">
                   <p class="label">Terrains de base</p>
                   <div id="mmBasics" class="card-grid card-grid--sm">
                     ${MM.cardSkeletons(BASIC_LANDS.length)}</div>
                 </div>` : ''}
               <div class="field">
                 <label class="label" for="mmAddCard">Nom de la carte</label>
                 <input class="input" id="mmAddCard" type="text" autocomplete="off" data-recall
                        placeholder="Tapez un nom puis appuyez sur Entrée">
               </div>
               <div id="mmAddResults"></div>
             </div>`,
      onClose() {
        document.removeEventListener('mm:card-change', onChange);
        if (onClose) onClose();
      },
    });

    const input = el('#mmAddCard', dialog.root);
    const host = el('#mmAddResults', dialog.root);

    if (basics) {
      const basicHost = el('#mmBasics', dialog.root);
      Promise.all([MM.resolveCards(BASIC_LANDS), ready()])
        .then(([resolved]) => {
          basicHost.innerHTML = BASIC_LANDS.map((name) => MM.cardTile(
            { ...(resolved[name] || {}), card_name: name },
            // Un terrain de base se trouve partout : ni l'acheter, ni le vendre,
            // ni lui chercher un commandant n'a de sens.
            { variant: 'deck', deckQty: deckQty(name),
              without: ['buy', 'sell', 'commander'] })).join('');
        })
        .catch(() => { basicHost.innerHTML = ''; });
    }

    let asked = 0;   // une reponse en retard ne remplace pas la bonne
    async function search() {
      const mine = (asked += 1);
      const term = input.value.trim();
      if (term.length < 2) {
        host.innerHTML = '<p class="muted small">Saisissez au moins deux caractères.</p>';
        MM.announce('Saisissez au moins deux caractères.');
        return;
      }
      host.innerHTML = `<div class="card-grid">${MM.cardSkeletons(8)}</div>`;
      try {
        const [data] = await Promise.all([
          MM.api.get(`/api/v2/cards/suggest?q=${encodeURIComponent(term)}&limit=20`),
          ready(),
        ]);
        if (mine !== asked) return;
        const found = data.cards || [];
        MM.announce(found.length ? MM.fmt.plural(found.length, 'carte trouvée', 'cartes trouvées')
          : 'Aucune carte trouvée');
        if (!found.length) {
          host.innerHTML = MM.empty({
            icon: 'search', title: 'Aucune carte trouvée',
            text: `Aucune carte ne correspond à « ${term} ».` });
          return;
        }
        host.innerHTML = `<div class="card-grid">${found.map((card) => MM.cardTile(card, {
          variant: 'deck',
          deckQty: deckQty(card.card_name || card.name || ''),
          note: card.printed_name && card.printed_name !== card.name
            ? esc(card.printed_name) : '',
        })).join('')}</div>`;
      } catch (err) {
        if (mine !== asked) return;
        host.innerHTML = MM.empty({
          icon: 'warning', title: 'Recherche impossible', text: err.message });
        MM.announce(`Recherche impossible. ${err.message}`);
      }
    }

    // Apres un ajout, le champ reprend la main, son texte selectionne : le nom
    // suivant se tape sans avoir a effacer le precedent. Sans faire defiler : le
    // « + » suivant tombait sur une autre carte. Un terrain de base s'ajoute
    // plusieurs fois de suite, et au doigt le clavier recouvrirait la liste.
    function onChange({ detail }) {
      if (detail.scope !== 'deck' || BASIC_LANDS.includes(detail.card_name)
          || matchMedia('(pointer: coarse)').matches) return;
      input.focus({ preventScroll: true });
      input.select();
    }
    document.addEventListener('mm:card-change', onChange);

    input.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter') return;
      event.preventDefault();
      search();
    });

    input.focus();
    return dialog;
  };

  /* ══ Mana d'un deck ════════════════════════════════════════════════════ */

  /** Barres de la courbe : les couts 0 a 6, puis 7 et plus. La reference
   *  servie par l'API suit le meme decoupage. */
  const BUCKETS = 8;

  const BASICS = { plains: 'W', island: 'U', swamp: 'B', mountain: 'R', forest: 'G' };

  /** Une reference par commandant et par page : elle ne bouge pas d'un
   *  affichage a l'autre, et plusieurs courbes peuvent la partager. */
  const referenceCache = new Map();

  MM.mana = {
    COLORS: ['W', 'U', 'B', 'R', 'G'],

    /** Un cout « {2}{U}{U} » rendu en jetons lisibles. */
    cost(value) {
      const parts = (value || '').match(/\{[^}]+\}/g) || [];
      if (!parts.length) return '';
      return `<span class="mana-cost">${parts.map((symbol) => {
        const inner = symbol.slice(1, -1);
        const color = MM.mana.COLORS.find((c) => inner === c);
        return `<span class="mana-token ${color ? `mana-token--${color}` : ''}"
                      title="${esc(symbol)}">${esc(inner)}</span>`;
      }).join('')}</span>`;
    },

    /** Symboles colores exiges par les couts, face avant seule et sans le
     *  commandant : le compte d'« Ameliorer » (roles_deck.py). Un symbole hybride
     *  compte pour chacune de ses couleurs, faute de savoir laquelle sera payee. */
    symbols(list, commander = null) {
      const counts = { W: 0, U: 0, B: 0, R: 0, G: 0 };
      list.forEach((card) => {
        if (commander && MM.isCommander(commander, card.card_name)) return;
        const matches = (card.mana_cost || '').split('//')[0].match(/\{[^}]+\}/g) || [];
        matches.forEach((symbol) => {
          MM.mana.COLORS.forEach((color) => {
            if (symbol.includes(color)) counts[color] += card.quantity || 1;
          });
        });
      });
      return counts;
    },

    /** Sources de mana : toute carte dont le texte ajoute du mana d'une
     *  couleur — terrains comme artefacts. « any » compte a part. Un terrain de
     *  recherche vaut pour ce qu'il rapporte. Meme regle qu'« Ameliorer »
     *  (roles_deck.sources), commandant a part. */
    sources(list, commander = null) {
      const counts = { W: 0, U: 0, B: 0, R: 0, G: 0, any: 0 };
      list.forEach((card) => {
        if (commander && MM.isCommander(commander, card.card_name)) return;
        const text = card.oracle_text || '';
        const found = new Set();
        // « Add » jusqu'a la fin de la phrase : evite de compter un symbole
        // mentionne ailleurs dans le texte de la carte. Le mot entier : un cout
        // « additional {1}{B} » n'ajoute rien.
        (text.match(/\b[Aa]dds?\b[^.]*/g) || []).forEach((segment) => {
          if (/any (one )?color|any type|chosen color/i.test(segment)) found.add('any');
          MM.mana.COLORS.forEach((color) => {
            if (segment.includes(`{${color}}`)) found.add(color);
          });
        });
        if (!found.size && /search your library/i.test(text) && MM.mana.lands([card]).front) {
          Object.entries(BASICS).forEach(([land, color]) => {
            if (new RegExp(`\\b${land}\\b`, 'i').test(text)) found.add(color);
          });
          if (!found.size) found.add('any');
        }
        // « Ajoute {R} ou un mana de la couleur choisie » : une seule source.
        (found.has('any') ? ['any'] : [...found])
          .forEach((key) => { counts[key] += card.quantity || 1; });
      });
      return counts;
    },

    /** Terrains du deck : ceux qui en sont un d'emblee, et ceux qui ne le
     *  deviennent qu'au verso — a ne pas confondre dans un compte de mana. */
    lands(list) {
      let front = 0;
      let back = 0;
      list.forEach((card) => {
        const faces = (card.type_line || '').split('//');
        const quantity = card.quantity || 1;
        if (/\bLand\b/i.test(faces[0])) front += quantity;
        else if (faces.length > 1 && /\bLand\b/i.test(faces.slice(1).join(' '))) {
          back += quantity;
        }
      });
      return { front, back };
    },

    /** Sorts du deck : ni terrains, ni commandant. Le commandant est une
     *  donnee du deck et non un choix de construction ; le compter fausserait
     *  la comparaison avec des decks qui le portent tous. Une carte dont le
     *  cout est inconnu sort du calcul plutot que de passer pour un sort a
     *  zero mana. */
    spells(list, commander = null) {
      return (list || []).filter((card) => {
        if (/Land/i.test(card.type_line || '')) return false;
        if (card.mana_value === null || card.mana_value === undefined) return false;
        return !(commander && MM.isCommander(commander, card.card_name));
      });
    },

    /** Cout de mana moyen des sorts, chaque exemplaire comptant pour un.
     *  null quand le deck n'a aucun sort au cout connu. */
    average(list, commander = null) {
      let sum = 0;
      let copies = 0;
      MM.mana.spells(list, commander).forEach((card) => {
        const quantity = card.quantity || 1;
        sum += Number(card.mana_value) * quantity;
        copies += quantity;
      });
      return copies ? sum / copies : null;
    },

    /** Part de chaque cout dans les sorts du deck, en pourcentage. */
    shares(list, commander = null) {
      const buckets = new Array(BUCKETS).fill(0);
      MM.mana.spells(list, commander).forEach((card) => {
        buckets[Math.min(BUCKETS - 1, Math.floor(card.mana_value))] += card.quantity || 1;
      });
      const total = buckets.reduce((sum, count) => sum + count, 0);
      return { buckets, total, shares: buckets.map((c) => (total ? (c / total) * 100 : 0)) };
    },

    /** Courbe de mana, terrains et commandant exclus. Chaque barre porte sa
     *  part du deck, et la plus haute occupe toute la hauteur donnee.
     *
     *  `commander` et `reference` sont facultatifs : donnes, ils ajoutent la
     *  courbe moyenne des decks qui jouent le meme commandant, en repere par
     *  dessus les barres, et la comparaison des couts moyens sous la courbe.
     *  Sans reference, le cout moyen du deck s'affiche seul.
     *
     *  `average: false` retire cette ligne : dans un bandeau, elle volait a la
     *  courbe la hauteur qui porte toute son information, et le chiffre se lit
     *  mieux range avec les autres donnees du deck (voir `rows`). */
    curve(list, height = 40, { commander = null, reference = null, average = true } = {}) {
      const { buckets, total, shares } = MM.mana.shares(list, commander);
      const refShares = (reference && reference.curve && reference.curve.length === BUCKETS)
        ? reference.curve : null;
      // Une echelle commune aux deux courbes, sans quoi le repere se lirait
      // dans une autre unite que la barre qu'il surplombe.
      const scale = Math.max(...shares, ...(refShares || []), 1);

      const bars = shares.map((share, index) => {
        const label = index === BUCKETS - 1 ? `${index}+` : `${index}`;
        const count = buckets[index];
        const refShare = refShares ? refShares[index] : null;
        const title = `${count} carte${count > 1 ? 's' : ''} à ${label}`
          + ` — ${Math.round(share)} % des sorts`
          + (refShare === null ? '' : `, contre ${Math.round(refShare)} % pour ce commandant`);
        return `
        <span class="curve__bar" data-bucket="${index}" title="${esc(title)}">
          <span class="curve__pct" aria-hidden="true">${count ? `${Math.round(share)} %` : ''}</span>
          <span class="curve__track" aria-hidden="true">
            <span class="curve__fill" style="height:${(share / scale) * 100}%"></span>
            ${refShare === null ? '' : `<span class="curve__ref"
              style="bottom:${(refShare / scale) * 100}%"></span>`}
          </span>
          <span class="curve__label" aria-hidden="true">${label}</span>
        </span>`;
      }).join('');

      // Les barres ne disent rien a qui ne les voit pas : la courbe entiere se
      // lit d'une traite, dans l'ordre des couts. A cote et non en role="img" :
      // un ecran qui fait des barres des boutons les rendrait muettes.
      const reading = shares.map((share, index) =>
        `coût ${index}${index === BUCKETS - 1 ? ' et plus' : ''} : `
        + `${MM.fmt.plural(buckets[index], 'carte')}, ${Math.round(share)} %`
        + (refShares ? ` contre ${Math.round(refShares[index])} % en moyenne` : '')).join(' ; ');

      return `<div class="curve-block">
        <p class="sr-only">Courbe de mana. ${esc(reading)}.</p>
        <div class="curve" style="--curve-h:${height}px">${bars}</div>
        ${average && total ? MM.mana.averageLine(list, commander, reference) : ''}
      </div>`;
    },

    /** Le cout moyen du deck, compare a celui des decks du meme commandant. */
    averageLine(list, commander = null, reference = null) {
      const average = MM.mana.average(list, commander);
      if (average === null) return '';

      const ref = reference && reference.avg_mana_value ? reference : null;
      const delta = ref ? MM.mana.delta(average, ref.avg_mana_value) : null;
      // Un deck plus cher n'est ni meilleur ni pire : l'ecart se donne sans
      // jugement, d'ou l'absence de couleur.
      const gap = delta === null ? ''
        : `<span class="curve-avg__delta">${MM.mana.gap(delta, MM.fmt.dec(Math.abs(delta)))}</span>`;
      const title = ref
        ? `Coût de mana moyen des sorts du deck, hors terrains et commandant, `
          + `comparé à ${MM.fmt.dec(ref.avg_mana_value)} pour ${MM.fmt.int(ref.decks)} `
          + `deck${ref.decks > 1 ? 's' : ''} jouant ${ref.commander}`
        : 'Coût de mana moyen des sorts du deck, hors terrains et commandant';

      return `<div class="curve-avg" title="${esc(title)}">
        <span class="curve-avg__label">Coût moyen</span>
        <b class="curve-avg__value">${MM.fmt.dec(average)}</b>
        ${ref ? `<span class="curve-avg__ref">
          <i class="curve-avg__key" aria-hidden="true"></i>
          contre <b>${MM.fmt.dec(ref.avg_mana_value)}</b>
          <span class="dim">pour les decks ${esc(ref.commander)},</span></span> ${gap}` : ''}
      </div>`;
    },

    /** Courbe moyenne des decks publics jouant ce commandant, ou null.
     *  Les pages l'attendent avant de dessiner leur courbe ; une meme page en
     *  demandant plusieurs fois ne declenche qu'un appel. */
    reference(commander) {
      const name = String(commander || '').trim();
      if (!name) return Promise.resolve(null);
      if (!referenceCache.has(name)) {
        referenceCache.set(name, MM.api
          .get('/api/v2/stats/mana-curve' + MM.api.qs({ commander: name }))
          .then((data) => (data && data.reference) || null)
          // La comparaison est un supplement : son echec laisse la courbe, et la
          // lecture suivante la redemande.
          .catch(() => { referenceCache.delete(name); return null; }));
      }
      return referenceCache.get(name);
    },

    /** Une ligne de comptes colores, avec la part de chacun. */
    row(label, counts, extra) {
      const shown = MM.mana.COLORS.filter((color) => counts[color] > 0);
      if (!shown.length && !extra) return '';
      // Les sources « de n'importe quelle couleur » restent hors du calcul :
      // elles alimentent toutes les couleurs et fausseraient la repartition.
      const total = shown.reduce((sum, color) => sum + counts[color], 0);
      // Chaque couleur porte sa classe : c'est elle qui lui donne sa colonne,
      // toujours la meme d'une rangee a l'autre, pour que le blanc des symboles
      // tombe au-dessus du blanc des sources. Une couleur absente laisse sa
      // colonne vide plutot que de decaler les suivantes.
      return `
        <div class="mana-row mana-row--colors">
          <span class="mana-row__label">${esc(label)}</span>
          ${shown.map((color) => `
            <span class="mana-count mana-count--${color}"
                  title="${counts[color]} sur ${total} — ${esc(label.toLowerCase())}, ${MM.fmt.color(color)}">
              <span class="mana-count__n"><span class="pip pip--${color}" role="img"
                aria-label="${MM.fmt.color(color)}"></span>${counts[color]}</span>
              <span class="dim">${Math.round((counts[color] / total) * 100)} %</span></span>`).join('')}
          ${extra || ''}
        </div>`;
    },

    /** Le cout moyen au gabarit des autres donnees du deck, pour les ecrans
     *  qui le sortent de sous la courbe. La comparaison ne redit pas le nom du
     *  commandant : la ligne vit sous un bandeau qui le porte deja. */
    avgRow(list, commander = null, reference = null) {
      const average = MM.mana.average(list, commander);
      if (average === null) return '';
      const ref = reference && reference.avg_mana_value ? reference : null;
      const delta = ref ? MM.mana.delta(average, ref.avg_mana_value) : null;
      const title = ref
        ? `Coût de mana moyen des sorts du deck, hors terrains et commandant, `
          + `comparé à ${MM.fmt.dec(ref.avg_mana_value)} pour ${MM.fmt.int(ref.decks)} `
          + `deck${ref.decks > 1 ? 's' : ''} jouant ${ref.commander}`
        : 'Coût de mana moyen des sorts du deck, hors terrains et commandant';
      return `
        <div class="mana-row" title="${esc(title)}">
          <span class="mana-row__label">Coût moyen</span>
          <span class="mana-count"><span class="strong">${MM.fmt.dec(average)}</span></span>
          ${ref ? `<span class="xs dim">
            <i class="curve-avg__key" aria-hidden="true"></i>
            contre ${MM.fmt.dec(ref.avg_mana_value)} pour ce commandant,
            ${MM.mana.gap(delta, MM.fmt.dec(Math.abs(delta)))}</span>` : ''}
        </div>`;
    },

    /** L'ecart de deux couts moyens, pris sur les centiemes qui s'affichent :
     *  « 3,21 contre 3,08 » annoncait sinon 0,14 de plus. toFixed n'arrondit pas
     *  comme l'affichage une moyenne qui finit par un 5. */
    delta(mine, other) {
      const shown = (value) => Number(MM.fmt.dec(value).replace(',', '.'));
      return shown(mine) - shown(other);
    },

    /** L'ecart a la moyenne dit en toutes lettres : un « (+2,3) » se lisait
     *  comme une addition a la moyenne, pas comme une difference. */
    gap(delta, shown) {
      if (shown === MM.fmt.dec(0) || shown === MM.fmt.dec(0, 1)) return 'soit autant';
      return `soit ${shown} de ${delta > 0 ? 'plus' : 'moins'}`;
    },

    /** Symboles exiges, sources et terrains — la lecture des couleurs.
     *  `average: true` y ajoute le cout moyen, quand la courbe ne le porte
     *  plus elle-meme. `lands` ({ low, high }) situe les terrains parmi les decks
     *  de tous les commandants : la moyenne d'un seul oublie ceux de base. */
    rows(list, { commander = null, reference = null, average = false, lands = null } = {}) {
      const src = MM.mana.sources(list, commander);
      const land = MM.mana.lands(list);
      return `
        <div class="mana-rows">
          ${MM.mana.row('Symboles', MM.mana.symbols(list, commander))}
          ${MM.mana.row('Sources', src, src.any
            ? `<span class="xs dim mana-row__extra">+ ${src.any} toutes couleurs</span>`
            : '')}
          <div class="mana-row">
            <span class="mana-row__label">Terrains</span>
            <span class="mana-count"><span class="strong">${land.front}</span></span>
            ${land.back ? `<span class="xs dim"
              title="Cartes dont seule la face arrière est un terrain"
              >+ ${land.back} au verso</span>` : ''}
            ${lands ? `<span class="xs dim"
              title="Huit decks Commander sur dix, à un coût moyen proche du vôtre"
              >le plus souvent ${lands.low} à ${lands.high} à ce coût moyen, tous commandants
              confondus</span>` : ''}
          </div>
          ${average ? MM.mana.avgRow(list, commander, reference) : ''}
        </div>`;
    },

    /** Courbe et repartition cote a cote, pour les ecrans qui n'ont qu'une
     *  place a leur donner. */
    block(list, height = 40, options = {}) {
      return `<div class="mana-block">
        ${MM.mana.curve(list, height, options)}
        ${MM.mana.rows(list, { commander: options.commander })}
      </div>`;
    },
  };

  /**
   * Resout un lot de noms de cartes : illustration, rarete, prix, disponibilite.
   * Les endpoints d'analyse ne renvoient que des noms.
   *
   * @param {string[]} names
   * @param {object} options { deckId } le deck consulte : chaque carte dit alors
   *   combien il en cite, dans `deck_quantity`
   * @returns {Promise<Object<string, object>>} indexe par le nom demande
   */
  MM.resolveCards = async function (names, { deckId } = {}) {
    const unique = [...new Set(names.filter(Boolean))];
    if (!unique.length) return {};
    const chunks = [];
    for (let i = 0; i < unique.length; i += 400) chunks.push(unique.slice(i, i + 400));
    const results = await Promise.all(
      chunks.map((chunk) => MM.api.post('/api/v2/cards/resolve',
        { names: chunk, deck_id: deckId })));
    return Object.assign({}, ...results.map((result) => result.cards || {}));
  };

  /**
   * Selecteur de deck partage par les pages d'analyse.
   * Preselectionne ?deck= de l'URL, sinon le premier deck.
   *
   * @param {HTMLElement} host  conteneur ou injecter le champ
   * @param {(deck:object)=>void} onChange
   * @returns {Promise<object[]>} les decks charges
   */
  /**
   * Selecteur de deck.
   * @param {object} options { label, autoSelect } — autoSelect:false laisse le
   *   champ vide et n'analyse rien tant que l'utilisateur n'a pas choisi. Un
   *   deck passe dans l'URL reste honore dans les deux cas.
   */
  MM.deckPicker = async function (host, onChange,
                                  { label = 'Deck à analyser', autoSelect = true } = {}) {
    host.innerHTML = '<div class="skeleton skeleton--text" style="width:260px;height:38px"></div>';
    let decks = [];
    let lastDeckId = null;
    try {
      const data = await MM.api.get('/api/v2/decks');
      decks = data.decks;
      // Le deck sur lequel on travaille, retenu d'une visite a l'autre.
      lastDeckId = data.last_deck_id || null;
    } catch (err) {
      host.innerHTML = `<p class="small" style="color:var(--danger)">${esc(err.message)}</p>`;
      return [];
    }

    if (!decks.length) {
      host.innerHTML = MM.empty({
        icon: 'decks',
        title: 'Aucun deck à analyser',
        text: 'Importez une liste ou créez un deck pour utiliser cet outil.',
        action: { href: '/collection/import?type=deck', label: 'Importer un deck' },
      });
      return [];
    }

    // Le deck vise par l'URL prime ; sinon on reprend celui de la derniere
    // fois, sur cet ecran comme sur les autres. Sans souvenir, le premier deck
    // de la liste, quand l'ecran en demande un d'emblee.
    const requested = new URLSearchParams(location.search).get('deck');
    const current = decks.find((deck) => deck.deck_id === requested)
      || decks.find((deck) => deck.deck_id === lastDeckId)
      || (autoSelect ? decks[0] : null);

    // Le menu se lit de A a Z : c'est par son nom qu'on y cherche un deck.
    // L'ordre de l'API, du plus recemment modifie au plus ancien, reste celui
    // du choix par defaut ci-dessus.
    const ordered = decks.slice()
      .sort((a, b) => (a.name || '').localeCompare(b.name || '', 'fr'));

    host.innerHTML = `
      <div class="field" style="max-width:420px">
        <label class="label" for="mmDeckPick">${esc(label)}</label>
        <select class="select" id="mmDeckPick">
          ${current ? '' : '<option value="" selected>Choisissez un deck…</option>'}
          ${ordered.map((deck) => `
            <option value="${esc(deck.deck_id)}" ${deck === current ? 'selected' : ''}>
              ${esc(deck.name)}
            </option>`).join('')}
        </select>
      </div>`;

    /** Retenir le deck courant : un echec ici ne doit rien interrompre. */
    function remember(deckId) {
      if (deckId === lastDeckId) return;
      lastDeckId = deckId;
      MM.api.post('/api/v2/decks/last', { deck_id: deckId })
        .catch(() => { /* le choix vaut pour cette page, faute de mieux */ });
    }

    el('#mmDeckPick', host).addEventListener('change', (event) => {
      const deck = decks.find((entry) => entry.deck_id === event.target.value);
      if (!deck) return;
      const url = new URL(location.href);
      url.searchParams.set('deck', deck.deck_id);
      history.replaceState(null, '', url);
      remember(deck.deck_id);
      onChange(deck);
    });

    // La bande de decks de l'ecran de depart selectionne le deck sans passer
    // par le menu deroulant : les deux doivent rester d'accord.
    host._mmSelect = (deckId) => {
      const select = el('#mmDeckPick', host);
      if (!select) return false;
      select.value = deckId;
      select.dispatchEvent(new Event('change'));
      return true;
    };

    if (current) {
      remember(current.deck_id);
      onChange(current);
    }
    return decks;
  };

  /** Selectionne un deck dans le selecteur monte sur `host`. */
  MM.pickDeck = function (host, deckId) {
    return Boolean(host && host._mmSelect && host._mmSelect(deckId));
  };

  /**
   * Les commandants d'un deck. Ils peuvent etre deux — Partner, Background,
   * Doctor's companion — et tiennent alors dans une seule chaine, « A & B »,
   * les noms ranges par ordre alphabetique. C'est sous cette forme que les
   * statistiques indexent les decks : miroir de manamind/commanders.py.
   *
   * « // » ne separe pas deux commandants mais les deux faces d'une meme
   * carte, qui n'en fait qu'un. « Minsc & Boo, Timeless Heroes » n'est qu'une
   * carte aussi, et « Bebop, Skull & Crossbones » a une partenaire : le serveur,
   * qui a le catalogue, donne le commandant principal tout entier, et ce qui
   * reste est le second.
   *
   * @param {string|object} source  le champ commander du deck, ou le deck : lui
   *   seul permet de reconnaitre un nom qui porte un « & »
   * @returns {string[]}
   */
  MM.commanders = function (source) {
    const { commander, lead_commander: lead } = source && typeof source === 'object'
      ? source : { commander: source };
    const raw = String(commander || '').trim();
    let names = raw.split(/\s*[&+]\s*/);
    if (lead && raw === lead) names = [raw];
    else if (lead && raw.startsWith(`${lead} & `)) names = [lead, raw.slice(lead.length + 3)];
    else if (lead && raw.endsWith(` & ${lead}`)) names = [raw.slice(0, -lead.length - 3), lead];
    return names.map((name) => name.trim())
      .filter((name) => name && name.toLowerCase() !== 'unknown');
  };

  /** Cette carte est-elle l'un des commandants du deck ?
   *
   *  Un commandant recto-verso s'ecrit « A // B » ou « A » selon le
   *  deckbuilder d'origine : les deux ecritures designent la meme carte, et
   *  n'en reconnaitre qu'une la laissait passer pour une carte ordinaire du
   *  deck — comptee dans la courbe, envoyee a l'analyse, proposee au retrait.
   *  Un nom qui porte un « & » est commandant si le deck en a les deux moities :
   *  miroir de is_commander, dans manamind/commanders.py.
   */
  MM.isCommander = function (raw, cardName) {
    const keys = new Set(MM.commanders(raw).map(cardKey));
    const parts = MM.commanders(cardName);
    return parts.length > 0 && parts.every((part) => keys.has(cardKey(part)));
  };

  /**
   * Le commandant en surtitre d'un bandeau, ou rien quand le deck porte deja
   * son nom. « Kestia, the Cultivator » ecrit deux fois, l'un au-dessus de
   * l'autre, n'apprend rien et alourdit le bandeau. Le numero qui prefixe les
   * decks importes (« 05 - Jodah… ») ne compte pas dans la comparaison.
   */
  /**
   * Les commandants d'un deck, principal en tete. La paire s'ecrit par ordre
   * alphabetique pour les statistiques ; l'affichage suit le principal que le
   * serveur renvoie (choisi, sinon le premier qui n'est pas un Background).
   */
  MM.leadFirst = function (deck) {
    const names = MM.commanders(deck);
    const lead = deck && deck.lead_commander;
    if (names.length < 2 || !lead) return (deck && deck.commander) || '';
    return [lead, ...names.filter((name) => name !== lead)].join(' & ');
  };

  MM.deckEyebrow = function (commander, deckName) {
    const nom = String(commander || '').trim();
    if (!nom) return '';
    const cle = (value) => String(value || '')
      .replace(/^\s*\d+\s*[-–—.)]\s*/, '')
      .trim().toLowerCase();
    return cle(deckName) === cle(nom) ? '' : nom;
  };

  /**
   * Un deck dont l'import n'a pas identifie le commandant est enregistre sous
   * « Unknown ». Les analyses partent toutes du commandant : sans lui, elles
   * ne renvoient rien d'exploitable.
   */
  MM.commanderMissing = function (deck) {
    const name = ((deck && deck.commander) || '').trim().toLowerCase();
    return !name || name === 'unknown';
  };

  /** Invite a designer un commandant, sur la fiche du deck concerne. */
  MM.commanderPrompt = function (deck) {
    return MM.empty({
      icon: 'crown',
      title: 'Ce deck n’a pas de commandant',
      text: `L’import n’a pas su identifier le commandant de ${
        deck.name ? `« ${deck.name} »` : 'ce deck'}. `
        + 'Désignez-le depuis la fiche du deck : dans le menu « … » d’une carte '
        + 'légendaire, choisissez « En faire le commandant ».',
      action: { href: `/decks/${encodeURIComponent(deck.deck_id)}`,
                label: 'Ouvrir la fiche du deck' },
    });
  };

  /**
   * Etat vide, ou echec de chargement.
   * @param {object} options
   *   action {object} { label, href } pour un lien, { label, act } pour un
   *     bouton que la page ecoute par data-act
   */
  MM.empty = function ({ icon = 'box', title, text, action }) {
    return `
      <div class="empty">
        <span class="empty__mark">${MM.icons[icon] || MM.icons.box}</span>
        <div class="stack-2" style="align-items:center">
          <p class="empty__title">${esc(title)}</p>
          <p class="empty__text">${esc(text || '')}</p>
        </div>
        ${action ? (action.href
          ? `<a class="btn btn--primary" href="${esc(action.href)}">${esc(action.label)}</a>`
          : `<button class="btn btn--primary" type="button" data-act="${esc(action.act)}"
               >${esc(action.label)}</button>`) : ''}
      </div>`;
  };

  /**
   * Barre de progression.
   * @param {number} percent de 0 a 100
   * @param {string} label ce qu'elle mesure ; vide si le chiffre est deja ecrit
   *   a cote, auquel cas la barre n'est qu'un dessin
   */
  MM.progress = function (percent, label = '') {
    const value = Math.max(0, Math.min(100, Math.round(Number(percent) || 0)));
    return `<div class="progress" ${label
      ? `role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${value}"
         aria-label="${esc(label)}"` : 'aria-hidden="true"'}><div class="progress__bar"
      style="width:${value}%"></div></div>`;
  };

  /** Un chargement qui echoue le dit a la place de la liste, avec de quoi
   *  recommencer : une notification passe, et laissait des cadres vides. */
  MM.failure = function (message, act = 'retry') {
    return MM.empty({ icon: 'warning', title: 'Chargement impossible', text: message,
                      action: { label: 'Réessayer', act } });
  };

  /**
   * Ecran de depart d'un outil.
   *
   * Les pages d'analyse s'ouvraient sur un titre, un menu deroulant et un vide :
   * rien ne disait ce que l'outil allait chercher ni sur quoi il s'appuie. Ce
   * bloc occupe l'attente et repond aux deux questions avant le premier clic.
   *
   * @param {object} options
   *   icon        cle dans MM.icons, pour la pastille de tete
   *   title, text l'intention de l'outil, en une phrase
   *   steps       [{ title, text }] — les trois temps du parcours
   *   checks      [{ strong, text }] — ce que l'outil prend en compte
   *   checksTitle intitule de la colonne de droite
   *   note        la limite a connaitre, en bas de la colonne de droite
   */
  MM.toolIntro = function ({ icon = 'sparkle', title, text = '', steps = [],
                             checks = [], checksTitle = 'Ce que l’outil regarde',
                             note = '' } = {}) {
    const walk = steps.map((step, index) => `
      <div class="walk__step">
        <span class="walk__index">${index + 1}</span>
        <div class="stack-2" style="gap:2px">
          <p class="walk__title">${esc(step.title)}</p>
          <p class="walk__text">${esc(step.text)}</p>
        </div>
      </div>`).join('');

    const list = checks.map((item) => `
      <div class="checks__item">
        ${MM.icons.check}
        <span>${item.strong ? `<b>${esc(item.strong)}</b> ` : ''}${esc(item.text)}</span>
      </div>`).join('');

    return `
      <div class="intro">
        <div class="intro__panel">
          <div class="intro__head">
            <span class="intro__mark">${MM.icons[icon] || MM.icons.sparkle}</span>
            <div class="stack-2" style="gap:4px">
              <p class="intro__title">${esc(title)}</p>
              ${text ? `<p class="small muted">${esc(text)}</p>` : ''}
            </div>
          </div>
          ${walk ? `<div class="walk">${walk}</div>` : ''}
        </div>

        ${(list || note) ? `
          <div class="intro__panel intro__panel--soft">
            ${list ? `<div class="stack-2" style="gap:var(--sp-4)">
                        <p class="h4">${esc(checksTitle)}</p>
                        <div class="checks">${list}</div>
                      </div>` : ''}
            ${note ? `<p class="note"><b>Bon à savoir.</b> ${esc(note)}</p>` : ''}
          </div>` : ''}
      </div>`;
  };

  /** « 100 cartes · 90 % en collection » ; le pourcentage se tait tant que la
   *  collection est vide, faute de savoir. */
  MM.deckMeta = function (deck) {
    const cards = MM.fmt.plural(deck.card_count || 0, 'carte');
    return deck.collection_known === false ? cards
      : `${cards} · ${Math.round((deck.owned_ratio || 0) * 100)} % en collection`;
  };

  /**
   * Bande de decks cliquables. Elle double le menu deroulant : l'illustration
   * du commandant vaut mieux qu'un nom dans une liste pour reconnaitre un deck.
   *
   * @param {object[]} decks  decks de l'API
   * @param {object} options
   *   limit  {number} decks montres
   *   title, text     titre et phrase de la section
   *   href   {(deck) => string} chaque deck est un lien ; sans elle, un bouton
   *     que la page ecoute (MM.bindDeckStrip)
   *   meta   {(deck) => string} mention sous le nom, en texte
   */
  MM.deckStrip = function (decks, { limit = 8, title = 'Démarrer sur un de vos decks',
                                    text = '', href = null, meta = MM.deckMeta } = {}) {
    const shown = decks.slice(0, limit);
    if (!shown.length) return '';

    const chips = shown.map((deck) => {
      const art = deck.scryfall_id ? MM.scryfallArt(deck.scryfall_id) : null;
      const [open, close] = href
        ? [`a class="deck-chip" href="${esc(href(deck))}"`, 'a']
        : [`button class="deck-chip" type="button" data-deck="${esc(deck.deck_id)}"`, 'button'];
      return `
        <${open}>
          ${art ? `<span class="deck-chip__art"
                         style="background-image:url('${esc(art)}')"></span>` : ''}
          <span class="deck-chip__name truncate">${esc(deck.name)}</span>
          <span class="deck-chip__meta truncate">${esc(meta(deck))}</span>
        </${close}>`;
    }).join('');

    return `
      <section class="section">
        <div class="section-head">
          <div class="section-head__title">
            <h2 class="h3">${esc(title)}</h2>
            ${decks.length > shown.length
              ? `<span class="muted small">${MM.fmt.int(decks.length)} au total</span>`
              : ''}
          </div>
          <a class="btn btn--sm" href="/decks">Tous mes decks</a>
        </div>
        ${text ? `<p class="muted small" style="margin-top:-8px">${esc(text)}</p>` : ''}
        <div class="deck-strip">${chips}</div>
      </section>`;
  };

  /** Branche les vignettes de MM.deckStrip sur un selecteur de deck. */
  MM.bindDeckStrip = function (root, onPick) {
    root.addEventListener('click', (event) => {
      const chip = event.target.closest('[data-deck]');
      if (chip && root.contains(chip)) onPick(chip.dataset.deck);
    });
  };

  /**
   * Legende de lecture posee au-dessus d'une grille : elle nomme les reperes
   * que porte chaque vignette, qui restaient sinon a deviner.
   */
  MM.legend = function (items) {
    return `
      <div class="legend">
        ${items.map((item) => `
          <span class="legend__item">${MM.icons[item.icon] || MM.icons.check}
            <span>${item.strong ? `<b>${esc(item.strong)}</b> ` : ''}${esc(item.text)}</span>
          </span>`).join('')}
      </div>`;
  };

  /* ══ Installation sur l'ecran d'accueil ════════════════════════════════ */

  /**
   * Enregistre le service worker. C'est lui qui fait la difference, sur
   * Chrome Android, entre « Creer un raccourci » — un marque-page — et
   * « Installer l'application ». L'enregistrement se fait ici plutot que dans
   * MM.boot pour couvrir aussi la connexion et l'inscription, seules pages
   * sans coquille : c'est souvent la qu'on arrive en premier.
   */
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js', { scope: '/' })
        .catch(() => { /* hors contexte securise : l'application marche sans */ });
    });
  }

  global.MM = MM;
})(window);
