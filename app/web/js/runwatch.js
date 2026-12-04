/* Background run tracking.
 *
 * Long operations stream their log in the background. Deploys, lifecycle
 * actions and repo queues keep a small bottom-left chip that stays out of the
 * way and raises the full log only when clicked.
 *
 * Updates are deliberately quiet: an update belongs to exactly one row in the
 * Updates table (and one pin row on the stack page), so it paints an inline
 * spinner next to that row's action button instead of stacking a popup for
 * every streamed line and another one when the run finishes. Clicking the
 * spinner opens the same live console the chip would.
 */

import { streamRun } from './api.js';
import { modalOpen, runModal, toast } from './ui.js';

const watches = new Map();
// host/stack/service -> inline watch, queried by the row that owns the action.
const inlineRuns = new Map();
// Stale /api/state snapshots can still say "running" after the SSE stream has
// already delivered its done event. Remember finished run ids for a couple of
// minutes so such a snapshot cannot adopt the same run (and raise the same
// popup) again.
const finishedRuns = new Map();
const FINISHED_TTL_MS = 2 * 60_000;
const INLINE_OK_VISIBLE_MS = 4000;
const INLINE_FAILED_VISIBLE_MS = 10 * 60_000;

function pruneFinished() {
  const now = Date.now();
  for (const [runId, expiry] of finishedRuns) {
    if (expiry <= now) finishedRuns.delete(runId);
  }
}

function rememberFinished(runId) {
  finishedRuns.set(runId, Date.now() + FINISHED_TTL_MS);
}

function targetKey(target) {
  if (!target?.host || !target?.stack) return '';
  return `${target.host}/${target.stack}/${target.service || ''}`;
}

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
      : watch.status === 'interrupted'
        ? 'interrupted'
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
  // The tracker owns the outcome notification for every run it watches; the
  // console is a second SSE reader and must not toast the same finish again.
  runModal(watch.ctx, watch.runId, watch.title, { quiet: true });
}

function notifyViews(watch) {
  if (!watch?.ctx || modalOpen()) return;
  // A background run must not replace a form the operator is still using.
  if (watch.ctx.isEditing?.()) return;
  try {
    watch.ctx.rerender?.();
  } catch (error) {
    console.error(error);
  }
}

function detachInline(watch) {
  if (!watch.inline || !watch.target) return;
  const key = targetKey(watch.target);
  if (inlineRuns.get(key) === watch) inlineRuns.delete(key);
}

function dismiss(watch, { notify = true } = {}) {
  if (!watch) return;
  if (watch.timer) clearTimeout(watch.timer);
  watch.timer = null;
  if (watch.ticker) clearInterval(watch.ticker);
  watch.ticker = null;
  watch.closeStream?.();
  watch.closeStream = null;
  watch.el?.remove();
  watch.el = null;
  watch.dismissed = true;
  detachInline(watch);
  if (watches.get(watch.runId) === watch) watches.delete(watch.runId);
  // Removing a chip does not change the page; only an inline row needs repaint.
  if (notify && watch.inline) notifyViews(watch);
}

function refreshAfterRun(watch) {
  watch.ctx?.refreshState?.({ force: true });
  // The monitor collects again after a run; one follow-up sample keeps a
  // just-updated row from sitting stale for a whole poll interval.
  setTimeout(() => watch.ctx?.refreshState?.({ force: true }), 2500);
}

function finish(watch, meta) {
  if (watch.finished) return;
  watch.finished = true;
  watch.closeStream?.();
  watch.closeStream = null;
  if (watch.ticker) clearInterval(watch.ticker);
  watch.ticker = null;
  const reported = meta?.status || 'failed';
  watch.status = reported === 'ok' ? 'ok' : reported;
  watch.endedAt = Number(meta?.finished) || Date.now() / 1000;
  rememberFinished(watch.runId);

  if (watch.inline) {
    // No toast on start or completion: the row's spinner is the whole status
    // surface. Keep the final state inline long enough to open the console
    // (success briefly, failure long enough to investigate).
    notifyViews(watch);
    refreshAfterRun(watch);
    const delay = watch.status === 'ok' ? INLINE_OK_VISIBLE_MS : INLINE_FAILED_VISIBLE_MS;
    watch.timer = setTimeout(() => dismiss(watch), delay);
    return;
  }

  paint(watch);
  const failed = watch.status !== 'ok';
  const detail = meta?.error ? ` — ${meta.error}` : '';
  toast(
    failed ? 'Run failed' : 'Run complete',
    failed ? 'err' : 'ok',
    `${watch.title}${detail}`,
    failed ? 9000 : 4200,
  );
  refreshAfterRun(watch);
  watch.timer = setTimeout(() => dismiss(watch), failed ? 30000 : 5000);
}

/**
 * Start tracking a run.
 * options: { started, announce, inline, target: { host, stack, service } }
 *
 * inline runs never raise a chip or a toast; the target row owns the UI.
 */
export function trackRun(ctx, runId, title = 'Run', options = {}) {
  if (!runId) return null;
  pruneFinished();
  if (finishedRuns.has(runId)) return null;
  const existing = watches.get(runId);
  if (existing) {
    if (!existing.inline) raise(existing);
    return existing;
  }
  const inline = Boolean(options.inline);
  const target = options.target || null;
  const watch = {
    ctx,
    runId,
    title: title || 'Run',
    status: options.status || 'running',
    phase: '',
    started: Number(options.started) || Date.now() / 1000,
    endedAt: Number(options.endedAt) || 0,
    finished: false,
    dismissed: false,
    inline,
    target,
    el: null,
    timer: null,
    ticker: null,
    closeStream: null,
  };
  if (inline && target) {
    const previous = inlineRuns.get(targetKey(target));
    if (previous && previous.runId !== runId) dismiss(previous, { notify: false });
  }
  watches.set(runId, watch);
  if (inline) {
    if (target) inlineRuns.set(targetKey(target), watch);
    notifyViews(watch);
  } else {
    watch.el = createChip(watch);
    root().appendChild(watch.el);
    paint(watch);
    watch.ticker = setInterval(() => paintClock(watch), 1000);
  }
  if (options.static) {
    // Nothing to stream: this run ended with the process that ran it.
    if (watch.ticker) clearInterval(watch.ticker);
    watch.ticker = null;
    paintClock(watch);
    return watch;
  }
  watch.closeStream = streamRun(runId, {
    onLines: (lines) => {
      for (const line of lines) {
        const text = String(line?.text || '');
        if (text.startsWith('>>')) watch.phase = text.replace(/^>>\s*/, '').slice(0, 52);
        if (text.startsWith('✓')) watch.phase = 'finishing';
      }
      if (!watch.inline) paint(watch);
    },
    onStatus: (status) => {
      if (status) watch.status = status;
    },
    onDone: (meta) => finish(watch, meta),
    onError: () => {
      // The run may still be alive; say the log dropped instead of pretending
      // the tracker is still receiving. The inline spinner waits for the state
      // poll to reconcile; a chip keeps its clock ticking either way.
      if (watch.status === 'running') {
        watch.phase = 'log stream dropped';
        if (!watch.inline) paint(watch);
      }
    },
  });
  if (!inline && options.announce !== false) {
    toast('Running in the background', 'ok', `${watch.title} — follow the chip to see the live log.`, 4200);
  }
  return watch;
}

/** The newest run for one update target, if any. Used to paint row controls. */
export function runForTarget(ctx, host, stack, service) {
  const key = `${host}/${stack}/${service || ''}`;
  const local = inlineRuns.get(key);
  if (local && !local.dismissed) {
    return { runId: local.runId, title: local.title, status: local.status, inline: true };
  }
  // Runs adopted from another tab (or started by the auto-update sweeper) are
  // only known from the console's run list until syncRuns() picks them up.
  const run = (ctx?.state?.runs || []).find((item) =>
    item?.status === 'running'
    && !finishedRuns.has(item.id)
    && item.kind === 'update'
    && item.host === host
    && (item.svc || item.stack) === stack
    && item.service === service);
  if (!run) return null;
  return { runId: run.id, title: run.title || `${host}/${stack} update`, status: run.status, inline: true };
}

/** Open a run's live console. Used by the inline spinner and failed marker. */
export function openRunLog(ctx, runId, title = 'Update') {
  runModal(ctx, runId, title, { quiet: true });
}

// Runs already adopted in this page, so a refresh of /api/state (which keeps
// reporting the interruption for the life of the process) cannot stack chips.
const adoptedInterrupted = new Set();

/**
 * Re-show the runs the previous console process left behind.
 *
 * A run lives in the console process, so quitting mid-run kills it.  The
 * record and its log survive on disk; paint them as chips so the work that was
 * cut off is visible instead of silently vanishing.
 */
export function adoptInterrupted(ctx, rows = []) {
  for (const run of Array.isArray(rows) ? rows : []) {
    if (!run?.id || adoptedInterrupted.has(run.id) || watches.has(run.id) || finishedRuns.has(run.id)) continue;
    adoptedInterrupted.add(run.id);
    const title = run.title || [run.kind, run.host].filter(Boolean).join(' on ') || 'Run';
    const watch = trackRun(ctx, run.id, title, {
      static: true,
      status: 'interrupted',
      started: run.started,
      endedAt: run.finished,
      announce: false,
    });
    if (watch && !watch.timer) {
      // Long enough to notice on the next launch, not forever.
      watch.timer = setTimeout(() => dismiss(watch), 30 * 60_000);
    }
  }
}

/**
 * Reconcile chips and inline rows with the run list the console reports.
 * Adopts runs started elsewhere (another tab, an auto-update, or before a page
 * reload) and retires rows whose run finished while its stream was unavailable.
 */
export function syncRuns(ctx, runs = []) {
  pruneFinished();
  const rows = Array.isArray(runs) ? runs : [];
  for (const run of rows) {
    if (!run?.id) continue;
    if (run.status !== 'running') {
      const watch = watches.get(run.id);
      if (watch && watch.status === 'running') finish(watch, run);
      continue;
    }
    if (watches.has(run.id) || finishedRuns.has(run.id)) continue;
    const inline = run.kind === 'update';
    const target = inline && run.service
      ? { host: run.host, stack: run.svc || run.stack, service: run.service }
      : null;
    if (inline && !target) continue; // old run with no target: nothing to paint
    const title = run.title || [run.host, run.svc].filter(Boolean).join('/') || run.kind || 'Run';
    trackRun(ctx, run.id, title, {
      started: run.started,
      announce: false,
      inline,
      target,
    });
  }
}
