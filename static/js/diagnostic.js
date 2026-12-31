/* diagnostic.js — Le diagnostic d'un deck, premiere vue de l'ecran « Ameliorer ».

   Du plus utile au plus detaille :
   - les constats : ce qui distingue ce deck de ceux du meme commandant ;
   - un volet par sujet, ferme, dont le resume se lit sans l'ouvrir ;
   - l'analyse complete, toutes categories, chargee quand on la demande.

   La moyenne des autres decks situe, elle ne prescrit pas : aucun texte n'en
   fait une cible, et un ecart ne prend pas la couleur d'une erreur.

   Depend de mm.js, charge avant lui. */
(function () {
  'use strict';

  const { esc, el, els, fmt } = MM;

  const colorName = (key) => {
    const name = fmt.color(key);
    return name.charAt(0).toUpperCase() + name.slice(1);
  };

  /* Les volets d'un role, dans l'ordre de lecture d'une partie : trouver ses
     cartes, les payer, repondre, tenir. Les cles sont celles du serveur
     (src/manamind/roles_deck.py). */
  const ROLE_FOLDS = [
    { key: 'pioche', title: 'Pioche', roles: ['pioche'] },
    { key: 'acceleration', title: 'Accélération', roles: ['acceleration'] },
    { key: 'interaction', title: 'Interaction',
      roles: ['interaction', 'cible', 'masse', 'contresort'] },
    { key: 'protection', title: 'Protection', roles: ['protection'] },
    { key: 'autres', title: 'Autres rôles', roles: ['tuteur', 'recursion'] },
  ];

  const TAGS = {
    watch: { label: 'À surveiller', icon: 'eye' },
    note: { label: 'À noter', icon: 'info' },
  };

  /** « 10,4 en moyenne ailleurs ». Une liste en cours, ou bien plus longue qu'un
   *  deck, se compare a proportion : la moyenne n'est alors plus celle des autres
   *  decks, et le dit. */
  const elsewhere = (other, { digits = 1, scaled = false } = {}) =>
    `${fmt.dec(other, digits)} ${scaled ? 'ailleurs à taille égale' : 'en moyenne ailleurs'}`;

  /** « 4 · 10,4 en moyenne ailleurs » : le resume d'un volet ferme. */
  const versus = (deck, other, options) => (other == null ? deck
    : `${deck} · ${elsewhere(other, options)}`);

  /* ══ La fenetre des cartes ═════════════════════════════════════════════ */

  const EMPTY_DECK = '<p class="muted small">Aucune carte de votre deck ici.</p>';
  const EMPTY_MISSING = '<p class="muted small">Votre deck contient déjà toutes celles que '
    + 'jouent les autres.</p>';

  const narrow = window.matchMedia('(max-width: 1080px)');

  /**
   * Les cartes d'un sujet : celles du deck, et celles que jouent les autres.
   *
   * @param {object} diagnosis  l'ecran qui l'ouvre (voir MM.diagnostic)
   * @param {string} title
   * @param {() => Promise<{cards: object[], missing: object[]|null}>} find
   *   `missing` a null quand le sujet ne compare rien : une seule liste.
   */
  async function openCards(diagnosis, title, find) {
    // La fenetre peut se fermer avant la fin du chargement des cartes.
    let closed = false;
    const dialog = MM.modal({
      title,
      wide: 'xl',
      body: `<div class="card-grid" aria-busy="true">${MM.cardSkeletons(6)}</div>`,
      onClose() {
        closed = true;
        narrow.removeEventListener('change', render);
        // Les constats se relisent a la fermeture seulement : pendant les
        // reglages, les cartes restent a leur place.
        diagnosis.settle();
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
        // Une carte de la colonne du deck y est au moins une fois, meme si le
        // detail des cartes n'a pas pu etre lu.
        deckQty: absent ? known.deck_quantity || 0 : Math.max(1, known.deck_quantity || 0),
        note: card.rate == null ? '' : fmt.rate(card.rate),
        buylist: absent ? diagnosis.pinned(card.card_name) : null,
      });
    };
    const grid = (list, absent, empty) => (list.length
      ? `<div class="card-grid">${list.map((card) => tile(card, absent)).join('')}</div>` : empty);

    const headDeck = () => `
      <h3 class="h4">Dans votre deck <span class="badge">${fmt.int(cards.length)}</span></h3>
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
            : `<div class="deep-modal__missing" style="grid-row:2">${EMPTY_MISSING}</div>`}
        </div>`;
    }

    function stacked() {
      return `
        <div class="stack-6">
          <section class="stack-2">${headDeck()}${grid(cards, false, EMPTY_DECK)}</section>
          <section class="stack-2">${headMissing}${grid(missing, true, EMPTY_MISSING)}</section>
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
        { deckId: diagnosis.deck.deck_id });
    } catch { /* les vignettes s'affichent sans image plutot que pas du tout */ }
    if (closed) return;
    render();
    narrow.addEventListener('change', render);
  }

  /* ══ Les constats ══════════════════════════════════════════════════════ */

  /** Ou mene un constat : aux cartes concernees, ou a la courbe. */
  const GO = {
    role: 'Voir les cartes',
    average_cost: 'Voir la courbe',
    lands: 'Voir les terrains',
    colors: 'Voir les sources',
  };

  const goButton = (item, index) => (GO[item.kind] ? `
    <button class="btn btn--sm" type="button" data-finding="${index}"
      aria-label="${esc(GO[item.kind])} : ${esc(item.title)}">${esc(GO[item.kind])}</button>` : '');

  function finding(item, index, scaled) {
    const tag = item.marked ? 'watch' : 'note';
    // Terrains et sources se jugent sur tous les decks Commander qui en
    // demandent autant, pas sur ceux de ce seul commandant.
    const others = ['lands', 'colors'].includes(item.kind) ? 'Le plus souvent'
      : `Autres decks${scaled && item.kind === 'role' ? ', à taille égale' : ''}`;
    const figures = [
      ['Votre deck', item.value],
      [others, item.reference],
      ['Écart', item.gap],
    ].filter(([, value]) => value);
    return `
      <li class="finding finding--${tag}">
        <div class="finding__head">
          <h3 class="h4">${esc(item.title)}</h3>
          <span class="finding__tag">${MM.icons[TAGS[tag].icon]}${esc(TAGS[tag].label)}</span>
        </div>
        ${figures.length ? `<dl class="finding__figures">${figures.map(([term, value]) => `
          <div><dt>${esc(term)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>` : ''}
        <p class="small muted">${esc(item.text)}</p>
        ${goButton(item, index)}
      </li>`;
  }

  /** Ce que le deck fait comme les autres. Plus discret qu'un constat : c'est
   *  bon a savoir, il n'y a rien a y faire. */
  const strength = (item, index) => `
    <li class="strength">
      ${MM.icons.check}
      <div class="grow">
        <p><b>${esc(item.title)}</b> <span class="muted">${esc(item.value)}</span></p>
        <p class="small muted">${esc(item.text)}</p>
      </div>
      ${goButton(item, index)}
    </li>`;

  /* ══ Les volets ════════════════════════════════════════════════════════ */

  /** Une ligne de comparaison qui ouvre ses cartes. Sans deck comparable,
   *  `other` est null et la barre du deck reste seule. */
  function compareRow({ attr, label, deck, other, max, scaled }) {
    const spoken = `${label} : ${fmt.plural(deck, 'carte')} dans votre deck${other == null ? ''
      : `, ${elsewhere(other, { scaled })}`}. Voir les cartes`;
    return `
      <button class="gap-row deep-row" type="button" ${attr} aria-label="${esc(spoken)}">
        <span class="gap-row__label truncate" title="${esc(label)}">${esc(label)}</span>
        <span class="gap-row__track">
          <span class="gap-row__deck" style="width:${(deck / max) * 100}%"></span>
          ${other == null ? '' : `<span class="gap-row__tick" style="left:${(other / max) * 100}%"></span>`}
        </span>
        <span class="gap-row__delta"><b>${fmt.int(deck)}</b>${other == null ? ''
          : ` <span class="dim">/ ${fmt.dec(other, 1)}</span>`}</span>
      </button>`;
  }

  const LEGEND = `
    <div class="legend">
      <span class="legend__item"><i class="deep-key deep-key--deck" aria-hidden="true"></i>
        <span><b>Barre dorée</b> votre deck</span></span>
      <span class="legend__item"><i class="deep-key deep-key--other" aria-hidden="true"></i>
        <span><b>Trait clair</b> moyenne des decks du même commandant</span></span>
    </div>`;

  /** Une couleur : ce que le deck en demande, ou ce qu'il en produit. */
  function colorRow({ color, value, shown, tick = null }) {
    return `
      <div class="gap-row">
        <span class="gap-row__label deep-color"><span class="pip pip--${esc(color)}"></span>${
          esc(colorName(color))}</span>
        <span class="gap-row__track">
          <span class="gap-row__deck" style="width:${value}%"></span>
          ${tick == null ? '' : `<span class="gap-row__tick" style="left:${tick}%"></span>`}
        </span>
        <span class="gap-row__delta">${shown}</span>
      </div>`;
  }

  /**
   * Prepare le diagnostic d'un deck dans `host`.
   *
   * @param {HTMLElement} host
   * @param {object} options
   *   pinned   {(name) => boolean|null} la carte est-elle dans les achats
   *   onChange {() => void} le deck a change depuis une fenetre de cartes
   * @returns {{show: (deck: object, analysis: object) => void}} le rend, ou le
   *   relit sur place ; `analysis` : reponse de /api/v2/decks/{id}/recommendations
   */
  MM.diagnostic = function (host, { pinned = () => null, onChange = () => {} } = {}) {
    let deck = null;
    let analysis = null;
    let data = null;         // le diagnostic que porte l'analyse
    let cards = null;        // les cartes du deck, une fois lues
    let reference = null;    // la courbe moyenne de ce commandant
    let reading = null;      // promesse de ces deux lectures
    let categories = null;   // promesse : lues au premier besoin
    let changed = false;

    const url = () => `/api/v2/decks/${encodeURIComponent(deck.deck_id)}`;
    const loadCategories = () => {
      if (!categories) {
        // Sans l'interaction : elle a son volet, compte sur des listes de cartes
        // controlees. La redonner avec les nombres plus larges des categories
        // faisait dire deux choses a la meme page.
        categories = MM.api.get(`${url()}/categories`).then((answer) => ({
          ...answer, categories: (answer.categories || []).filter((row) => !row.always),
        }));
        // Un echec ne se retient pas : la demande suivante recommence.
        categories.catch(() => { categories = null; });
      }
      return categories;
    };

    const diagnosis = {
      get deck() { return deck; },
      pinned,
      settle() {
        if (!changed) return;
        changed = false;
        onChange();
      },
    };
    document.addEventListener('mm:card-change', (event) => {
      if (event.detail.scope === 'deck') changed = true;
    });

    const role = (key) => data.roles.find((entry) => entry.key === key);
    const rates = () => new Map(analysis.cuts.map((card) =>
      [MM.cardKey(card.card_name), card.inclusion_rate]));

    /* ── Contenu des volets ─────────────────────────────────────────────── */

    const waiting = '<div class="center"><span class="spinner"></span></div>';

    function curveBody() {
      if (!cards) return waiting;
      const options = { commander: deck.commander, reference };
      return `
        <div class="stack">
          <p class="small muted">Part de chaque coût dans vos sorts, hors terrains et commandant.
            Choisissez une barre pour voir les cartes de ce coût.</p>
          <div class="deep-curve">${MM.mana.curve(cards, 150, options)}</div>
        </div>`;
    }

    /** Chaque barre ouvre les cartes de son cout : un bouton pour le clavier et
     *  les lecteurs d'ecran, sans changer le dessin de mm.js. */
    function wireCurve() {
      els('.deep-curve .curve__bar', host).forEach((bar) => {
        bar.setAttribute('role', 'button');
        bar.tabIndex = 0;
        bar.setAttribute('aria-label', `${bar.title}. Voir les cartes`);
      });
    }

    function colorsBody() {
      return `
        <div class="stack-2">
          <p class="small muted">Symboles de mana colorés demandés par les coûts de vos cartes.
            Un symbole hybride compte pour chacune de ses couleurs.</p>
          <div>${data.colors.filter((entry) => entry.symbols).map((entry) => colorRow({
            color: entry.color, value: entry.share,
            shown: `<b>${fmt.int(entry.share)} %</b> <span class="dim">(${fmt.int(entry.symbols)})</span>`,
          })).join('')}</div>
        </div>`;
    }

    function sourcesBody() {
      const max = Math.max(1, ...data.colors.flatMap((entry) => [entry.sources, entry.typical || 0]));
      const compared = data.colors.some((entry) => entry.typical != null);
      const short = data.colors.filter((entry) => entry.notable && entry.low != null);
      const any = cards ? MM.mana.sources(cards, deck.commander).any : 0;
      return `
        <div class="stack-2">
          <p class="small muted">Cartes qui peuvent donner chaque couleur, terrains compris. Une carte
            qui en donne plusieurs compte pour chacune.</p>
          <div>${data.colors.map((entry) => colorRow({
            color: entry.color, value: (entry.sources / max) * 100,
            tick: entry.typical == null ? null : (entry.typical / max) * 100,
            shown: `<b>${fmt.int(entry.sources)}</b>${entry.typical == null ? ''
              : ` <span class="dim">/ ${fmt.int(entry.typical)}</span>`}`,
          })).join('')}</div>
          ${short.map((entry) => `<p class="small">${esc(colorName(entry.color))} :
            ${fmt.plural(entry.sources, 'source')}, quand les decks aussi demandeurs en comptent
            rarement moins de ${fmt.int(entry.low)}.</p>`).join('')}
          ${any ? `<p class="xs dim">Dont ${fmt.plural(any, 'carte qui donne', 'cartes qui donnent')}
            n’importe quelle couleur.</p>` : ''}
          ${compared ? `<p class="xs dim">Trait clair : le nombre habituel des decks qui demandent
            autant de cette couleur.</p>` : ''}
          <div><button class="btn btn--sm" type="button" data-open="sources">Voir les cartes qui
            produisent du mana</button></div>
        </div>`;
    }

    function landsBody() {
      const back = cards ? MM.mana.lands(cards).back : 0;
      return `
        <div class="stack-2">
          ${data.lands.text ? `<p class="small muted">${esc(data.lands.text)}</p>` : ''}
          ${back ? `<p class="xs dim">S’y ajoutent ${fmt.plural(back, 'carte dont', 'cartes dont')}
            seule la face arrière est un terrain.</p>` : ''}
          <div><button class="btn btn--sm" type="button" data-open="lands">Voir les terrains</button></div>
        </div>`;
    }

    function rolesBody(keys) {
      const shown = keys.map(role).filter(Boolean);
      const max = Math.max(1, ...shown.flatMap((entry) => [entry.deck, entry.reference || 0]));
      return `
        <div class="stack-2 deep-panel">
          <p class="small muted">Choisissez une ligne pour voir ses cartes, dans votre deck et
            ailleurs.${shown.length > 1 ? ` Une carte peut tenir plusieurs rôles : les lignes ne
            s’additionnent pas.` : ''}${data.scaled ? ` La moyenne des autres decks est ramenée à la
            taille du vôtre.` : ''}</p>
          <div>${shown.map((entry) => compareRow({
            attr: `data-role="${esc(entry.key)}"`, label: entry.label,
            deck: entry.deck, other: entry.reference, max, scaled: data.scaled,
          })).join('')}</div>
        </div>`;
    }

    /** Toutes les categories jouees par les decks du meme commandant. */
    function categoriesBody(answer) {
      const rows = answer.categories;
      if (!rows.length) {
        return MM.empty({
          icon: 'box', title: 'Aucun deck similaire connu',
          text: 'Aucun deck public de ce commandant n’est encore en base : il n’y a rien à quoi '
            + 'comparer ce deck.' });
      }
      // Une seule echelle pour toutes les lignes : une barre se compare aussi a
      // celles des autres categories, pas seulement a sa voisine.
      const max = Math.max(1, ...rows.flatMap((row) => [row.deck, row.similar]));
      return `
        <div class="stack deep-panel">
          <p class="small muted">Les ${fmt.int(rows.length)} catégories les plus jouées par
            ${answer.decks > 1 ? `les ${fmt.int(answer.decks)} decks` : 'le deck'} du même commandant.
            Choisissez une ligne pour voir ses cartes, dans votre deck et ailleurs.${data.scaled ? `
            Les moyennes sont ici celles de decks entiers.` : ''}</p>
          <div>${rows.map((row, index) => compareRow({
            attr: `data-category="${index}"`, label: row.category,
            deck: row.deck, other: row.similar, max })).join('')}</div>
          <p class="xs dim">Ces catégories sont plus larges que les rôles des volets précédents : leurs
            nombres peuvent différer. Une carte compte dans chaque catégorie qu’elle touche, et les
            totaux dépassent donc le nombre de cartes du deck. Le commandant et les terrains de base ne
            sont pas comptés.</p>
        </div>`;
    }

    const fold = (key, title, meta, body, notable = false) => `
      <details class="fold" data-fold="${key}">
        <summary data-summary="${key}"><span>${esc(title)}</span>${notable
          ? `<span class="finding__tag">${MM.icons.eye}${esc(TAGS.watch.label)}</span>` : ''}
          <span class="fold__meta">${esc(meta)}</span></summary>
        <div class="fold__body" data-body="${key}">${body}</div>
      </details>`;

    function foldsHtml() {
      const { average_cost: cost, lands, colors } = data;
      const shares = colors.filter((entry) => entry.share > 0)
        .slice().sort((a, b) => b.share - a.share)
        .map((entry) => `${colorName(entry.color)} ${fmt.int(entry.share)} %`).join(' · ');
      // Un volet porte le meme repere que le constat qui y renvoie.
      const watched = new Set(data.findings.filter((item) => item.marked)
        .map((item) => item.role || item.kind));
      const range = lands.low == null ? '' : ` · le plus souvent ${fmt.int(lands.low)} à ${fmt.int(lands.high)}`;
      return [
        cost.deck == null ? '' : fold('curve', 'Courbe de mana',
          `coût moyen ${versus(fmt.dec(cost.deck), cost.reference, { digits: 2 })}`, curveBody(),
          watched.has('average_cost')),
        colors.length ? fold('colors', 'Répartition des couleurs', shares, colorsBody()) : '',
        colors.length ? fold('sources', 'Sources de mana',
          colors.map((entry) => `${colorName(entry.color)} ${fmt.int(entry.sources)}`).join(' · '),
          sourcesBody(), watched.has('colors')) : '',
        fold('lands', 'Terrains', `${fmt.int(lands.deck)}${range}`, landsBody(), watched.has('lands')),
        ...ROLE_FOLDS.map(({ key, title, roles }) => {
          const shown = roles.map(role).filter(Boolean);
          if (!shown.length) return '';
          const meta = roles.length === 1 || roles[0] === key
            ? versus(fmt.int(shown[0].deck), shown[0].reference, { scaled: data.scaled })
            : shown.map((entry) => `${entry.label} ${fmt.int(entry.deck)}`).join(' · ');
          return fold(key, title, meta, rolesBody(roles), roles.some((one) => watched.has(one)));
        }),
        fold('all', 'Analyse complète', 'toutes les catégories de cartes', waiting),
      ].join('');
    }

    /* ── Rendu ──────────────────────────────────────────────────────────── */

    const notes = () => [...data.findings, ...data.strengths];
    const compared = () => data.roles.some((entry) => entry.reference != null);

    function render() {
      const open = new Set(els('details[data-fold][open]', host).map((node) => node.dataset.fold));
      const { size } = data;
      host.innerHTML = `
        <div class="stack-6">
          <section class="panel">
            <div class="panel__head">
              <div class="stack-2">
                <h2 class="h3">Diagnostic du deck</h2>
                <p class="small muted">Ce qui le distingue des decks du même commandant. Un écart n’est
                  pas un défaut : il dit ce que ce deck fait autrement.</p>
              </div>
            </div>
            <div class="panel__body stack">
              ${size.text ? `<p class="note">${esc(size.text)}</p>` : ''}
              ${data.note ? `<p class="small">${esc(data.note)}</p>` : ''}
              ${data.findings.length ? `
                <ul class="findings">${data.findings.map((item, index) =>
                  finding(item, index, data.scaled)).join('')}</ul>` : ''}
              ${data.strengths.length ? `
                <div class="stack-2">
                  <h3 class="h4">Points d’appui</h3>
                  <ul class="strengths">${data.strengths.map((item, index) =>
                    strength(item, data.findings.length + index)).join('')}</ul>
                </div>` : ''}
            </div>
          </section>
          <section class="stack-2">
            <h2 class="h3">Dans le détail</h2>
            ${compared() ? LEGEND : ''}
            <div class="folds">${foldsHtml()}</div>
          </section>
        </div>`;
      wireCurve();
      els('details[data-fold]', host).forEach((node) => {
        node.addEventListener('toggle', () => {
          if (node.open && node.dataset.fold === 'all') fillCategories();
        });
        if (open.has(node.dataset.fold)) node.open = true;
      });
    }

    async function fillCategories() {
      const body = el('[data-body="all"]', host);
      try {
        const answer = await loadCategories();
        if (body.isConnected) body.innerHTML = categoriesBody(answer);
      } catch (error) {
        if (body.isConnected) body.innerHTML = MM.failure(error.message, 'categories');
      }
    }

    /** Ouvre un volet et y amene la lecture. */
    function reveal(key) {
      const node = el(`details[data-fold="${key}"]`, host);
      if (!node) return;
      node.open = true;
      el('summary', node).focus({ preventScroll: true });
      node.scrollIntoView({ block: 'start' });
    }

    const openRole = (key) => {
      const entry = role(key);
      if (entry) openCards(diagnosis, entry.label, async () => entry);
    };

    const openBucket = (bucket) => openCards(diagnosis,
      bucket === 7 ? 'Cartes à 7 mana et plus' : `Cartes à ${bucket} mana`,
      async () => {
        const { curve } = await loadCategories();
        return (curve && curve[bucket]) || { cards: [], missing: [] };
      });

    /** Les cartes du deck qui passent `test`, de la moins a la plus jouee. */
    const fromDeck = (test) => {
      const known = rates();
      return (cards || []).filter(test)
        .map((card) => ({ card_name: card.card_name, rate: known.get(MM.cardKey(card.card_name)) }))
        .sort((a, b) => (a.rate ?? 101) - (b.rate ?? 101));
    };
    const isLand = (card) => /\bLand\b/i.test((card.type_line || '').split('//')[0]);
    const OPEN = {
      lands: () => openCards(diagnosis, 'Terrains', async () => {
        await reading;
        return {
          cards: fromDeck(isLand),
          // Sans decks a comparer, une liste vide dirait que rien ne manque.
          missing: !analysis.reference.commander ? null
            : analysis.additions.filter((card) => card.land)
              .sort((a, b) => b.inclusion_rate - a.inclusion_rate).slice(0, 30)
              .map((card) => ({ card_name: card.card_name, rate: card.inclusion_rate })),
        };
      }),
      sources: () => openCards(diagnosis, 'Cartes qui produisent du mana', async () => {
        await reading;
        return {
          cards: fromDeck((card) => isLand(card)
            || Object.values(MM.mana.sources([card])).some(Boolean)),
          missing: null,
        };
      }),
    };

    host.addEventListener('click', async (event) => {
      const hit = (selector) => event.target.closest(selector);
      const found = hit('[data-finding]');
      if (found) {
        const item = notes()[Number(found.dataset.finding)];
        if (item.kind === 'role') openRole(item.role);
        else if (item.kind === 'average_cost') reveal('curve');
        else OPEN[item.kind === 'lands' ? 'lands' : 'sources']();
        return;
      }
      const roleRow = hit('[data-role]');
      if (roleRow) { openRole(roleRow.dataset.role); return; }
      const row = hit('[data-category]');
      if (row) {
        const { categories: rows } = await loadCategories();
        const chosen = rows[Number(row.dataset.category)];
        openCards(diagnosis, chosen.category, async () => chosen);
        return;
      }
      const open = hit('[data-open]');
      if (open) { OPEN[open.dataset.open](); return; }
      const bar = hit('.deep-curve .curve__bar');
      if (bar) { openBucket(Number(bar.dataset.bucket)); return; }
      if (hit('[data-act="categories"]')) fillCategories();
    });
    host.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      const bar = event.target.closest('.deep-curve .curve__bar');
      if (!bar) return;
      event.preventDefault();
      openBucket(Number(bar.dataset.bucket));
    });

    /** Les cartes du deck et la courbe de ce commandant : seuls les volets de
     *  mana les attendent, les constats sont deja a l'ecran. */
    function readDeck() {
      const asked = deck.deck_id;
      return Promise.all([
        MM.api.get(url()),
        // Une paire d'associes peut n'avoir de reference que par l'un des deux.
        MM.commanderMissing(deck) ? null
          : MM.mana.reference(analysis.reference.commander || deck.commander),
      ]).then(([detail, found]) => {
        // Un autre deck a ete choisi entre-temps.
        if (deck.deck_id !== asked) return;
        cards = detail.cards || [];
        reference = found;
        const fill = (key, body) => {
          const node = el(`[data-body="${key}"]`, host);
          if (node) node.innerHTML = body;
        };
        fill('curve', curveBody());
        fill('sources', sourcesBody());
        fill('lands', landsBody());
        wireCurve();
      }).catch((error) => {
        const node = el('[data-body="curve"]', host);
        if (node) node.innerHTML = `<p class="small muted">${esc(error.message)}</p>`;
      });
    }

    return {
      show(nextDeck, nextAnalysis) {
        if (deck && deck.deck_id !== nextDeck.deck_id) {
          host.innerHTML = '';   // les volets ouverts sont ceux d'un autre deck
          cards = null;
          reference = null;
        }
        deck = nextDeck;
        analysis = nextAnalysis;
        data = nextAnalysis.diagnostic;
        categories = null;
        changed = false;
        MM.keepFocus(render);
        reading = readDeck();
      },
    };
  };
})();
