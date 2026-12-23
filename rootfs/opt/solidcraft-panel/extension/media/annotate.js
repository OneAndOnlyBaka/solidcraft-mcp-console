// Mark places on a picture of the design: ellipse, freehand, arrow, numbered
// label. Shapes are kept in picture coordinates, so they can be drawn again
// at any size. Saving returns the marked picture as PNG and the list of marks.
(function () {
  'use strict';
  const vscode = acquireVsCodeApi();
  const app = document.getElementById('app');
  const MAX_SIDE = 1400;   // long side of the saved picture, in pixels
  // The names go to the AI with each mark, so they are plain English words.
  const COLORS = { red: '#e5241d', orange: '#ff8a00', yellow: '#f5c400', green: '#22a559',
    blue: '#1f6feb', purple: '#a63de0', black: '#111111', white: '#ffffff' };
  const DARK_DIGIT = ['orange', 'yellow', 'white'];   // too light for a white number
  // a label's text stands on white: a darker shade where the colour is too light
  const ON_WHITE = { orange: '#a34e00', yellow: '#7a6200', white: '#444444' };

  const TEXT = {
    en: { ellipse: 'Circle', pen: 'Freehand', arrow: 'Arrow', label: 'Label', undo: 'Undo', clear: 'Clear',
      save: 'Done', cancel: 'Cancel', labelHint: 'What is wrong here?', ok: 'OK',
      colors: { red: 'Red', orange: 'Orange', yellow: 'Yellow', green: 'Green', blue: 'Blue', purple: 'Purple', black: 'Black', white: 'White' },
      hint: 'Drag to draw. Label: click the spot, then type. Arrow: drag from the note towards the spot.' },
    de: { ellipse: 'Kreis', pen: 'Freihand', arrow: 'Pfeil', label: 'Marke', undo: 'Rückgängig', clear: 'Alles löschen',
      save: 'Fertig', cancel: 'Abbrechen', labelHint: 'Was stimmt hier nicht?', ok: 'OK',
      colors: { red: 'Rot', orange: 'Orange', yellow: 'Gelb', green: 'Grün', blue: 'Blau', purple: 'Violett', black: 'Schwarz', white: 'Weiß' },
      hint: 'Ziehen zum Zeichnen. Marke: Stelle anklicken, dann Text eingeben. Pfeil: von außen zur Stelle ziehen.' },
  };

  let t = TEXT.en;
  let image = null;
  let shapes = [];
  let tool = 'ellipse';
  let color = 'red';
  let current = null;       // the shape being drawn
  let canvas, ctx, stage, labelBox;

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (key === 'class') node.className = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else if (value != null && value !== false) node.setAttribute(key, value);
    }
    for (const child of children.flat()) if (child != null && child !== false) node.append(child);
    return node;
  }

  function point(event) {
    const box = canvas.getBoundingClientRect();
    return { x: (event.clientX - box.left) / box.width * image.naturalWidth,
      y: (event.clientY - box.top) / box.height * image.naturalHeight };
  }

  function drawShape(g, shape, scale) {
    const width = Math.max(3, image.naturalWidth / 260) * scale;
    g.lineWidth = width;
    g.lineCap = 'round';
    g.lineJoin = 'round';
    g.strokeStyle = COLORS[shape.color];
    g.fillStyle = COLORS[shape.color];
    const s = (value) => value * scale;
    if (shape.type === 'ellipse') {
      g.beginPath();
      g.ellipse(s((shape.x1 + shape.x2) / 2), s((shape.y1 + shape.y2) / 2),
        Math.abs(s(shape.x2 - shape.x1)) / 2, Math.abs(s(shape.y2 - shape.y1)) / 2, 0, 0, 2 * Math.PI);
      g.stroke();
    } else if (shape.type === 'pen') {
      g.beginPath();
      shape.points.forEach((p, index) => (index ? g.lineTo(s(p.x), s(p.y)) : g.moveTo(s(p.x), s(p.y))));
      g.stroke();
    } else if (shape.type === 'arrow') {
      const angle = Math.atan2(shape.y2 - shape.y1, shape.x2 - shape.x1);
      const head = width * 5;
      g.beginPath();
      g.moveTo(s(shape.x1), s(shape.y1));
      g.lineTo(s(shape.x2) - Math.cos(angle) * head * 0.6, s(shape.y2) - Math.sin(angle) * head * 0.6);
      g.stroke();
      g.beginPath();
      g.moveTo(s(shape.x2), s(shape.y2));
      g.lineTo(s(shape.x2) - head * Math.cos(angle - 0.42), s(shape.y2) - head * Math.sin(angle - 0.42));
      g.lineTo(s(shape.x2) - head * Math.cos(angle + 0.42), s(shape.y2) - head * Math.sin(angle + 0.42));
      g.closePath();
      g.fill();
    } else if (shape.type === 'label') {
      const radius = width * 4;
      const size = radius * 1.15;
      g.beginPath();
      g.arc(s(shape.x), s(shape.y), radius, 0, 2 * Math.PI);
      g.fill();
      g.font = `bold ${size}px sans-serif`;
      g.textAlign = 'center';
      g.textBaseline = 'middle';
      g.fillStyle = DARK_DIGIT.includes(shape.color) ? '#000' : '#fff';
      g.fillText(String(shape.n), s(shape.x), s(shape.y) + size * 0.05);
      if (shape.text) {
        g.font = `600 ${size}px sans-serif`;
        g.textAlign = 'left';
        const textWidth = g.measureText(shape.text).width;
        // keep the text inside the picture: to the left of the dot if needed
        const left = s(shape.x) + radius * 1.5 + textWidth + size > s(image.naturalWidth);
        const x = left ? s(shape.x) - radius * 1.5 - textWidth - size * 0.5 : s(shape.x) + radius * 1.5;
        g.fillStyle = 'rgba(255,255,255,0.92)';
        g.fillRect(x - size * 0.25, s(shape.y) - size * 0.75, textWidth + size * 0.5, size * 1.5);
        g.fillStyle = ON_WHITE[shape.color] || COLORS[shape.color];
        g.fillText(shape.text, x, s(shape.y) + size * 0.05);
      }
    }
  }

  function paint(g, scale) {
    g.drawImage(image, 0, 0, image.naturalWidth * scale, image.naturalHeight * scale);
    for (const shape of shapes) drawShape(g, shape, scale);
    if (current) drawShape(g, current, scale);
  }

  function redraw() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    paint(ctx, 1);
  }

  function nextNumber() {
    return shapes.filter((shape) => shape.type === 'label').length + 1;
  }

  function askLabel(event, at) {
    closeLabel();
    const input = el('input', { type: 'text', placeholder: t.labelHint });
    const commit = () => {
      shapes.push({ type: 'label', color, x: at.x, y: at.y, n: nextNumber(), text: input.value.trim() });
      closeLabel();
      redraw();
    };
    input.addEventListener('keydown', (key) => {
      if (key.key === 'Enter') commit();
      if (key.key === 'Escape') closeLabel();
    });
    labelBox = el('div', { class: 'label-box' }, input, el('button', { onclick: commit }, t.ok));
    const box = stage.getBoundingClientRect();
    labelBox.style.left = `${Math.min(event.clientX - box.left + 12, box.width - 290)}px`;
    labelBox.style.top = `${Math.max(event.clientY - box.top - 16, 4)}px`;
    stage.append(labelBox);
    input.focus();
  }

  function closeLabel() {
    if (labelBox) labelBox.remove();
    labelBox = null;
  }

  function down(event) {
    if (event.button !== 0) return;
    const at = point(event);
    if (tool === 'label') { askLabel(event, at); return; }
    closeLabel();
    canvas.setPointerCapture(event.pointerId);
    current = tool === 'pen' ? { type: 'pen', color, points: [at] }
      : { type: tool, color, x1: at.x, y1: at.y, x2: at.x, y2: at.y };
  }

  function move(event) {
    if (!current) return;
    const at = point(event);
    if (current.type === 'pen') current.points.push(at);
    else { current.x2 = at.x; current.y2 = at.y; }
    redraw();
  }

  function up() {
    if (!current) return;
    const small = image.naturalWidth / 150;
    const size = current.type === 'pen' ? current.points.length * small
      : Math.hypot(current.x2 - current.x1, current.y2 - current.y1);
    if (size > small) shapes.push(current);   // a click without a drag draws nothing
    current = null;
    redraw();
  }

  // One entry per shape, for the AI to read next to the picture: where it is
  // (fractions of width and height from the top left) and what it says.
  function marks() {
    const w = image.naturalWidth, h = image.naturalHeight;
    const round = (value) => Math.round(value * 1000) / 1000;
    return shapes.map((shape) => {
      let x, y;
      if (shape.type === 'label') { x = shape.x; y = shape.y; }
      else if (shape.type === 'arrow') { x = shape.x2; y = shape.y2; }   // where it points
      else if (shape.type === 'ellipse') { x = (shape.x1 + shape.x2) / 2; y = (shape.y1 + shape.y2) / 2; }
      else {
        x = shape.points.reduce((sum, p) => sum + p.x, 0) / shape.points.length;
        y = shape.points.reduce((sum, p) => sum + p.y, 0) / shape.points.length;
      }
      const mark = { type: shape.type === 'ellipse' ? 'circle' : shape.type, color: shape.color, x: round(x / w), y: round(y / h) };
      if (shape.type === 'label') { mark.n = shape.n; mark.text = shape.text; }
      if (shape.type === 'ellipse') {
        mark.width = round(Math.abs(shape.x2 - shape.x1) / w);
        mark.height = round(Math.abs(shape.y2 - shape.y1) / h);
      }
      return mark;
    });
  }

  function save() {
    closeLabel();
    const scale = Math.min(1, MAX_SIDE / Math.max(image.naturalWidth, image.naturalHeight));
    const out = document.createElement('canvas');
    out.width = Math.round(image.naturalWidth * scale);
    out.height = Math.round(image.naturalHeight * scale);
    paint(out.getContext('2d'), scale);
    vscode.postMessage({ type: 'save', png: out.toDataURL('image/png'), shapes, marks: marks() });
  }

  function build() {
    const toolButtons = {};
    const colorButtons = {};
    const pick = (name) => { tool = name; for (const [key, b] of Object.entries(toolButtons)) b.classList.toggle('on', key === name); };
    const paintWith = (name) => { color = name; for (const [key, b] of Object.entries(colorButtons)) b.classList.toggle('on', key === name); };
    for (const name of ['ellipse', 'arrow', 'label', 'pen']) toolButtons[name] = el('button', { onclick: () => pick(name) }, t[name]);
    for (const name of Object.keys(COLORS)) {
      colorButtons[name] = el('button', { class: 'color', title: t.colors[name], 'aria-label': t.colors[name], onclick: () => paintWith(name) });
      colorButtons[name].style.background = COLORS[name];
    }
    canvas = el('canvas', { width: image.naturalWidth, height: image.naturalHeight,
      // without this the mousedown after pointerdown takes the focus from the label's text field
      onmousedown: (event) => event.preventDefault(),
      onpointerdown: down, onpointermove: move, onpointerup: up, onpointercancel: up });
    ctx = canvas.getContext('2d');
    stage = el('div', { class: 'stage' }, canvas);
    app.replaceChildren(
      el('div', { class: 'tools' },
        Object.values(toolButtons), Object.values(colorButtons),
        el('button', { onclick: () => { shapes.pop(); renumber(); redraw(); } }, t.undo),
        el('button', { onclick: () => { shapes = []; redraw(); } }, t.clear),
        el('span', { class: 'gap' }),
        el('button', { onclick: () => vscode.postMessage({ type: 'cancel' }) }, t.cancel),
        el('button', { class: 'primary', onclick: save }, t.save)),
      stage,
      el('div', { class: 'hint' }, t.hint));
    pick(tool);
    paintWith(color);
    redraw();
  }

  function renumber() {
    let n = 0;
    for (const shape of shapes) if (shape.type === 'label') shape.n = ++n;
  }

  window.addEventListener('message', (event) => {
    const message = event.data;
    if (message.type !== 'image') return;
    t = TEXT[(message.lang || 'en').slice(0, 2)] || TEXT.en;
    shapes = message.shapes || [];
    image = new Image();
    image.onload = build;
    image.src = message.uri;
  });

  window.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === 'z' && !labelBox) { shapes.pop(); renumber(); redraw(); }
  });

  vscode.postMessage({ type: 'ready' });
}());
