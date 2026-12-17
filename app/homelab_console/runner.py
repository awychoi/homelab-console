"""Background runs: deploy, lifecycle, update, rollback.

Runs are streamed to the browser over SSE and persisted under ``.hlc/runs``.
A run is deliberately *not* the place where gates are decided: the HTTP layer
refuses destructive deploys without a fresh diff hash, and this layer checks
again before writing anything.
"""

from __future__ import annotations

import json
import logging
import secrets
import shlex
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from . import remote, stacks, updates, util
from .config import Settings
from .hosts import HostStore
from .monitor import FleetMonitor
from .secrets import verify_account
from .store import Store

log = logging.getLogger("hlc.runs")


class RunError(RuntimeError):
    pass


@dataclass
class Run:
    id: str
    kind: str
    host: str
    svc: str
    title: str
    service: str = ""
    status: str = "running"
    started: int = field(default_factory=util.now_ts)
    finished: int = 0
    error: str = ""
    result: dict[str, Any] = field(default_factory=dict)
    log_path: Path | None = None
    lines: list[dict[str, Any]] = field(default_factory=list)
    cond: threading.Condition = field(default_factory=threading.Condition)
    runner: Callable[["Run"], dict[str, Any]] | None = None

    def emit(self, text: str, level: str = "info") -> None:
        text = str(text)
        for chunk in text.splitlines() or [""]:
            entry = {"i": len(self.lines), "ts": util.now_ts(), "text": chunk, "level": level}
            with self.cond:
                self.lines.append(entry)
                if len(self.lines) > 5000:
                    del self.lines[:1000]
                    for index, item in enumerate(self.lines):
                        item["i"] = index
                self.cond.notify_all()
            if self.log_path:
                try:
                    with self.log_path.open("a", encoding="utf-8") as handle:
                        handle.write(f"{util.iso(entry['ts'])} {chunk}\n")
                except OSError:
                    pass

    def finish(self, status: str, error: str = "", result: dict[str, Any] | None = None) -> None:
        with self.cond:
            self.status = status
            self.finished = util.now_ts()
            self.error = error
            self.result = result or {}
            self.cond.notify_all()

    def public(self, since: int = 0) -> dict[str, Any]:
        with self.cond:
            lines = self.lines[since:]
            next_index = self.lines[-1]["i"] + 1 if self.lines else 0
            return {
                "id": self.id,
                "kind": self.kind,
                "host": self.host,
                "svc": self.svc,
                "service": self.service,
                "title": self.title,
                "status": self.status,
                "started": self.started,
                "started_iso": util.iso(self.started),
                "finished": self.finished,
                "finished_iso": util.iso(self.finished) if self.finished else "",
                "error": self.error,
                "result": self.result,
                "lines": lines,
                "next": next_index,
                "next_index": next_index,
            }

    def stream(self, since: int = 0) -> Iterator[dict[str, Any]]:
        index = max(0, since)
        while True:
            with self.cond:
                if index >= len(self.lines) and self.status == "running":
                    self.cond.wait(timeout=15)
                lines = self.lines[index:]
                index = len(self.lines)
                status = self.status
                payload = {
                    "status": status,
                    "error": self.error,
                    "result": self.result,
                    "next": index,
                    "lines": lines,
                }
            if lines:
                yield {"event": "lines", "data": payload}
            elif status != "running":
                yield {"event": "done", "data": payload}
                return
            else:
                yield {"event": "ping", "data": {"status": status, "next": index}}
            if status != "running":
                yield {"event": "done", "data": payload}
                return


@dataclass
class BatchItem:
    host: str
    stack: str
    service: str
    current: str
    latest: str
    status: str = "queued"
    run_id: str = ""
    error: str = ""

    def public(self) -> dict[str, Any]:
        return {
            "host": self.host,
            "stack": self.stack,
            "service": self.service,
            "current": self.current,
            "latest": self.latest,
            "status": self.status,
            "run_id": self.run_id,
            "error": self.error,
        }


@dataclass
class Batch:
    id: str
    scope: str
    host: str
    items: list[BatchItem]
    excluded: list[dict[str, Any]] = field(default_factory=list)
    status: str = "queued"
    created: int = field(default_factory=util.now_ts)
    started: int = 0
    finished: int = 0
    error: str = ""

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scope": self.scope,
            "host": self.host,
            "status": self.status,
            "created": self.created,
            "created_iso": util.iso(self.created),
            "started": self.started,
            "finished": self.finished,
            "finished_iso": util.iso(self.finished) if self.finished else "",
            "error": self.error,
            "excluded": self.excluded,
            "items": [item.public() for item in self.items],
            "completed": sum(1 for item in self.items if item.status in ("ok", "failed", "skipped")),
            "total": len(self.items),
        }


class TaskManager:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        host_store: HostStore,
        monitor: FleetMonitor,
    ):
        self.settings = settings
        self.store = store
        self.host_store = host_store
        self.monitor = monitor
        self.runs: dict[str, Run] = {}
        self.batches: dict[str, Batch] = {}
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- api
    def get(self, run_id: str) -> Run | None:
        with self._lock:
            return self.runs.get(run_id)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            runs = sorted(self.runs.values(), key=lambda run: run.started, reverse=True)[:limit]
            return [run.public(since=10**9) for run in runs]

    def _active_locked(self, host: str = "", svc: str = "") -> Run | None:
        """The active run that conflicts with the requested scope.

        Host lookups ignore ``svc``: every stack on that host shares one
        Docker daemon (and update cleanup prunes its content store), so only
        one host operation may run at a time.  Hostless runs such as the repo
        push queue also match because they may commit the same workspace
        files an update is editing.
        """
        for run in self.runs.values():
            if run.status != "running":
                continue
            if host:
                # Any stack on the host conflicts: Docker state is shared.
                if run.host and run.host != host:
                    continue
            elif svc and run.svc and run.svc != svc:
                continue
            return run
        return None

    def active_for(self, host: str = "", svc: str = "") -> Run | None:
        with self._lock:
            return self._active_locked(host, svc)

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for run in self.runs.values() if run.status == "running")

    def get_batch(self, batch_id: str) -> Batch | None:
        with self._lock:
            return self.batches.get(batch_id)

    def batch_active(self) -> bool:
        with self._lock:
            return any(batch.status in ("queued", "running") for batch in self.batches.values())

    def start(
        self,
        kind: str,
        fn: Callable[[Run], dict[str, Any]],
        *,
        host: str = "",
        svc: str = "",
        service: str = "",
        title: str = "",
        idle_for: tuple[str, str] | None = None,
    ) -> Run:
        run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        log_path = self.settings.runs_dir / f"{run_id}.log"
        util.ensure_dir(log_path.parent, 0o700)
        log_path.touch(exist_ok=True)
        try:
            log_path.chmod(0o600)
        except OSError:
            pass
        run = Run(
            id=run_id, kind=kind, host=host, svc=svc, service=service,
            title=title or kind, log_path=log_path,
        )
        with self._lock:
            if idle_for:
                active = self._active_locked(*idle_for)
                if active:
                    scope = (
                        f"{idle_for[0]}/{idle_for[1]}" if idle_for[1] else (idle_for[0] or "the fleet")
                    )
                    raise RunError(
                        f"a run is already active for {scope}: {active.id} — wait for it to finish"
                    )
            self.runs[run_id] = run
        self.store.start_run(run_id, kind, host, svc, str(log_path))
        thread = threading.Thread(target=self._execute, args=(run, fn), name=f"hlc-run-{run_id}", daemon=True)
        thread.start()
        return run

    def _execute(self, run: Run, fn: Callable[[Run], dict[str, Any]]) -> None:
        try:
            result = fn(run)
            run.finish("ok", result=result or {})
            self.store.finish_run(run.id, "ok", json.dumps(result or {})[:1800])
        except updates.UpdateError as exc:
            run.emit(f"✗ {exc}", "error")
            if getattr(exc, "rolled_back", False):
                run.emit("   compose files were rolled back", "warning")
            run.finish("failed", error=str(exc), result=getattr(exc, "details", {}) or {})
            self.store.finish_run(run.id, "failed", str(exc))
        except RunError as exc:
            # An expected refusal (nothing selected, nothing reclaimable), not
            # a bug: no traceback, just the reason in the run log.
            run.emit(f"✗ {exc}", "error")
            run.finish("failed", error=str(exc), result={})
            self.store.finish_run(run.id, "failed", str(exc))
        except Exception as exc:
            # Repo queue failures are expected partial results, not bugs; keep
            # the queue payload available to the UI while still failing the run.
            result_payload = getattr(exc, "run_result", None)
            if result_payload is None:
                log.exception("run %s failed", run.id)
                run.emit(f"✗ unexpected failure: {exc}", "error")
            else:
                run.emit(f"✗ {exc}", "error")
            run.finish("failed", error=str(exc), result=result_payload or {})
            self.store.finish_run(run.id, "failed", str(exc))
        finally:
            self.monitor.request_refresh()

    # ------------------------------------------------------------- deploy
    def deploy(
        self,
        host_alias: str,
        stack_name: str,
        action: str,
        plan_hash: str,
        approve: bool,
        *,
        dry_run: bool = False,
    ) -> Run:
        if action not in ("up", "pull", "sync"):
            raise RunError("deploy action must be up, pull or sync")
        if not str(plan_hash or "").strip():
            raise RunError("a reviewed plan hash is required before deploying")
        host = self.host_store.get(host_alias)
        if host.local:
            raise RunError("local deploys are not supported by the console")
        stack = stacks.get_stack(self.settings, host_alias, stack_name)

        def work(run: Run) -> dict[str, Any]:
            run.emit(f">> deploy {host_alias}/{stack_name} · {action}")
            plan = stacks.compute_plan(host, stack, self.settings.remote_root)
            if plan_hash and plan["hash"] != plan_hash:
                raise stacks.StackError("the diff changed since it was reviewed — review again")
            changes = plan["changes"]
            if changes:
                for change in changes:
                    run.emit(f"   {change.kind}: {change.path}")
            else:
                run.emit("   repo is already in sync with the host")
            if plan["destructive"] and not approve:
                raise stacks.StackError("destructive changes require explicit approval")
            if not changes and action != "down":
                run.emit("   nothing to push")
            run.emit(">> validating compose on the host (staging dir)")
            validation = stacks.validate_remote(host, stack.files, self.settings.remote_root)
            if not validation.get("ok"):
                raise stacks.StackError(f"compose validation failed: {validation.get('error')}")
            run.emit(f"   valid services: {', '.join(validation.get('services') or [])}")
            if dry_run:
                run.emit("   dry-run: stopping before any write")
                return {"dry_run": True, "changes": [change.path for change in changes]}

            if action in ("up", "pull", "sync"):
                run.emit(">> pushing files")
                push = stacks.push_files(host, stack_name, stack.files, self.settings.remote_root, base=stack.path)
                if push.get("repaired"):
                    run.emit("   repaired remote file ownership (a container had chowned the stack directory)")
                if not push.get("ok"):
                    raise stacks.StackError(f"push failed: {push.get('error')}")
                for rel in sorted(stack.files):
                    run.emit(f"   → {rel}")
            if action == "sync":
                run.emit("✓ files pushed (no compose action)")
                self.store.add_event("deploy", "success", f"{host_alias}/{stack_name}: files synced", host=host_alias, svc=stack_name)
                return {"pushed": len(stack.files), "action": action}

            if action == "pull":
                run.emit(">> docker compose pull")
                pulled = _stream_compose(
                    run,
                    host,
                    stack_name,
                    "pull",
                    self.settings.remote_root,
                    timeout=updates.PULL_TIMEOUT_S,
                    idle_timeout=updates.PULL_IDLE_TIMEOUT_S,
                )
                if pulled.returncode != 0:
                    raise stacks.StackError(f"docker compose pull failed (rc={pulled.returncode})")
            else:
                run.emit(">> docker compose up -d --remove-orphans")
                upped = _stream_compose(
                    run,
                    host,
                    stack_name,
                    "up",
                    self.settings.remote_root,
                    timeout=updates.RECREATE_TIMEOUT_S,
                    idle_timeout=updates.RECREATE_IDLE_TIMEOUT_S,
                )
                if upped.returncode != 0:
                    raise stacks.StackError(f"docker compose up failed (rc={upped.returncode})")

            run.emit(">> waiting for health")
            health = updates.wait_healthy(
                host, stack, self.settings.remote_root, run.emit,
                timeout=int(self.settings.get("health_timeout_s", 300)),
            )
            if not health.get("ok"):
                self.store.add_event(
                    "deploy", "warning",
                    f"{host_alias}/{stack_name}: deployed but health is not green ({updates.describe_health(health)})",
                    host=host_alias, svc=stack_name,
                )
                raise stacks.StackError(
                    f"deploy completed but health is not green: {updates.describe_health(health)}"
                )
            run.emit("✓ deploy complete")
            self.store.add_event(
                "deploy", "success", f"{host_alias}/{stack_name}: {action} deployed", host=host_alias, svc=stack_name
            )
            return {"pushed": len(stack.files), "action": action, "health": health}

        return self.start(
            "deploy", work, host=host_alias, svc=stack_name,
            title=f"deploy {host_alias}/{stack_name}",
            idle_for=(host_alias, ""),
        )

    # ----------------------------------------------------------- lifecycle
    def lifecycle(self, host_alias: str, stack_name: str, action: str) -> Run:
        if action not in ("restart", "down", "up"):
            raise RunError("lifecycle action must be restart, down or up")
        host = self.host_store.get(host_alias)
        stack = stacks.get_stack(self.settings, host_alias, stack_name)

        def work(run: Run) -> dict[str, Any]:
            run.emit(f">> {action} {host_alias}/{stack_name} (no file push)")
            run.emit(f"   $ docker compose {action}")
            result = stacks.compose(host, stack_name, action, self.settings.remote_root, timeout=180)
            _emit_result(run, result)
            if result.returncode != 0:
                raise stacks.StackError(f"docker compose {action} failed (rc={result.returncode})")
            if action in ("restart", "up"):
                health = updates.wait_healthy(
                    host, stack, self.settings.remote_root, run.emit,
                    timeout=int(self.settings.get("health_timeout_s", 300)),
                )
                if not health.get("ok"):
                    raise stacks.StackError(f"containers not healthy after {action}: {updates.describe_health(health)}")
            run.emit(f"✓ {action} complete")
            self.store.add_event(
                "lifecycle", "success", f"{host_alias}/{stack_name}: {action}", host=host_alias, svc=stack_name
            )
            return {"action": action}

        return self.start(
            "lifecycle", work, host=host_alias, svc=stack_name,
            title=f"{action} {host_alias}/{stack_name}",
            idle_for=(host_alias, ""),
        )

    # ------------------------------------------------------------- reclaim
    def reclaim(
        self,
        host_alias: str,
        images: list[str],
        *,
        build_cache: bool = False,
        stopped_containers: bool = False,
    ) -> Run:
        """Remove unused Docker data the user selected.

        The selection is re-checked against a fresh ``docker system df`` inside
        the run: an image that gained a container since the dialog was opened is
        skipped rather than deleted.  Docker would refuse it anyway, but the log
        should say why instead of surfacing a raw conflict.
        """
        host = self.host_store.get(host_alias)
        if host.local:
            raise RunError("the controller has no Docker to reclaim")
        active = self.active_for(host_alias, "")
        if active:
            raise RunError(f"{host_alias} already has a run in progress: {active.id} — wait for it to finish")

        def work(run: Run) -> dict[str, Any]:
            run.emit(f">> reclaim space on {host_alias}")
            before = remote.fetch_storage(host)
            unused = {item["id"]: item for item in before.get("unused_images") or []}
            chosen = [image for image in dict.fromkeys(images) if image in unused]
            for image in dict.fromkeys(images):
                if image not in unused:
                    run.emit(f"   skip {image[:19]} — in use or already removed", "warning")
            if not chosen and not build_cache and not stopped_containers:
                raise RunError("nothing to reclaim: every selected image is in use")

            if stopped_containers:
                run.emit(">> removing stopped containers")
                _emit_result(run, remote.remote_shell(host, "docker container prune -f", timeout=180))
            if build_cache:
                run.emit(">> pruning build cache")
                _emit_result(run, remote.remote_shell(host, "docker builder prune -f", timeout=300))

            failures = 0
            if chosen:
                estimate = sum(int(unused[image]["size"]) for image in chosen)
                run.emit(f">> removing {len(chosen)} unused image(s), about {util.human_bytes(estimate)}")
                # Remove by tag reference: Docker refuses `docker rmi <id>`
                # for an image still tagged in more than one repository, which
                # is how multi-tag images (:2.33.2 + :latest + :lts) survive.
                # A dangling image has no refs, so it falls back to its id.
                arguments: list[str] = []
                for image in chosen:
                    arguments.extend(unused[image].get("refs") or [image])
                # Small batches: one stubborn image should not hide the rest.
                for index in range(0, len(arguments), 20):
                    batch = arguments[index:index + 20]
                    run.emit("   $ docker rmi " + " ".join(entry[:19] for entry in batch))
                    result = remote.remote_shell(
                        host, "docker rmi " + " ".join(shlex.quote(entry) for entry in batch), timeout=600
                    )
                    _emit_result(run, result)
                    if result.returncode != 0:
                        failures += 1

            after = remote.fetch_storage(host)
            freed = max(0, int(before.get("total_size") or 0) - int(after.get("total_size") or 0))
            remaining = int(after.get("reclaimable") or 0)
            if failures and not freed:
                raise RunError("no space was reclaimed; see the log for the failing image(s)")
            run.emit(f"✓ reclaimed {util.human_bytes(freed)} · {util.human_bytes(remaining)} still reclaimable")
            self.store.add_event(
                "maintenance", "success", f"{host_alias}: reclaimed {util.human_bytes(freed)}", host=host_alias
            )
            return {
                "host": host_alias,
                "freed": freed,
                "remaining": remaining,
                "images": len(chosen),
                "failures": failures,
            }

        return self.start(
            "reclaim", work, host=host_alias, title=f"reclaim space on {host_alias}", idle_for=(host_alias, "")
        )

    # -------------------------------------------------------------- update
    def update(
        self,
        host_alias: str,
        stack_name: str,
        service: str,
        action: str,
        *,
        acknowledge: bool = False,
        automatic: bool = False,
        review_hash: str = "",
        _bulk: bool = False,
    ) -> Run:
        if not _bulk and self.batch_active():
            raise RunError("a bulk update queue is active; wait for it to finish")
        host = self.host_store.get(host_alias)
        stack = stacks.get_stack(self.settings, host_alias, stack_name)

        def work(run: Run) -> dict[str, Any]:
            state = self.monitor.state()
            host_state = next((item for item in state.get("hosts", []) if item["alias"] == host_alias), None)
            data = (host_state or {}).get("data") or {}
            remote_hashes = (data.get("stack_files") or {}).get(stack_name)
            runtime = stacks.stack_runtime(stack, data.get("containers") or [], remote_hashes)
            targets = updates.build_targets(
                stack, runtime, self.monitor.releases, host_arch=str(data.get("arch") or "")
            )
            target = next((item for item in targets if item["service"] == service), None)
            if target is None:
                raise updates.UpdateError(f"no update target found for {stack_name}/{service}")
            if review_hash and updates.review_hash(target, action) != review_hash:
                raise updates.UpdateError(
                    "the update target changed since it was reviewed — refresh the updates view"
                )
            if automatic:
                if target.get("safety", {}).get("level") == "critical":
                    raise updates.UpdateError("critical stacks are never auto-updated")
                if runtime.get("status") != "up":
                    raise updates.UpdateError(f"stack is not healthy ({runtime.get('status')}); auto-update skipped")
                run.emit("   automatic policy triggered this update")
            result = updates.perform_update(
                self.settings, self.store, host, stack, target,
                action=action, log=run.emit, acknowledge=acknowledge,
            )
            policy = self.store.policy(host_alias, stack_name)
            if policy:
                self.store.mark_policy_attempt(
                    host_alias, stack_name, str(target.get("latest") or ""), applied=True
                )
            return result

        run = self.start(
            "update", work, host=host_alias, svc=stack_name, service=service,
            title=f"update {host_alias}/{stack_name}",
            idle_for=(host_alias, ""),
        )
        if self.store.policy(host_alias, stack_name):
            self.store.mark_policy_attempt(host_alias, stack_name, "", applied=False)
        return run

    # --------------------------------------------------------- bulk updates
    def start_bulk(self, scope: str, host_alias: str = "") -> Batch:
        """Queue eligible updates sequentially, stopping at the first failure."""
        if scope not in ("fleet", "host"):
            raise RunError("bulk scope must be fleet or host")
        if self.batch_active():
            raise RunError("a bulk update queue is already active")
        if self.active_count():
            raise RunError("a run is already active; wait for it to finish before queueing")
        state = self.monitor.state()
        if state.get("warming_up"):
            raise RunError("fleet state is still warming up")
        if scope == "host":
            if not host_alias:
                raise RunError("host is required for a host-scoped queue")
            target_host = self.host_store.get(host_alias)
            if target_host.local:
                raise RunError("local stacks cannot be updated this way")

        host_rows = {
            str(host.get("alias")): host
            for host in (state.get("hosts") or [])
        }
        host_order = {
            str(host.get("alias")): index
            for index, host in enumerate(state.get("hosts") or [])
        }
        eligible: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()
        for target in state.get("updates") or []:
            if "update" not in (target.get("actions") or []):
                continue
            if scope == "host" and target.get("host") != host_alias:
                continue
            key = (str(target.get("host")), str(target.get("stack")), str(target.get("service")))
            if key in seen:
                continue
            seen.add(key)
            host_name = str(target.get("host"))
            if (target.get("safety") or {}).get("level") == "critical":
                excluded.append({
                    "host": host_name,
                    "stack": target.get("stack"),
                    "service": target.get("service"),
                    "latest": target.get("latest"),
                    "reason": "critical stack — apply individually after a database dump",
                })
                continue
            if host_rows.get(host_name, {}).get("online") is False:
                excluded.append({
                    "host": host_name,
                    "stack": target.get("stack"),
                    "service": target.get("service"),
                    "latest": target.get("latest"),
                    "reason": "host is offline",
                })
                continue
            try:
                host = self.host_store.get(host_name)
            except Exception:
                continue
            if host.local:
                continue
            eligible.append(target)
        if not eligible:
            if excluded:
                reasons = sorted({str(item.get("reason") or "not eligible") for item in excluded})
                raise RunError(f"no eligible updates — {'; '.join(reasons)}")
            raise RunError("no updates are available in this scope")

        eligible.sort(key=lambda item: (
            host_order.get(str(item.get("host")), 99),
            str(item.get("stack")),
            str(item.get("service")),
        ))
        items = [
            BatchItem(
                host=str(target.get("host")),
                stack=str(target.get("stack")),
                service=str(target.get("service")),
                current=str(target.get("current_display") or target.get("current") or ""),
                latest=str(target.get("latest") or ""),
            )
            for target in eligible
        ]
        batch = Batch(
            id=f"bulk-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}",
            scope=scope,
            host=host_alias,
            items=items,
            excluded=excluded,
        )
        with self._lock:
            self.batches[batch.id] = batch
        self.store.add_event(
            "bulk-update", "info",
            f"queued {len(items)} update(s) · {scope}" + (f" · {host_alias}" if scope == "host" else ""),
            host=host_alias if scope == "host" else "",
        )
        thread = threading.Thread(
            target=self._run_batch, args=(batch,), name=f"hlc-{batch.id}", daemon=True
        )
        thread.start()
        return batch

    def _run_batch(self, batch: Batch) -> None:
        with self._lock:
            batch.status = "running"
            batch.started = util.now_ts()
        for item in batch.items:
            if batch.error:
                item.status = "skipped"
                continue
            with self._lock:
                item.status = "running"
            try:
                run = self.update(
                    item.host, item.stack, item.service, "update", _bulk=True
                )
            except Exception as exc:
                item.status = "failed"
                item.error = str(exc)
                batch.status = "failed"
                batch.error = f"{item.host}/{item.stack}: {exc}"
                break
            item.run_id = run.id
            deadline = time.time() + 3600
            with run.cond:
                while run.status == "running" and time.time() < deadline:
                    run.cond.wait(timeout=5)
            if run.status != "ok":
                item.status = "failed"
                item.error = run.error or "update did not finish successfully"
                batch.status = "failed"
                batch.error = f"{item.host}/{item.stack}: {item.error}"
                break
            item.status = "ok"
        for item in batch.items:
            if item.status == "queued":
                item.status = "skipped"
        with self._lock:
            batch.status = "ok" if all(item.status == "ok" for item in batch.items) else "failed"
            batch.finished = util.now_ts()
        if batch.status == "ok":
            self.store.add_event(
                "bulk-update", "success",
                f"{len(batch.items)} update(s) completed sequentially",
                host=batch.host if batch.scope == "host" else "",
            )
        else:
            self.store.add_event(
                "bulk-update", "error", batch.error or "bulk update failed",
                host=batch.host if batch.scope == "host" else "",
            )
        self.monitor.request_refresh()

    def rollback(self, host_alias: str, stack_name: str, snapshot_id: str) -> Run:
        host = self.host_store.get(host_alias)
        stack = stacks.get_stack(self.settings, host_alias, stack_name)

        def work(run: Run) -> dict[str, Any]:
            return updates.rollback_to_snapshot(
                self.settings, self.store, host, stack, snapshot_id, run.emit
            )

        return self.start(
            "rollback", work, host=host_alias, svc=stack_name,
            title=f"rollback {host_alias}/{stack_name}",
            idle_for=(host_alias, ""),
        )

    # ------------------------------------------------------------- secrets
    def rotate(self, host_alias: str, stack_name: str, rotation) -> Run:
        host = self.host_store.get(host_alias)
        if host.local:
            raise RunError("local stacks cannot be rotated")
        spec = rotation.spec

        def work(run: Run) -> dict[str, Any]:
            rotate_secret(self.settings, self.store, run, host, host_alias, stack_name, rotation)
            return {"key": spec.key, "file": spec.file, "mechanism": spec.mechanism}

        return self.start(
            "secrets", work, host=host_alias, svc=stack_name,
            title=f"rotate {spec.key} on {host_alias}/{stack_name}",
            idle_for=(host_alias, ""),
        )

    # -------------------------------------------------------- auto updates
    def auto_sweep(self) -> str | None:
        """Start at most one auto-update; called by the app service loop."""
        if not self.settings.get("auto_update_enabled", False):
            return None
        if self.batch_active() or self.active_count():
            return None
        state = self.monitor.state()
        if state.get("warming_up"):
            return None
        for policy in self.store.policies():
            if policy.get("mode") != "auto" or policy.get("host") == "":
                continue
            host_alias, stack_name = policy["host"], policy["svc"]
            host = next((item for item in state.get("hosts", []) if item["alias"] == host_alias), None)
            if not host or not host.get("online"):
                continue
            stack_state = next(
                (item for item in state.get("stacks", []) if item["host"] == host_alias and item["name"] == stack_name),
                None,
            )
            if not stack_state or stack_state["runtime"].get("status") != "up":
                continue
            if stack_state["runtime"].get("sync", {}).get("state") == "drift":
                continue
            target = next((item for item in stack_state.get("updates") or [] if item.get("actions")), None)
            if target is None:
                continue
            if target["safety"]["level"] == "critical":
                continue
            if policy.get("last_attempt_ts") and util.now_ts() - policy["last_attempt_ts"] < 6 * 3600:
                continue
            if policy.get("last_applied_version") == target.get("latest"):
                continue
            try:
                run = self.update(
                    host_alias, stack_name, target["service"],
                    "update", acknowledge=False, automatic=True,
                )
            except Exception as exc:
                log.warning("auto-update failed to start for %s/%s: %s", host_alias, stack_name, exc)
                continue
            self.store.mark_policy_attempt(host_alias, stack_name, str(target.get("latest") or ""), applied=False)
            self.store.add_event(
                "update", "info",
                f"auto-update started: {host_alias}/{stack_name} → {target.get('latest')}",
                host=host_alias, svc=stack_name, run_id=run.id,
            )
            return run.id
        return None


def _service_port(stack, service: str) -> int:
    """The container port copyparty listens on, from the compose mapping."""
    for item in getattr(stack, "services", None) or []:
        if item.name != service:
            continue
        for port in item.ports:
            if port.get("protocol") != "tcp":
                continue
            value = str(port.get("container_port") or "")
            if value.isdigit() and 0 < int(value) < 65536:
                return int(value)
    return 3923


def _push_and_restart(settings, run: Run, host, host_alias: str, stack_name: str, spec, files: dict[str, str]) -> None:
    """Push the rotated file and restart so the new credential is live."""
    stack = stacks.get_stack(settings, host_alias, stack_name)
    run.emit(f">> pushing {', '.join(sorted(files))} to {host_alias}")
    push = stacks.push_files(host, stack_name, files, settings.remote_root, base=stack.path)
    if not push.get("ok"):
        raise stacks.StackError(f"push failed: {push.get('error')}")
    # accounts files are read at startup, so the container must restart; .env
    # changes need compose to recreate with the new environment.
    action = "restart" if spec.mechanism == "copyparty-accounts" else "recreate"
    run.emit(f">> docker compose {action}")
    result = stacks.compose(host, stack_name, action, settings.remote_root, timeout=300)
    _emit_result(run, result)
    if result.returncode != 0:
        raise stacks.StackError(f"docker compose {action} failed (rc={result.returncode})")
    run.emit(">> waiting for health")
    health = updates.wait_healthy(
        host, stack, settings.remote_root, run.emit,
        timeout=int(settings.get("health_timeout_s", 300)),
    )
    if not health.get("ok"):
        raise stacks.StackError(f"containers not healthy: {updates.describe_health(health)}")


def rotate_secret(settings, store, run: Run, host, host_alias: str, stack_name: str, rotation) -> None:
    """Snapshot, write, push, restart and verify; restore the old value on failure."""
    spec = rotation.spec
    run.emit(f">> rotate {spec.key} on {host_alias}/{stack_name} ({spec.mechanism})")
    stack = stacks.get_stack(settings, host_alias, stack_name)
    snapshot = updates.create_snapshot(
        settings,
        stack,
        {
            "host": host_alias,
            "stack": stack_name,
            "service": spec.service,
            "key": spec.key,
            "mechanism": spec.mechanism,
        },
        "rotate",
    )
    snapshot_id = str(snapshot.get("id") or "")
    run.emit(f"   recovery snapshot {snapshot_id}".rstrip())
    written = False
    try:
        stacks.write_file(
            settings, host_alias, stack_name, spec.file, rotation.new_content,
            base_hash=rotation.base,
        )
        written = True
        run.emit(f"   wrote {spec.file}")
        _push_and_restart(
            settings, run, host, host_alias, stack_name, spec,
            {spec.file: rotation.new_content},
        )
        if spec.mechanism == "copyparty-accounts":
            run.emit(">> verifying the new login")
            verify_account(
                host, stack_name, spec.service, rotation.secret,
                settings.remote_root, port=_service_port(stack, spec.service),
            )
            run.emit("   login ok")
    except Exception:
        try:
            current = stacks.get_stack(settings, host_alias, stack_name).files.get(spec.file)
        except Exception:
            current = None
        if current != rotation.new_content:
            if written:
                run.emit("!! the secret file changed during the rotation; leaving it for review")
                store.add_event(
                    "secrets", "error",
                    f"{host_alias}/{stack_name}: rotation of {spec.key} failed and the file changed; "
                    f"recovery snapshot {snapshot_id or 'unknown'}",
                    host=host_alias, svc=stack_name,
                )
            else:
                run.emit("!! rotation stopped before writing — nothing to restore")
            raise
        # The file is on the new value (or write_file landed it before
        # raising), so a rollback is both safe and necessary.
        run.emit("!! rotation failed — restoring the previous credential")
        try:
            stacks.write_file(
                settings, host_alias, stack_name, spec.file, rotation.old_content,
                base_hash=util.sha256_text(rotation.new_content),
            )
            _push_and_restart(
                settings, run, host, host_alias, stack_name, spec,
                {spec.file: rotation.old_content},
            )
            run.emit("   previous credential restored and healthy")
            store.add_event(
                "secrets", "warning",
                f"{host_alias}/{stack_name}: rotation of {spec.key} failed and was rolled back",
                host=host_alias, svc=stack_name,
            )
        except Exception as restore_exc:
            run.emit(f"!! restore failed as well: {restore_exc}")
            store.add_event(
                "secrets", "error",
                f"{host_alias}/{stack_name}: rotation of {spec.key} failed and the restore failed; "
                f"recovery snapshot {snapshot_id or 'unknown'}",
                host=host_alias, svc=stack_name,
            )
        raise
    run.emit(f"✓ rotated {spec.key}")
    store.add_event(
        "secrets", "success", f"{host_alias}/{stack_name}: rotated {spec.key}", host=host_alias, svc=stack_name
    )


def _fmt_elapsed(seconds: float) -> str:
    total = int(max(0.0, seconds))
    return f"{total}s" if total < 60 else f"{total // 60}m{total % 60:02d}s"


def _stream_compose(
    run: Run,
    host,
    stack_name: str,
    action: str,
    remote_root: str,
    *,
    timeout: float,
    idle_timeout: float | None = None,
):
    """Run a compose pull/up, echoing progress and a heartbeat into the run."""

    def line(text: str) -> None:
        run.emit("   " + text.strip()[:600])

    def beat(seconds: float) -> None:
        run.emit(f"   … {action} — {_fmt_elapsed(seconds)} elapsed, still working")

    return stacks.compose_streamed(
        host,
        stack_name,
        action,
        remote_root,
        on_line=line,
        timeout=timeout,
        idle_timeout=idle_timeout,
        heartbeat=20.0,
        on_heartbeat=beat,
    )


def _emit_result(run: Run, result) -> None:
    output = ((result.stdout or "") + (result.stderr or "")).strip()
    seen: set[str] = set()
    for line in output.splitlines():
        text = line.strip()
        if text and text not in seen:
            seen.add(text)
            run.emit("   " + text[:600])
