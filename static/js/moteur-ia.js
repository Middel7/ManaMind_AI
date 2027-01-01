/* moteur-ia.js — L'analyse par le modele entraine, sous l'analyse d'un deck.

   Reservee aux administrateurs : elle demande une minute de calcul et un moteur
   qui n'est charge que sur certaines machines. La page ne charge ce fichier que
   pour eux, et la route verifie elle-meme le role.

   Depend de mm.js, charge avant lui. */
(function () {
  'use strict';

  const { esc, el, fmt } = MM;

  // Le dernier resultat, garde le temps de la visite : aller voir une carte et
  // revenir ne doit pas couter une seconde minute de calcul.
  const RESULT_KEY = 'mm_engine_result';
  const POLL_MS = 8000;

  const saved = (deckId) => {
    try {
      const kept = JSON.parse(sessionStorage.getItem(RESULT_KEY));
      return kept && kept.deck_id === deckId ? kept.result : null;
    } catch { return null; }
  };

  /**
   * @param {HTMLElement} host
   * @returns {{show: (deck: object) => void}} se cale sur le deck affiche
   */
  MM.engineAnalysis = function (host) {
    let deck = null;
    let running = false;

    host.innerHTML = `
      <details class="fold">
        <summary><span>Analyse par le moteur d’intelligence artificielle</span>
          <span class="fold__meta">réservée aux administrateurs</span></summary>
        <div class="fold__body stack">
          <p class="small muted">Étudie la cohérence du deck, sa courbe et ses familles de cartes, puis
            propose des remplacements argumentés. Compter environ une minute.</p>
          <div class="cluster">
            <button class="btn btn--primary" type="button" data-engine-run disabled>
              Lancer l’analyse</button>
            <span class="badge" role="status" data-engine-state>Vérification du moteur…</span>
          </div>
          <div data-engine-result></div>
        </div>
      </details>`;

    const fold = el('details', host);
    const button = el('[data-engine-run]', host);
    const state = el('[data-engine-state]', host);
    const output = el('[data-engine-result]', host);

    async function check() {
      const say = (tone, text, ready = false) => {
        state.className = `badge badge--${tone}`;
        state.textContent = text;
        button.disabled = !ready || running;
      };
      try {
        const { ready, failed } = await MM.api.get('/api/engine/status');
        if (ready) say('ok', 'Moteur prêt', true);
        // Le chargement a echoue : attendre ne le fera pas aboutir.
        else if (failed) say('danger', 'Moteur indisponible');
        else {
          say('warn', 'Moteur en cours de chargement…');
          setTimeout(() => { if (fold.open) check(); }, POLL_MS);
        }
      } catch {
        say('danger', 'Moteur indisponible');
      }
    }
    fold.addEventListener('toggle', () => { if (fold.open) check(); });

    button.addEventListener('click', async () => {
      const asked = deck;
      running = true;
      button.disabled = true;
      output.innerHTML = '<div class="cluster"><span class="spinner"></span>'
        + '<p class="small" role="status">Analyse en cours : cela prend une minute.</p></div>';
      try {
        const detail = await MM.api.get(`/api/v2/decks/${encodeURIComponent(asked.deck_id)}`);
        // Le corps du deck, commandants exclus : ils sont envoyes a part, et un
        // deck peut en avoir deux.
        const decklist = detail.cards
          .filter((card) => !MM.isCommander(asked.commander, card.card_name))
          .flatMap((card) => Array(card.quantity).fill(card.card_name));
        const result = await MM.api.post('/api/deck/analyze',
          { commander: asked.commander, decklist });
        try {
          sessionStorage.setItem(RESULT_KEY, JSON.stringify({ deck_id: asked.deck_id, result }));
        } catch { /* sans stockage, le resultat vaut pour cet affichage */ }
        if (deck === asked) render(result);
      } catch (error) {
        if (deck === asked) output.innerHTML = MM.failure(error.message, 'engine');
      } finally {
        running = false;
        button.disabled = false;
      }
    });
    output.addEventListener('click', (event) => {
      if (event.target.closest('[data-act="engine"]')) button.click();
    });

    async function render(result) {
      const score = Math.round((result.deck_score || 0) * 100);
      const swaps = (result.replacements || []).slice(0, 20);
      const adds = (result.top_additions || []).slice(0, 24);
      const cuts = (result.top_cuts || []).slice(0, 24);
      const gaps = (result.gap || []).slice(0, 10);

      let info = {};
      try {
        info = await MM.resolveCards([...adds, ...cuts].map((card) => card.card_name)
          .concat(swaps.flatMap((swap) => [swap.cut_card, swap.add_card])),
        { deckId: deck.deck_id });
      } catch { /* les vignettes s'affichent sans image plutot que pas du tout */ }

      const card = (name) => Object.assign(info[name] || (info[name] = {}), { card_name: name });
      const grid = (list, move, points) => `
        <div class="card-grid">${list.map((entry) => {
          const item = card(entry.card_name);
          return MM.cardTile(item, {
            variant: 'analysis', move,
            deckQty: item.deck_quantity ?? (move === 'cut' ? 1 : 0),
            note: `${fmt.int(points(entry) * 100)} points`,
          });
        }).join('')}</div>`;
      const thumb = (name) => (card(name).image_small
        ? `<img class="engine-swap__thumb" src="${esc(info[name].image_small)}" alt="" loading="lazy">`
        : '<span class="engine-swap__thumb"></span>');
      const side = (name) => `
        <span class="engine-swap__side">${thumb(name)}
          <button class="truncate small" type="button" data-card-detail="${esc(name)}">${
            esc(name)}</button>${MM.gameChanger(card(name))}</span>`;
      const block = (title, count, body) => (count ? `
        <section class="stack-2"><h3 class="h4">${title} <span class="badge">${fmt.int(count)}</span></h3>
          ${body}</section>` : '');

      output.innerHTML = `
        <div class="stack-6">
          <div class="grid-2" style="align-items:start">
            <section class="stack-2">
              <h3 class="h4">Score global</h3>
              <div class="engine-gauge">
                <div class="engine-gauge__ring" style="--value:${score}">
                  <span class="engine-gauge__value">${score}</span></div>
                <div class="stack-2">
                  <p class="small">Cohérence <strong>${fmt.pct((result.coherence || 0) * 100, 0)}</strong></p>
                  <p class="small">Écart aux decks habituellement joués
                    <strong>${fmt.pct((result.distance_meta || 0) * 100, 0)}</strong></p>
                  <p class="xs dim">Un grand écart n’est pas un défaut : il signale un deck original.</p>
                </div>
              </div>
            </section>
            ${gaps.length ? `
              <section class="stack-2">
                <h3 class="h4">Écarts par famille</h3>
                <div>${gaps.map((gap) => {
                  // Le serveur donne deja ces parts en pourcentage.
                  const max = Math.max(gap.deck_share, gap.meta_share, 1);
                  return `
                    <div class="gap-row">
                      <span class="gap-row__label truncate" title="${esc(gap.cluster_name)}">
                        ${esc(gap.cluster_name)}</span>
                      <span class="gap-row__track">
                        <span class="gap-row__deck" style="width:${(gap.deck_share / max) * 100}%"></span>
                        <span class="gap-row__tick" style="left:${(gap.meta_share / max) * 100}%"></span>
                      </span>
                      <span class="gap-row__delta">${gap.delta > 0 ? '+' : ''}${fmt.dec(gap.delta, 1)} pt</span>
                    </div>`;
                }).join('')}</div>
                <p class="xs dim">Barre dorée : votre deck. Trait clair : les decks du même commandant. Un
                  écart négatif signale une famille moins présente chez vous.</p>
              </section>` : ''}
          </div>
          ${block('Remplacements suggérés', swaps.length, `
            <div class="panel">${swaps.map((swap) => `
              <div class="engine-swap">
                ${side(swap.cut_card)}
                <span class="engine-swap__arrow accent"><span aria-hidden="true">→</span
                  ><span class="sr-only">remplacée par</span></span>
                ${side(swap.add_card)}
                <span class="xs dim num" title="Gain estimé par le moteur">+${
                  fmt.int(swap.gain_delta || 0)}</span>
              </div>`).join('')}</div>`)}
          ${block('Ajouts recommandés', adds.length, grid(adds, 'add', (entry) => entry.addition_score || 0))}
          ${block('Retraits proposés', cuts.length, grid(cuts, 'cut', (entry) => entry.cut_score || 0))}
        </div>`;
    }

    return {
      show(next) {
        const same = deck && deck.deck_id === next.deck_id;
        deck = next;
        host.hidden = MM.commanderMissing(next);
        if (same) return;
        output.innerHTML = '';
        const kept = saved(next.deck_id);
        if (kept) render(kept);
      },
    };
  };
})();
