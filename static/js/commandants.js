/* commandants.js — Ce que partagent les trois facons de trouver un commandant et
   leurs fiches : la tuile d'un commandant, le bandeau d'une fiche et ses listes
   de cartes, les reglages et le chargement.

   Depend de mm.js, charge avant lui. */
(() => {
  'use strict';

  const { esc, el, els, fmt, icons } = MM;

  /* Un seul deck connu donne 100 % a toutes ses cartes : sous ce nombre, un taux
     ne veut rien dire, et ces commandants prenaient les premieres places. */
  const MIN_DECKS = 8;

  const MODES = ['/cartes/commandant', '/collection/commandants', '/decks/commandant'];

  /* ══ D'un mode a l'autre ═══════════════════════════════════════════════ */

  /** Changer de mode garde la carte cherchee et le deck choisi : l'adresse les
   *  porte, et les liens des autres modes la reprennent. */
  function carry() {
    const here = new URLSearchParams(location.search);
    els('#mmSubnav a').forEach((link) => {
      const url = new URL(link.href);
      ['card', 'deck'].forEach((key) => {
        if (here.get(key)) url.searchParams.set(key, here.get(key));
        else url.searchParams.delete(key);
      });
      link.href = url.pathname + url.search;
    });
  }

  /** La page que « Retour » rouvre depuis une fiche : celui des trois modes d'ou
   *  l'on vient, sinon celui de la fiche. */
  function origin(fallback) {
    try {
      const from = new URL(document.referrer);
      if (from.origin === location.origin && MODES.includes(from.pathname)) {
        return from.pathname + from.search;
      }
    } catch { /* arrivee directe */ }
    return fallback;
  }

  const SHEETS = '/collection/commandants/';

  /** La fiche d'un commandant : ses cartes, selon ce que la collection en a. */
  const sheet = (name, params) => SHEETS + encodeURIComponent(name) + MM.api.qs(params);

  /* ══ Reglages ══════════════════════════════════════════════════════════ */

  /**
   * Les reglages d'un mode, poses sur MM.filters. Chaque controle de #filters
   * porte `data-set`, le champ de l'etat qu'il regle : un groupe de boutons
   * (`data-value`), un menu, ou un interrupteur (« 1 » ou « 0 »). `data-recap`
   * remplace son libelle dans le rappel des filtres actifs.
   *
   * @param {object} options
   *   state, defaults {object}       l'etat de l'ecran, dont ces champs font partie
   *   list, count                    voir MM.filters
   *   onChange        {() => void}   un reglage vient de changer
   * @returns {{sync: Function, refresh: Function}} sync() apres un changement
   *   d'etat venu d'ailleurs, refresh() quand le nombre de resultats est connu
   */
  function settings({ state, defaults, list, count, onChange }) {
    const panel = el('#filters');
    const fields = els('[data-set]', panel);
    const keys = [...new Set(fields.map((field) => field.dataset.set))];
    const of = (key) => fields.filter((field) => field.dataset.set === key);

    const allowed = (field) => (field.matches('button') ? [field.dataset.value]
      : field.type === 'checkbox' ? ['0', '1'] : els('option', field).map(({ value }) => value));

    /** Le controle, ou son option retenue, dit ce qu'il a de change. */
    const recap = (key) => {
      const field = of(key).find((entry) => !entry.matches('button')
        || entry.dataset.value === state[key]);
      return field.dataset.recap
        || (field.selectedOptions ? field.selectedOptions[0] : field).textContent.trim();
    };

    function sync() {
      keys.forEach((key) => {
        // Une adresse retouchee a la main ne demande pas un reglage inconnu.
        if (!of(key).flatMap(allowed).includes(state[key])) state[key] = defaults[key];
      });
      fields.forEach((field) => {
        const value = state[field.dataset.set];
        if (field.matches('button')) {
          field.setAttribute('aria-pressed', String(field.dataset.value === value));
        } else if (field.type === 'checkbox') field.checked = value === '1';
        else field.value = value;
      });
    }

    function change(values) {
      Object.assign(state, values);
      sync();
      MM.urlState.write(state, defaults);
      onChange();
      filters.refresh();
    }

    panel.addEventListener('click', (event) => {
      const button = event.target.closest('button[data-set]');
      if (button && state[button.dataset.set] !== button.dataset.value) {
        change({ [button.dataset.set]: button.dataset.value });
      }
    });
    panel.addEventListener('change', ({ target }) => {
      if (!target.dataset.set) return;
      change({ [target.dataset.set]: target.type === 'checkbox'
        ? (target.checked ? '1' : '0') : target.value });
    });

    sync();
    const filters = MM.filters({
      panel, trigger: el('#openFilters'), recap: el('#activeFilters'), list, count,
      title: 'Régler la recherche', unit: ['commandant', 'commandants'],
      // Un reglage que l'ecran ne montre pas n'y sert a rien : il ne se rappelle pas.
      active: () => keys.filter((key) => state[key] !== defaults[key]
        && !of(key)[0].closest('[hidden]')).map((key) => ({
        label: recap(key), clear: () => change({ [key]: defaults[key] }) })),
      reset: () => change(Object.fromEntries(keys.map((key) => [key, defaults[key]]))),
    });
    return { sync() { sync(); filters.refresh(); }, refresh: filters.refresh };
  }

  /** L'interrupteur commun aux trois modes. */
  const significance = `
    <div class="filter-group" role="group" aria-labelledby="significantLabel">
      <span class="label" id="significantLabel">Fiabilité</span>
      <label class="switch">
        <input type="checkbox" data-set="significant" aria-describedby="significantHint"
               data-recap="Résultats peu significatifs compris">
        <span class="switch__track"></span>
        <span class="small">Écarter les résultats peu significatifs</span>
      </label>
      <p class="xs dim" id="significantHint">Commandants dont on connaît moins de ${
        MIN_DECKS} decks.</p>
    </div>`;

  /** Le meme, tel que l'attendent les routes. */
  const minDecks = (state) => (state.significant === '1' ? MIN_DECKS : '');

  /** Les cartes qu'un classement par collection prend en compte : le meme choix
   *  et les memes mots sur la liste et sur la fiche. */
  const SCOPES = {
    available: { label: 'Dans aucun deck', hint: 'Les cartes qu’aucun de vos decks ne joue. '
      + 'Le second exemplaire d’une carte déjà jouée ne compte pas.' },
    all: { label: 'Toute ma collection',
      hint: 'Toutes vos cartes, même celles que vos decks jouent déjà.' },
  };
  const scope = (mode) => `
    <div class="filter-group" role="group" aria-labelledby="scopeLabel" aria-describedby="scopeHint">
      <span class="label" id="scopeLabel">Cartes prises en compte</span>
      <div class="btn-group">${Object.entries(SCOPES).map(([key, { label }]) => `
        <button class="btn" type="button" data-set="mode" data-value="${key}"
                aria-pressed="${key === mode}">${label}</button>`).join('')}</div>
      <p class="xs dim" id="scopeHint">${SCOPES[mode].hint}</p>
    </div>`;

  /* ══ Chargement ════════════════════════════════════════════════════════ */

  const skeletons = (count = 8) => `<div class="cmd-grid" aria-hidden="true">${
    Array.from({ length: count }, () => `
      <div class="cmd-card">
        <div class="cmd-card__head"><div class="skeleton skeleton--text" style="width:60%"></div></div>
        <div class="cmd-card__body">
          <div class="cmd-portraits"><div class="skeleton skeleton--card cmd-portrait"></div></div>
          <div class="cmd-card__facts"><div class="skeleton skeleton--text"></div></div>
        </div>
      </div>`).join('')}</div>`;

  /**
   * Une zone qui se charge : formes grises, echec avec de quoi reessayer, et
   * seule la derniere demande s'affiche. Si l'element actionne a disparu avec
   * l'ancien contenu, le focus revient a la zone.
   *
   * @param {HTMLElement} host
   * @param {object} options
   *   read   {() => Promise}   va chercher les donnees
   *   show   {(data) => void}  les affiche dans `host`
   *   grey   {() => string}    les formes grises
   *   absent {object}          ce que l'on dit (MM.empty) quand l'objet demande
   *                            n'existe pas : reessayer n'y changerait rien
   *   onEnd  {() => void}      la zone est a jour, donnees ou echec
   * @returns {() => Promise<void>} a appeler pour charger, et a chaque changement
   */
  function loader(host, { read, show, grey = skeletons, absent = null, onEnd = () => {} }) {
    let ticket = 0;
    let wait = 0;
    let inside = false;

    async function load() {
      const mine = (ticket += 1);
      inside = inside || host.contains(document.activeElement);
      host.setAttribute('aria-busy', 'true');
      // Une reponse rapide remplace la liste sans l'effacer : passer par les
      // formes grises pour un dixieme de seconde faisait clignoter la page. Une
      // seule attente a la fois : celle d'une demande abandonnee venait griser
      // la reponse de la suivante, et rien ne la retirait plus.
      clearTimeout(wait);
      wait = setTimeout(() => { host.innerHTML = grey(); }, host.childElementCount ? 200 : 0);
      let data = null;
      let failure = null;
      try { data = await read(); } catch (error) { failure = error; }
      if (mine !== ticket) return;
      clearTimeout(wait);
      host.removeAttribute('aria-busy');
      if (failure) {
        host.innerHTML = failure.status === 404 && absent
          ? MM.empty(absent) : MM.failure(failure.message);
      } else show(data);
      // `show` a pu demander autre chose : la suite revient a cette demande.
      if (mine !== ticket) return;
      onEnd();
      if (inside && document.activeElement === document.body) {
        host.tabIndex = -1;
        host.focus({ preventScroll: true });
      }
      inside = false;
    }

    host.addEventListener('click', (event) => {
      if (event.target.closest('[data-act="retry"]')) load();
    });
    return load;
  }

  /* ══ Le commandant ═════════════════════════════════════════════════════ */

  /** Une carte, ou les deux d'un duo. L'illustration ouvre la fiche de la carte,
   *  comme partout ailleurs. */
  function portraits(entry) {
    const cards = entry.commander_cards;
    return `<div class="cmd-portraits ${cards.length > 1 ? 'cmd-portraits--pair' : ''}">${
      cards.map((name, index) => {
        const changer = entry.commander_game_changers[index];
        return `
        <button class="cmd-portrait" type="button" data-card-detail="${esc(name)}"
                aria-label="Voir la fiche de ${esc(name)}${changer ? ', Game Changer' : ''}">${
          MM.img.frame({ card_name: name, image_normal: entry.commander_images[index],
                         game_changer: changer })
        }</button>`;
      }).join('')}</div>`;
  }

  /** Ses couleurs, ce que l'on sait de lui, et s'il mene deja un de vos decks. */
  const identity = (entry) => `
    <p class="cluster-2 xs muted">${MM.img.pips(entry.color_identity)}
      <span>${fmt.plural(entry.total_decks, 'deck connu', 'decks connus')}</span>
      ${entry.decks.length ? '<span class="badge badge--info">Dans vos decks</span>' : ''}</p>`;

  /** Ce que l'on peut faire d'un commandant, quel que soit le mode. */
  function actions(entry, { withSheet = true } = {}) {
    const cards = entry.commander_cards;
    const pair = cards.length > 1;   // il faut alors dire de quelle carte on parle
    return [
      ...(withSheet ? [{ label: 'Voir ses cartes', icon: 'collection',
        href: sheet(entry.commander) }] : []),
      ...entry.decks.flatMap((deck) => [
        { label: 'Ouvrir votre deck', hint: deck.name, icon: 'decks',
          href: `/decks/${encodeURIComponent(deck.deck_id)}` },
        { label: 'Améliorer votre deck', hint: deck.name, icon: 'chart',
          href: `/analyse${MM.api.qs({ deck: deck.deck_id })}#ajouter` },
      ]),
      { label: 'Créer un deck', hint: 'avec ce commandant', icon: 'plus',
        href: `/decks/nouveau${MM.api.qs({ q: entry.commander })}` },
      ...cards.map((name) => ({ label: 'Trouver un commandant', icon: 'crown',
        hint: `pour ${pair ? name : 'cette carte'}`,
        href: `/cartes/commandant?card=${encodeURIComponent(name)}` })),
      ...cards.map((name) => ({ label: 'Fiche de la carte', hint: pair ? name : '', icon: 'eye',
        detail: true, card: name })),
    ];
  }

  /** Le bouton « … ». Ses actions voyagent avec lui : la page n'a rien a retenir. */
  const menuButton = (name, items, style = '') => `
    <button class="btn btn--ghost btn--icon btn--sm ${style}" type="button"
            data-cmd-menu="${esc(JSON.stringify({ title: name, items }))}"
            aria-haspopup="menu" aria-expanded="false"
            aria-label="Autres actions pour ${esc(name)}">${icons.more}</button>`;

  document.addEventListener('click', (event) => {
    const trigger = event.target.closest('[data-cmd-menu]');
    if (!trigger) return;
    MM.menu(trigger, { ...JSON.parse(trigger.dataset.cmdMenu),
      host: trigger.closest('.cmd-card, .build-hero') });
  });

  /**
   * La tuile d'un commandant, la meme dans les trois modes : son illustration,
   * son nom, ses couleurs, le chiffre qui le justifie, une action, un menu.
   *
   * @param {object} entry  commandant, tel que le rendent les routes
   * @param {object} options
   *   value, label {string}  le chiffre, et ce qu'il mesure
   *   percent      {number}  le meme en barre, quand il se compare
   *   note         {string}  ce qui l'explique, HTML deja echappe
   *   open         {object}  { label, href } : ou mene la tuile
   *   control      {string}  un reglage a la place de ce bouton, en HTML
   */
  function tile(entry, { value = '', label = '', percent = null, note = '', open,
                         control = '' }) {
    const art = MM.img.art({ image_normal: entry.commander_image });
    const name = esc(entry.commander);
    // Ce que fait deja le bouton ne se repete pas dans le menu.
    const menu = actions(entry, { withSheet: Boolean(control) || !open.href.startsWith(SHEETS) });
    return `
      <article class="cmd-card">
        <div class="cmd-card__head">
          ${art ? `<div class="cmd-card__art" style="background-image:url('${esc(art)}')"></div>` : ''}
          <div class="grow stack-2">
            <h3 class="h3">${name}</h3>
            ${identity(entry)}
          </div>
          ${menuButton(entry.commander, menu, 'cmd-card__more')}
        </div>
        <div class="cmd-card__body">
          ${portraits(entry)}
          <div class="cmd-card__facts">
            ${value ? `<p class="cmd-card__figure"><b>${esc(value)}</b> ${esc(label)}</p>` : ''}
            ${percent === null ? '' : MM.progress(percent)}
            ${note}
          </div>
          <div class="cmd-card__actions">${control || `
            <a class="btn btn--sm btn--block btn--outline cmd-card__open" href="${esc(open.href)}"
               aria-label="${esc(open.label)} : ${name}">${esc(open.label)}</a>`}</div>
        </div>
      </article>`;
  }

  /** Les cartes qu'un deck perdrait en passant sous ce commandant, par raison. */
  const losses = (entry) => [
    entry.lost_color_count && `${fmt.int(entry.lost_color_count)} hors de ses couleurs`,
    entry.lost_archetype_count
      && fmt.plural(entry.lost_archetype_count, 'peu jouée avec lui', 'peu jouées avec lui'),
  ].filter(Boolean).join(', ');

  /* ══ Sa fiche ══════════════════════════════════════════════════════════ */

  /**
   * Le bandeau d'une fiche.
   * @param {object} entry
   * @param {object} options
   *   text      {string}  ce que montre la fiche
   *   stats     {Array}   { value, label, note }
   *   more      {string}  reglages, en HTML
   *   links     {Array}   liens propres a la page, avant ceux du commandant : le
   *     premier de tous se montre, les autres sont dans le menu
   *   withSheet {boolean} proposer la fiche de ses cartes
   */
  function hero(entry, { text, stats, more = '', links = [], withSheet = true }) {
    // L'illustration ouvre deja la fiche de la carte : restent les liens.
    const [first, ...others] = [...links, ...actions(entry, { withSheet })]
      .filter(({ href }) => href);
    return `
      <section class="build-hero">
        ${portraits(entry)}
        <div class="stack-2">
          <p class="h2">${esc(entry.commander)}</p>
          ${identity(entry)}
          <p class="muted small">${esc(text)}</p>
        </div>
        <div class="build-hero__more stack">
          ${stats.length ? `<div class="stats">${stats.map((stat) => `
            <div class="stat">
              <span class="stat__value">${esc(stat.value)}</span>
              <span class="stat__label">${esc(stat.label)}</span>
              <span class="stat__note">${esc(stat.note)}</span>
            </div>`).join('')}</div>` : ''}
          ${more}
          <div class="build-hero__links">
            <a class="btn btn--sm" href="${esc(first.href)}">${icons[first.icon]}
              <span class="truncate">${esc(first.label)}
                <span class="dim">${esc(first.hint)}</span></span></a>
            ${others.length ? menuButton(entry.commander, others) : ''}
          </div>
        </div>
      </section>`;
  }

  /** Le meme, en attendant : le nom vient de l'adresse. */
  const heroSkeleton = (name) => `
    <section class="build-hero" aria-busy="true">
      <div class="cmd-portraits"><div class="skeleton skeleton--card cmd-portrait"></div></div>
      <div class="stack-2">
        <p class="h2">${esc(name)}</p>
        <div class="skeleton skeleton--text" style="max-width:260px"></div>
      </div>
    </section>`;

  /** Des cartes en grille, avec l'illustration que la route a deja trouvee.
   *  @param {(card: object) => object} options  celles de MM.cardTile */
  const cards = (list, options) => `<div class="card-grid">${list.map((card) => MM.cardTile(
    { ...card, image_normal: card.image_url }, options(card))).join('')}</div>`;

  /**
   * Les listes d'une fiche, une par onglet.
   * @param {HTMLElement} host
   * @param {object} options
   *   views    {Array}  { key, label, short, count, body: () => string } ; short :
   *     l'intitule sur telephone
   *   view     {string} celle a ouvrir
   *   onSelect {(key: string) => void} l'utilisateur en ouvre une autre
   */
  function lists(host, { views, view, onSelect }) {
    host.innerHTML = `
      <div class="view-tabs" aria-label="Cartes du commandant">${views.map((entry) => `
        <button class="view-tab" type="button" data-tab="${entry.key}">
          <span class="view-tab__long">${esc(entry.label)}</span>
          <span class="view-tab__short">${esc(entry.short || entry.label)}</span>
          <span class="view-tab__count">${fmt.int(entry.count)}</span></button>`).join('')}</div>
      <div class="stack" id="cmdCards"></div>`;
    const panel = el('#cmdCards', host);
    let open = '';
    MM.tabs(el('.view-tabs', host), {
      panel,
      onSelect(key) {
        if (key === open) return;
        panel.innerHTML = views.find((entry) => entry.key === key).body();
        if (open) onSelect(key);
        open = key;
      },
    }).select(view);
  }

  window.MMCommanders = {
    minDecks, carry, origin, sheet, settings, significance, SCOPES, scope, skeletons, loader,
    tile, losses, hero, heroSkeleton, cards, lists,
  };
})();
