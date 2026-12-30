// Player for a motion of the design: play it, go through it frame by frame, see
// where parts collide, mark a frame, and move the mechanism in SolidCraft along
// with the time line.
(function () {
  'use strict';
  const vscode = acquireVsCodeApi();
  const app = document.getElementById('app');
  const SPEEDS = [0.25, 0.5, 1, 2];

  const TEXT = {
    en: { play: 'Play', pause: 'Pause', back: 'Previous frame', next: 'Next frame', loop: 'Loop', speed: 'Speed',
      mark: 'Mark this frame', show: 'Show in SolidCraft', live: 'Move in SolidCraft',
      liveHint: 'The mechanism in the SolidCraft window follows the time line. The design is not changed.',
      frame: 'Frame', step: 'step', clear: 'Checked: no collision in the whole motion.', unchecked: 'Not checked for collisions, or not completely.',
      steps: 'steps', keys: 'Space plays and stops, the arrow keys go frame by frame.', missing: 'The frames of this motion are gone.' },
    de: { play: 'Abspielen', pause: 'Anhalten', back: 'Voriges Bild', next: 'Nächstes Bild', loop: 'Schleife', speed: 'Tempo',
      mark: 'Dieses Bild markieren', show: 'In SolidCraft zeigen', live: 'In SolidCraft bewegen',
      liveHint: 'Der Mechanismus im SolidCraft-Fenster folgt der Zeitleiste. Das Design wird nicht geändert.',
      frame: 'Bild', step: 'Schritt', clear: 'Geprüft: keine Kollision in der ganzen Bewegung.', unchecked: 'Nicht oder nicht vollständig auf Kollisionen geprüft.',
      steps: 'Schritte', keys: 'Leertaste spielt ab und hält an, die Pfeiltasten gehen Bild für Bild.', missing: 'Die Bilder dieser Bewegung gibt es nicht mehr.' },
  };

  let t = TEXT.en;
  let motion = null;
  let frame = 0;
  let playing = false;
  let live = false;
  let loop = true;
  let speed = 1;
  let timer = null;
  const parts = {};

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (key === 'class') node.className = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else if (value !== false && value != null) node.setAttribute(key, value === true ? '' : value);
    }
    for (const child of children.flat(Infinity)) if (child != null && child !== false) node.append(child);
    return node;
  }

  const last = () => motion.frames.length - 1;
  const stepAt = (index) => index / last() * motion.steps;
  const frameAt = (step) => Math.max(0, Math.min(last(), Math.round(step / motion.steps * last())));
  const round = (value) => Math.round(value * 100) / 100;

  function show(index) {
    frame = Math.max(0, Math.min(last(), index));
    parts.image.src = motion.frames[frame].uri;
    parts.slider.value = frame;
    const step = motion.steps ? stepAt(frame) : null;
    // half a frame's width: a collision between two frames still shows at the nearest
    const near = motion.steps ? motion.steps / last() / 2 : 0;
    const hits = step === null ? [] : motion.collisions.filter((hit) => hit.steps.some(([from, to]) => step >= from - near && step <= to + near));
    parts.place.textContent = `${t.frame} ${frame + 1}/${last() + 1}` + (step === null ? '' : ` · ${t.step} ${round(step)}`)
      + (hits.length ? ` · ${hits.map((hit) => `${hit.a} ↔ ${hit.b}`).join(', ')}` : '');
    parts.place.classList.toggle('hit', hits.length > 0);
    if (live) vscode.postMessage({ type: 'step', step });
  }

  function play(on) {
    clearTimeout(timer);
    playing = on;
    parts.play.textContent = on ? `⏸ ${t.pause}` : `▶ ${t.play}`;
    if (!on) return;
    if (frame === last() && !loop) show(0);
    const next = () => {
      timer = setTimeout(() => {
        if (frame === last() && !loop) { play(false); return; }
        show(frame === last() ? 0 : frame + 1);
        next();
      }, motion.frames[frame].ms / speed);
    };
    next();
  }

  function go(index) { play(false); show(index); }

  function setLive(on) {
    live = on;
    parts.live.classList.toggle('on', on);
  }

  function build() {
    parts.image = el('img', { alt: motion.title, onerror: () => { parts.place.textContent = t.missing; } });
    parts.slider = el('input', { type: 'range', min: 0, max: last(), step: 1, value: 0, 'aria-label': t.frame,
      oninput: (event) => go(Number(event.target.value)) });
    parts.play = el('button', { class: 'primary', onclick: () => play(!playing) });
    parts.place = el('span', { class: 'place' });
    parts.live = el('button', { title: t.liveHint, onclick: () => {
      setLive(!live);
      vscode.postMessage({ type: 'live', on: live, step: stepAt(frame) });
    } }, t.live);
    const speeds = el('select', { title: t.speed, 'aria-label': t.speed, onchange: (event) => { speed = Number(event.target.value); } },
      SPEEDS.map((value) => el('option', { value, selected: value === speed }, `${value}×`)));
    const repeat = el('button', { class: loop ? 'on' : '', onclick: () => { loop = !loop; repeat.classList.toggle('on', loop); } }, t.loop);

    const hits = motion.steps ? motion.collisions.flatMap((hit) => hit.steps.map(([from, to]) => {
      const bar = el('button', { title: `${hit.a} ↔ ${hit.b}`, onclick: () => go(frameAt(from)) });
      bar.style.left = `${Math.min(99, from / motion.steps * 100)}%`;
      bar.style.width = `${(to - from) / motion.steps * 100}%`;
      return bar;
    })) : [];
    const list = motion.collisions.map((hit) => {
      const volume = typeof hit.volume_mm3 === 'number' ? ` · ${round(hit.volume_mm3)} mm³` : '';
      const where = hit.steps.map(([from, to]) => (from === to ? from : `${from}–${to}`)).join(', ');
      return el('button', { class: 'collision', onclick: () => { if (motion.steps && hit.steps.length) go(frameAt(hit.steps[0][0])); } },
        `${hit.a} ↔ ${hit.b}${where ? ` · ${t.steps} ${where}` : ''}${volume}`);
    });

    app.replaceChildren(
      el('div', { class: 'stage' }, parts.image),
      el('div', { class: 'panel' },
        el('div', { class: 'track' }, parts.slider),
        hits.length ? el('div', { class: 'hits' }, hits) : '',
        el('div', { class: 'row' },
          el('button', { title: t.back, 'aria-label': t.back, onclick: () => go(frame - 1) }, '◀'),
          parts.play,
          el('button', { title: t.next, 'aria-label': t.next, onclick: () => go(frame + 1) }, '▶'),
          speeds, repeat, parts.place, el('span', { class: 'gap' }),
          motion.design && el('button', { onclick: () => vscode.postMessage({ type: 'show' }) }, t.show),
          motion.study && parts.live,
          el('button', { class: 'primary', onclick: () => { play(false); vscode.postMessage({ type: 'mark', frame }); } }, t.mark)),
        list.length ? el('div', { class: 'list' }, list)
          : el('div', { class: 'note' }, motion.checked ? t.clear : t.unchecked),
        el('div', { class: 'note' }, t.keys)));
    // Loaded ahead, or the first round would flicker.
    motion.loaded = motion.frames.map((entry) => { const image = new Image(); image.src = entry.uri; return image; });
    show(0);
    play(true);
  }

  window.addEventListener('message', (event) => {
    const message = event.data;
    if (message.type === 'motion') {
      t = TEXT[(message.lang || 'en').slice(0, 2)] || TEXT.en;
      motion = message;
      build();
    } else if (message.type === 'live' && motion) setLive(message.on);
  });

  window.addEventListener('keydown', (event) => {
    if (!motion || event.target.tagName === 'SELECT') return;
    if (event.key === ' ') { event.preventDefault(); play(!playing); }
    else if (event.key === 'ArrowLeft') { event.preventDefault(); go(frame - 1); }
    else if (event.key === 'ArrowRight') { event.preventDefault(); go(frame + 1); }
  });

  vscode.postMessage({ type: 'ready' });
}());
