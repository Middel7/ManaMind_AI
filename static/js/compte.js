/* compte.js — Ce que partagent les pages d'avant la connexion : l'adresse de
   retour, l'oeil des mots de passe, l'envoi d'un formulaire et ses refus.

   MM.api n'y sert pas : sur un 401, il renvoie a la page de connexion, ou l'on
   est deja. Depend de mm.js, charge avant lui. */
(() => {
  'use strict';

  const { el, els, icons } = MM;

  /* ══ Adresse de retour ═════════════════════════════════════════════════ */

  /** La page demandee avant la connexion, ou l'accueil.
   *
   *  Seul un chemin du site convient : « //ailleurs », « /\ailleurs » ou
   *  « javascript: » ouvriraient autre chose au nom de ManaMind. Le navigateur
   *  tranche, et c'est son adresse complete que l'on suit : reduite a son
   *  chemin, « /.//ailleurs » redeviendrait « //ailleurs ». */
  function destination() {
    const asked = new URLSearchParams(location.search).get('next') || '';
    try {
      const url = new URL(asked, location.origin);
      if (asked.startsWith('/') && url.origin === location.origin) return url.href;
    } catch { /* adresse illisible */ }
    return '/';
  }

  /** Entre dans l'application. Le navigateur a pu servir a un autre compte : son
   *  identite et ses recherches ne s'y montrent plus. */
  function enter(address) {
    sessionStorage.removeItem('_mm_user');
    MM.recall.keep([]);
    location.href = address;
  }

  /* ══ Echanges ══════════════════════════════════════════════════════════ */

  /** Reglages du serveur (inscriptions, e-mails, contact), ou null sans reponse. */
  async function options() {
    try {
      const response = await fetch('/auth/options');
      return response.ok ? await response.json() : null;
    } catch { return null; }
  }

  /** Envoie une demande ; l'erreur levee porte le code HTTP du refus. */
  async function send(url, body) {
    let response;
    try {
      response = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } catch {
      throw new Error('Connexion au serveur impossible. Vérifiez votre réseau, puis réessayez.');
    }
    const data = await response.json().catch(() => ({}));
    if (response.ok && data.ok) return data;
    throw Object.assign(new Error(data.error
      || `Le serveur n’a pas pu répondre (erreur ${response.status}). Réessayez dans un instant.`),
    { status: response.status });
  }

  /* ══ Mots de passe ═════════════════════════════════════════════════════ */

  function reveal(input, eye, shown) {
    input.type = shown ? 'text' : 'password';
    eye.setAttribute('aria-pressed', String(shown));
  }

  // On tape sans voir, et une faute de frappe ne se decouvre qu'au refus. Le
  // libelle ne change pas : c'est aria-pressed qui dit l'etat.
  els('.auth__secret > input').forEach((input) => {
    const eye = document.createElement('button');
    eye.type = 'button';
    eye.className = 'auth__eye';
    eye.title = `Afficher ${input.dataset.secret || 'le mot de passe'}`;
    eye.setAttribute('aria-label', eye.title);
    eye.innerHTML = icons.eye;
    reveal(input, eye, false);
    eye.addEventListener('click', (event) => {
      reveal(input, eye, input.type === 'password');
      // A la souris ou au doigt, le curseur revient en fin de saisie : on
      // continue de taper. Au clavier, le focus reste sur le bouton.
      if (!event.detail) return;
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
    });
    input.after(eye);
  });

  /* ══ Formulaires ═══════════════════════════════════════════════════════ */

  /** Ecrit un message sous son champ et l'y relie, ou l'efface. */
  function fieldError(input, message = '') {
    const note = el(`#${input.id}Error`);
    note.textContent = message;
    note.hidden = !message;
    if (message) input.setAttribute('aria-invalid', 'true');
    else input.removeAttribute('aria-invalid');
  }

  /** Conduit au champ refuse. Un lecteur d'ecran lit alors son message ; deja
   *  dans le champ, il ne dirait rien, et le message s'annonce a part. */
  function goTo(input) {
    if (document.activeElement === input) {
      MM.announce(el(`#${input.id}Error`).textContent, { urgent: true });
    }
    input.focus();
    input.select();
  }

  /**
   * Controle les champs, envoie, et dit ce qui a ete refuse.
   *
   * @param {HTMLFormElement} form  porte un bouton d'envoi et un p[role="alert"]
   * @param {object} options
   *   url, busy        adresse d'envoi, texte du bouton pendant l'attente
   *   checks           [[champ, (valeur) => message ou ''], …], dans l'ordre de la page
   *   payload()        ce qui est envoye
   *   blames(status)   le champ que vise un refus du serveur, s'il y en a un
   *   done(data)       la suite, une fois la demande acceptee
   */
  function bind(form, { url, busy, checks, payload, blames = () => null, done }) {
    const button = el('[type="submit"]', form);
    const alert = el('[role="alert"]', form);
    const label = button.textContent;
    let sending = false;

    // Un champ corrige ne garde pas son reproche.
    checks.forEach(([input]) => input.addEventListener('input', () => fieldError(input)));

    // aria-disabled et non disabled : desactive, le bouton perdrait le focus, et
    // l'on ne saurait plus d'ou reprendre apres un refus.
    function lock(on) {
      sending = on;
      button.setAttribute('aria-disabled', String(on));
      if (on) button.innerHTML = `<span class="spinner"></span> ${busy}`;
      else button.textContent = label;
    }

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (sending) return;
      alert.hidden = true;

      const wrong = checks.filter(([input, check]) => {
        const message = check(input.value);
        fieldError(input, message);
        return message;
      });
      if (wrong.length) { goTo(wrong[0][0]); return; }

      els('.auth__secret', form).forEach((box) => {
        reveal(el('input', box), el('.auth__eye', box), false);
      });
      lock(true);
      MM.announce(busy);
      try {
        done(await send(url, payload()));
      } catch (error) {
        lock(false);
        const input = blames(error.status);
        if (input) {
          fieldError(input, error.message);
          goTo(input);
        } else {
          alert.textContent = error.message;
          alert.hidden = false;
        }
      }
    });

    // « Precedent » peut rendre la page telle qu'on l'a quittee, en plein envoi.
    window.addEventListener('pageshow', (event) => { if (event.persisted) lock(false); });
  }

  /* Les controles communs. Le serveur refait les siens : ceux-ci evitent un
     aller-retour, et nomment le champ a reprendre. */
  const checks = {
    email(value) {
      const address = value.trim();
      if (!address) return 'Indiquez votre adresse e-mail.';
      return /^[^\s@]+@[^\s@]+$/.test(address) ? ''
        : 'Cette adresse n’est pas valable. Exemple : nom@exemple.fr';
    },
    newPassword(value) {
      if (!value) return 'Choisissez un mot de passe.';
      return value.length < 8 ? 'Mot de passe trop court : 8 caractères au minimum.' : '';
    },
    /** @param {HTMLInputElement} other le mot de passe a repeter */
    repeats: (other) => (value) => {
      if (!value) return 'Répétez votre mot de passe.';
      return value === other.value ? '' : 'Les deux mots de passe sont différents.';
    },
  };

  window.MMAccount = { destination, enter, options, bind, checks };
})();
