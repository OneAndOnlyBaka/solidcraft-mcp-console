// SolidCraft panel for code-server.
//
//  - the SolidCraft desktop (Selkies, a port inside the container) as an editor tab
//  - the steps the AI takes in the CAD servers, as they happen
//  - review: rate the steps, mark places on pictures of the design, send it back
//  - motions: play what moves, mark single frames, move it in the app itself
//  - the app's window shows the design chosen here, as it is on disk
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
const os = require('os');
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
const MAX_IMAGES = 10;      // the AI's pictures and what the user adds
// The designs the panel loaded in the app, and which version of the file each time:
// {file: {state, backup, revision, time}}, see markLoaded.
const SHOWN = path.join(STATE_DIR, 'shown.json');
// The version of each design the user saw last: {project: {file: version}}.
const SEEN = path.join(STATE_DIR, 'seen.json');
// The window of the console that leads the app: {pid}, see takeLead.
const LEAD = path.join(STATE_DIR, 'lead.json');

let context;
let view;                 // the webview view, once resolved
let desktopPanel;
const annotators = new Map();   // image -> panel
const players = new Map();      // request id and motion index -> panel

// What the panel knows.
let steps = [];
let stepsOffset = 0;      // bytes of steps.jsonl already read
let requests = [];        // the open reviews the AI asked for, oldest first
let known = new Set();    // their ids, to notice a new one
let project = null;       // the project shown
let follow = true;        // go to the project the AI works on
let posted = '';          // the state the view has, to leave it alone if nothing changed
const drafts = new Map(); // key -> pictures of the feedback being written
const used = new Set();   // keys whose form has something typed or rated
const preferred = new Set(); // requests the user opened although a draft is in work
const passedOver = new Set(); // requests at which the user chose another design than the one asked about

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
  const last = steps.length ? steps[steps.length - 1] : null;
  readNewSteps();
  requests = readRequests();
  const fresh = requests.filter((request) => !known.has(request.id));
  known = new Set(requests.map((request) => request.id));
  // drafts of requests that are gone (answered elsewhere or replaced)
  for (const key of [...drafts.keys()]) {
    if (key.startsWith('request:') && !known.has(key.slice(8))) forget(key);
  }
  for (const request of fresh) {
    draftOf(requestKey(request)).images = (request.images || [])
      .map((image) => ({ title: image.title || path.basename(image.path), source: image.path, annotated: null, marks: [] }));
  }

  for (const [key, panel] of [...players]) {
    if (!known.has(key.split('#')[0])) panel.dispose();
  }

  // Do not take the user away from feedback they are writing, or from a review
  // the AI is waiting for right now.
  const now = Date.now() / 1000;
  const busy = project !== null && (inWork(shownKey(project))
    || requestsOf(project).some((request) => !fresh.includes(request) && request.until > now));
  const latest = last ? steps.slice(steps.findIndex((step) => step.id === last.id) + 1) : steps;
  const before = project;
  if (fresh.length) {
    // A project chosen by hand stays; the message then leads to the request.
    if (!busy && (follow || project === null)) project = fresh[0].project;
    // Bring the panel up without taking the keyboard from what the user is typing.
    if (view) view.show(true);
    else vscode.commands.executeCommand('solidcraft.steps.focus').then(undefined, () => {});
    for (const request of fresh) announce(request);
  } else if (latest.length && !busy && (follow || project === null)) {
    // Steps that belong to no project (looking up a command) lead nowhere.
    const step = [...latest].reverse().find((entry) => entry.project);
    if (step) project = step.project;
    else if (project === null) project = '';
  }
  // The window follows what the panel shows. A design that is only saved again is
  // not brought to the front for that: see checkFiles.
  const request = project === null ? null : shownRequest(project);
  if (started && (project !== before || designOf(project) !== inFront || fresh.includes(request))) showSoon();
  post();
}

function announce(request) {
  const shown = request.project === project && shownRequest(project) === request;
  vscode.window.showInformationMessage(`${text('reviewWanted')} (${label(request.project)})`, ...(shown ? [] : [text('goThere')]))
    .then((answer) => {
      if (!answer || !requests.some((entry) => entry.id === request.id)) return;
      preferred.add(request.id);
      goTo(request.project);
      vscode.commands.executeCommand('solidcraft.steps.focus').then(undefined, () => {});
    });
}

// ---------------------------------------------------------------------------
// The designs of the projects
// ---------------------------------------------------------------------------
// Scratch files of the scripts that build designs do not count, nor do copies
// from before a change and previews.
const scratch = (file) => /(^|[\\/])tmp(_[^\\/]*)?[\\/]/.test(path.relative(WORKSPACE, file));
const copied = (file) => /_(before|vor)_|_(preview|vorschau)(?![a-z])/i.test(path.basename(file));
const changedAt = (file) => { try { return fs.statSync(file).mtimeMs; } catch { return 0; } };

// {project: its designs}, looked up again after a few seconds.
let found = { time: 0, designs: new Map() };
function allDesigns() {
  if (Date.now() - found.time < 5000) return found.designs;
  const designs = new Map();
  const walk = (folder, depth) => {
    let entries = [];
    try { entries = fs.readdirSync(folder, { withFileTypes: true }); } catch { return; }
    const files = entries.filter((entry) => entry.isFile() && entry.name.endsWith('.sc') && !entry.name.startsWith('.'))
      .map((entry) => path.join(folder, entry.name));
    if (files.length) {
      const owner = projectOf(files[0]);
      designs.set(owner, [...(designs.get(owner) || []), ...files]);
    }
    if (depth === 0) return;
    for (const entry of entries) {
      if (entry.isDirectory() && !/^(\.|tmp$|tmp_|node_modules$|venv$|__pycache__$|reviews$)/.test(entry.name)) walk(path.join(folder, entry.name), depth - 1);
    }
  };
  walk(WORKSPACE, 5);
  found = { time: Date.now(), designs };
  return designs;
}

// The main design a project names in its notes, "Main file: `Box.sc`".
function mainDesign(name) {
  if (!name) return null;
  const folder = path.join(WORKSPACE, name);
  for (const notes of ['AGENTS.md', 'CLAUDE.md']) {
    let content = '';
    try { content = fs.readFileSync(path.join(folder, notes), 'utf8'); } catch { continue; }
    const named = /(?:Hauptdatei|Main file|Main design)[^`\n]*`([^`\n]+\.sc)`/i.exec(content);
    if (!named) continue;
    for (const base of [folder, WORKSPACE]) {
      const file = path.resolve(base, named[1]);
      if (file.startsWith(WORKSPACE + path.sep) && fs.existsSync(file)) return file;
    }
  }
  return null;
}

// Without a choice of the user: the main design, else the newest in the project's
// folder, else the newest below it.
function usualDesign(name) {
  const main = mainDesign(name);
  if (main || !name) return main;
  const all = allDesigns().get(name) || [];
  const newest = (files) => [...files].sort((a, b) => changedAt(b) - changedAt(a))[0];
  const top = all.filter((file) => path.dirname(file) === path.join(WORKSPACE, name));
  return newest(top.filter((file) => !copied(file))) || newest(all.filter((file) => !copied(file))) || newest(top) || null;
}

// The design to show for a project: the one a review is asked for (the usual one, if the
// request names none), the one the user chose, else the usual one. Not the one saved last: that may be a side part.
function designOf(name) {
  if (name === null) return null;
  const request = shownRequest(name);
  if (request && !passedOver.has(request.id)) {
    const asked = request.design && fs.existsSync(request.design) ? request.design : usualDesign(name);
    if (asked) return asked;
  }
  const chosen = context.globalState.get('designs', {})[name];
  return chosen && fs.existsSync(chosen) ? chosen : usualDesign(name);
}

function chooseDesign(name, file) {
  const request = shownRequest(name);
  if (request) passedOver.add(request.id);
  const chosen = { ...context.globalState.get('designs', {}) };
  if (file === mainDesign(name)) delete chosen[name];
  else chosen[name] = file;
  context.globalState.update('designs', chosen);
}

// The designs to choose from, the usual one first.
function choicesOf(name, shown) {
  const usual = usualDesign(name);
  const all = new Set((allDesigns().get(name) || []).filter((file) => !copied(file)).sort((a, b) => a.localeCompare(b)));
  return [...new Set([usual, ...all, shown])].filter(Boolean)
    .map((file) => ({ file, label: path.relative(path.join(WORKSPACE, name), file) }));
}

// Which designs of a project were written since the user last saw them? The one shown
// counts as seen. The first look at a project is where it starts from.
function changedDesigns(name, files, shown) {
  const all = readJson(SEEN) || {};
  const seen = {};
  for (const file of files) {
    const version = all[name] ? all[name][file] : versionOf(file);
    if (version) seen[file] = version;
  }
  if (shown && leads()) seen[shown] = versionOf(shown);
  if (JSON.stringify(seen) !== JSON.stringify(all[name])) writeJsonAtomic(SEEN, { ...all, [name]: seen });
  return new Set(files.filter((file) => file !== shown && seen[file] !== versionOf(file)));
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
    ...[...latest.keys()].filter((name) => stepsOf(name, data).length),
    ...[...allDesigns()].filter(([, files]) => files.some((file) => !copied(file))).map(([name]) => name)]);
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
  const design = designOf(name);
  const designs = choicesOf(name, design);
  const changed = changedDesigns(name, designs.map((entry) => entry.file), design);

  view.badge = requests.length ? { value: requests.length, tooltip: text('reviewWanted') } : undefined;
  const state = {
    type: 'state',
    follow,
    lang: vscode.env.language,
    key,
    project: name,
    projects: [...all].sort((a, b) => a.localeCompare(b)).map((entry) => ({
      name: entry, label: label(entry), requests: requestsOf(entry).length,
      open: stepsOf(entry, data).filter((step) => step.open).length,
    })),
    design,
    designs: designs.map((entry) => ({ ...entry, changed: changed.has(entry.file) })),
    steps: stepsOf(name, data),
    request: request ? { id: request.id, summary: request.summary } : null,
    motions: ((request && request.motions) || []).map((motion, index) => ({
      index, title: motion.title, frames: motion.frames.length, checked: motion.checked, collisions: motion.collisions.length,
      uri: view.webview.asWebviewUri(vscode.Uri.file(motion.frames[0].path)).toString(),
    })),
    // reviews of this project that are not shown now
    more: requestsOf(name).length - (request ? 1 : 0),
    images: draftOf(key).images.map((image, index) => ({
      index,
      title: image.title,
      marked: Boolean(image.annotated),
      marks: image.marks.length,
      uri: view.webview.asWebviewUri(vscode.Uri.file(image.annotated || image.source)).toString() + '?v=' + encodeURIComponent(key),
    })),
    waiting: waiting.get(name) || 0,
  };
  const now = JSON.stringify(state);
  if (now === posted) return;
  posted = now;
  view.webview.postMessage(state);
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
    tooMany: 'At most 10 pictures per feedback.',
    closed: 'SolidCraft is not running. Start it from the right-click menu of the desktop.',
    showFailed: 'Could not show the design in SolidCraft: ',
    noDesign: 'This project has no saved design yet.',
    unsaved: (name) => `${name} was changed in the workspace, but the SolidCraft window has unsaved changes to it. Load the file and lose them?`,
    unsavedMove: (name) => `${name} has unsaved changes in SolidCraft. Save or discard them there first, then the mechanism can be moved from here.`,
    reload: 'Load the file',
    goThere: 'Show',
    frame: (title, n, all) => `${title}, frame ${n} of ${all}`,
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
    tooMany: 'Höchstens 10 Bilder je Rückmeldung.',
    closed: 'SolidCraft läuft nicht. Starte es über das Rechtsklick-Menü des Desktops.',
    showFailed: 'Das Design konnte in SolidCraft nicht gezeigt werden: ',
    noDesign: 'Dieses Projekt hat noch kein gespeichertes Design.',
    unsaved: (name) => `${name} wurde im Workspace geändert, im SolidCraft-Fenster gibt es aber ungespeicherte Änderungen daran. Datei laden und diese verwerfen?`,
    unsavedMove: (name) => `${name} hat in SolidCraft ungespeicherte Änderungen. Speichere oder verwirf sie dort, dann lässt sich der Mechanismus von hier aus bewegen.`,
    reload: 'Datei laden',
    goThere: 'Anzeigen',
    frame: (title, n, all) => `${title}, Bild ${n} von ${all}`,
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
      takeLead();
      if (message.type === 'ready') { used.clear(); posted = ''; post(); }   // a new page: its forms are empty
      else if (message.type === 'desktop') { openDesktop(); showChosen({ quiet: true }); }
      else if (message.type === 'capture') captureView();
      else if (message.type === 'annotate') openAnnotator(message.key, message.index);
      else if (message.type === 'remove') { draftOf(message.key).images.splice(message.index, 1); post(); }
      else if (message.type === 'project') {
        // Chosen by hand: stay there, and show its design in the app.
        setFollow(false);
        goTo(message.name);
      }
      else if (message.type === 'design') {
        chooseDesign(message.project, message.file);
        goTo(message.project);
      }
      else if (message.type === 'show') { openDesktop(); goTo(message.project); }
      else if (message.type === 'follow') {
        setFollow(message.on);
        const step = follow && !inWork(shownKey(project || '')) && [...steps].reverse().find((entry) => entry.project);
        if (step && step.project !== project) goTo(step.project);
        else post();
      }
      else if (message.type === 'motion') openPlayer(message.key, message.index);
      else if (message.type === 'used') { if (message.used) used.add(message.key); else used.delete(message.key); }
      else if (message.type === 'openRequest') {
        const waiting = requestsOf(message.project)[0];
        if (waiting) preferred.add(waiting.id);
        post();
      }
      else if (message.type === 'send') send(message);
    });
    view.onDidDispose(() => { view = undefined; posted = ''; });
    view.onDidChangeVisibility(() => { if (view && view.visible) { posted = ''; post(); } });
  }
}

// Whether to go along with the AI, and if not, the project to stay at.
function setFollow(on) {
  follow = on;
  context.globalState.update('follow', on);
}

// Show a project the user asked for, here and in the app's window.
function goTo(name) {
  project = name;
  context.globalState.update('project', name);
  post();
  if (designOf(name)) showChosen();
  else {
    inFront = null;
    if (name) vscode.window.setStatusBarMessage(text('noDesign'), 5000);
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
// The running app, through a short MCP session of our own with solidcraft-cli
// ---------------------------------------------------------------------------
class AppClosed extends Error {}

class Session {
  constructor(folders = []) {
    this.waiting = new Map();
    this.next = 1;
    this.ended = null;
    // The app shows a design only to callers that may use its folder.
    const allowed = [WORKSPACE, ...folders].flatMap((folder) => ['--allow-path', folder]);
    this.child = spawn('solidcraft-cli', ['mcp', ...allowed], { stdio: ['pipe', 'pipe', 'ignore'] });
    this.child.on('error', (error) => this.end(error));
    this.child.on('exit', () => this.end(new Error('solidcraft-cli ended')));
    this.child.stdin.on('error', () => {});       // told by 'exit'
    this.child.stdout.setEncoding('utf8');
    let buffer = '';
    this.child.stdout.on('data', (chunk) => {
      buffer += chunk;
      let end;
      while ((end = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, end);
        buffer = buffer.slice(end + 1);
        let reply;
        try { reply = JSON.parse(line); } catch { continue; }
        const call = this.waiting.get(reply.id);
        if (!call || reply.method) continue;
        this.waiting.delete(reply.id);
        clearTimeout(call.timer);
        if (reply.error) call.reject(new Error(reply.error.message));
        else call.resolve(reply.result);
      }
    });
  }

  end(error) {
    if (this.ended) return;
    this.ended = error;
    for (const call of this.waiting.values()) { clearTimeout(call.timer); call.reject(error); }
    this.waiting.clear();
    this.child.kill();
  }

  say(message) { this.child.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n'); }

  request(method, params) {
    return new Promise((resolve, reject) => {
      if (this.ended) { reject(this.ended); return; }
      const id = this.next++;
      this.waiting.set(id, { resolve, reject, timer: setTimeout(() => this.end(new Error('timeout')), 60000) });
      this.say({ id, method, params });
    });
  }

  async start() {
    await this.request('initialize', { protocolVersion: '2025-06-18', capabilities: {},
      clientInfo: { name: 'solidcraft-panel', version: context.extension.packageJSON.version } });
    this.say({ method: 'notifications/initialized' });
    return this;
  }

  // The parts of a tool's reply; an error of the tool is thrown.
  async tool(name, args) {
    const result = await this.request('tools/call', { name, arguments: args });
    const content = (result && result.content) || [];
    const note = content.filter((part) => part.type === 'text').map((part) => part.text).join('\n');
    if (result.isError) throw new Error(note.slice(0, 300) || 'no reply');
    // Without the app the CLI works on, in a session nobody sees.
    if (/user cannot see this headless session/i.test(note)) throw new AppClosed(text('closed'));
    return content;
  }

  async command(id, params = {}, document = undefined) {
    const content = await this.tool('call_command', { id, params, ...(document ? { document } : {}) });
    for (const part of content) {
      try { return JSON.parse(part.text); } catch { /* a note */ }
    }
    return {};
  }
}

// One after the other: which design is active is the same for all of them.
let line = Promise.resolve();
function withApp(work, folders) {
  const run = line.then(async () => {
    const session = new Session(folders);
    try { return await work(await session.start()); } finally { session.end(new Error('done')); }
  });
  line = run.catch(() => {});
  return run;
}

// ---------------------------------------------------------------------------
// The design in the app's window
// ---------------------------------------------------------------------------
// The app does not notice when a file is written past it (solidcraft-cli, cp, mv,
// git), and opening it again only shows its tab. So the panel remembers which
// version of each file it loaded, and compares.
const SETTLED = 1500;               // ms without a change, before a file is loaded
const lastSame = new Map();         // file -> when it was last seen as loaded (ms)
const askedAbout = new Map();       // file -> the version the user was asked about

function versionOf(file) {
  try {
    const { ino, size, mtimeMs } = fs.statSync(file);
    return `${ino}:${size}:${mtimeMs}`;
  } catch { return null; }
}

function isSettled(file) {
  try {
    const { mtimeMs, ctimeMs } = fs.statSync(file);
    return Date.now() - Math.max(mtimeMs, ctimeMs) > SETTLED;
  } catch { return false; }
}

const loadedAs = (file) => {
  const entry = (readJson(SHOWN) || {})[file];
  return entry && entry.state ? entry : null;       // up to 0.4.0 only a time
};

function setLoaded(file, entry) {
  const all = readJson(SHOWN) || {};
  if (entry) all[file] = entry; else delete all[file];
  writeJsonAtomic(SHOWN, all);
}

// state, backup: read before the file was loaded, so that a change meanwhile shows.
const onDisk = (file) => ({ state: versionOf(file), backup: versionOf(file + '.bak'), time: Date.now() / 1000 });
async function markLoaded(app, file, disk) {
  const { revision } = await app.command('document.revision', {}, file);
  setLoaded(file, { ...disk, revision });
  lastSame.set(file, Date.now());
}

function isOutdated(file) {
  const loaded = loadedAs(file);
  return !loaded || loaded.state !== versionOf(file);
}

// Was it the app that wrote the file (saved in the window, or by the AI through the
// app)? Then the window is up to date, and loading would only lose the undo list.
// The app cannot be asked, but: the design was edited there, the app keeps the
// version before as .bak (cp and mv do not), and a run of solidcraft-cli, which
// does so too, is among the steps. Only for a change seen as it happened.
async function savedByApp(app, file) {
  const loaded = loadedAs(file);
  if (!loaded || Date.now() - (lastSame.get(file) || 0) > 10000) return false;
  if (loaded.backup === versionOf(file + '.bak')) return false;
  refresh();
  if (steps.some((step) => step.outside && step.design === file && step.time > loaded.time)) return false;
  const { revision } = await app.command('document.revision', {}, file);
  return revision !== loaded.revision;
}

// Load the design in front again if its file is another one now. Changes made in the
// window and not saved are only given up if the user says so (discard).
// Resolves to whether they stand in the way.
async function bringUpToDate(app, open, discard = false) {
  const file = open.path;
  if (!discard) {
    if (!isOutdated(file)) return false;
    const disk = onDisk(file);
    if (!disk.state) return false;                     // the file is gone
    if (await savedByApp(app, file)) { await markLoaded(app, file, disk); return false; }
    if (open.dirty) {
      if (loadedAs(file)) return true;
      await markLoaded(app, file, disk);               // opened by somebody else: watched from here on
      return false;
    }
  }
  const disk = onDisk(file);
  await app.command('file.revert_saved', {}, file);
  await markLoaded(app, file, disk);
  return false;
}

function askToLoad(file, again) {
  const version = versionOf(file);
  if (!again && askedAbout.get(file) === version) return;
  askedAbout.set(file, version);
  vscode.window.showWarningMessage(text('unsaved')(path.basename(file)), text('reload')).then((answer) => {
    if (answer) showDesign(file, { discard: true });
  });
}

// The console can be open in several browser windows, and the extension of a closed
// one runs on for hours. There is one app: only the window used last moves it by
// itself. A button works in every window, and makes it the one used last.
function takeLead() {
  if ((readJson(LEAD) || {}).pid !== process.pid) writeJsonAtomic(LEAD, { pid: process.pid });
}

function leads() {
  const { pid } = readJson(LEAD) || {};
  if (pid === process.pid) return true;
  try { process.kill(pid, 0); return false; } catch { takeLead(); return true; }     // the other one has ended
}

// Bring a design to the front of the app's window, as it is on disk.
//   atStart  not if the window shows something that is not saved
//   quiet    no message if the app is closed
// Resolves to whether the app could be reached.
async function showDesign(file, { quiet = false, atStart = false, discard = false } = {}) {
  if (live) await stopLive();
  let unsaved = false;
  try {
    await withApp(async (app) => {
      const list = await app.command('document.list');
      const active = list.documents.find((entry) => entry.active);
      if (!file || (atStart && active && active.dirty && !list.start_page)) return;
      const open = list.documents.find((entry) => entry.path === file);
      if (!open) {
        const disk = onDisk(file);
        await app.command('doc.open', { path: file, new_tab: true });
        await markLoaded(app, file, disk);
        return;
      }
      if (!open.active || list.start_page) await app.command('document.activate', { document_id: open.document_id });
      unsaved = await bringUpToDate(app, open, discard);
    });
  } catch (error) {
    if (!quiet) vscode.window.showWarningMessage(error instanceof AppClosed ? error.message : text('showFailed') + error.message);
    else if (!(error instanceof AppClosed)) console.warn(`SolidCraft panel: could not show ${file}: ${error.message}`);
    return false;
  }
  if (unsaved) askToLoad(file, !quiet);
  return true;
}

// Bring what the panel shows to the front of the window.
let started = false;
let inFront = null;         // the design last brought there
let showing;
function showChosen(options) {
  clearTimeout(showing);
  inFront = designOf(project);
  return showDesign(inFront, options);
}

// After the files have settled: a script may save several times in a row.
function showSoon(tries = 3) {
  clearTimeout(showing);
  inFront = designOf(project);
  showing = setTimeout(async () => {
    if (leads() && designOf(project) && !await showChosen({ quiet: true }) && tries > 1) showSoon(tries - 1);
  }, SETTLED);
}

// At the start of the console the window has an empty design. The app may still
// be starting, too.
async function showAtStart(tries = 12) {
  if (!leads()) return;
  if (await showChosen({ quiet: true, atStart: true }) || tries <= 1) return;
  setTimeout(() => showAtStart(tries - 1), 5000);
}

// The app was closed or crashed, and somebody started it again: its window is empty.
// It writes this file at every start.
const APP_START = path.join(os.homedir(), '.local/share/solidcraft/control/current.port');
let appStart = null;
function checkApp() {
  const now = versionOf(APP_START);
  if (!now || now === appStart) return;
  appStart = now;
  showAtStart();
}

// Every few seconds: were designs written that are open in the app? The one in front
// is loaded again. The app can only do that with the one in front, so the others
// follow when they get there, through the panel or with a click on their tab.
let checking = false;
async function checkFiles() {
  if (checking || live || !started || !leads()) return;
  const files = [];
  for (const [file, entry] of Object.entries(readJson(SHOWN) || {})) {
    if (!fs.existsSync(file)) setLoaded(file, null);
    else if (entry.state === versionOf(file)) lastSame.set(file, Date.now());
    else if (isSettled(file)) files.push(file);
  }
  if (!files.length) return;
  checking = true;
  try {
    let unsaved = null;
    await withApp(async (app) => {
      const list = await app.command('document.list');
      for (const file of files) {
        const open = list.documents.find((entry) => entry.path === file);
        if (!open) setLoaded(file, null);              // its tab was closed
        else if (open.active && !list.start_page) unsaved = await bringUpToDate(app, open) ? file : unsaved;
        else {
          const disk = onDisk(file);
          if (await savedByApp(app, file)) await markLoaded(app, file, disk);
        }
      }
    });
    if (unsaved) askToLoad(unsaved, false);
  } catch (error) {
    if (!(error instanceof AppClosed)) console.warn(`SolidCraft panel: could not load a changed design: ${error.message}`);
  }
  checking = false;
}

// ---------------------------------------------------------------------------
// Motions: a player in an editor tab
// ---------------------------------------------------------------------------
// live: the player that moves the mechanism in the app: {panel, session, design, study, step, busy}
let live = null;

function openPlayer(key, index) {
  const request = requests.find((entry) => requestKey(entry) === key);
  const motion = request && (request.motions || [])[index];
  if (!motion) return;
  const name = `${request.id}#${index}`;
  if (players.has(name)) { players.get(name).reveal(); return; }
  const panel = vscode.window.createWebviewPanel('solidcraft.motion', motion.title, vscode.ViewColumn.Active,
    { enableScripts: true, retainContextWhenHidden: true, localResourceRoots: resourceRoots() });
  players.set(name, panel);
  panel.webview.html = page(panel.webview, 'motion');
  panel.webview.onDidReceiveMessage(async (message) => {
    if (message.type === 'ready') {
      panel.webview.postMessage({
        type: 'motion', lang: vscode.env.language, title: motion.title, steps: motion.steps, checked: motion.checked,
        collisions: motion.collisions, design: Boolean(motion.design), study: motion.study !== null && Boolean(motion.design),
        frames: motion.frames.map((frame) => ({ ms: frame.ms, uri: panel.webview.asWebviewUri(vscode.Uri.file(frame.path)).toString() })),
      });
    } else if (message.type === 'mark') markFrame(key, motion, message.frame);
    else if (message.type === 'show') { openDesktop(); showDesign(motion.design); }
    else if (message.type === 'live') {
      if (!message.on) { if (live && live.panel === panel) stopLive(); }
      else if (!await startLive(panel, motion, message.step)) panel.webview.postMessage({ type: 'live', on: false });
    } else if (message.type === 'step' && live && live.panel === panel) moveLive(message.step);
  });
  panel.onDidDispose(() => {
    players.delete(name);
    if (live && live.panel === panel) stopLive();
  });
}

function markFrame(key, motion, frame) {
  const picture = motion.frames[frame];
  if (!picture || !requests.some((entry) => requestKey(entry) === key)) return;
  const images = draftOf(key).images;
  let index = images.findIndex((image) => image.source === picture.path);
  if (index < 0) {
    if (images.length >= MAX_IMAGES) { vscode.window.showWarningMessage(text('tooMany')); return; }
    const last = motion.frames.length - 1;
    index = images.push({
      title: text('frame')(motion.title, frame + 1, last + 1), source: picture.path, annotated: null, marks: [],
      motion: { title: motion.title, frame: frame + 1, frames: last + 1,
        ...(motion.study !== null ? { study: motion.study, step: Math.round(frame / last * motion.steps * 100) / 100 } : {}) },
    }) - 1;
    post();
  }
  openAnnotator(key, index);
}

// Move the mechanism in the app's window. motion.play with `preview` only shows a
// step, it does not change the design; loading the file again ends the preview.
// So this is not done to a design with unsaved changes.
async function startLive(panel, motion, step) {
  openDesktop();
  if (!await showDesign(motion.design)) return false;
  let session;
  try {
    session = await new Session().start();
    const list = await session.command('document.list');
    const open = list.documents.find((entry) => entry.path === motion.design);
    if (!open || open.dirty) {
      session.end(new Error('done'));
      if (open) vscode.window.showWarningMessage(text('unsavedMove')(path.basename(motion.design)));
      return false;
    }
  } catch (error) {
    if (session) session.end(error);
    vscode.window.showWarningMessage(error instanceof AppClosed ? error.message : text('showFailed') + error.message);
    return false;
  }
  if (![...players.values()].includes(panel)) { session.end(new Error('done')); return false; }   // closed meanwhile
  live = { panel, session, design: motion.design, study: motion.study, step: null, busy: null };
  moveLive(step);
  return true;
}

// Only the newest position counts: the app may be slower than the slider.
function moveLive(step) {
  const now = live;
  now.step = step;
  if (now.busy) return;
  now.busy = (async () => {
    try {
      while (now.step !== null && live === now) {
        const next = now.step;
        now.step = null;
        await now.session.command('motion.play', { study: now.study, step: next, preview: true, quiet: true }, now.design);
      }
    } catch (error) {
      vscode.window.showWarningMessage(text('showFailed') + error.message);
      now.busy = null;
      if (live === now) stopLive();
    }
    now.busy = null;
  })();
}

async function stopLive() {
  const was = live;
  if (!was) return;
  live = null;
  if (players.size && [...players.values()].includes(was.panel)) was.panel.webview.postMessage({ type: 'live', on: false });
  try {
    if (was.busy) await was.busy;
    const list = await was.session.command('document.list');
    const open = list.documents.find((entry) => entry.path === was.design);
    if (open && !open.dirty) {
      const disk = onDisk(was.design);
      await was.session.command('file.revert_saved', {}, was.design);
      await markLoaded(was.session, was.design, disk);
    }
  } catch { /* the app was closed */ }
  was.session.end(new Error('done'));
}

// ---------------------------------------------------------------------------
// Capture the current view of the running app: which design is active, then the
// screenshot tool. Resolves to the path of the design, null if it was never saved.
// ---------------------------------------------------------------------------
function screenshot(file) {
  return withApp(async (app) => {
    let design = null;
    const list = await app.command('document.list');
    try { design = list.documents.find((entry) => entry.active).path; } catch { /* the picture is what counts */ }
    const content = await app.tool('screenshot', { source: 'model', path: file, width: 1280, height: 800 });
    if (!fs.existsSync(file)) {
      const picture = content.find((part) => part.type === 'image');
      if (!picture) throw new Error('no picture');
      fs.writeFileSync(file, Buffer.from(picture.data, 'base64'));
    }
    return design;
  }, [path.dirname(file)]);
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
  inFront = designOf(project);           // leave the window at what was captured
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
  const motions = ((request && request.motions) || [])
    .map((motion, index) => ({ title: motion.title, path: motion.path, ...(message.motions || {})[index] }))
    .filter((motion) => motion.rating);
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
    return { title: image.title, path: file, marks: image.marks, ...(image.motion ? { motion: image.motion } : {}) };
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
  if (motions.length) {
    lines.push('## Motions', '');
    for (const motion of motions) {
      lines.push(`- ${motion.rating === 'good' ? 'good' : 'REJECTED'}: ${motion.title} (\`${path.relative(folder, motion.path)}\`)${motion.comment ? ' — ' + motion.comment : ''}`);
    }
    lines.push('');
  }
  images.forEach((image, index) => {
    lines.push(`## Picture ${index + 1}: ${image.title}`, '', `![${image.title}](${path.basename(image.path)})`, '');
    if (image.motion) {
      const { title, frame, frames, study, step } = image.motion;
      lines.push(`Frame ${frame} of ${frames} of the motion "${title}"${step === undefined ? '' : `, step ${step} of the study "${study}"`}`, '');
    }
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
    verdict, comment, steps: rated, motions, images, record,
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
  follow = context.globalState.get('follow', true);
  const last = context.globalState.get('project');
  if (!follow && last && fs.existsSync(path.join(WORKSPACE, last))) project = last;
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
  const poll = setInterval(() => { refresh(); checkApp(); checkFiles(); }, 3000);
  context.subscriptions.push({ dispose: () => clearInterval(poll) });
  takeLead();
  context.subscriptions.push(vscode.window.onDidChangeWindowState((state) => { if (state.focused) takeLead(); }));
  refresh();
  started = true;
  appStart = versionOf(APP_START);
  showAtStart();

  prepareOllamaChat();
  if (vscode.workspace.getConfiguration('solidcraft').get('openDesktopOnStart', true)) {
    openDesktop().then(undefined, () => {});
  }
}

function deactivate() { return stopLive(); }

module.exports = { activate, deactivate };
