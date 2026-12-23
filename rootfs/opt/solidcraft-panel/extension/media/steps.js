// The "Steps and review" view: list of steps, pictures to mark, the form.
(function () {
  'use strict';
  const vscode = acquireVsCodeApi();
  const app = document.getElementById('app');

  const TEXT = {
    en: {
      desktop: 'Open SolidCraft', capture: 'Capture view',
      asks: 'The AI asks for your review', pictures: 'Pictures', picturesHint: 'Click a picture to mark it: circles, arrows, labels.',
      noPictures: 'No pictures yet. Turn the model in SolidCraft to the spot, then capture the view.',
      mark: 'Mark', remove: 'Remove', marks: 'marks',
      steps: 'Steps', empty: 'Nothing yet. The steps the AI takes in SolidCraft, the slicer and the stress check appear here.',
      good: 'Good', bad: 'Not good', why: 'What is wrong with this step?',
      comment: 'Comment', commentHint: 'What should the AI change or keep?',
      accept: 'Accept', rework: 'Rework', send: 'Send to the AI', sendFeedback: 'Send feedback',
      waiting: (n) => `${n} feedback waiting. Tell the AI in the chat, e.g. "see my feedback".`,
      earlier: 'Reviewed earlier', project: 'Project', reviewWanted: 'review wanted',
      open: (n) => `${n} open`,
      more: 'The AI asks for a review here too.', show: 'Show it',
    },
    de: {
      desktop: 'SolidCraft öffnen', capture: 'Ansicht aufnehmen',
      asks: 'Die KI bittet um deine Bewertung', pictures: 'Bilder', picturesHint: 'Bild anklicken zum Markieren: Kreise, Pfeile, Marken.',
      noPictures: 'Noch keine Bilder. Das Modell in SolidCraft an die Stelle drehen, dann die Ansicht aufnehmen.',
      mark: 'Markieren', remove: 'Entfernen', marks: 'Marken',
      steps: 'Schritte', empty: 'Noch nichts. Hier erscheinen die Schritte, die die KI in SolidCraft, im Slicer und in der Festigkeitsprüfung ausführt.',
      good: 'Gut', bad: 'Nicht gut', why: 'Was stimmt an diesem Schritt nicht?',
      comment: 'Kommentar', commentHint: 'Was soll die KI ändern oder beibehalten?',
      accept: 'Annehmen', rework: 'Nachbessern', send: 'An die KI senden', sendFeedback: 'Rückmeldung senden',
      waiting: (n) => `${n} Rückmeldung wartet. Schreib es der KI im Chat, z. B. „sieh dir meine Rückmeldung an“.`,
      earlier: 'Früher bewertet', project: 'Projekt', reviewWanted: 'Bewertung erwartet',
      open: (n) => `${n} offen`,
      more: 'Die KI bittet hier außerdem um eine Bewertung.', show: 'Anzeigen',
    },
  };

  let state = { key: '', project: '', projects: [], steps: [], request: null, more: 0, images: [], waiting: 0, lang: 'en' };
  // The forms live here, one for each review and project, so neither a refresh
  // of the list nor a look at another project loses what was typed.
  const forms = new Map();
  const emptyForm = () => ({ ratings: {}, comment: '', verdict: 'rework', expanded: {} });
  let form = emptyForm();
  let shown = null;         // the key on the screen
  let t = TEXT.en;

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (key === 'class') node.className = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else if (value !== false && value != null) node.setAttribute(key, value === true ? '' : value);
    }
    for (const child of children.flat()) {
      if (child == null || child === false) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function pretty(text) {
    try { return JSON.stringify(JSON.parse(text), null, 1); } catch { return text; }
  }

  function clock(seconds) {
    return new Date(seconds * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  }

  // Tell the extension whether this form holds anything, so that it does not
  // move the user to another review in the middle of it.
  function changed() {
    vscode.postMessage({ type: 'used', key: shown, used: Boolean(form.comment.trim() || Object.keys(form.ratings).length) });
  }

  function projectNode() {
    if (state.projects.length < 2) return state.project ? el('div', { class: 'project' }, state.project) : null;
    return el('label', { class: 'project' }, t.project,
      el('select', { id: 'project', onchange: (event) => vscode.postMessage({ type: 'project', name: event.target.value }) },
        state.projects.map((entry) => el('option', { value: entry.name, selected: entry.name === state.project },
          entry.label + (entry.requests ? ` ● ${t.reviewWanted}` : entry.open ? ` (${t.open(entry.open)})` : '')))));
  }

  function stepNode(step) {
    const rating = form.ratings[step.id] || {};
    const rate = (value) => {
      form.ratings[step.id] = rating.rating === value ? {} : { rating: value, comment: rating.comment || '' };
      if (!form.ratings[step.id].rating) delete form.ratings[step.id];
      changed();
      render();
    };
    const facts = Object.entries(step.facts || {}).map(([key, value]) => `${key}: ${value}`).join(' · ');
    return el('div', { class: `step ${step.kind}${step.ok ? '' : ' failed'}${step.open ? '' : ' old'}` },
      el('div', { class: 'head' },
        el('span', { class: 'dot', title: step.ok ? 'ok' : 'error' }),
        el('span', { class: 'server' }, step.server),
        el('span', { class: 'title', title: step.title,
          onclick: () => { form.expanded[step.id] = !form.expanded[step.id]; render(); } }, step.title),
        el('span', { class: 'time' }, clock(step.time)),
        step.open && el('button', { class: `icon good${rating.rating === 'good' ? ' on' : ''}`, title: t.good, onclick: () => rate('good') }, '👍'),
        step.open && el('button', { class: `icon bad${rating.rating === 'bad' ? ' on' : ''}`, title: t.bad, onclick: () => rate('bad') }, '👎')),
      facts && el('div', { class: 'facts' }, facts),
      rating.rating === 'bad' && el('div', { class: 'why' },
        el('input', { type: 'text', placeholder: t.why, value: rating.comment || '',
          oninput: (event) => { form.ratings[step.id].comment = event.target.value; } })),
      form.expanded[step.id] && el('pre', {}, pretty(step.input)),
      form.expanded[step.id] && step.result && el('pre', {}, pretty(step.result)));
  }

  function render() {
    t = TEXT[(state.lang || 'en').slice(0, 2)] || TEXT.en;
    if (!forms.has(state.key)) forms.set(state.key, emptyForm());
    form = forms.get(state.key);
    shown = state.key;
    const { key, project } = state;
    const upTo = state.steps.length ? state.steps[state.steps.length - 1].time : 0;
    const focused = document.activeElement && document.activeElement.id;
    const open = state.steps.filter((step) => step.open).reverse();
    const old = state.steps.filter((step) => !step.open).reverse();

    // el() flattens lists and drops empty entries; replaceChildren would print them as text.
    app.replaceChildren(...el('div', {},
      el('div', { class: 'bar' },
        el('button', { onclick: () => vscode.postMessage({ type: 'desktop' }) }, t.desktop),
        el('button', { onclick: () => vscode.postMessage({ type: 'capture' }) }, t.capture)),
      projectNode(),
      state.waiting > 0 && el('div', { class: 'waiting' }, t.waiting(state.waiting)),
      state.request && el('div', { class: 'request' }, el('b', {}, t.asks), state.request.summary),

      state.more > 0 && !state.request && el('div', { class: 'waiting' }, t.more, ' ',
        el('button', { onclick: () => vscode.postMessage({ type: 'openRequest', project }) }, t.show)),

      el('h3', {}, t.pictures),
      state.images.length
        ? [el('div', { class: 'note' }, t.picturesHint),
          el('div', { class: 'images' }, state.images.map((image) =>
            el('div', { class: `image${image.marked ? ' marked' : ''}` },
              el('img', { src: image.uri, alt: image.title, title: t.mark,
                onclick: () => vscode.postMessage({ type: 'annotate', key, index: image.index }) }),
              el('div', { class: 'caption' },
                el('span', { title: image.title }, image.marks ? `${image.title} (${image.marks} ${t.marks})` : image.title),
                el('button', { class: 'icon', title: t.remove,
                  onclick: () => vscode.postMessage({ type: 'remove', key, index: image.index }) }, '✕')))))]
        : el('div', { class: 'note' }, t.noPictures),

      el('h3', {}, t.comment),
      el('textarea', { id: 'comment', placeholder: t.commentHint,
        oninput: (event) => { form.comment = event.target.value; changed(); } }, form.comment),
      state.request && el('div', { class: 'verdict' }, ['accept', 'rework'].map((value) =>
        el('label', {},
          el('input', { type: 'radio', name: 'verdict', checked: form.verdict === value,
            onchange: () => { form.verdict = value; } }), ' ', t[value]))),
      el('div', { class: 'bar' },
        el('button', { class: 'primary', onclick: () => vscode.postMessage({ type: 'send', key, project, upTo, ...form }) },
          state.request ? t.send : t.sendFeedback)),

      el('h3', {}, t.steps),
      open.length || old.length ? null : el('div', { class: 'empty' }, t.empty),
      open.map(stepNode),
      old.length ? el('h3', {}, t.earlier) : null,
      old.map(stepNode)).childNodes);

    if (focused) {
      const again = document.getElementById(focused);
      if (again) again.focus();
    }
  }

  window.addEventListener('message', (event) => {
    const message = event.data;
    if (message.type === 'state') {
      // Do not rebuild under the user's cursor while they type a reason.
      const active = document.activeElement;
      const typing = active && (active.tagName === 'TEXTAREA' || (active.tagName === 'INPUT' && active.type === 'text'));
      state = message;
      if (!typing || state.key !== shown) render();
    } else if (message.type === 'reset') {
      forms.delete(message.key);
      render();
    }
  });

  render();
  vscode.postMessage({ type: 'ready' });
}());
