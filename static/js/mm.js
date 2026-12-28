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
      sessionStorage.removeItem('_mm_user');
      const next = encodeURIComponent(location.pathname + location.search);
      location.href = '/login?next=' + next;
      throw new Error('Session expirée');
    }

    let data = null;
    const type = response.headers.get('content-type') || '';
    if (type.includes('application/json')) {
      data = await response.json().catch(() => null);
    }

    // 405 : la route existe dans le code mais pas dans le serveur qui tourne.
    // Le message par defaut (« Method Not Allowed ») n'aide en rien.
    if (response.status === 405) {
      throw new Error('Cette action n’est pas disponible sur le serveur en cours '
        + "d'exécution. Redémarrez-le pour charger la dernière version.");
    }

    if (!response.ok) {
      throw new Error(errorText(data) || `Erreur ${response.status}`);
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
        sessionStorage.removeItem(USER_KEY);
        const next = encodeURIComponent(location.pathname + location.search);
        location.href = '/login?next=' + next;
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
     *  inutile. toFixed() ecrivait « 0.0 % » au milieu d'une page en francais. */
    pct(value, digits = 1) {
      const amount = Number(value);
      if (!isFinite(amount)) return '—';
      const rounded = Number(amount.toFixed(digits));
      return `${rounded.toLocaleString('fr-FR', { maximumFractionDigits: digits })} %`;
    },

    /** "il y a 3 jours", "aujourd'hui", "il y a 2 mois" */
    since(iso) {
      if (!iso) return null;
      const then = new Date(iso);
      if (isNaN(then)) return null;
      const days = Math.floor((Date.now() - then.getTime()) / 86400000);
      if (days <= 0) return "aujourd'hui";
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

    /** Accorde un nom commun sur son nombre. */
    plural: (count, one, many) => `${nfInt.format(count)} ${count > 1 ? (many || one + 's') : one}`,

    finish(value) {
      return { foil: 'Foil', etched: 'Gravé' }[value] || null;
    },

    rarity(value) {
      return {
        common: 'Commune', uncommon: 'Peu commune',
        rare: 'Rare', mythic: 'Mythique', special: 'Spéciale', bonus: 'Bonus',
      }[value] || value || '';
    },
  };

  /* ══ Images de cartes ══════════════════════════════════════════════════ */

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

    /** Vignette de carte, avec repli lisible quand l'image manque. */
    frame(item, { size = 'normal', lazy = true } = {}) {
      const src = MM.img.card(item, size);
      if (src) {
        // `data-card` porte de quoi retenter ailleurs : une URL enregistree
        // peut ne plus repondre, et le filet de MM.boot s'en sert.
        return `<img src="${esc(src)}" alt="${esc(item.card_name || '')}"
                  data-card="${esc(item.card_name || '')}"
                  ${item.scryfall_id ? `data-scryfall="${esc(item.scryfall_id)}"` : ''}
                  ${lazy ? 'loading="lazy" decoding="async"' : ''}>`;
      }
      return `<div class="mtg-card__fallback">
                <span class="strong">${esc(item.card_name || 'Carte inconnue')}</span>
                <span class="xs dim">Illustration indisponible</span>
              </div>`;
    },

    pips(colors) {
      const list = (colors && colors.length) ? colors : ['C'];
      return `<span class="pips">${list
        .map((c) => `<span class="pip pip--${esc(c)}" title="${esc(c)}"></span>`)
        .join('')}</span>`;
    },
  };

  /* ══ Notifications ═════════════════════════════════════════════════════ */

  function toastHost() {
    let host = el('.toasts');
    if (!host) {
      host = node('<div class="toasts" role="status" aria-live="polite"></div>');
      document.body.appendChild(host);
    }
    return host;
  }

  MM.toast = function (message, kind = 'info', ms = 3600) {
    const item = node(`<div class="toast toast--${esc(kind)}">
        <span class="toast__mark"></span><span>${esc(message)}</span>
      </div>`);
    toastHost().appendChild(item);
    setTimeout(() => {
      item.classList.add('toast--leaving');
      setTimeout(() => item.remove(), 250);
    }, ms);
    return item;
  };

  MM.toast.ok = (message) => MM.toast(message, 'ok');
  MM.toast.error = (message) => MM.toast(message, 'error', 5200);

  /* ══ Modale ════════════════════════════════════════════════════════════ */

  /* Ce qu'un Tab peut atteindre a l'interieur d'une modale ou d'un tiroir. */
  const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]),'
    + ' select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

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
  function trapFocus(container) {
    const previous = document.activeElement;

    function onTab(event) {
      if (event.key !== 'Tab') return;
      const list = focusables(container);
      if (!list.length) { event.preventDefault(); return; }
      const first = list[0];
      const last = list[list.length - 1];
      // document.activeElement suffit : la cible de l'evenement peut etre le
      // conteneur lui-meme quand il porte tabindex="-1".
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener('keydown', onTab, true);
    // `rendre` a false quand la page s'apprete a changer : rendre le focus a un
    // element qu'on quitte ne sert a rien et rouvre parfois ce qu'on ferme.
    return function release(rendre = true) {
      document.removeEventListener('keydown', onTab, true);
      if (rendre && previous && previous.isConnected && previous.focus) previous.focus();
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

  MM.modal = function ({ title, body, footer, wide = false, onClose }) {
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
      overlay.remove();
      libererFond();
      if (release) release();
      if (onClose) onClose();
    }

    function onKey(event) { if (event.key === 'Escape') close(); }

    overlay.addEventListener('click', (event) => {
      if (event.target === overlay || event.target.closest('[data-close]')) close();
    });
    document.addEventListener('keydown', onKey);
    document.body.appendChild(overlay);
    bloquerFond();
    release = trapFocus(overlay);

    // Un champ de saisie d'abord, sinon la boite elle-meme : le lecteur
    // d'ecran annonce alors le titre de la fenetre plutot que de rester sur la
    // page qu'elle recouvre.
    const focusable = overlay.querySelector('input, select, textarea')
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

  // Fenetre de retour, ouverte par le bouton du coin bas droit. Le message part
  // avec le compte connecte : rien a saisir d'autre que le texte, et l'ecran
  // d'administration sait de qui il vient.
  MM.feedbackForm = function () {
    const dialog = MM.modal({
      title: 'Aidez-moi à améliorer ManaMind',
      body: `
        <div class="stack">
          <p class="muted small">Ce qui vous manque, ce qui vous gêne, ce que vous
            aimeriez voir&nbsp;: écrivez-le ici, je le lis.</p>
          <label class="field">
            <span class="sr-only">Votre message</span>
            <textarea class="textarea textarea--prose" id="mmFeedbackText" rows="6"
              maxlength="4000"
              placeholder="Par exemple : j'aimerais pouvoir trier ma collection par extension."></textarea>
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
      if (!message) { champ.focus(); return MM.toast.error("Écrivez quelque chose avant d'envoyer."); }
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

  const svg = (paths, extra = '') => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor"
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
  };

  /* ══ Coquille de navigation ════════════════════════════════════════════ */

  const NAV_GROUPS = [
    {
      items: [
        { key: 'home', label: 'Accueil', href: '/', icon: 'home' },
        { key: 'collection', label: 'Ma collection', href: '/collection', icon: 'collection' },
        { key: 'decks', label: 'Mes decks', href: '/decks', icon: 'decks' },
      ],
    },
    {
      label: 'Gérer ma collection',
      items: [
        { key: 'add', label: 'Ajouter des cartes à ma collection',
          href: '/collection/ajout', icon: 'plus' },
        { key: 'import',
          label: 'Importer une liste de cartes pour ma collection ou une decklist',
          href: '/collection/import', icon: 'upload' },
        { key: 'buylist', label: 'Ma buylist : les cartes à acheter pour mes decks',
          href: '/collection/buylist', icon: 'coin' },
        // Les extensions ouvertes se choisissent depuis la collection, par un
        // bouton en tete de page : le menu n'en porte plus l'entree.
        // En essai : reserve a l'administrateur, comme ses donnees.
        { key: 'themes', label: 'Mes collections à thème',
          href: '/collection/themes', icon: 'collection', admin: true },
      ],
    },
    {
      label: 'Analyser',
      items: [
        // « Avec les cartes de ma collection » n'est plus un outil a part : c'est
        // le choix « Mes cartes » des cartes a ajouter.
        { key: 'analyze', label: 'Améliorer mon deck',
          href: '/decks/analyse', icon: 'chart' },
        { key: 'build', label: 'Construire un deck avec mes cartes disponibles',
          href: '/collection/commandants', icon: 'crown' },
        { key: 'card', label: 'Trouver un commandant pour une carte',
          href: '/cartes/commandant', icon: 'search' },
        { key: 'moves', label: 'Cartes à changer de deck',
          href: '/decks/deplacements', icon: 'move' },
        { key: 'swap', label: 'Trouver un nouveau commandant pour mon deck',
          href: '/decks/commandant', icon: 'swap' },
      ],
    },
  ];

  // Le rond central de la barre d'onglets menait a l'ajout de cartes. Il mene
  // desormais a l'analyse : ajouter une carte se fait depuis « Ma collection »,
  // qui porte son propre bouton, tandis qu'ameliorer un deck n'avait aucun
  // acces direct sur telephone. Le libelle reprend celui de la barre laterale.
  const TABS = [
    { key: 'home', label: 'Accueil', href: '/', icon: 'home' },
    { key: 'collection', label: 'Collection', href: '/collection', icon: 'collection' },
    { key: 'analyze', label: 'Améliorer', href: '/decks/analyse', icon: 'chart', primary: true },
    { key: 'decks', label: 'Decks', href: '/decks', icon: 'decks' },
    { key: 'profile', label: 'Profil', href: '/profil', icon: 'user' },
  ];

  function renderSidebar(active, user) {
    const groups = NAV_GROUPS.map((group) => `
      <div class="nav__group">
        ${group.label ? `<div class="nav__label">${esc(group.label)}</div>` : ''}
        ${group.items.filter((item) => !item.admin || (user && user.role === 'admin'))
          .map((item) => `
          <a class="nav__item" href="${item.href}"
             ${item.key === active ? 'aria-current="page"' : ''}>
            ${MM.icons[item.icon]}<span>${esc(item.label)}</span>
          </a>`).join('')}
      </div>`).join('');

    const initials = (user && (user.display_name || user.email) || '?')
      .trim().slice(0, 2).toUpperCase();

    return `
      <a class="brand" href="/">
        <img class="brand__mark" src="/static/img/logo-emblem.webp" alt=""
             width="62" height="62">
        <span class="brand__name">ManaMind</span>
      </a>
      <nav class="nav" aria-label="Navigation principale">${groups}</nav>
      <div class="sidebar__foot">
        ${user && user.role === 'admin'
          ? `<a class="nav__item" href="/admin">${MM.icons.shield}<span>Administration</span></a>`
          : ''}
        <button class="nav__item" id="mmLogout" type="button">
          ${MM.icons.logout}<span>Déconnexion</span>
        </button>
        <a class="user-chip" href="/profil">
          <span class="avatar" id="mmAvatar">${esc(initials)}</span>
          <span class="grow truncate">
            <span class="small strong truncate" style="display:block">
              ${esc((user && (user.display_name || user.email)) || '')}
            </span>
            <span class="xs dim">Voir mon profil</span>
          </span>
        </a>
        <a class="sidebar__legal xs dim" href="/mentions-legales">Mentions légales</a>
      </div>`;
  }

  function renderTabs(active) {
    return TABS.map((tab) => {
      if (tab.primary) {
        // L'icone vient de l'onglet, et non plus du seul « plus » : ce rond ne
        // designe plus une seule action, c'est la place centrale de la barre.
        return `<a class="tab tab--primary" href="${tab.href}"
                   aria-label="${esc(tab.label)}"
                   ${tab.key === active ? 'aria-current="page"' : ''}>
                  <span>${MM.icons[tab.icon]}</span><em>${esc(tab.label)}</em>
                </a>`;
      }
      return `<a class="tab" href="${tab.href}" ${tab.key === active ? 'aria-current="page"' : ''}>
                ${MM.icons[tab.icon]}<span>${esc(tab.label)}</span>
              </a>`;
    }).join('');
  }

  /**
   * Construit la coquille autour de #page et charge la session.
   * @returns {Promise<object|null>} l'utilisateur connecte
   */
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

  MM.boot = async function ({ title = '', nav = '', actions = '', back = null } = {}) {
    const page = el('#page');
    if (!page) throw new Error('MM.boot : #page introuvable');

    watchBrokenCardImages();

    // Des l'entree, avant toute requete : le numero de version doit s'afficher
    // meme si la session ou les donnees echouent — c'est souvent la qu'on veut
    // savoir quelle version on regarde.
    MM.showVersion();

    // La barre du haut n'affiche plus le titre de l'ecran : il repetait
    // l'entree de menu active et le titre de la page juste en dessous. Il ne
    // sert plus qu'a nommer l'onglet du navigateur, si la page ne l'a pas fait.
    if (title && !document.title) document.title = `ManaMind — ${title}`;

    const user = MM.session.cached();

    const shell = node(`
      <div class="app">
        <aside class="sidebar" id="mmSidebar"></aside>
        <div class="main">
          <header class="topbar">
            <button class="btn btn--ghost topbar__burger" id="mmBurger"
                    aria-label="Ouvrir la navigation">
              ${MM.icons.menu}<span>Menu</span></button>
          </header>
        </div>
      </div>
      `);

    document.body.insertBefore(shell, page);
    el('.main', shell).appendChild(page);
    page.classList.add('content');

    // Le retour et les actions d'ecran vivaient dans la barre du haut, ce qui
    // obligeait a la garder sur les pages qui en ont. Places dans le contenu,
    // ils permettent a la barre de disparaitre partout sur grand ecran.
    if (back || actions) {
      page.insertAdjacentHTML('afterbegin', `
        <div class="page-head">
          ${back ? `<a class="btn btn--ghost btn--icon" href="${esc(back)}"
                       aria-label="Retour">${MM.icons.back}</a>` : ''}
          <div class="topbar__actions" id="mmTopActions">${actions}</div>
        </div>`);
    }

    // Coin bas droit : l'appel a retour et le lien de soutien, sur toutes les
    // pages sans exception — l'accueil les portait a moitie, ce qui rendait
    // leur presence imprevisible d'un ecran a l'autre.
    // Le lien est nu, sans script ni image tierce : la page n'emet aucune
    // requete vers Ko-fi tant qu'on ne clique pas.
    // Deux libelles par pastille : le long, au coin bas droit d'un grand ecran,
    // ou la place ne manque pas ; le court, dans la barre du haut d'un
    // telephone, qui doit loger le menu, ces deux pastilles et le numero de
    // version. Une icone seule n'y disait rien de ce qu'elle declenchait.
    const dock = node('<div class="dock"></div>');
    dock.appendChild(node(`
      <button class="support-tag" type="button" id="mmFeedback"
              aria-label="Help me improve" title="Help me improve"
              >${MM.icons.chat}<span class="support-tag__long">Help me improve</span
              ><span class="support-tag__short">Feedback</span></button>`));
    dock.appendChild(node(`
      <a class="support-tag support-tag--kofi" href="https://ko-fi.com/middel7"
         target="_blank" rel="noopener noreferrer"
         aria-label="Support the project — buy me a coffee"
         title="Support the project — buy me a coffee"
         >${MM.icons.coin}<span class="support-tag__long"
           >Support the project &mdash; buy me a coffee</span
         ><span class="support-tag__short">Contribuer</span></a>`));
    el('#mmFeedback', dock).addEventListener('click', () => MM.feedbackForm());
    // Son point de chute definitif depend de la largeur : voir placerDock(),
    // plus bas, qui le monte dans la barre du haut sur petit ecran.
    document.body.appendChild(dock);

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

    // Les deux pastilles — retour et soutien — vivent dans la barre du haut sur
    // petit ecran, et flottent au coin bas droit au-dela. Elles changent donc de
    // parent, et non seulement de position : la barre du haut disparait
    // au-dessus de 860 px, une pastille qui y serait restee disparaitrait avec
    // elle. Le noeud est deplace, pas recree — ses ecouteurs le suivent.
    const topbar = el('.topbar', shell);
    function placerDock() {
      const hote = petitEcran.matches ? topbar : document.body;
      if (dock.parentElement !== hote) hote.appendChild(dock);
    }
    placerDock();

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
      burger.setAttribute('aria-label', 'Ouvrir la navigation');
    };

    const openDrawer = () => {
      sidebar.dataset.open = 'true';
      ajusterInert();
      burger.setAttribute('aria-expanded', 'true');
      burger.setAttribute('aria-label', 'Fermer la navigation');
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
      if (event.target.closest('a[href], button')) closeDrawer(false);
    });

    petitEcran.addEventListener('change', () => {
      // Elargir la fenetre rend la barre visible en place : le tiroir n'a plus
      // lieu d'etre, et son voile resterait sur un ecran qui n'en veut plus.
      if (!petitEcran.matches) closeDrawer(false);
      ajusterInert();
      placerDock();
    });
    ajusterInert();

    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeDrawer(); });

    const bindLogout = () => {
      const button = el('#mmLogout');
      if (button) button.addEventListener('click', () => MM.session.logout());
    };
    bindLogout();

    // Verification reseau : rafraichit l'affichage si la session a change
    const fresh = await MM.session.load();
    if (fresh && (!user || fresh.display_name !== user.display_name || fresh.role !== user.role)) {
      sidebar.innerHTML = renderSidebar(nav, fresh);
      bindLogout();
      MM.cardZoom.mount(sidebar);
    }
    if (fresh) MM.decorateAvatar(fresh);
    return fresh;
  };

  /** Numero de version, en haut a droite : dit d'un coup d'oeil si la page
   *  qu'on regarde vient bien du dernier deploiement. */
  /** Coin haut droit, partage par le zoom et le numero de version. */
  function corner() {
    let host = el('#mmCorner');
    if (!host) {
      host = node('<div class="corner" id="mmCorner"></div>');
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

  MM.showVersion = async function () {
    if (el('#mmVersion')) return;
    try {
      const v = await MM.api.get('/api/version');
      const tag = node(`<a class="version-tag" id="mmVersion" href="/api/version"
        target="_blank" rel="noopener"
        title="${esc(v.subject || '')} — ${esc(v.sha || '')} du ${esc((v.date || '').slice(0, 10))}"
        >v${v.build}</a>`);
      corner().appendChild(tag);
    } catch { /* l'absence de version n'empeche rien */ }
  };

  /** Remplace les initiales par la carte fetiche du profil, si elle existe. */
  MM.decorateAvatar = async function () {
    try {
      const data = await MM.api.get('/api/profile');
      const avatar = el('#mmAvatar');
      const art = data.profile && data.profile.avatar_scryfall_id;
      if (avatar && art) {
        avatar.innerHTML = `<img src="${MM.scryfallArt(art)}" alt="">`;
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
          <button type="button" class="autocomplete__item" role="option"
                  id="${listId}o${index}" data-index="${index}" aria-selected="false">
            ${image ? `<img src="${esc(image)}" alt="" loading="lazy">` : ''}
            <span class="grow truncate">${esc(card.name || card.card_name)}</span>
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
      } else if (event.key === 'Escape') close();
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
          if (input && !recallList) showRecall(input);
        })
        .catch(() => { /* la copie locale reste */ });
    },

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
    if (recallInput) recallInput.setAttribute('aria-expanded', 'false');
    recallList = null;
    recallInput = null;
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
      <div class="autocomplete__list recall" role="listbox" aria-label="Recherches récentes">
        <p class="recall__head">Recherches récentes</p>
        ${terms.map((term) => `
          <button type="button" class="autocomplete__item" role="option"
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
    if (event.key === 'Escape') hideRecall();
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

  /* ══ Rendu de cartes ═══════════════════════════════════════════════════ */

  /* ══ Vignette de carte ═════════════════════════════════════════════════
   *
   * Une seule vignette pour tout le projet : meme taille, memes informations,
   * memes gestes. Chaque ecran n'y ajoute que ses propres boutons.
   *
   * Gestes uniformes, partout :
   *   - un clic sur l'illustration ou sur le nom ouvre la fiche de la carte ;
   *   - « Acheter » et « Vendre » sont toujours proposes ;
   *   - « + » et « − » reglent le deck courant sur un ecran de deck, la
   *     collection ailleurs — un libelle le dit sous les boutons.
   */

  /** Deck vise par les reglages des vignettes. Pose par les ecrans de deck. */
  MM.deckContext = null;

  /** Ce qu'une API peut nommer de dix facons, ramene a un seul jeu de champs. */
  function cardFacts(item) {
    const owned = item.owned ?? item.quantity ?? item.copies_owned ?? 0;
    const used = item.used
      ?? (item.in_decks ? item.in_decks.length : undefined)
      ?? item.copies_used ?? 0;
    return {
      name: item.card_name || item.name || '',
      owned: Number(owned) || 0,
      used: Number(used) || 0,
      free: item.free != null ? Number(item.free) : Math.max(0, (Number(owned) || 0) - (Number(used) || 0)),
      price: item.unit_price != null ? item.unit_price : (item.low_price ?? null),
      decks: item.in_decks || [],
    };
  }

  /**
   * Vignette de carte, unique pour tout le projet.
   *
   * @param {object} item     carte, sous n'importe quelle forme d'API
   * @param {object} options
   *   context {'deck'|'collection'|null} ce que reglent « + » et « − »
   *   deckQty {number}   exemplaires dans le deck courant, pour le reglage deck
   *   actions {Array}    boutons propres a l'ecran : { label, act, variant, title, done }
   *   note    {string}   mention de l'ecran (frequence, score, motif…)
   *   muted   {boolean}  vignette grisee
   *   market  {boolean}  proposer l'achat et la vente (vrai par defaut)
   *   buylist {boolean|null} remplace « Vendre » par l'ajout a la buylist ;
   *                       vrai si la carte y est deja. null (par defaut) garde
   *                       « Vendre » : vendre une carte qu'on veut acquerir n'a
   *                       pas de sens, l'ecran qui en propose le sait.
   *   commander {boolean} proposer la recherche de commandant (vrai par defaut ;
   *                       faux sur l'ecran qui la rend deja, ou le lien
   *                       ramenerait a la page ouverte)
   */
  MM.cardTile = function (item, options = {}) {
    const { context = 'collection', deckQty = null, actions = [],
            note = '', muted = false, market = true, commander = true,
            buylist = null } = options;
    const facts = cardFacts(item);
    const finish = MM.fmt.finish(item.finish);

    // Le nombre de decks ne se pose plus sur l'illustration : la ligne sous la
    // carte dit deja ce qui est possede et ce qui reste libre.
    const badges = [];
    if (item.game_changer) {
      badges.push('<span class="badge badge--warn" title="Carte à fort impact">GC</span>');
    }
    if (item.printing_unknown) {
      badges.push(`<span class="badge badge--warn"
        title="L'illustration montrée est celle d'une autre édition : ouvrez la fiche pour préciser la vôtre"
        >Édition à préciser</span>`);
    }
    if (options.flag) {
      badges.push(`<span class="badge badge--ok"
        ${options.flagTitle ? `title="${esc(options.flagTitle)}"` : ''}
        >${esc(options.flag)}</span>`);
    }

    // Reglage : le deck quand on est sur un ecran de deck, la collection sinon.
    // Le reglage ne se nomme plus sous les boutons — « en collection » repetait
    // la ligne juste au-dessus, qui dit deja ce qui est possede et ce qui reste
    // libre. L'intitule survit dans les aria-label, ou il sert vraiment.
    const stepper = (kind, value, hint) => `
      <span class="mtg-card__ops">
        <span class="stepper">
          <button data-mm="${kind}-dec" data-card="${esc(facts.name)}"
                  ${item.id ? `data-item="${esc(item.id)}"` : ''}
                  aria-label="Retirer un exemplaire ${hint}">−</button>
          <span class="stepper__value">${MM.fmt.int(value)}</span>
          <button data-mm="${kind}-inc" data-card="${esc(facts.name)}"
                  ${item.id ? `data-item="${esc(item.id)}"` : ''}
                  aria-label="Ajouter un exemplaire ${hint}">+</button>
        </span>
      </span>`;

    return `
      <article class="mtg-card ${muted ? 'mtg-card--muted' : ''}"
               data-id="${esc(item.id ?? '')}" data-name="${esc(facts.name)}">
        <div class="mtg-card__frame" title="Voir ${esc(facts.name)} en grand">
          ${MM.img.frame({ ...item, card_name: facts.name })}
          ${badges.length ? `<div class="mtg-card__badges">${badges.join('')}</div>` : ''}
        </div>
        <div class="mtg-card__foot">
          <span class="mtg-card__name" title="${esc(facts.name)}">${esc(facts.name)}</span>

          <span class="mtg-card__meta">
            ${item.set_code ? `<span>${esc(item.set_code)}</span>` : ''}
            ${finish ? `<span class="accent">${esc(finish)}</span>` : ''}
            ${note ? `<span class="dim">${note}</span>` : ''}
            ${facts.price != null
              ? `<span class="mtg-card__price">${MM.fmt.eur(facts.price)}</span>` : ''}
          </span>

          <span class="mtg-card__owned">
            ${facts.owned
              ? `<span title="${facts.owned} exemplaire${facts.owned > 1 ? 's' : ''} en collection"
                  ><span class="strong">${MM.fmt.int(facts.owned)}</span> en collection</span>
                 <span class="${facts.free ? 'accent' : 'dim'}"
                       title="${facts.free
                         ? `${facts.free} qu'aucun deck n'utilise`
                         : 'tous les exemplaires sont engagés dans des decks'}"
                   >${facts.free ? `${MM.fmt.int(facts.free)} libre${facts.free > 1 ? 's' : ''}`
                                 : 'aucune libre'}</span>`
              : '<span class="dim">absente de la collection</span>'}
          </span>

          ${context === 'deck'
            ? stepper('deck', deckQty ?? 0, 'de ce deck')
            : (context === 'collection'
              ? stepper('coll', facts.owned, 'de ma collection')
              : '')}

          <span class="mtg-card__bottom">
          ${market ? `
            <span class="mtg-card__market">
              <a class="btn btn--sm" target="_blank" rel="noopener"
                 href="${esc(MM.market.buy(facts.name))}"
                 title="Voir les offres d'achat de ${esc(facts.name)} sur Cardmarket"
                >Acheter</a>
              ${buylist === null ? `
                <a class="btn btn--sm" target="_blank" rel="noopener"
                   href="${esc(MM.market.sell(facts.name))}"
                   title="Proposer ${esc(facts.name)} à la vente sur RELIC-TRADE"
                  >Vendre</a>` : `
                <button class="btn btn--sm ${buylist ? 'is-done' : ''}" type="button"
                        data-act="buylist" data-card="${esc(facts.name)}"
                        aria-pressed="${buylist ? 'true' : 'false'}"
                        title="${buylist
                          ? `Retirer ${esc(facts.name)} de votre buylist`
                          : `Ajouter ${esc(facts.name)} à votre buylist`}"
                  >${buylist ? 'Dans ma buylist' : 'Ajouter à ma buylist'}</button>`}
            </span>` : ''}

          ${commander ? `
            <a class="btn btn--sm mtg-card__commander"
               href="/cartes/commandant?card=${encodeURIComponent(facts.name)}"
               title="Chercher les commandants dont les decks jouent ${esc(facts.name)}"
              >Dans quel commandant ?</a>` : ''}

          ${actions.length ? `
            <span class="mtg-card__actions">
              ${actions.map((action) => `
                <button class="btn btn--sm ${action.variant ? `btn--${action.variant}` : ''}
                               ${action.done ? 'is-done' : ''}"
                        data-act="${esc(action.act)}" data-card="${esc(facts.name)}"
                        ${action.title ? `title="${esc(action.title)}"` : ''}
                  >${esc(action.label)}</button>`).join('')}
            </span>` : ''}
          </span>
        </div>
      </article>`;
  };

  /* Reglages de quantite : une seule ecoute pour tout le projet. La page qui
     affiche les vignettes n'a qu'a se rafraichir sur l'evenement emis. */
  document.addEventListener('click', async (event) => {
    const button = event.target.closest('[data-mm]');
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();

    const [scope, direction] = button.dataset.mm.split('-');
    const name = button.dataset.card;
    const delta = direction === 'inc' ? 1 : -1;
    const value = button.parentElement.querySelector('.stepper__value');
    button.disabled = true;

    try {
      if (scope === 'coll') {
        const res = await MM.api.post('/api/v2/collection/adjust', {
          card_name: name, delta,
          // La ligne visee, quand la vignette en designe une : une carte peut
          // exister en plusieurs editions dans la collection.
          id: button.dataset.item ? Number(button.dataset.item) : undefined,
        });
        if (value) value.textContent = MM.fmt.int(res.quantity);
      } else {
        const deck = MM.deckContext;
        if (!deck) throw new Error('Aucun deck sélectionné.');
        await MM.api.post(delta > 0 ? '/api/deck-card/add' : '/api/deck-card/remove',
          { deck_id: deck.deck_id, commander: deck.commander, card_name: name });
        if (value) value.textContent = MM.fmt.int(Math.max(0, Number(value.textContent) + delta));
      }
      document.dispatchEvent(new CustomEvent('mm:card-change', {
        detail: { card_name: name, scope, delta,
                  id: button.dataset.item ? Number(button.dataset.item) : null },
      }));
    } catch (error) {
      MM.toast.error(error.message);
    } finally {
      button.disabled = false;
    }
  }, true);

  /** Squelettes de chargement pour une grille de cartes. */
  /** Langues d'un exemplaire, avec les codes de Scryfall. */
  const LANGUAGES = {
    en: 'Anglais', fr: 'Français', de: 'Allemand', it: 'Italien',
    es: 'Espagnol', pt: 'Portugais', ja: 'Japonais', ko: 'Coréen',
    ru: 'Russe', zhs: 'Chinois simplifié', zht: 'Chinois traditionnel',
  };
  // Les collections a theme proposent les memes langues que les exemplaires.
  MM.languages = Object.entries(LANGUAGES);
  const FINISH_LABELS = { nonfoil: 'Non foil', foil: 'Foil', etched: 'Gravé' };
  const CONDITIONS = ['NM', 'EX', 'GD', 'LP', 'PL', 'PO'];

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
    const dialog = MM.modal({
      title: name, wide: 'xl',
      body: '<p class="muted">Chargement…</p>',
    });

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

      const stats = [];
      if (card.power != null) stats.push(`${esc(card.power)}/${esc(card.toughness)}`);
      if (card.loyalty != null) stats.push(`Loyauté ${esc(card.loyalty)}`);
      if (card.defense != null) stats.push(`Défense ${esc(card.defense)}`);

      const tags = [];
      if (card.legal_commander) tags.push('<span class="badge">Peut être commandant</span>');
      if (card.game_changer) tags.push('<span class="badge badge--warn">Game changer</span>');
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
                    : '<span class="badge badge--warn">Édition à préciser</span>'}</p>
                  <div class="cluster card-detail__fields">
                    <select class="select" data-field="finish" aria-label="Finition">
                      ${choices(finishes, entry.finish, FINISH_LABELS)}</select>
                    <select class="select" data-field="language" aria-label="Langue">
                      ${choices(languages, entry.language, LANGUAGES)}</select>
                    <select class="select" data-field="condition" aria-label="État">
                      <option value="" ${entry.condition ? '' : 'selected'}>État non précisé</option>
                      ${choices(CONDITIONS, entry.condition, {})}</select>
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
        <p class="xs dim card-detail__hint">Un clic sur une édition la montre partout où cette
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
              <span>${data.owned
                ? `<span class="strong">${MM.fmt.plural(data.owned, 'exemplaire')}</span> en collection`
                : '<span class="dim">Absente de votre collection</span>'}</span>
              ${data.decks.length ? `<span class="dim">·</span>
                <span>Jouée dans ${data.decks.map((d) =>
                  `<a href="/decks/${encodeURIComponent(d.deck_id)}">${esc(d.name)}</a>`)
                  .join(', ')}</span>` : ''}
            </div>

            <div class="card-detail__market">
              <a class="btn btn--sm" target="_blank" rel="noopener"
                 href="${esc(MM.market.buy(card.name))}">Acheter</a>
              <a class="btn btn--sm" target="_blank" rel="noopener"
                 href="${esc(MM.market.sell(card.name))}">Vendre</a>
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
        if (count) marks.push(`<span class="badge badge--ok">possédée ×${MM.fmt.int(count)}</span>`);
        if (p.scryfall_id === preferred) marks.push('<span class="badge badge--info">affichée</span>');
        else if (p === cheapest && !count) {
          marks.push('<span class="badge badge--info" title="Prix de référence du projet">moins chère</span>');
        }
        return `
        <article class="mtg-card ${p === cheapest ? 'is-cheapest' : ''} ${count ? 'is-mine' : ''}"
                 data-pick="${esc(p.scryfall_id)}"
                 title="${line
                   ? 'Enregistrer cette édition pour votre exemplaire'
                   : 'Montrer cette carte dans cette édition sur les autres écrans'}">
          <div class="mtg-card__frame">
            ${MM.img.frame({
              card_name: card.name,
              image_normal: p.image_normal, image_small: p.image_small,
            })}
          </div>
          <div class="mtg-card__foot">
            <span class="mtg-card__name" data-no-detail
                  title="${esc(p.set_name || p.set_code || '')}"
              >${esc(p.set_name || p.set_code || '—')}</span>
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
                >Ajouter</button>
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
     *  defile a part, et la fenetre elle-meme peut defiler. */
    function redraw() {
      const grid = el('.editions', dialog.body);
      const gridTop = grid ? grid.scrollTop : 0;
      const bodyTop = dialog.body.scrollTop;
      render();
      const fresh = el('.editions', dialog.body);
      if (fresh) fresh.scrollTop = gridTop;
      dialog.body.scrollTop = bodyTop;
    }

    /** Relit la fiche apres un changement, et previent l'ecran en dessous. */
    async function refresh() {
      await load();
      redraw();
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
        redraw();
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
        await refresh();
      } catch (error) {
        MM.toast.error(error.message);
        field.disabled = false;
      }
    });

    dialog.body.addEventListener('click', async (event) => {
      const change = event.target.closest('[data-change]');
      if (change) {
        const id = Number(change.dataset.change);
        if (picking === id) picking = null; else startPicking(id);
        redraw();
        const guide = el('.card-detail__pick', dialog.body);
        if (guide) guide.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        return;
      }

      if (event.target.closest('[data-pick-cancel]')) {
        picking = null;
        redraw();
        return;
      }

      if (event.target.closest('[data-pick-qty]')) return;

      if (event.target.closest('[data-pref-reset]')) {
        try {
          await MM.api.del(`/api/v2/cards/${encodeURIComponent(data.card.name)}/printing`);
          MM.toast.ok('L’édition affichée est de nouveau choisie automatiquement.');
          await refresh();
        } catch (error) { MM.toast.error(error.message); }
        return;
      }

      const add = event.target.closest('[data-add]');
      if (add) {
        const printing = data.printings.find((p) => p.scryfall_id === add.dataset.add);
        if (!printing) return;
        add.disabled = true;
        try {
          await MM.api.post('/api/v2/collection/items', {
            card_name: data.card.name, quantity: 1,
            set_code: printing.set_code, collector_number: printing.collector_number,
            // Une edition toute foil ne s'ajoute pas en non foil.
            finish: printing.finishes.includes('nonfoil') ? 'nonfoil' : printing.finishes[0],
          });
          MM.toast.ok(`Exemplaire ${printing.set_code} ajouté à votre collection.`);
          await refresh();
        } catch (error) {
          MM.toast.error(error.message);
          add.disabled = false;
        }
        return;
      }

      const picked = event.target.closest('[data-pick]');
      if (!picked) return;
      const printing = picked.dataset.pick;
      try {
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
        await refresh();
      } catch (error) {
        MM.toast.error(error.message);
      }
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
    const name = label.dataset.cardDetail
      || (label.classList.contains('mtg-card__frame')
        ? (tile && tile.dataset.name)
        : (label.getAttribute('title') || label.textContent.trim()));
    if (!name) return;
    event.preventDefault();
    event.stopPropagation();
    MM.cardDetail(name, { itemId });
  }, true);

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
   * les cartes — et rend la main au champ, son texte selectionne.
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
   * @returns {object} la fenetre { root, body, close }
   */
  /** Les terrains de base, Wastes compris pour les decks incolores. */
  const BASIC_LANDS = ['Plains', 'Island', 'Swamp', 'Mountain', 'Forest', 'Wastes'];

  MM.addCardDialog = function ({ title = 'Ajouter une carte au deck',
                                 deckQty = () => 0,
                                 ready = () => Promise.resolve(),
                                 basics = false } = {}) {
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
      onClose: () => document.removeEventListener('mm:card-change', onChange),
    });

    const input = el('#mmAddCard', dialog.root);
    const host = el('#mmAddResults', dialog.root);

    if (basics) {
      const basicHost = el('#mmBasics', dialog.root);
      Promise.all([MM.resolveCards(BASIC_LANDS), ready()])
        .then(([resolved]) => {
          basicHost.innerHTML = BASIC_LANDS.map((name) => MM.cardTile(
            { ...(resolved[name] || {}), card_name: name },
            { context: 'deck', deckQty: deckQty(name), market: false,
              commander: false })).join('');
        })
        .catch(() => { basicHost.innerHTML = ''; });
    }

    async function search() {
      const term = input.value.trim();
      if (term.length < 2) {
        host.innerHTML = '<p class="muted small">Saisissez au moins deux caractères.</p>';
        return;
      }
      host.innerHTML = `<div class="card-grid">${MM.cardSkeletons(8)}</div>`;
      try {
        const [data] = await Promise.all([
          MM.api.get(`/api/v2/cards/suggest?q=${encodeURIComponent(term)}&limit=20`),
          ready(),
        ]);
        const found = data.cards || [];
        if (!found.length) {
          host.innerHTML = MM.empty({
            icon: 'search', title: 'Aucune carte trouvée',
            text: `Aucune carte ne correspond à « ${term} ».` });
          return;
        }
        host.innerHTML = `<div class="card-grid">${found.map((card) => MM.cardTile(card, {
          context: 'deck',
          deckQty: deckQty(card.card_name || card.name || ''),
          note: card.printed_name && card.printed_name !== card.name
            ? esc(card.printed_name) : '',
        })).join('')}</div>`;
      } catch (err) {
        host.innerHTML = MM.empty({
          icon: 'warning', title: 'Recherche impossible', text: err.message });
      }
    }

    // Apres un ajout, le champ reprend la main, son texte selectionne : le nom
    // suivant se tape sans avoir a effacer le precedent.
    function onChange(event) {
      if (event.detail.scope !== 'deck') return;
      input.focus();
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

  /**
   * Resout un lot de noms de cartes (illustration, rarete, prix, possession).
   * Les endpoints d'analyse ne renvoient que des noms.
   *
   * @param {string[]} names
   * @returns {Promise<Object<string, object>>} indexe par le nom demande
   */
  /* ══ Mana d'un deck ════════════════════════════════════════════════════ */

  /** Barres de la courbe : les couts 0 a 6, puis 7 et plus. La reference
   *  servie par l'API suit le meme decoupage. */
  const BUCKETS = 8;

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

    /** Symboles colores exiges par les couts. Un symbole hybride compte pour
     *  chacune de ses couleurs, faute de savoir laquelle sera payee. */
    symbols(list) {
      const counts = { W: 0, U: 0, B: 0, R: 0, G: 0 };
      list.forEach((card) => {
        const matches = (card.mana_cost || '').match(/\{[^}]+\}/g) || [];
        matches.forEach((symbol) => {
          MM.mana.COLORS.forEach((color) => {
            if (symbol.includes(color)) counts[color] += card.quantity || 1;
          });
        });
      });
      return counts;
    },

    /** Sources de mana : toute carte dont le texte ajoute du mana d'une
     *  couleur — terrains comme artefacts. « any » compte a part. */
    sources(list) {
      const counts = { W: 0, U: 0, B: 0, R: 0, G: 0, any: 0 };
      list.forEach((card) => {
        const found = new Set();
        // « Add » jusqu'a la fin de la phrase : evite de compter un symbole
        // mentionne ailleurs dans le texte de la carte.
        ((card.oracle_text || '').match(/[Aa]dd[^.]*/g) || []).forEach((segment) => {
          if (/any color/i.test(segment)) found.add('any');
          MM.mana.COLORS.forEach((color) => {
            if (segment.includes(`{${color}}`)) found.add(color);
          });
        });
        found.forEach((key) => { counts[key] += card.quantity || 1; });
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
          <span class="curve__pct">${count ? `${Math.round(share)} %` : ''}</span>
          <span class="curve__track">
            <span class="curve__fill" style="height:${(share / scale) * 100}%"></span>
            ${refShare === null ? '' : `<span class="curve__ref"
              style="bottom:${(refShare / scale) * 100}%"></span>`}
          </span>
          <span class="curve__label">${label}</span>
        </span>`;
      }).join('');

      return `<div class="curve-block">
        <div class="curve" style="--curve-h:${height}px">${bars}</div>
        ${average && total ? MM.mana.averageLine(list, commander, reference) : ''}
      </div>`;
    },

    /** Le cout moyen du deck, compare a celui des decks du meme commandant. */
    averageLine(list, commander = null, reference = null) {
      const average = MM.mana.average(list, commander);
      if (average === null) return '';

      const ref = reference && reference.avg_mana_value ? reference : null;
      const delta = ref ? average - ref.avg_mana_value : null;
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
          vs <b>${MM.fmt.dec(ref.avg_mana_value)}</b>
          <span class="dim">des decks ${esc(ref.commander)}</span></span>, ${gap}` : ''}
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
          // La comparaison est un supplement : son echec laisse la courbe.
          .catch(() => null));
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
                  title="${counts[color]} sur ${total} — ${esc(label.toLowerCase())} ${color}">
              <span class="mana-count__n"><span class="pip pip--${color}"></span>${counts[color]}</span>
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
      const delta = ref ? average - ref.avg_mana_value : null;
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
            vs ${MM.fmt.dec(ref.avg_mana_value)} pour ce commandant,
            ${MM.mana.gap(delta, MM.fmt.dec(Math.abs(delta)))}</span>` : ''}
        </div>`;
    },

    /** La comparaison du nombre de terrains a celui des decks du meme
     *  commandant, au gabarit de celle du cout moyen. Seule l'analyse poussee
     *  connait cette moyenne (`reference.lands`) : ailleurs, rien ne s'ajoute. */
    landsRef(front, reference = null) {
      if (!reference || reference.lands == null) return '';
      const delta = front - reference.lands;
      return `<span class="xs dim"
        title="Moyenne estimée : sur les 100 cartes d’un deck, ce qui n’est pas un sort est un terrain">
        <i class="curve-avg__key" aria-hidden="true"></i>
        vs ${MM.fmt.dec(reference.lands, 1)} pour ce commandant,
        ${MM.mana.gap(delta, MM.fmt.dec(Math.abs(delta), 1))}</span>`;
    },

    /** L'ecart a la moyenne dit en toutes lettres : un « (+2,3) » se lisait
     *  comme une addition a la moyenne, pas comme une difference. */
    gap(delta, shown) {
      if (shown === MM.fmt.dec(0) || shown === MM.fmt.dec(0, 1)) return 'soit autant';
      return `soit ${shown} de ${delta > 0 ? 'plus' : 'moins'}`;
    },

    /** Symboles exiges, sources et terrains — la lecture des couleurs.
     *  `average: true` y ajoute le cout moyen, quand la courbe ne le porte
     *  plus elle-meme. */
    rows(list, { commander = null, reference = null, average = false } = {}) {
      const src = MM.mana.sources(list);
      const land = MM.mana.lands(list);
      return `
        <div class="mana-rows">
          ${MM.mana.row('Symboles', MM.mana.symbols(list))}
          ${MM.mana.row('Sources', src, src.any
            ? `<span class="xs dim mana-row__extra">+ ${src.any} toutes couleurs</span>`
            : '')}
          <div class="mana-row">
            <span class="mana-row__label">Terrains</span>
            <span class="mana-count"><span class="strong">${land.front}</span></span>
            ${land.back ? `<span class="xs dim"
              title="Cartes dont seule la face arrière est un terrain"
              >+ ${land.back} au verso</span>` : ''}
            ${MM.mana.landsRef(land.front, reference)}
          </div>
          ${average ? MM.mana.avgRow(list, commander, reference) : ''}
        </div>`;
    },

    /** Courbe et repartition cote a cote, pour les ecrans qui n'ont qu'une
     *  place a leur donner. */
    block(list, height = 40, options = {}) {
      return `<div class="mana-block">
        ${MM.mana.curve(list, height, options)}
        ${MM.mana.rows(list)}
      </div>`;
    },
  };

  MM.resolveCards = async function (names) {
    const unique = [...new Set(names.filter(Boolean))];
    if (!unique.length) return {};
    const chunks = [];
    for (let i = 0; i < unique.length; i += 400) chunks.push(unique.slice(i, i + 400));
    const results = await Promise.all(
      chunks.map((chunk) => MM.api.post('/api/v2/cards/resolve', { names: chunk })));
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
        text: 'Importez une decklist pour utiliser cet outil.',
        action: { href: '/collection/import', label: 'Importer un deck' },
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
   * carte, qui n'en fait qu'un.
   *
   * @param {string} raw  le champ commander du deck
   * @returns {string[]}
   */
  MM.commanders = function (raw) {
    return String(raw || '').split(/\s*[&+]\s*/)
      .map((name) => name.trim())
      .filter((name) => name && name.toLowerCase() !== 'unknown');
  };

  /** Cette carte est-elle l'un des commandants du deck ?
   *
   *  Un commandant recto-verso s'ecrit « A // B » ou « A » selon le
   *  deckbuilder d'origine : les deux ecritures designent la meme carte, et
   *  n'en reconnaitre qu'une la laissait passer pour une carte ordinaire du
   *  deck — comptee dans la courbe, envoyee a l'analyse, proposee au retrait.
   */
  MM.isCommander = function (raw, cardName) {
    const front = (name) => name.split(' // ')[0].trim();
    const target = String(cardName || '').trim().toLowerCase();
    if (!target) return false;
    const keys = new Set();
    MM.commanders(raw).forEach((name) => {
      const key = name.toLowerCase();
      keys.add(key);
      keys.add(front(key));
    });
    return keys.has(target) || keys.has(front(target));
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
    const names = MM.commanders(deck && deck.commander);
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
      text: `L'import n'a pas su identifier le commandant de « ${esc(deck.name)} ». `
        + 'Désignez-le depuis la fiche du deck : la couronne, à côté du nom de chaque '
        + 'carte légendaire, en fait le commandant.',
      action: { href: `/decks/${encodeURIComponent(deck.deck_id)}`,
                label: 'Ouvrir la fiche du deck' },
    });
  };

  MM.empty = function ({ icon = 'box', title, text, action }) {
    return `
      <div class="empty">
        <span class="empty__mark">${MM.icons[icon] || MM.icons.box}</span>
        <div class="stack-2" style="align-items:center">
          <p class="empty__title">${esc(title)}</p>
          <p class="empty__text">${esc(text || '')}</p>
        </div>
        ${action ? `<a class="btn btn--primary" href="${esc(action.href)}">
                      ${esc(action.label)}</a>` : ''}
      </div>`;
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
                             checks = [], checksTitle = "Ce que l'outil regarde",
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

  /**
   * Bande de decks cliquables. Elle double le menu deroulant : l'illustration
   * du commandant vaut mieux qu'un nom dans une liste pour reconnaitre un deck.
   */
  MM.deckStrip = function (decks, { limit = 8, title = 'Démarrer sur un de vos decks',
                                    text = '' } = {}) {
    const shown = decks.slice(0, limit);
    if (!shown.length) return '';

    const chips = shown.map((deck) => {
      const art = deck.scryfall_id ? MM.scryfallArt(deck.scryfall_id) : null;
      const percent = Math.round((deck.owned_ratio || 0) * 100);
      return `
        <button class="deck-chip" type="button" data-deck="${esc(deck.deck_id)}">
          ${art ? `<span class="deck-chip__art"
                         style="background-image:url('${esc(art)}')"></span>` : ''}
          <span class="deck-chip__name truncate">${esc(deck.name)}</span>
          <span class="deck-chip__meta truncate">
            ${MM.fmt.int(deck.card_count || 0)} cartes · ${percent} % en collection
          </span>
        </button>`;
    }).join('');

    return `
      <section class="section">
        <div class="section-head">
          <div class="section-head__title">
            <h3 class="h3">${esc(title)}</h3>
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
