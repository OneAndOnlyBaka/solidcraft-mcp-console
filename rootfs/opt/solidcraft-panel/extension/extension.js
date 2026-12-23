// SolidCraft panel for code-server.
//
//  - the SolidCraft desktop (Selkies, a port inside the container) as an editor tab
//  - the steps Claude Code takes in the CAD servers, as they happen
//  - review: rate the steps, mark places on pictures of the design, send it back
//
// It talks to Claude Code only through files in a state folder, which the
// "review" MCP server and the Claude Code hook of this image read and write
// (/opt/review-mcp). No network access, no dependencies.
'use strict';

const vscode = require('vscode');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { spawn } = require('child_process');

const STATE_DIR = process.env.SOLIDCRAFT_PANEL_DIR || '/config/.local/state/solidcraft-panel';
const STEPS = path.join(STATE_DIR, 'steps.jsonl');
const REQUEST = path.join(STATE_DIR, 'request.json');
const OUTBOX = path.join(STATE_DIR, 'outbox');
const DRAFT = path.join(STATE_DIR, 'draft');
const CAPTURES = path.join(STATE_DIR, 'captures');
const MAX_STEPS = 300;
const MAX_IMAGES = 6;

let context;
let view;                 // the webview view, once resolved
let desktopPanel;
const annotators = new Map();   // image index -> panel

// What the panel knows.
let steps = [];
let stepsOffset = 0;      // bytes of steps.jsonl already read
let request = null;       // the review Claude waits for, if any
let draft = emptyDraft(); // pictures of the feedback being written

function emptyDraft() {
  return { images: [] };  // {title, source, annotated, marks, width, height}
}

function workspaceRoot() {
  const folders = vscode.workspace.workspaceFolders;
  return folders && folders.length ? folders[0].uri.fsPath : '/config/workspace';
}

function readJson(file) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return null; }
}

function writeJsonAtomic(file, data) {
  const temp = file + '.' + process.pid + '.tmp';
  fs.writeFileSync(temp, JSON.stringify(data, null, 1));
  fs.renameSync(temp, file);
}

function stamp(date = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${p(date.getMonth() + 1)}-${p(date.getDate())}_${p(date.getHours())}${p(date.getMinutes())}${p(date.getSeconds())}`;
}

// ---------------------------------------------------------------------------
// State folder: steps, request, what is waiting for Claude
// ---------------------------------------------------------------------------
function readNewSteps() {
  let size;
  try { size = fs.statSync(STEPS).size; } catch { size = 0; }
  if (size < stepsOffset) { steps = []; stepsOffset = 0; }   // file was cleared
  if (size === stepsOffset) return false;
  const handle = fs.openSync(STEPS, 'r');
  const buffer = Buffer.alloc(size - stepsOffset);
  fs.readSync(handle, buffer, 0, buffer.length, stepsOffset);
  fs.closeSync(handle);
  const text = buffer.toString('utf8');
  const end = text.lastIndexOf('\n');
  if (end < 0) return false;                                  // a line still being written
  stepsOffset += Buffer.byteLength(text.slice(0, end + 1));
  for (const line of text.slice(0, end).split('\n')) {
    if (!line.trim()) continue;
    try { steps.push(JSON.parse(line)); } catch { /* skip a broken line */ }
  }
  if (steps.length > MAX_STEPS) steps = steps.slice(-MAX_STEPS);
  return true;
}

function waitingCount() {
  try {
    return fs.readdirSync(OUTBOX).filter((name) => name.endsWith('.json')).length;
  } catch { return 0; }
}

function refresh() {
  readNewSteps();
  const found = readJson(REQUEST);
  const answered = context.globalState.get('answeredRequest');
  const next = found && found.id !== answered ? found : null;
  if (next && (!request || request.id !== next.id)) {
    // a new request: its pictures become the pictures of the draft
    draft = emptyDraft();
    for (const image of (next.images || []).slice(0, MAX_IMAGES)) {
      draft.images.push({ title: image.title || path.basename(image.path), source: image.path, annotated: null, marks: [] });
    }
    vscode.commands.executeCommand('solidcraft.steps.focus').then(undefined, () => {});
    vscode.window.showInformationMessage(text('reviewWanted'));
  }
  request = next;
  post();
}

function reviewedUpTo() {
  return context.globalState.get('reviewedUpTo', 0);
}

function post() {
  if (!view) return;
  const since = reviewedUpTo();
  view.badge = request ? { value: 1, tooltip: text('reviewWanted') } : undefined;
  view.webview.postMessage({
    type: 'state',
    lang: vscode.env.language,
    steps: steps.map((step) => ({ ...step, open: step.time > since })),
    request: request ? { id: request.id, summary: request.summary } : null,
    images: draft.images.map((image, index) => ({
      index,
      title: image.title,
      marked: Boolean(image.annotated),
      marks: image.marks.length,
      uri: view.webview.asWebviewUri(vscode.Uri.file(image.annotated || image.source)).toString() + '?v=' + Date.now(),
    })),
    waiting: waitingCount(),
  });
}

const TEXT = {
  en: {
    reviewWanted: 'Claude asks for your review in the SolidCraft panel.',
    sent: 'Sent to Claude.',
    sentLater: 'Saved. Claude gets it with your next message.',
    nothing: 'Rate a step, mark a picture or write a comment first.',
    captureFailed: 'Could not capture the view: ',
    tooMany: 'At most 6 pictures per feedback.',
    desktop: 'SolidCraft',
  },
  de: {
    reviewWanted: 'Claude bittet im SolidCraft-Panel um deine Bewertung.',
    sent: 'An Claude gesendet.',
    sentLater: 'Gespeichert. Claude bekommt es mit deiner nächsten Nachricht.',
    nothing: 'Erst einen Schritt bewerten, ein Bild markieren oder einen Kommentar schreiben.',
    captureFailed: 'Ansicht konnte nicht aufgenommen werden: ',
    tooMany: 'Höchstens 6 Bilder je Rückmeldung.',
    desktop: 'SolidCraft',
  },
};

function text(key) {
  const lang = (vscode.env.language || 'en').slice(0, 2);
  return (TEXT[lang] || TEXT.en)[key];
}

// ---------------------------------------------------------------------------
// Webviews
// ---------------------------------------------------------------------------
function nonce() {
  return crypto.randomBytes(16).toString('hex');
}

function page(webview, name, extraCsp = '') {
  const media = vscode.Uri.joinPath(context.extensionUri, 'media');
  const uri = (file) => webview.asWebviewUri(vscode.Uri.joinPath(media, file));
  const n = nonce();
  return `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src ${webview.cspSource} data: blob:; style-src ${webview.cspSource}; script-src 'nonce-${n}'; ${extraCsp}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="${uri(name + '.css')}">
</head><body><div id="app"></div>
<script nonce="${n}" src="${uri(name + '.js')}"></script>
</body></html>`;
}

function resourceRoots() {
  const roots = [context.extensionUri, vscode.Uri.file(STATE_DIR)];
  for (const folder of vscode.workspace.workspaceFolders || []) roots.push(folder.uri);
  return roots;
}

class StepsView {
  resolveWebviewView(webviewView) {
    view = webviewView;
    view.webview.options = { enableScripts: true, localResourceRoots: resourceRoots() };
    view.webview.html = page(view.webview, 'steps');
    view.webview.onDidReceiveMessage((message) => {
      if (message.type === 'ready') post();
      else if (message.type === 'desktop') openDesktop();
      else if (message.type === 'capture') captureView();
      else if (message.type === 'annotate') openAnnotator(message.index);
      else if (message.type === 'remove') { draft.images.splice(message.index, 1); post(); }
      else if (message.type === 'send') send(message);
    });
    view.onDidDispose(() => { view = undefined; });
    view.onDidChangeVisibility(() => { if (view && view.visible) post(); });
  }
}

async function openDesktop() {
  if (desktopPanel) { desktopPanel.reveal(); return; }
  const port = vscode.workspace.getConfiguration('solidcraft').get('desktopPort', 3000);
  // In code-server this resolves to its own proxy (/proxy/<port>/), which is
  // behind the console's login. The desktop needs no port of its own.
  const external = await vscode.env.asExternalUri(vscode.Uri.parse(`http://localhost:${port}/`));
  let url = external.toString(true);
  if (!url.endsWith('/')) url += '/';
  desktopPanel = vscode.window.createWebviewPanel('solidcraft.desktop', text('desktop'),
    { viewColumn: vscode.ViewColumn.One, preserveFocus: true },
    { enableScripts: true, retainContextWhenHidden: true });
  desktopPanel.iconPath = vscode.Uri.joinPath(context.extensionUri, 'media', 'icon.svg');
  const n = nonce();
  desktopPanel.webview.html = `<!DOCTYPE html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; frame-src ${external.scheme}://${external.authority}; style-src 'nonce-${n}';">
<style nonce="${n}">html,body{height:100%;margin:0;padding:0;overflow:hidden;background:#000}iframe{border:0;width:100%;height:100%;display:block}</style>
</head><body>
<iframe src="${url.replace(/"/g, '&quot;')}" allow="clipboard-read; clipboard-write; fullscreen; autoplay; gamepad; microphone"></iframe>
</body></html>`;
  desktopPanel.onDidDispose(() => { desktopPanel = undefined; });
}

function openAnnotator(index) {
  const image = draft.images[index];
  if (!image) return;
  const open = annotators.get(image);
  if (open) { open.reveal(); return; }
  const panel = vscode.window.createWebviewPanel('solidcraft.annotate', image.title,
    vscode.ViewColumn.Active, { enableScripts: true, localResourceRoots: resourceRoots() });
  annotators.set(image, panel);
  panel.webview.html = page(panel.webview, 'annotate');
  panel.webview.onDidReceiveMessage((message) => {
    if (message.type === 'ready') {
      // Always start from the unmarked picture: the shapes are kept and can
      // still be changed.
      panel.webview.postMessage({
        type: 'image', lang: vscode.env.language, title: image.title,
        // as data: a picture from another origin would taint the canvas, and
        // the marked picture could not be read back from it
        uri: `data:image/${path.extname(image.source).toLowerCase() === '.png' ? 'png' : 'jpeg'};base64,`
          + fs.readFileSync(image.source).toString('base64'),
        shapes: image.shapes || [],
      });
    } else if (message.type === 'save') {
      fs.mkdirSync(DRAFT, { recursive: true });
      const file = path.join(DRAFT, `${Date.now()}.png`);
      fs.writeFileSync(file, Buffer.from(message.png.split(',')[1], 'base64'));
      image.annotated = message.shapes.length ? file : null;
      image.shapes = message.shapes;
      image.marks = message.marks;
      panel.dispose();
      post();
    } else if (message.type === 'cancel') {
      panel.dispose();
    }
  });
  panel.onDidDispose(() => annotators.delete(image));
}

// ---------------------------------------------------------------------------
// Capture the current view of the running app: a short MCP session of our own
// with solidcraft-cli, one call of its screenshot tool.
// ---------------------------------------------------------------------------
function screenshot(file) {
  return new Promise((resolve, reject) => {
    const child = spawn('solidcraft-cli', ['mcp', '--allow-path', path.dirname(file)],
      { stdio: ['pipe', 'pipe', 'ignore'] });
    let buffer = '';
    let done = false;
    const finish = (error) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      child.kill();
      error ? reject(error) : resolve(file);
    };
    const timer = setTimeout(() => finish(new Error('timeout')), 60000);
    const say = (message) => child.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n');
    child.on('error', finish);
    child.on('exit', () => finish(new Error('solidcraft-cli ended')));
    child.stdout.on('data', (chunk) => {
      buffer += chunk;
      let end;
      while ((end = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, end);
        buffer = buffer.slice(end + 1);
        let reply;
        try { reply = JSON.parse(line); } catch { continue; }
        if (reply.id === 1) {
          say({ method: 'notifications/initialized' });
          say({ id: 2, method: 'tools/call', params: { name: 'screenshot',
            arguments: { source: 'model', path: file, width: 1280, height: 800 } } });
        } else if (reply.id === 2) {
          if (reply.error) return finish(new Error(reply.error.message));
          const content = (reply.result && reply.result.content) || [];
          if (!fs.existsSync(file)) {
            const picture = content.find((part) => part.type === 'image');
            if (picture) fs.writeFileSync(file, Buffer.from(picture.data, 'base64'));
          }
          if (fs.existsSync(file)) return finish();
          const note = content.find((part) => part.type === 'text');
          finish(new Error(note ? note.text.slice(0, 300) : 'no picture'));
        }
      }
    });
    say({ id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {},
      clientInfo: { name: 'solidcraft-panel', version: '0.1.0' } } });
  });
}

async function captureView() {
  if (draft.images.length >= MAX_IMAGES) {
    vscode.window.showWarningMessage(text('tooMany'));
    return;
  }
  fs.mkdirSync(CAPTURES, { recursive: true });
  const file = path.join(CAPTURES, `view_${stamp()}.png`);
  try {
    await vscode.window.withProgress({ location: { viewId: 'solidcraft.steps' } }, () => screenshot(file));
  } catch (error) {
    vscode.window.showErrorMessage(text('captureFailed') + error.message);
    return;
  }
  draft.images.push({ title: `View ${stamp().slice(11)}`, source: file, annotated: null, marks: [] });
  post();
  openAnnotator(draft.images.length - 1);
}

// ---------------------------------------------------------------------------
// Send: a record in the project, and the answer for Claude in the outbox
// ---------------------------------------------------------------------------
function projectFolder(openSteps) {
  const root = workspaceRoot();
  const inRoot = (folder) => {
    if (!folder) return null;
    const full = path.resolve(root, folder);
    return full.startsWith(root + path.sep) && fs.existsSync(full) && fs.statSync(full).isDirectory() ? full : null;
  };
  const named = inRoot(request && request.project);
  if (named) return named;
  // otherwise the folder most of the files of these steps lie in
  const count = new Map();
  const files = [];
  for (const step of openSteps) files.push(...(step.paths || []));
  for (const image of draft.images) files.push(image.source);
  for (const file of files) {
    const relative = path.relative(root, file);
    if (relative.startsWith('..') || path.isAbsolute(relative)) continue;
    const first = relative.split(path.sep)[0];
    if (first && !first.startsWith('.') && relative.includes(path.sep)) count.set(first, (count.get(first) || 0) + 1);
  }
  const best = [...count.entries()].sort((a, b) => b[1] - a[1])[0];
  return (best && inRoot(best[0])) || root;
}

function send(message) {
  const since = reviewedUpTo();
  const openSteps = steps.filter((step) => step.time > since);
  const rated = openSteps
    .filter((step) => message.ratings[step.id])
    .map((step) => ({ id: step.id, server: step.server, title: step.title,
      rating: message.ratings[step.id].rating, comment: message.ratings[step.id].comment || '' }));
  const pictures = draft.images;
  const comment = (message.comment || '').trim();
  if (!request && !rated.length && !pictures.length && !comment) {
    vscode.window.showWarningMessage(text('nothing'));
    return;
  }

  const id = request ? request.id : String(Date.now());
  const folder = path.join(projectFolder(openSteps), 'reviews');
  fs.mkdirSync(folder, { recursive: true });
  const name = stamp();
  const images = pictures.map((image, index) => {
    const extension = path.extname(image.annotated || image.source) || '.png';
    const file = path.join(folder, `${name}_${index + 1}${extension}`);
    fs.copyFileSync(image.annotated || image.source, file);
    return { title: image.title, path: file, marks: image.marks };
  });

  const verdict = request ? (message.verdict === 'accept' ? 'accept' : 'rework') : null;
  const lines = [`# Review ${name.replace('_', ' ')}`, ''];
  if (request) lines.push(`Verdict: **${verdict}**`, '', '## Claude\'s summary', '', request.summary, '');
  if (comment) lines.push('## Comment', '', comment, '');
  if (rated.length) {
    lines.push('## Steps', '');
    for (const step of rated) {
      lines.push(`- ${step.rating === 'good' ? 'good' : 'REJECTED'}: \`${step.server}\` ${step.title}${step.comment ? ' — ' + step.comment : ''}`);
    }
    lines.push('');
  }
  images.forEach((image, index) => {
    lines.push(`## Picture ${index + 1}: ${image.title}`, '', `![${image.title}](${path.basename(image.path)})`, '');
    for (const mark of image.marks) {
      lines.push(`- ${mark.n ? mark.n + '. ' : ''}${mark.type}${mark.text ? ': ' + mark.text : ''} (at ${Math.round(mark.x * 100)} %, ${Math.round(mark.y * 100)} %)`);
    }
    lines.push('');
  });
  const record = path.join(folder, `${name}.md`);
  fs.writeFileSync(record, lines.join('\n'));

  fs.mkdirSync(OUTBOX, { recursive: true });
  writeJsonAtomic(path.join(OUTBOX, `${id}.json`), {
    id, time: Date.now() / 1000, kind: request ? 'review' : 'feedback',
    verdict, comment, steps: rated, images, record,
  });

  const last = openSteps.length ? openSteps[openSteps.length - 1].time : since;
  context.globalState.update('reviewedUpTo', last);
  if (request) context.globalState.update('answeredRequest', request.id);
  vscode.window.showInformationMessage(request ? text('sent') : text('sentLater'));
  request = null;
  draft = emptyDraft();
  fs.rmSync(DRAFT, { recursive: true, force: true });
  if (view) view.webview.postMessage({ type: 'reset' });
  post();
}

// ---------------------------------------------------------------------------
function activate(extensionContext) {
  context = extensionContext;
  try {
    fs.mkdirSync(OUTBOX, { recursive: true });
  } catch (error) {
    vscode.window.showErrorMessage(`SolidCraft panel: cannot use ${STATE_DIR}: ${error.message}`);
    return;
  }

  context.subscriptions.push(
    vscode.window.registerWebviewViewProvider('solidcraft.steps', new StepsView(),
      { webviewOptions: { retainContextWhenHidden: true } }),
    vscode.commands.registerCommand('solidcraft.openDesktop', openDesktop),
    vscode.commands.registerCommand('solidcraft.giveFeedback', async () => {
      await vscode.commands.executeCommand('solidcraft.steps.focus');
      captureView();
    }),
    vscode.commands.registerCommand('solidcraft.clearSteps', () => {
      try { fs.writeFileSync(STEPS, ''); } catch { /* nothing to clear */ }
      steps = [];
      stepsOffset = 0;
      post();
    }),
  );

  // The folder is watched; a slow poll covers file systems without events.
  let pending;
  const soon = () => { clearTimeout(pending); pending = setTimeout(refresh, 100); };
  try {
    const watcher = fs.watch(STATE_DIR, soon);
    const outbox = fs.watch(OUTBOX, soon);
    context.subscriptions.push({ dispose: () => { watcher.close(); outbox.close(); } });
  } catch { /* the poll below still works */ }
  const poll = setInterval(refresh, 3000);
  context.subscriptions.push({ dispose: () => clearInterval(poll) });
  refresh();

  if (vscode.workspace.getConfiguration('solidcraft').get('openDesktopOnStart', true)) {
    openDesktop().then(undefined, () => {});
  }
}

function deactivate() {}

module.exports = { activate, deactivate };
