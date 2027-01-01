/* analyse.js — L'analyse d'un deck, premiere vue de l'ecran « Ameliorer ».

   Deux panneaux, lisibles d'emblee, sans rien a ouvrir :
   - le mana du deck : sa courbe, ses couleurs, ses terrains, son cout moyen ;
   - ses categories de cartes les plus jouees, puis l'interaction.
   Chaque barre ouvre ses cartes : celles du deck, et celles que jouent les autres.

   La moyenne des autres decks situe, elle ne prescrit pas : aucun texte n'en
   fait une cible, et un ecart ne prend pas la couleur d'une erreur.

   Depend de mm.js, charge avant lui. */
(function () {
  'use strict';

  const { esc, els, fmt } = MM;

  /* Montree quel que soit son rang : un deck se juge aussi a sa capacite de
     repondre, meme chez un commandant qui en joue peu. Les cles sont celles du
     serveur (src/manamind/roles_deck.py). */
  const INTERACTION = ['cible', 'masse', 'contresort'];

  /* ══ La fenetre des cartes ═════════════════════════════════════════════ */

  const EMPTY_DECK = '<p class="muted small">Aucune carte de votre deck ici.</p>';
  const EMPTY_MISSING = '<p class="muted small">Votre deck contient déjà toutes celles que '
    + 'jouent les autres.</p>';
  const EMPTY_BOTH = '<p class="muted small">Les autres decks n’en jouent pas non plus.</p>';

  const narrow = window.matchMedia('(max-width: 1080px)');

  /**
   * Les cartes d'un sujet : celles du deck, et celles que jouent les autres.
   *
   * @param {object} screen  l'ecran qui l'ouvre (voir MM.deckAnalysis)
   * @param {string} title
   * @param {() => Promise<{cards: object[], missing: object[]|null}>} find
   *   `missing` a null quand le sujet ne compare rien : une seule liste.
   */
  async function openCards(screen, title, find) {
    // La fenetre peut se fermer avant la fin du chargement des cartes.
    let closed = false;
    const dialog = MM.modal({
      title,
      wide: 'xl',
      body: `<div class="card-grid" aria-busy="true">${MM.cardSkeletons(6)}</div>`,
      onClose() {
        closed = true;
        narrow.removeEventListener('change', render);
        // Les chiffres se relisent a la fermeture seulement : pendant les
        // reglages, les cartes restent a leur place.
        screen.settle();
      },
    });
    dialog.root.querySelector('.modal__box').classList.add('deep-modal');

    let cards = [];
    let missing = null;
    let info = {};

    const tile = (card, absent) => {
      // Le meme objet d'un rendu a l'autre : le socle y reporte les reglages.
      const known = info[card.card_name] || (info[card.card_name] = {});
      known.card_name = card.card_name;
      return MM.cardTile(known, {
        variant: 'analysis',
        move: absent ? 'add' : 'cut',
        // Une carte de la colonne du deck y est, meme si le detail des cartes n'a
        // pas pu etre lu.
        deckQty: absent ? known.deck_quantity || 0 : copies(card),
        note: card.rate == null ? '' : fmt.rate(card.rate),
        buylist: absent ? screen.pinned(card.card_name) : null,
      });
    };
    const grid = (list, absent, empty) => (list.length
      ? `<div class="card-grid">${list.map((card) => tile(card, absent)).join('')}</div>` : empty);

    // Les exemplaires, comme la barre ou la ligne qui ouvre la fenetre : dix
    // terrains differents n'en font pas trente-sept.
    const copies = (card) => (info[card.card_name] || {}).deck_quantity ?? 1;
    const inDeck = () => cards.reduce((sum, card) => sum + copies(card), 0);
    const nothingMissing = () => (cards.length ? EMPTY_MISSING : EMPTY_BOTH);

    const headDeck = () => `
      <h3 class="h4">Dans votre deck <span class="badge">${fmt.int(inDeck())}</span></h3>
      <p class="xs dim">De la moins jouée à la plus jouée par les decks du même commandant.</p>`;
    const headMissing = `
      <h3 class="h4">Jouées ailleurs, absentes de votre deck</h3>
      <p class="xs dim">Les plus jouées d’abord.</p>`;

    /** Grand ecran : trois cartes du deck a gauche, trois absentes a droite,
     *  placees rangee par rangee dans une seule grille. */
    function sideBySide() {
      const place = (list, firstColumn, absent) => list.map((card, i) => `
        <div style="grid-column:${firstColumn + (i % 3)};grid-row:${2 + Math.floor(i / 3)}">
          ${tile(card, absent)}</div>`).join('');
      return `
        <div class="deep-modal__grid">
          <div class="stack-2 deep-modal__deck" style="grid-row:1">${headDeck()}</div>
          <div class="stack-2 deep-modal__missing" style="grid-row:1">${headMissing}</div>
          ${cards.length ? place(cards, 1, false)
            : `<div class="deep-modal__deck" style="grid-row:2">${EMPTY_DECK}</div>`}
          ${missing.length ? place(missing, 5, true)
            : `<div class="deep-modal__missing" style="grid-row:2">${nothingMissing()}</div>`}
        </div>`;
    }

    function stacked() {
      return `
        <div class="stack-6">
          <section class="stack-2">${headDeck()}${grid(cards, false, EMPTY_DECK)}</section>
          <section class="stack-2">${headMissing}${grid(missing, true, nothingMissing())}</section>
        </div>`;
    }

    // La disposition suit la largeur, y compris si la fenetre du navigateur
    // change de taille pendant que celle-ci est ouverte.
    function render() {
      if (!missing) dialog.body.innerHTML = grid(cards, false, EMPTY_DECK);
      else dialog.body.innerHTML = narrow.matches ? stacked() : sideBySide();
    }

    try {
      ({ cards, missing } = await find());
    } catch (error) {
      if (!closed) {
        dialog.body.innerHTML = MM.empty({
          icon: 'warning', title: 'Cartes indisponibles', text: error.message });
      }
      return;
    }
    try {
      info = await MM.resolveCards([...cards, ...(missing || [])].map((card) => card.card_name),
        { deckId: screen.deck.deck_id });
    } catch { /* les vignettes s'affichent sans image plutot que pas du tout */ }
    if (closed) return;
    // Rouverte avant que la page ait relu ses chiffres, la fenetre montrait encore
    // « dans ce deck » la carte qu'on venait d'en retirer.
    cards = cards.filter(copies);
    render();
    narrow.addEventListener('change', render);
  }

  /* ══ Les lignes de comparaison ═════════════════════════════════════════ */

  /** Une ligne qui ouvre ses cartes : la barre du deck, un trait pour la moyenne
   *  des autres. Sans deck comparable, `other` est null et la barre reste seule. */
  function compareRow({ attr, label, deck, other, max }) {
    // Une moyenne n'est jamais un compte entier : moins d'une carte d'ecart ne
    // dit rien, et la dorer ferait passer « 6 / 6,7 » pour un manque.
    const below = other != null && deck + 1 <= other;
    const spoken = `${label} : ${fmt.plural(deck, 'carte')} dans votre deck${other == null ? ''
      : `, ${fmt.dec(other, 1)} en moyenne ailleurs`}. Voir les cartes`;
    return `
      <button class="gap-row deep-row" type="button" ${attr} aria-label="${esc(spoken)}">
        <span class="gap-row__label truncate" title="${esc(label)}">${esc(label)}</span>
        <span class="gap-row__track">
          <span class="gap-row__deck" style="width:${(deck / max) * 100}%"></span>
          ${other == null ? '' : `<span class="gap-row__tick" style="left:${(other / max) * 100}%"></span>`}
        </span>
        <span class="gap-row__delta"><b${below ? ' class="accent"' : ''}>${fmt.int(deck)}</b>${
          other == null ? '' : ` <span class="dim">/ ${fmt.dec(other, 1)}</span>`}</span>
      </button>`;
  }

  const LEGEND = `
    <div class="legend">
      <span class="legend__item"><i class="deep-key deep-key--deck" aria-hidden="true"></i>
        <span><b>Barre dorée</b> votre deck</span></span>
      <span class="legend__item"><i class="deep-key deep-key--other" aria-hidden="true"></i>
        <span><b>Trait clair</b> moyenne des decks du même commandant</span></span>
      <span class="legend__item"><span><b class="accent">Chiffre doré</b> au moins une carte de moins
        que la moyenne</span></span>
    </div>`;

  /* Deux panneaux a peu pres de la taille de ceux qui viennent : la page ne saute
     pas a leur arrivee. */
  const WAITING = {
    mana: `<section class="panel" aria-busy="true"><div class="panel__body">
      <div class="skeleton deep-mana__wait"></div></div></section>`,
    categories: `<section class="panel" aria-busy="true"><div class="panel__body stack">
      ${'<div class="skeleton skeleton--text"></div>'.repeat(12)}</div></section>`,
  };

  /** Les cartes d'un cout : la derniere barre reunit 7 et plus. */
  const bucketTitle = (bucket) => (bucket === 7 ? 'Cartes à 7 mana et plus' : `Cartes à ${bucket} mana`);

  const isLand = (card) => /\bLand\b/i.test((card.type_line || '').split('//')[0]);

  /**
   * Prepare l'analyse d'un deck dans `host`.
   *
   * @param {HTMLElement} host
   * @param {object} options
   *   pinned   {(name) => boolean|null} la carte est-elle dans la Buylist
   *   onChange {() => void} le deck a change depuis une fenetre de cartes
   * @returns {{show: (deck: object, analysis: object) => void}} le rend, ou le
   *   relit sur place ; `analysis` : reponse de /api/v2/decks/{id}/recommendations
   */
  MM.deckAnalysis = function (host, { pinned = () => null, onChange = () => {} } = {}) {
    let deck = null;
    let analysis = null;
    let data = null;         // ce que l'analyse dit des roles et du mana
    let mana = null;         // { cards, reference } : le deck, et la courbe des autres
    let answer = null;       // les categories et les cartes de chaque cout
    let failed = {};         // message de ce qui n'a pas pu etre lu
    let ticket = 0;          // une lecture remplacee entre-temps s'ignore
    let changed = false;

    const url = () => `/api/v2/decks/${encodeURIComponent(deck.deck_id)}`;

    const screen = {
      get deck() { return deck; },
      pinned,
      settle() {
        if (!changed) return;
        changed = false;
        onChange();
      },
    };
    // Un reglage fait dans une autre vue de la page se relit en revenant ici : seul
    // compte celui d'une fenetre ouverte par-dessus ces panneaux.
    document.addEventListener('mm:card-change', (event) => {
      if (event.detail.scope !== 'deck' || host.hidden) return;
      changed = true;
      // La fenetre a pu se fermer avant la reponse : plus rien ne relirait les
      // chiffres. Apres l'ecoute de la page, qui note elle aussi le reglage.
      if (!document.querySelector('.modal')) setTimeout(screen.settle);
    });

    const role = (key) => data.roles.find((entry) => entry.key === key);

    /** Les commandants du deck : le sien, et celui que sa liste lui associe quand
     *  seule leur paire a des decks. Aucun des deux ne compte parmi les sorts. */
    const leaders = () => [deck.commander, analysis.reference.commander].filter(Boolean).join(' & ');

    /* ── Le mana ────────────────────────────────────────────────────────── */

    /** Une couleur a court de sources : ce que les pourcentages ne disent pas. */
    const shortColors = () => data.colors.filter((entry) => entry.notable).map((entry) => `
      <p class="small deep-mana__note"><span class="pip pip--${esc(entry.color)}" aria-hidden="true"></span>
        <span><b>${fmt.plural(entry.sources, 'source')} de mana ${esc(fmt.color(entry.color))}</b>, celles
          de toutes couleurs comprises. Les decks qui en demandent autant en ont ${
            fmt.int(entry.typical)} en général, et rarement moins de ${fmt.int(entry.low)}.</span></p>`).join('');

    function manaPanel() {
      if (failed.mana) return `<section class="panel">${MM.failure(failed.mana, 'mana')}</section>`;
      if (!mana) return WAITING.mana;
      const { cards, reference } = mana;
      const options = { commander: leaders(), reference };
      return `
        <section class="panel">
          <div class="panel__body deep-mana">
            <div class="stack-2">
              <h2 class="h3">Mana du deck</h2>
              <p class="small muted">Courbe et coût moyen${reference
                ? ' face aux decks du même commandant' : ''}, puis symboles, sources et terrains.</p>
              <p class="small muted">Choisissez une barre pour voir les cartes de ce coût.</p>
            </div>
            ${MM.mana.curve(cards, 170, { ...options, average: false })}
            <div class="stack">
              ${MM.mana.rows(cards, { ...options, average: true, lands: data.lands })}
              <div class="cluster-2">
                <button class="btn btn--sm" type="button" data-open="lands">Voir les terrains</button>
                <button class="btn btn--sm" type="button" data-open="sources">Voir les sources</button>
              </div>
            </div>
            ${shortColors()}
          </div>
        </section>`;
    }

    /** Chaque barre ouvre les cartes de son cout : un bouton pour le clavier et
     *  les lecteurs d'ecran, sans changer le dessin de mm.js. */
    function wireCurve() {
      els('.deep-mana .curve__bar', host).forEach((bar) => {
        bar.setAttribute('role', 'button');
        bar.tabIndex = 0;
        bar.setAttribute('aria-label', `${bar.title}. Voir les cartes`);
      });
    }

    /* ── Les categories ─────────────────────────────────────────────────── */

    const roleRow = (max) => (entry) => compareRow({
      attr: `data-role="${esc(entry.key)}"`, label: entry.label,
      deck: entry.deck, other: entry.reference, max });

    /** L'interaction suit les autres lignes sans en faire partie. */
    const interaction = (max, text) => `
      <div class="stack-2 deep-panel__always">
        <h3 class="h4">Interaction</h3>
        <p class="small muted">${text}</p>
      </div>
      ${INTERACTION.map(role).map(roleRow(max)).join('')}`;

    /** Une seule echelle pour toutes les lignes : une barre se compare aussi a
     *  celles des autres, pas seulement a sa voisine. Un rien de marge : au bord,
     *  l'arrondi de la piste rongeait le trait de la plus grande moyenne. */
    const scaleOf = (values) => 1.01 * Math.max(1, ...values);

    function categoriesPanel() {
      if (failed.categories) {
        return `<section class="panel">${MM.failure(failed.categories, 'categories')}</section>`;
      }
      if (!answer) return WAITING.categories;
      const rows = answer.categories;
      if (!rows.length) return rolesPanel();
      const max = scaleOf([...rows.flatMap((row) => [row.deck, row.similar]),
        ...INTERACTION.map(role).flatMap((entry) => [entry.deck, entry.reference || 0])]);
      return `
        <section class="panel deep-panel">
          <div class="panel__head">
            <div class="stack-2">
              <h2 class="h3">Les ${fmt.int(rows.length)} catégories les plus jouées</h2>
              <p class="small muted">Classées selon les decks du même commandant : vos cartes, puis la
                moyenne des autres. Choisissez une ligne pour voir ses cartes.</p>
            </div>
          </div>
          <div class="panel__body">
            ${rows.map((row, index) => compareRow({
              attr: `data-category="${index}"`, label: row.category,
              deck: row.deck, other: row.similar, max })).join('')}
            ${interaction(max, 'Toujours affichée, quel que soit son rang : la capacité du deck à répondre '
              + 'à ce que jouent les adversaires.')}
            <div class="stack-2 deep-panel__foot">
              ${LEGEND}
              <p class="xs dim">Une carte compte dans chaque catégorie qu’elle touche : les totaux dépassent
                donc le nombre de cartes du deck. Le commandant et les terrains de base ne sont pas
                comptés.</p>
            </div>
          </div>
        </section>`;
    }

    /** Sans deck a qui le comparer : ce que fait le deck, a lui seul. */
    function rolesPanel() {
      const others = data.roles.filter((entry) =>
        entry.key !== 'interaction' && !INTERACTION.includes(entry.key));
      const max = scaleOf([...others, ...INTERACTION.map(role)].map((entry) => entry.deck));
      return `
        <section class="panel deep-panel">
          <div class="panel__head">
            <div class="stack-2">
              <h2 class="h3">Ce que fait votre deck</h2>
              <p class="small muted">Le nombre de cartes de chaque rôle, sans autres decks auxquels le
                comparer. Choisissez une ligne pour voir ses cartes.</p>
            </div>
          </div>
          <div class="panel__body">
            ${others.map(roleRow(max)).join('')}
            ${interaction(max, 'La capacité du deck à répondre à ce que jouent les adversaires.')}
            <p class="xs dim deep-panel__foot">Une carte peut tenir plusieurs rôles : les lignes ne
              s’additionnent pas. Le commandant et les terrains de base ne sont pas comptés.</p>
          </div>
        </section>`;
    }

    /* ── Rendu ──────────────────────────────────────────────────────────── */

    /** Ce qui change la lecture de toute la page, en une fois, et sinon rien. */
    const notes = () => [
      data.size.text,
      data.scaled ? 'Les moyennes des autres decks sont ramenées à la taille du vôtre.' : '',
      data.note,
    ].filter(Boolean).join(' ');

    function render() {
      if (!data.size.spells) {
        host.innerHTML = `<section class="panel">${MM.empty({
          icon: 'chart', title: 'Rien à analyser pour l’instant',
          text: 'Ajoutez des cartes à ce deck : sa courbe de mana et ses catégories de cartes '
            + 's’afficheront ici.',
          action: MM.commanderMissing(deck) ? null
            : { label: 'Voir les cartes à ajouter', href: '#ajouter' } })}</section>`;
        return;
      }
      const said = notes();
      host.innerHTML = `
        <div class="stack-6">
          ${said ? `<p class="note">${esc(said)}</p>` : ''}
          ${manaPanel()}
          ${categoriesPanel()}
        </div>`;
      wireCurve();
    }

    /* ── Lectures ───────────────────────────────────────────────────────── */

    const readMana = () => Promise.all([
      MM.api.get(url()),
      // Le nom que retient le serveur : rien quand trop peu de decks le jouent, et
      // l'un des deux quand la paire n'en a pas.
      MM.mana.reference(analysis.reference.commander),
    ]).then(([detail, reference]) => ({ cards: detail.cards || [], reference }));
    const readCategories = () => MM.api.get(`${url()}/categories`);

    /** Lit l'un des deux panneaux et le rend. */
    async function read(key, reading) {
      const mine = ticket;
      let found = null;
      let message = '';
      try { found = await reading(); } catch (error) { message = error.message; }
      if (mine !== ticket) return;
      failed[key] = message;
      if (key === 'mana') mana = found;
      else answer = found;
    }

    async function load() {
      ticket += 1;
      const mine = ticket;
      const first = !mana || !answer;
      failed = {};
      const steps = [read('mana', readMana), read('categories', readCategories)];
      // A la premiere lecture, chaque panneau parait des qu'il est pret. Relus apres un
      // reglage, les deux changent ensemble : les chiffres d'avant tiennent jusque-la.
      if (first) {
        MM.keepFocus(render);
        steps.forEach((step) => step.then(() => { if (mine === ticket) MM.keepFocus(render); }));
      }
      await Promise.all(steps);
      if (mine === ticket && !first) MM.keepFocus(render);
    }

    /** Relit un panneau qui n'a pas pu l'etre. */
    async function retry(key) {
      failed[key] = '';
      MM.keepFocus(render);
      const mine = ticket;
      await read(key, key === 'mana' ? readMana : readCategories);
      if (mine === ticket) MM.keepFocus(render);
    }

    /* ── Gestes ─────────────────────────────────────────────────────────── */

    /** Les cartes du deck qui passent `test`, de la moins a la plus jouee. */
    const fromDeck = (test) => {
      const known = new Map(Object.entries(analysis.rates)
        .map(([name, rate]) => [MM.cardKey(name), rate]));
      return mana.cards.filter(test)
        .map((card) => ({ card_name: card.card_name, rate: known.get(MM.cardKey(card.card_name)) }))
        .sort((a, b) => (a.rate ?? 101) - (b.rate ?? 101));
    };
    const OPEN = {
      lands: () => openCards(screen, 'Terrains', async () => ({
        cards: fromDeck(isLand),
        // Sans decks a comparer, une liste vide dirait que rien ne manque.
        missing: !analysis.reference.commander ? null
          : analysis.additions.filter((card) => card.land)
            .sort((a, b) => b.inclusion_rate - a.inclusion_rate).slice(0, 30)
            .map((card) => ({ card_name: card.card_name, rate: card.inclusion_rate })),
      })),
      // La rangee « Sources » ne compte que les couleurs : Sol Ring produit aussi du mana.
      sources: () => openCards(screen, 'Terrains et cartes qui produisent du mana', async () => ({
        cards: fromDeck((card) => !MM.isCommander(leaders(), card.card_name)
          && (isLand(card) || Object.values(MM.mana.sources([card])).some(Boolean)
            || /\badd\b[^.]*(\{C\}|mana\b(?! value))/i.test(card.oracle_text || ''))),
        missing: null,
      })),
    };

    // La courbe peut preceder les categories, qui portent les cartes de chaque cout.
    const openBucket = (bucket) => openCards(screen, bucketTitle(bucket), async () => {
      const { curve } = answer || await readCategories();
      return curve[bucket] || { cards: [], missing: [] };
    });

    host.addEventListener('click', (event) => {
      const hit = (selector) => event.target.closest(selector);
      const line = hit('[data-role], [data-category]');
      if (line) {
        const found = line.dataset.role ? role(line.dataset.role)
          : answer.categories[Number(line.dataset.category)];
        openCards(screen, found.label || found.category, async () => found);
        return;
      }
      const open = hit('[data-open]');
      if (open) { OPEN[open.dataset.open](); return; }
      const bar = hit('.deep-mana .curve__bar');
      if (bar) { openBucket(Number(bar.dataset.bucket)); return; }
      const again = hit('[data-act="mana"], [data-act="categories"]');
      if (again) retry(again.dataset.act);
    });
    host.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      const bar = event.target.closest('.deep-mana .curve__bar');
      if (!bar) return;
      event.preventDefault();
      openBucket(Number(bar.dataset.bucket));
    });

    return {
      show(nextDeck, nextAnalysis) {
        if (!deck || deck.deck_id !== nextDeck.deck_id) {
          mana = null;      // rien d'un autre deck ne doit rester a l'ecran
          answer = null;
        }
        deck = nextDeck;
        analysis = nextAnalysis;
        data = nextAnalysis.diagnostic;
        load();
      },
    };
  };

  /** Ce que la page montre en attendant sa premiere reponse. */
  MM.deckAnalysis.waiting = `<div class="stack-6">${WAITING.mana}${WAITING.categories}</div>`;
})();
