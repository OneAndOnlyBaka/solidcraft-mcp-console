// SolidCraft panel for code-server.
//
//  - the SolidCraft desktop (Selkies, a port inside the container) as an editor tab
//  - the steps the AI takes in the CAD servers, as they happen
//  - review: rate the steps, mark places on pictures of the design, send it back
//
// Several projects can be in work at once. Steps, requests and feedback carry
// their project (folder relative to the workspace, "" for the workspace
// itself), and the panel shows one project at a time.
//
// It talks to the AI (Claude Code, Copilot, an Ollama model, ...) only through
// files in a state folder, which the "review" MCP server and tap.py, the
// pass-through in front of the CAD servers, read and write (/opt/review-mcp).
// No network access, no dependencies.
'use strict';

const vscode = require('vscode');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { spawn } = require('child_process');

const STATE_DIR = process.env.SOLIDCRAFT_PANEL_DIR || '/config/.local/state/solidcraft-panel';
const STEPS = path.join(STATE_DIR, 'steps.jsonl');
const REQUESTS = path.join(STATE_DIR, 'requests');
const OUTBOX = path.join(STATE_DIR, 'outbox');
const DELIVERED = path.join(STATE_DIR, 'delivered');
const REVIEWED = path.join(STATE_DIR, 'reviewed.json');
const WORKSPACE = path.normalize(process.env.SOLIDCRAFT_WORKSPACE || '/config/workspace');
const DRAFT = path.join(STATE_DIR, 'draft');
const CAPTURES = path.join(STATE_DIR, 'captures');
const MAX_STEPS = 300;      // kept for each project
const MAX_IMAGES = 6;

let context;
let view;                 // the webview view, once resolved
let desktopPanel;
const annotators = new Map();   // image index -> panel

// What the panel knows.
let steps = [];
let stepsOffset = 0;      // bytes of steps.jsonl already read
let requests = [];        // the open reviews the AI asked for, oldest first
let known = new Set();    // their ids, to notice a new one
let project = null;       // the project shown
const drafts = new Map(); // key -> pictures of the feedback being written
const used = new Set();   // keys whose form has something typed or rated
const preferred = new Set(); // requests the user opened although a draft is in work

// Feedback in work is kept apart: one draft for each request, and one for each
// project for what the user writes on their own.
const requestKey = (request) => 'request:' + request.id;
const projectKey = (name) => 'project:' + name;

function draftOf(key) {
  if (!drafts.has(key)) drafts.set(key, { images: [] });  // {title, source, annotated, marks, shapes}
  return drafts.get(key);
}

function inWork(key) {
  return used.has(key) || (drafts.has(key) && drafts.get(key).images.length > 0);
}

function requestsOf(name) {
  return requests.filter((request) => request.project === name);
}

// What is shown of a project: the review the AI waits for, unless the user is
// in the middle of writing feedback of their own.
function shownRequest(name) {
  const own = requestsOf(name);
  const chosen = own.find((request) => preferred.has(request.id));
  if (chosen) return chosen;
  return inWork(projectKey(name)) ? null : own[0] || null;
}

function shownKey(name) {
  const request = shownRequest(name);
  return request ? requestKey(request) : projectKey(name);
}

// The same rule as project_of in /opt/review-mcp/common.py.
function projectOf(file) {
  const full = path.normalize(file);
  if (full !== WORKSPACE && !full.startsWith(WORKSPACE + path.sep)) return null;
  let parts = path.relative(WORKSPACE, full).split(path.sep).filter(Boolean);
  let isFolder = false;
  try { isFolder = fs.statSync(full).isDirectory(); } catch { /* not there: a file */ }
  if (!isFolder) parts = parts.slice(0, -1);
  if (!parts.length || parts[0].startsWith('.')) return '';
  for (const markers of [['.git'], ['AGENTS.md', 'CLAUDE.md']]) {
    for (let end = parts.length; end > 0; end--) {
      const folder = path.join(WORKSPACE, ...parts.slice(0, end));
      if (markers.some((marker) => fs.existsSync(path.join(folder, marker)))) return parts.slice(0, end).join('/');
    }
  }
  return parts[0];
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
// State folder: steps, request, what is waiting for the AI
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
    let step;
    try { step = JSON.parse(line); } catch { continue; }      // skip a broken line
    if (step.project === undefined) {                         // written before steps had a project
      step.project = (step.paths || []).map(projectOf).find(Boolean) || null;
    }
    steps.push(step);
  }
  // A design that is not saved yet has no project: its steps belong to the
  // project the same session names next.
  const next = new Map();
  const count = new Map();
  const kept = [];
  for (const step of steps.reverse()) {
    if (step.project === null) step.project = next.has(step.session) ? next.get(step.session) : null;
    else next.set(step.session, step.project);
    const name = step.project || '';
    count.set(name, (count.get(name) || 0) + 1);
    if (count.get(name) <= MAX_STEPS) kept.push(step);
  }
  steps = kept.reverse();
  return true;
}

const names = (folder) => {
  try { return fs.readdirSync(folder).filter((name) => name.endsWith('.json')).sort(); } catch { return []; }
};

// {project: feedback items the AI has not fetched yet}
function waitingCounts() {
  const count = new Map();
  for (const name of names(OUTBOX)) {
    // the answer to a review the AI is still waiting for is picked up at once
    const asked = readJson(path.join(REQUESTS, name));
    if (asked && asked.until > Date.now() / 1000) continue;
    const item = readJson(path.join(OUTBOX, name));
    if (item) count.set(item.project || '', (count.get(item.project || '') || 0) + 1);
  }
  return count;
}

function readRequests() {
  const found = [];
  for (const name of names(REQUESTS)) {
    // Answered, here or in another window of the console?
    if (fs.existsSync(path.join(OUTBOX, name)) || fs.existsSync(path.join(DELIVERED, name))) continue;
    const request = readJson(path.join(REQUESTS, name));
    if (request && request.id) found.push({ ...request, project: request.project || '' });
  }
  return found;
}

function refresh() {
  const before = steps.length ? steps[steps.length - 1].id : null;
  readNewSteps();
  requests = readRequests();
  const fresh = requests.filter((request) => !known.has(request.id));
  known = new Set(requests.map((request) => request.id));
  // drafts of requests that are gone (answered elsewhere or replaced)
  for (const key of [...drafts.keys()]) {
    if (key.startsWith('request:') && !known.has(key.slice(8))) forget(key);
  }
  for (const request of fresh) {
    draftOf(requestKey(request)).images = (request.images || []).slice(0, MAX_IMAGES)
      .map((image) => ({ title: image.title || path.basename(image.path), source: image.path, annotated: null, marks: [] }));
  }

  const busy = project !== null && (requestsOf(project).some((request) => !fresh.includes(request)) || inWork(shownKey(project)));
  if (fresh.length) {
    // Do not take the user away from a review they are at.
    if (!busy) project = fresh[0].project;
    // Bring the panel up without taking the keyboard from what the user is typing.
    if (view) view.show(true);
    else vscode.commands.executeCommand('solidcraft.steps.focus').then(undefined, () => {});
    for (const request of fresh) {
      vscode.window.showInformationMessage(`${text('reviewWanted')} (${label(request.project)})`);
    }
  } else if (steps.length && steps[steps.length - 1].id !== before && !busy) {
    // Follow the work, as long as the project shown has nothing to review.
    const latest = steps[steps.length - 1].project || '';
    if (project === null || !openSteps(project).length) project = latest;
  }
  post();
}

function label(name) {
  return name || text('workspace');
}

// Up to when each project's steps are reviewed, and up to when they are
// cleared from the list: {reviewed: {project: time}, cleared: {project: time}}.
// A file, so that two windows of the console agree.
function reviewedFile() {
  const data = readJson(REVIEWED) || {};
  return { reviewed: data.reviewed || {}, cleared: data.cleared || {} };
}

function setReviewed(kind, name, time) {
  const data = reviewedFile();
  data[kind][name] = Math.max(data[kind][name] || 0, time);
  writeJsonAtomic(REVIEWED, data);
}

// The steps of a project that are in the list, each with `open`.
function stepsOf(name, data = reviewedFile()) {
  // reviewedUpTo: one mark for all projects, from before 0.2.0
  const since = Math.max(data.reviewed[name] || 0, context.globalState.get('reviewedUpTo', 0));
  return steps.filter((step) => (step.project || '') === name && step.time > (data.cleared[name] || 0))
    .map((step) => ({ ...step, open: step.time > since }));
}

function openSteps(name) {
  return stepsOf(name).filter((step) => step.open);
}

function post() {
  if (!view) return;
  const data = reviewedFile();
  const waiting = waitingCounts();
  const latest = new Map();
  for (const step of steps) latest.set(step.project || '', step.time);
  const all = new Set([...requests.map((request) => request.project), ...waiting.keys(),
    ...[...latest.keys()].filter((name) => stepsOf(name, data).length)]);
  for (const key of new Set([...drafts.keys(), ...used])) {
    if (key.startsWith('project:') && inWork(key)) all.add(key.slice(8));
  }
  if (project === null && all.size) {
    project = requests.length ? requests[0].project : [...all].sort((a, b) => (latest.get(b) || 0) - (latest.get(a) || 0))[0];
  }
  if (project !== null) all.add(project);
  const name = project || '';
  const request = shownRequest(name);
  const key = shownKey(name);

  view.badge = requests.length ? { value: requests.length, tooltip: text('reviewWanted') } : undefined;
  view.webview.postMessage({
    type: 'state',
    lang: vscode.env.language,
    key,
    project: name,
    projects: [...all].sort((a, b) => a.localeCompare(b)).map((entry) => ({
      name: entry, label: label(entry), requests: requestsOf(entry).length,
      open: stepsOf(entry, data).filter((step) => step.open).length,
    })),
    steps: stepsOf(name, data),
    request: request ? { id: request.id, summary: request.summary } : null,
    // reviews of this project that are not shown now
    more: requestsOf(name).length - (request ? 1 : 0),
    images: draftOf(key).images.map((image, index) => ({
      index,
      title: image.title,
      marked: Boolean(image.annotated),
      marks: image.marks.length,
      uri: view.webview.asWebviewUri(vscode.Uri.file(image.annotated || image.source)).toString() + '?v=' + Date.now(),
    })),
    waiting: waiting.get(name) || 0,
  });
}

// Drop a draft with the marked pictures it holds.
function forget(key) {
  for (const image of (drafts.get(key) || { images: [] }).images) {
    if (image.annotated) fs.rmSync(image.annotated, { force: true });
  }
  drafts.delete(key);
  used.delete(key);
}

const TEXT = {
  en: {
    reviewWanted: 'The AI asks for your review in the SolidCraft panel.',
    sent: 'Sent to the AI.',
    sentLater: 'Saved. Tell the AI in the chat, e.g. "see my feedback".',
    nothing: 'Rate a step, mark a picture or write a comment first.',
    captureFailed: 'Could not capture the view: ',
    tooMany: 'At most 6 pictures per feedback.',
    desktop: 'SolidCraft',
    workspace: 'Workspace',
    gone: 'This review is no longer open. Your marks and comments were not sent.',
  },
  de: {
    reviewWanted: 'Die KI bittet im SolidCraft-Panel um deine Bewertung.',
    sent: 'An die KI gesendet.',
    sentLater: 'Gespeichert. Schreib es der KI im Chat, z. B. „sieh dir meine Rückmeldung an“.',
    nothing: 'Erst einen Schritt bewerten, ein Bild markieren oder einen Kommentar schreiben.',
    captureFailed: 'Ansicht konnte nicht aufgenommen werden: ',
    tooMany: 'Höchstens 6 Bilder je Rückmeldung.',
    desktop: 'SolidCraft',
    workspace: 'Workspace',
    gone: 'Diese Bewertung ist nicht mehr offen. Deine Markierungen und Kommentare wurden nicht gesendet.',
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
  const roots = [context.extensionUri, vscode.Uri.file(STATE_DIR), vscode.Uri.file(WORKSPACE)];
  for (const folder of vscode.workspace.workspaceFolders || []) roots.push(folder.uri);
  return roots;
}

class StepsView {
  resolveWebviewView(webviewView) {
    view = webviewView;
    view.webview.options = { enableScripts: true, localResourceRoots: resourceRoots() };
    view.webview.html = page(view.webview, 'steps');
    view.webview.onDidReceiveMessage((message) => {
      if (message.type === 'ready') { used.clear(); post(); }   // a new page: its forms are empty
      else if (message.type === 'desktop') openDesktop();
      else if (message.type === 'capture') captureView();
      else if (message.type === 'annotate') openAnnotator(message.key, message.index);
      else if (message.type === 'remove') { draftOf(message.key).images.splice(message.index, 1); post(); }
      else if (message.type === 'project') { project = message.name; post(); }
      else if (message.type === 'used') { if (message.used) used.add(message.key); else used.delete(message.key); }
      else if (message.type === 'openRequest') {
        const waiting = requestsOf(message.project)[0];
        if (waiting) preferred.add(waiting.id);
        post();
      }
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
  // an editor tab shows the picture as it is, without the theme's colour
  const icon = (theme) => vscode.Uri.joinPath(context.extensionUri, 'media', `icon-${theme}.svg`);
  desktopPanel.iconPath = { light: icon('light'), dark: icon('dark') };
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

function openAnnotator(key, index) {
  const image = draftOf(key).images[index];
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
// with solidcraft-cli: which design is active, then its screenshot tool.
// Resolves to the path of the design, null if it was never saved.
// ---------------------------------------------------------------------------
function screenshot(file) {
  return new Promise((resolve, reject) => {
    // The app shows a design only to callers that may use its folder, so the
    // workspace is allowed too.
    const child = spawn('solidcraft-cli', ['mcp', '--allow-path', path.dirname(file), '--allow-path', WORKSPACE],
      { stdio: ['pipe', 'pipe', 'ignore'] });
    let buffer = '';
    let done = false;
    let design = null;
    const finish = (error) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      child.kill();
      error ? reject(error) : resolve(design);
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
          say({ id: 3, method: 'tools/call', params: { name: 'execute', arguments: { command: 'document.list', params: {} } } });
        } else if (reply.id === 3) {
          try {
            const list = JSON.parse(reply.result.content.find((part) => part.type === 'text').text);
            design = list.documents.find((entry) => entry.active).path;
          } catch { /* the picture is what counts */ }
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
      clientInfo: { name: 'solidcraft-panel', version: context.extension.packageJSON.version } } });
  });
}

async function captureView() {
  fs.mkdirSync(CAPTURES, { recursive: true });
  const file = path.join(CAPTURES, `view_${stamp()}.png`);
  let design;
  try {
    design = await vscode.window.withProgress({ location: { viewId: 'solidcraft.steps' } }, () => screenshot(file));
  } catch (error) {
    vscode.window.showErrorMessage(text('captureFailed') + error.message);
    return;
  }
  // The picture belongs to the project of the design it shows, whichever
  // project the panel was at.
  project = (design && projectOf(design)) || project || '';
  const key = shownKey(project);
  const images = draftOf(key).images;
  if (images.length >= MAX_IMAGES) {
    vscode.window.showWarningMessage(text('tooMany'));
    post();
    return;
  }
  images.push({ title: `View ${stamp().slice(11)}`, source: file, annotated: null, marks: [] });
  post();
  openAnnotator(key, images.length - 1);
}

// ---------------------------------------------------------------------------
// Send: a record in the project, and the answer for the AI in the outbox
// ---------------------------------------------------------------------------
// The message names what the user saw when they pressed the button: the draft
// (key), its project and the last step in the list (upTo).
function send(message) {
  const name = message.project;
  const request = requests.find((entry) => requestKey(entry) === message.key) || null;
  if (message.key.startsWith('request:') && (!request || readRequests().every((entry) => entry.id !== request.id))) {
    vscode.window.showWarningMessage(text('gone'));
    refresh();
    return;
  }
  const seen = openSteps(name).filter((step) => step.time <= message.upTo);
  const rated = seen
    .filter((step) => message.ratings[step.id])
    .map((step) => ({ id: step.id, server: step.server, title: step.title,
      rating: message.ratings[step.id].rating, comment: message.ratings[step.id].comment || '' }));
  const pictures = draftOf(message.key).images;
  const comment = (message.comment || '').trim();
  if (!request && !rated.length && !pictures.length && !comment) {
    vscode.window.showWarningMessage(text('nothing'));
    return;
  }

  const id = request ? request.id : String(Date.now());
  const home = path.join(WORKSPACE, name);
  const folder = path.join(fs.existsSync(home) ? home : WORKSPACE, 'reviews');   // the project may be gone
  fs.mkdirSync(folder, { recursive: true });
  const when = stamp();
  const images = pictures.map((image, index) => {
    const extension = path.extname(image.annotated || image.source) || '.png';
    const file = path.join(folder, `${when}_${index + 1}${extension}`);
    fs.copyFileSync(image.annotated || image.source, file);
    return { title: image.title, path: file, marks: image.marks };
  });

  const verdict = request ? (message.verdict === 'accept' ? 'accept' : 'rework') : null;
  const lines = [`# Review ${when.replace('_', ' ')}`, ''];
  if (request) lines.push(`Verdict: **${verdict}**`, '', '## Summary', '', request.summary, '');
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
      lines.push(`- ${mark.n ? mark.n + '. ' : ''}${mark.type}${mark.text ? ': ' + mark.text : ''} (${mark.color ? mark.color + ', ' : ''}at ${Math.round(mark.x * 100)} %, ${Math.round(mark.y * 100)} %)`);
    }
    lines.push('');
  });
  const record = path.join(folder, `${when}.md`);
  fs.writeFileSync(record, lines.join('\n'));

  fs.mkdirSync(OUTBOX, { recursive: true });
  writeJsonAtomic(path.join(OUTBOX, `${id}.json`), {
    id, time: Date.now() / 1000, kind: request ? 'review' : 'feedback', project: name,
    verdict, comment, steps: rated, images, record,
  });

  if (seen.length) setReviewed('reviewed', name, seen[seen.length - 1].time);
  vscode.window.showInformationMessage(request ? text('sent') : text('sentLater'));
  forget(message.key);
  if (view) view.webview.postMessage({ type: 'reset', key: message.key });
  refresh();
}

// ---------------------------------------------------------------------------
// Marked pictures of feedback that was never sent, e.g. before the page was
// reloaded. A day old, so that another window's work is left alone.
function removeOldDrafts() {
  let files = [];
  try { files = fs.readdirSync(DRAFT); } catch { return; }
  for (const name of files) {
    const file = path.join(DRAFT, name);
    if (fs.statSync(file).mtimeMs < Date.now() - 86400000) fs.rmSync(file, { force: true });
  }
}

// In a new browser VS Code keeps the chat's extension (part of code-server) switched off until
// somebody signs in to GitHub, and asks the Ollama extension for its models only once somebody
// wants them. Ollama models need no account, so both is done here at the start.
async function prepareOllamaChat() {
  const ollama = vscode.extensions.getExtension('ollama.ollama');
  if (!ollama || !vscode.lm) return;
  if (vscode.workspace.getConfiguration('chat').get('disableAIFeatures')) return;
  try {
    if (!vscode.extensions.getExtension('GitHub.copilot-chat')) {
      await vscode.commands.executeCommand('workbench.extensions.installExtension', 'GitHub.copilot-chat', { enable: true });
    }
    await ollama.activate();
    await vscode.lm.selectChatModels({ vendor: 'ollama-models' });
  } catch (error) {
    console.warn(`SolidCraft panel: could not prepare the chat for Ollama: ${error.message}`);
  }
}

function activate(extensionContext) {
  context = extensionContext;
  try {
    for (const folder of [REQUESTS, OUTBOX]) fs.mkdirSync(folder, { recursive: true });
    removeOldDrafts();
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
      // The list of the project shown; the file goes when no project has steps left.
      if (project !== null && steps.length) setReviewed('cleared', project, steps[steps.length - 1].time);
      const data = reviewedFile();
      if (steps.every((step) => step.time <= (data.cleared[step.project || ''] || 0))) {
        try { fs.writeFileSync(STEPS, ''); } catch { /* nothing to clear */ }
        steps = [];
        stepsOffset = 0;
      }
      post();
    }),
  );

  // The folder is watched; a slow poll covers file systems without events.
  let pending;
  const soon = () => { clearTimeout(pending); pending = setTimeout(refresh, 100); };
  try {
    const watcher = fs.watch(STATE_DIR, soon);
    const others = [REQUESTS, OUTBOX].map((folder) => fs.watch(folder, soon));
    context.subscriptions.push({ dispose: () => { watcher.close(); others.forEach((other) => other.close()); } });
  } catch { /* the poll below still works */ }
  const poll = setInterval(refresh, 3000);
  context.subscriptions.push({ dispose: () => clearInterval(poll) });
  refresh();

  prepareOllamaChat();
  if (vscode.workspace.getConfiguration('solidcraft').get('openDesktopOnStart', true)) {
    openDesktop().then(undefined, () => {});
  }
}

function deactivate() {}

module.exports = { activate, deactivate };
