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
      design: 'Design', changed: 'changed', changedToo: 'Also changed:', bring: 'Show', bringHint: 'Bring this design to the front of the SolidCraft window, as it is on disk',
      earlier: 'Reviewed earlier', project: 'Project', reviewWanted: 'review wanted',
      open: (n) => `${n} open`,
      more: 'The AI asks for a review here too.', show: 'Show it',
      follow: 'Follow the work', followHint: 'Go to the project the AI is working on, here and in the SolidCraft window',
      motions: 'Motions', motionsHint: 'Play a motion, stop at a frame and mark it.', play: 'Play', frames: 'frames',
      whyMotion: 'What is wrong with this motion?', clear: 'no collision', collisions: (n) => `${n} collision${n === 1 ? '' : 's'}`,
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
      design: 'Design', changed: 'geändert', changedToo: 'Auch geändert:', bring: 'Zeigen', bringHint: 'Dieses Design im SolidCraft-Fenster nach vorn holen, so wie es auf der Platte liegt',
      earlier: 'Früher bewertet', project: 'Projekt', reviewWanted: 'Bewertung erwartet',
      open: (n) => `${n} offen`,
      more: 'Die KI bittet hier außerdem um eine Bewertung.', show: 'Anzeigen',
      follow: 'Der Arbeit folgen', followHint: 'Zum Projekt wechseln, an dem die KI arbeitet, hier und im SolidCraft-Fenster',
      motions: 'Bewegungen', motionsHint: 'Bewegung abspielen, an einem Bild anhalten und es markieren.', play: 'Abspielen', frames: 'Bilder',
      whyMotion: 'Was stimmt an dieser Bewegung nicht?', clear: 'keine Kollision', collisions: (n) => `${n} Kollision${n === 1 ? '' : 'en'}`,
    },
  };

  let state = { key: '', project: '', projects: [], design: null, designs: [], steps: [], request: null, more: 0, images: [], motions: [], follow: true, waiting: 0, lang: 'en' };
  // The forms live here, one for each review and project, so neither a refresh
  // of the list nor a look at another project loses what was typed.
  const forms = new Map();
  const emptyForm = () => ({ ratings: {}, motions: {}, comment: '', verdict: 'rework', expanded: {} });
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
    for (const child of children.flat(Infinity)) {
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
    vscode.postMessage({ type: 'used', key: shown, used: Boolean(form.comment.trim() || Object.keys(form.ratings).length
      || Object.keys(form.motions).length) });
  }

  function projectNode() {
    if (state.projects.length < 2) return state.project ? el('div', { class: 'project' }, state.project) : null;
    return el('label', { class: 'project' }, t.project,
      el('select', { id: 'project', onchange: (event) => vscode.postMessage({ type: 'project', name: event.target.value }) },
        state.projects.map((entry) => el('option', { value: entry.name, selected: entry.name === state.project },
          entry.label + (entry.requests ? ` ● ${t.reviewWanted}` : entry.open ? ` (${t.open(entry.open)})` : '')))));
  }

  // Closed, the list shows only the design in the window: so the others that were
  // written since the user saw them are also named below it.
  function designNode() {
    if (!state.design) return null;
    const { project } = state;
    const choose = (file) => vscode.postMessage({ type: 'design', project, file });
    const changed = state.designs.filter((entry) => entry.changed);
    return [el('div', { class: 'project design' },
      el('label', { for: 'design' }, t.design),
      el('select', { id: 'design', title: state.design, disabled: state.designs.length < 2,
        onchange: (event) => choose(event.target.value) },
        state.designs.map((entry) => el('option', { value: entry.file, selected: entry.file === state.design },
          entry.label + (entry.changed ? ` ● ${t.changed}` : '')))),
      el('button', { id: 'show', title: t.bringHint, onclick: () => vscode.postMessage({ type: 'show', project }) }, t.bring)),
    changed.length > 0 && el('div', { class: 'changed' }, t.changedToo,
      changed.slice(0, 3).map((entry) => el('button', { title: entry.file, onclick: () => choose(entry.file) }, entry.label)),
      changed.length > 3 && `+${changed.length - 3}`)];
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
        el('input', { type: 'text', id: `why-${step.id}`, placeholder: t.why, value: rating.comment || '',
          oninput: (event) => { form.ratings[step.id].comment = event.target.value; } })),
      form.expanded[step.id] && el('pre', {}, pretty(step.input)),
      form.expanded[step.id] && step.result && el('pre', {}, pretty(step.result)));
  }

  function motionNode(motion) {
    const rating = form.motions[motion.index] || {};
    const rate = (value) => {
      if (rating.rating === value) delete form.motions[motion.index];
      else form.motions[motion.index] = { rating: value, comment: rating.comment || '' };
      changed();
      render();
    };
    const open = () => vscode.postMessage({ type: 'motion', key: state.key, index: motion.index });
    const result = motion.collisions ? t.collisions(motion.collisions) : motion.checked ? t.clear : null;
    return el('div', { class: 'motion' },
      el('div', { class: 'head' },
        el('img', { src: motion.uri, alt: '', onclick: open }),
        el('div', { class: 'what' },
          el('div', { class: 'title', title: motion.title }, motion.title),
          el('div', { class: `note${motion.collisions ? ' hit' : ''}` }, `${motion.frames} ${t.frames}${result ? ' · ' + result : ''}`),
          el('button', { onclick: open }, `▶ ${t.play}`)),
        el('button', { class: `icon good${rating.rating === 'good' ? ' on' : ''}`, title: t.good, onclick: () => rate('good') }, '👍'),
        el('button', { class: `icon bad${rating.rating === 'bad' ? ' on' : ''}`, title: t.bad, onclick: () => rate('bad') }, '👎')),
      rating.rating === 'bad' && el('div', { class: 'why' },
        el('input', { type: 'text', id: `motion-${motion.index}`, placeholder: t.whyMotion, value: rating.comment || '',
          oninput: (event) => { form.motions[motion.index].comment = event.target.value; } })));
  }

  function render() {
    t = TEXT[(state.lang || 'en').slice(0, 2)] || TEXT.en;
    if (!forms.has(state.key)) forms.set(state.key, emptyForm());
    form = forms.get(state.key);
    shown = state.key;
    const { key, project } = state;
    const upTo = state.steps.length ? state.steps[state.steps.length - 1].time : 0;
    // Everything is built anew: put the cursor back where it was afterwards.
    const active = document.activeElement;
    const focused = active && active.id;
    const cursor = focused && 'selectionStart' in active && active.selectionStart !== null
      ? [active.selectionStart, active.selectionEnd, active.scrollTop] : null;
    const box = document.getElementById('comment');
    const height = box && box.style.height;       // dragged larger by the user
    const open = state.steps.filter((step) => step.open).reverse();
    const old = state.steps.filter((step) => !step.open).reverse();

    // el() flattens lists and drops empty entries; replaceChildren would print them as text.
    app.replaceChildren(...el('div', {},
      el('div', { class: 'bar' },
        el('button', { onclick: () => vscode.postMessage({ type: 'desktop' }) }, t.desktop),
        el('button', { onclick: () => vscode.postMessage({ type: 'capture' }) }, t.capture)),
      projectNode(),
      designNode(),
      el('label', { class: 'follow', title: t.followHint },
        el('input', { type: 'checkbox', id: 'follow', checked: state.follow,
          onchange: (event) => vscode.postMessage({ type: 'follow', on: event.target.checked }) }), t.follow),
      state.waiting > 0 && el('div', { class: 'waiting' }, t.waiting(state.waiting)),
      state.request && el('div', { class: 'request' }, el('b', {}, t.asks), state.request.summary),

      state.more > 0 && !state.request && el('div', { class: 'waiting' }, t.more, ' ',
        el('button', { onclick: () => vscode.postMessage({ type: 'openRequest', project }) }, t.show)),

      state.motions.length > 0 && [el('h3', {}, t.motions), el('div', { class: 'note' }, t.motionsHint), state.motions.map(motionNode)],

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

    if (height) document.getElementById('comment').style.height = height;
    const again = focused && document.getElementById(focused);
    if (again) {
      // not in a window that lost the keyboard: that would take it from the chat
      if (document.hasFocus()) again.focus({ preventScroll: true });
      if (cursor) { again.setSelectionRange(cursor[0], cursor[1]); again.scrollTop = cursor[2]; }
    }
  }

  let composing = false;
  document.addEventListener('compositionstart', () => { composing = true; });
  document.addEventListener('compositionend', () => { composing = false; setTimeout(render); });

  window.addEventListener('message', (event) => {
    const message = event.data;
    if (message.type === 'state') {
      state = message;
      // An input method (accents, Chinese, ...) would lose the character in work.
      if (!composing || state.key !== shown) render();
    } else if (message.type === 'reset') {
      forms.delete(message.key);
      render();
    }
  });

  render();
  vscode.postMessage({ type: 'ready' });
}());
