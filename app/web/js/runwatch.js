/* Background run tracking.
 *
 * Long operations (updates above all) used to own a modal that also owned the
 * SSE stream: closing the popup killed the stream, so a slow pull looked like a
 * hang and the log was gone once dismissed.  Instead every run is tracked by a
 * small status chip that stays out of the way, keeps ticking while the run is
 * alive, and raises the full log only when it is clicked.
 */

import { streamRun } from './api.js';
import { runModal, toast } from './ui.js';

const watches = new Map();

function mmss(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
}

function root() {
  let node = document.getElementById('run-watch');
  if (!node) {
    node = document.createElement('div');
    node.id = 'run-watch';
    node.className = 'run-watch';
    node.setAttribute('role', 'status');
    node.setAttribute('aria-live', 'polite');
    node.setAttribute('aria-label', 'Running operations');
    document.body.appendChild(node);
  }
  return node;
}

function paint(watch) {
  const el = watch.el;
  if (!el) return;
  const running = watch.status === 'running';
  el.className = `run-chip ${running ? 'running' : watch.status === 'ok' ? 'ok' : 'bad'}`;
  el.title = running ? `${watch.title} — click to follow the live log` : `${watch.title} — click to read the log`;
  el.querySelector('.run-chip-title').textContent = watch.title;
  el.querySelector('.run-chip-phase').textContent = running
    ? watch.phase || 'starting…'
    : watch.status === 'ok'
      ? 'complete'
      : 'failed';
  el.querySelector('.run-chip-action').textContent = running ? 'Follow' : 'Log';
  paintClock(watch);
}

function paintClock(watch) {
  if (!watch.el) return;
  const end = watch.endedAt || Date.now() / 1000;
  watch.el.querySelector('.run-chip-clock').textContent = mmss(end - watch.started);
}

function createChip(watch) {
  const el = document.createElement('button');
  el.type = 'button';
  el.className = 'run-chip running';
  el.innerHTML = `<span class="run-chip-dot" aria-hidden="true"></span>
    <span class="run-chip-text">
      <span class="run-chip-title"></span>
      <span class="run-chip-meta"><span class="run-chip-phase"></span><span class="run-chip-sep">·</span><span class="run-chip-clock"></span></span>
    </span>
    <span class="run-chip-action" aria-hidden="true"></span>`;
  el.addEventListener('click', () => raise(watch));
  return el;
}

function raise(watch) {
  runModal(watch.ctx, watch.runId, watch.title);
}

function dismiss(watch) {
  if (watch.timer) clearTimeout(watch.timer);
  watch.timer = null;
  if (watch.ticker) clearInterval(watch.ticker);
  watch.ticker = null;
  watch.closeStream?.();
  watch.closeStream = null;
  watch.el?.remove();
  watch.el = null;
  watches.delete(watch.runId);
}

function finish(watch, meta) {
  if (watch.finished) return;
  watch.finished = true;
  watch.closeStream?.();
  watch.closeStream = null;
  if (watch.ticker) clearInterval(watch.ticker);
  watch.ticker = null;
  watch.status = (meta?.status || 'failed') === 'ok' ? 'ok' : meta?.status || 'failed';
  watch.endedAt = Date.now() / 1000;
  paint(watch);
  const failed = watch.status !== 'ok';
  const detail = meta?.error ? ` — ${meta.error}` : '';
  toast(
    failed ? 'Run failed' : 'Run complete',
    failed ? 'err' : 'ok',
    `${watch.title}${detail}`,
    failed ? 9000 : 4200,
  );
  watch.ctx?.refreshState?.({ force: true });
  // A run's finally block asks the monitor for a fresh sample, but that SSH
  // collection can finish just after this refresh. One follow-up sample keeps
  // a just-fixed drift badge from sitting stale for a whole poll interval.
  setTimeout(() => watch.ctx?.refreshState?.({ force: true }), 2500);
  watch.timer = setTimeout(() => dismiss(watch), failed ? 30000 : 5000);
}

/**
 * Start tracking a run in the background and show its status chip.
 * options: { started, announce }
 */
export function trackRun(ctx, runId, title = 'Run', options = {}) {
  if (!runId) return null;
  const existing = watches.get(runId);
  if (existing) {
    raise(existing);
    return existing;
  }
  const watch = {
    ctx,
    runId,
    title: title || 'Run',
    status: 'running',
    phase: '',
    started: Number(options.started) || Date.now() / 1000,
    endedAt: 0,
    finished: false,
    el: null,
    timer: null,
    ticker: null,
    closeStream: null,
  };
  watch.el = createChip(watch);
  root().appendChild(watch.el);
  paint(watch);
  watch.ticker = setInterval(() => paintClock(watch), 1000);
  watch.closeStream = streamRun(runId, {
    onLines: (lines) => {
      for (const line of lines) {
        const text = String(line?.text || '');
        if (text.startsWith('>>')) watch.phase = text.replace(/^>>\s*/, '').slice(0, 52);
        if (text.startsWith('✓')) watch.phase = 'finishing';
      }
      paint(watch);
    },
    onStatus: (status) => {
      if (status) watch.status = status;
    },
    onDone: (meta) => finish(watch, meta),
    onError: () => {
      // The run may still be alive; say the log dropped instead of pretending
      // the chip is still receiving. The clock keeps ticking either way.
      if (watch.status === 'running') {
        watch.phase = 'log stream dropped';
        paint(watch);
      }
    },
  });
  if (options.announce !== false) {
    toast('Running in the background', 'ok', `${watch.title} — follow the chip to see the live log.`, 4200);
  }
  return watch;
}

/**
 * Reconcile chips with the run list the console reports.
 * Adopts runs that started elsewhere (another tab, or before a page reload) and
 * retires chips whose run finished while its stream was unavailable.
 */
export function syncRuns(ctx, runs = []) {
  for (const run of runs) {
    if (!run?.id || run.status !== 'running' || watches.has(run.id)) continue;
    const title = run.title || [run.host, run.svc].filter(Boolean).join('/') || run.kind || 'Run';
    trackRun(ctx, run.id, title, { started: run.started, announce: false });
  }
  for (const watch of [...watches.values()]) {
    if (watch.status !== 'running') continue;
    const match = runs.find((run) => run?.id === watch.runId);
    if (match && match.status && match.status !== 'running') finish(watch, match);
  }
}
