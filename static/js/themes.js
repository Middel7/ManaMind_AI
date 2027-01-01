/* Collections a theme : l'editeur de criteres, partage par la liste des
   collections (creation) et la page d'une collection (modification). */
(() => {
  'use strict';

  const esc = MM.esc;

  const NUMERIC_OPS = [
    ['eq', 'égal à'], ['gte', 'au moins'], ['lte', 'au plus'],
    ['gt', 'plus de'], ['lt', 'moins de'],
  ];
  const COLOR_OPS = [['exact', 'exactement'], ['include', 'au moins'], ['within', 'au plus']];
  const COLORS = [['W', 'Blanc'], ['U', 'Bleu'], ['B', 'Noir'], ['R', 'Rouge'],
                  ['G', 'Vert'], ['C', 'Incolore']];
  const RARITIES = [['common', 'Commune'], ['uncommon', 'Peu commune'], ['rare', 'Rare'],
                    ['mythic', 'Mythique'], ['special', 'Spéciale'], ['bonus', 'Bonus']];
  const FRAMES = [['1993', 'Ancien (1993)'], ['1997', 'Ancien (1997)'],
                  ['2003', 'Moderne (2003)'], ['2015', 'Actuel (2015)'], ['future', 'Futuriste']];
  const BORDERS = [['black', 'Noire'], ['white', 'Blanche'], ['borderless', 'Sans bordure'],
                   ['gold', 'Dorée'], ['silver', 'Argentée'], ['yellow', 'Jaune']];

  // Chaque champ : son libelle, la forme de sa valeur, et une aide de saisie.
  const FIELDS = {
    type: { label: 'Type ou sous-type', kind: 'text', hint: 'Angel, Legendary, Equipment…' },
    name: { label: 'Nom de la carte', kind: 'text', hint: 'contient…' },
    text: { label: 'Texte de règles', kind: 'text', hint: 'contient…' },
    keyword: { label: 'Mot-clé', kind: 'text', hint: 'Flying, Lifelink…' },
    mana_value: { label: 'Coût en mana', kind: 'number' },
    colors: { label: 'Couleurs', kind: 'colors' },
    identity: { label: 'Identité de couleur', kind: 'colors' },
    power: { label: 'Force', kind: 'number' },
    toughness: { label: 'Endurance', kind: 'number' },
    rarity: { label: 'Rareté', kind: 'list', choices: RARITIES },
    set: { label: 'Extension', kind: 'sets', hint: 'codes séparés par des virgules : DMU, M10' },
    year: { label: 'Année de sortie', kind: 'number' },
    artist: { label: 'Artiste', kind: 'text', hint: 'contient…' },
    frame: { label: 'Cadre', kind: 'choice', choices: FRAMES },
    border: { label: 'Bordure', kind: 'choice', choices: BORDERS },
    full_art: { label: 'Illustration pleine carte', kind: 'flag' },
    promo: { label: 'Promo', kind: 'flag' },
    commander: { label: 'Autorisée en Commander', kind: 'flag' },
    function: { label: 'Fonction de la carte', kind: 'function', hint: 'draw engine, ramp…' },
    price: { label: 'Prix (€)', kind: 'number' },
  };

  const options = (pairs, current) => pairs.map(([value, label]) =>
    `<option value="${esc(value)}" ${String(current) === String(value) ? 'selected' : ''}>
       ${esc(label)}</option>`).join('');

  /** Une ligne de critere, a partir de sa valeur enregistree. */
  function rowHtml(criterion) {
    const field = FIELDS[criterion.field] ? criterion.field : 'type';
    const spec = FIELDS[field];
    const value = criterion.value;
    // Trois reglages se suivent sans intitule visible : leur nom dit de quel
    // critere ils parlent.
    const named = (what) => `aria-label="${esc(`${spec.label} : ${what}`)}"`;
    const picks = (pairs, kind = '') => {
      const picked = new Set(value || []);
      return `<span class="chips" role="group" aria-label="${esc(spec.label)}">${pairs.map(([code, label]) => `
                 <button type="button" class="chip ${kind}" data-pick="${code}"
                         aria-pressed="${picked.has(code)}">${esc(label)}</button>`).join('')}</span>`;
    };
    let input = '';
    if (spec.kind === 'text' || spec.kind === 'function') {
      input = `<input class="input" data-value value="${esc(value || '')}" ${named('valeur')}
                 placeholder="${esc(spec.hint || '')}"
                 ${spec.kind === 'function' ? 'list="mmThemeFunctions"' : ''}>`;
    } else if (spec.kind === 'number') {
      input = `<select class="select" data-op ${named('comparaison')}>${
                 options(NUMERIC_OPS, criterion.op || 'eq')}</select>
               <input class="input" data-value type="number" step="any" ${named('valeur')}
                      value="${esc(value ?? '')}">`;
    } else if (spec.kind === 'colors') {
      input = `<select class="select" data-op ${named('comparaison')}>${
                 options(COLOR_OPS, criterion.op || 'exact')}</select>
               ${picks(COLORS, 'chip--color')}`;
    } else if (spec.kind === 'list') {
      input = picks(spec.choices);
    } else if (spec.kind === 'sets') {
      input = `<input class="input" data-value value="${esc((value || []).join(', ').toUpperCase())}"
                 ${named('codes')} placeholder="${esc(spec.hint)}">`;
    } else if (spec.kind === 'choice') {
      input = `<select class="select" data-value ${named('valeur')}>${options(spec.choices, value)}</select>`;
    }
    return `
      <div class="row theme-crit" data-field="${field}">
        <select class="select theme-crit__not" data-not aria-label="Inclure ou exclure">
          ${options([['', 'Avec'], ['1', 'Sauf']], criterion.not ? '1' : '')}</select>
        <select class="select theme-crit__field" data-field-select aria-label="Critère">
          ${Object.entries(FIELDS).map(([key, f]) =>
            `<option value="${key}" ${key === field ? 'selected' : ''}>${esc(f.label)}</option>`).join('')}
        </select>
        <span class="theme-crit__value">${input}</span>
        <button type="button" class="btn btn--ghost btn--icon btn--sm" data-remove
                aria-label="Retirer le critère « ${esc(spec.label)} »">${MM.icons.close}</button>
      </div>`;
  }

  /** Relit une ligne de critere telle que l'utilisateur l'a reglee. */
  function readRow(node) {
    const field = node.dataset.field;
    const spec = FIELDS[field];
    const criterion = { field };
    if (MM.el('[data-not]', node).value) criterion.not = true;
    const op = MM.el('[data-op]', node);
    if (op) criterion.op = op.value;
    const input = MM.el('[data-value]', node);
    if (spec.kind === 'colors' || spec.kind === 'list') {
      criterion.value = MM.els('[data-pick][aria-pressed="true"]', node)
        .map((chip) => chip.dataset.pick);
    } else if (spec.kind === 'sets') {
      criterion.value = input.value.split(/[\s,;]+/).filter(Boolean);
    } else if (spec.kind === 'number') {
      criterion.value = input.value;
    } else if (input) {
      criterion.value = input.value.trim();
    }
    return criterion;
  }

  let functions = null;

  /**
   * Ouvre l'editeur. `initial` porte une collection a modifier, sinon une
   * nouvelle est creee. `onSaved(id)` suit l'enregistrement.
   */
  function editor({ initial = null, onSaved } = {}) {
    const start = initial || { name: '', language: 'en', include_alt: false,
                               by_illustration: false, criteria: [{ field: 'type', value: '' }] };
    const dialog = MM.modal({
      title: initial ? 'Modifier la collection' : 'Nouvelle collection à thème',
      wide: true,
      body: `
        <div class="stack theme-editor">
          <div class="grid-2">
            <label class="field"><span class="label">Nom</span>
              <input class="input" id="thName" value="${esc(start.name)}"
                     placeholder="Les anges, Tout ce qui coûte 4…"></label>
            <label class="field"><span class="label">Langue des éditions</span>
              <select class="select" id="thLang">${options(MM.languages, start.language)}</select></label>
          </div>
          <div class="field" role="group" aria-labelledby="thCriteriaLabel">
            <span class="label" id="thCriteriaLabel">Critères — une carte doit les remplir tous</span>
            <div class="stack-2" id="thCriteria">${start.criteria.map(rowHtml).join('')}</div>
            <div><button type="button" class="btn btn--sm" id="thAdd">
              ${MM.icons.plus} Ajouter un critère</button></div>
          </div>
          <label class="switch">
            <input type="checkbox" id="thAlt" ${start.include_alt ? 'checked' : ''}>
            <span class="switch__track"></span>
            <span class="small">Inclure les éditions numériques, Secret Lair, Marvel Universe,
              Tortues Ninja et Avatar Eternal</span>
          </label>
          <label class="switch">
            <input type="checkbox" id="thArt" ${start.by_illustration ? 'checked' : ''}>
            <span class="switch__track"></span>
            <span class="small">Compter par illustration : les éditions d’une carte qui
              reprennent la même image ne font qu’une case, possédée dès que l’une l’est</span>
          </label>
          <div class="panel"><div class="panel__body stack-2" id="thPreview">
            <p class="small muted">L’aperçu compte les cartes et les éditions trouvées.</p>
          </div></div>
          <datalist id="mmThemeFunctions"></datalist>
        </div>`,
      // Un refus se lit sur sa propre ligne : a cote des deux boutons, un
      // telephone ne lui laissait que le tiers de la largeur.
      footer: `
        <div class="cluster grow">
          <p class="small" id="thError" role="alert" hidden
             style="flex:1 1 100%;color:var(--danger)"></p>
          <button class="btn" type="button" id="thPreviewBtn" style="margin-left:auto">Aperçu</button>
          <button class="btn btn--primary" type="button" id="thSave">Enregistrer</button>
        </div>`,
    });
    const root = dialog.root;
    const list = MM.el('#thCriteria', root);

    // Les fonctions de cartes portent des noms anglais : la liste en propose
    // les plus courantes plutot que de les laisser deviner.
    (async () => {
      try {
        functions = functions || (await MM.api.get('/api/v2/themes/functions')).functions;
        MM.el('#mmThemeFunctions', root).innerHTML = functions
          .map((name) => `<option value="${esc(name)}">`).join('');
      } catch {}
    })();

    const definition = () => ({
      name: MM.el('#thName', root).value.trim(),
      language: MM.el('#thLang', root).value,
      include_alt: MM.el('#thAlt', root).checked,
      by_illustration: MM.el('#thArt', root).checked,
      criteria: MM.els('.theme-crit', list).map(readRow),
    });

    // Une ligne ajoutee ou redessinee prend le focus sur son choix de critere :
    // au clavier, on repartait du haut de la fenetre.
    const chooseField = (row) => MM.el('[data-field-select]', row).focus();

    MM.el('#thAdd', root).addEventListener('click', () => {
      list.insertAdjacentHTML('beforeend', rowHtml({ field: 'type', value: '' }));
      chooseField(list.lastElementChild);
    });

    list.addEventListener('change', (event) => {
      if (!event.target.matches('[data-field-select]')) return;
      const row = event.target.closest('.theme-crit');
      const at = [...list.children].indexOf(row);
      const not = MM.el('[data-not]', row).value === '1';
      row.outerHTML = rowHtml({ field: event.target.value, not });
      chooseField(list.children[at]);
    });

    list.addEventListener('click', (event) => {
      const pick = event.target.closest('[data-pick]');
      if (pick) {
        pick.setAttribute('aria-pressed', String(pick.getAttribute('aria-pressed') !== 'true'));
        return;
      }
      const remove = event.target.closest('[data-remove]');
      if (!remove) return;
      const row = remove.closest('.theme-crit');
      const next = row.nextElementSibling || row.previousElementSibling;
      row.remove();
      (next ? MM.el('[data-remove]', next) : MM.el('#thAdd', root)).focus();
    });

    const showError = (message) => {
      const line = MM.el('#thError', root);
      line.textContent = message;
      line.hidden = !message;
    };

    async function preview() {
      const host = MM.el('#thPreview', root);
      host.innerHTML = '<p class="small muted">Calcul…</p>';
      showError('');
      try {
        const { stats, sample } = await MM.api.post('/api/v2/themes/preview', definition());
        host.innerHTML = `
          <p class="small"><span class="strong">${MM.fmt.plural(stats.cards, 'carte')}</span>,
            ${MM.fmt.plural(stats.editions, unit(definition()))} · vous en possédez
            <span class="strong">${MM.fmt.int(stats.owned)}</span></p>
          ${sample.length ? `<div class="card-grid card-grid--sm">${sample.map((card) => `
            <article class="mtg-card" data-name="${esc(card.name)}">
              <div class="mtg-card__frame" title="Ouvrir la fiche de ${esc(card.name)}">${
                MM.img.frame({ card_name: card.name, image_normal: card.image_normal,
                               image_small: card.image_small, game_changer: card.game_changer },
                             { size: 'small' })}</div>
              <div class="mtg-card__foot"><div class="mtg-card__head">
                <button class="mtg-card__name" type="button"
                  ><span class="clamp-2">${esc(card.name)}</span></button></div></div>
            </article>`).join('')}</div>` : '<p class="small muted">Aucune carte ne répond à ces critères.</p>'}`;
        MM.announce(`${MM.fmt.plural(stats.cards, 'carte trouvée', 'cartes trouvées')}.`);
      } catch (error) {
        host.innerHTML = '<p class="small muted">L’aperçu n’a pas pu se calculer.</p>';
        showError(error.message);
      }
    }

    MM.el('#thPreviewBtn', root).addEventListener('click', preview);

    let saving = false;
    MM.el('#thSave', root).addEventListener('click', async () => {
      if (saving) return;
      saving = true;
      showError('');
      try {
        const body = definition();
        const result = initial
          ? await MM.api.put(`/api/v2/themes/${initial.id}`, body)
          : await MM.api.post('/api/v2/themes', body);
        dialog.close();
        MM.toast.ok(initial ? 'Collection modifiée.' : 'Collection créée.');
        if (onSaved) onSaved(initial ? initial.id : result.id);
      } catch (error) {
        showError(error.message);
        saving = false;
      }
    });
  }

  /** Ce que compte une collection : ses editions, ou ses illustrations quand
   *  les editions d'une meme image n'y font qu'une case. */
  const unit = (definition) => (definition && definition.by_illustration
    ? 'illustration' : 'édition');

  /** Ce que voit un compte qui n'a pas acces a l'essai. */
  const closed = () => MM.empty({ icon: 'collection', title: 'Bientôt disponible',
    text: 'Les collections à thème sont en essai.' });

  window.MMThemes = { editor, unit, closed };
})();
