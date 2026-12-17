# Troubleshooting

Start with the read-only checks, then use the symptom table. The console keeps
logs on disk; they usually say more than the UI banner.

## First checks

```sh
./hlc doctor                  # repo, tools, hosts.json, keys, SSH, port
./hlc status                  # one-shot fleet snapshot
./hlc check-releases          # upstream checks with errors
```

- Native app sidecar log: `~/Library/Logs/Homelab Console/sidecar.log`
- Workspace log: `<workspace>/.hlc/logs/console.log`
- Run logs: `<workspace>/.hlc/runs/*.log`
- The backend binds loopback and requires its per-process token; open the URL
  printed by `./hlc`, not the port by hand from another machine.

## Common symptoms

| Symptom | Check |
|---|---|
| `python3` is missing or older than 3.10 | Install a current Python and create `.venv`; `./hlc` prefers it. |
| Browser/API says `unexpected Host header` (421) | Open the console through `127.0.0.1:<port>` or `localhost:<port>`, not a DNS name. For a deliberate non-loopback bind, set `HLC_ALLOWED_HOSTS` to the exact `host:port` values clients use. |
| `port 8765 is not free` | `./hlc serve --port 8766`; the native app picks a free port itself. |
| `./hlc doctor` reports `MISS no SSH key` | Expected before onboarding; create a dedicated key in the wizard. |
| App shows no hosts after install | It is in its empty workspace. Use **Choose Workspace…** (or `HLC_REPO`) to point it at yours, or add a host from scratch. An old pointer at the checkout root resolves its `workspace/` folder automatically. |
| App says “backend error” or the window never loads | Read the sidecar log, then the workspace console log. |
| macOS refuses to open the app | Right-click → Open, or Privacy & Security → Open Anyway. The build is not notarized. |
| SSH fails in the wizard | `./hlc doctor`; check address, user, port, key and `~/.ssh/config`. SSH usernames are case-sensitive (`pi`, not `Pi`). Host-key changes fail closed. |
| `~/.ssh/config` was not written | Some sandboxes deny writes outside the project. The host entry is still saved; add the stanza manually or run outside the sandbox. |
| Host is online but deploy fails on permissions | The SSH user needs write access to the remote stack root; a container may have chowned a bind mount. Follow the printed `sudo chown` command, or grant passwordless sudo for the specific `mkdir`/`chown` repair. |
| Deploy says a plan hash is required | Reload the stack, review the plan again, and use **Push & up**. The hash is mandatory; a stale hash returns “diff changed”. |
| **Push & up** or **Pull & recreate** looks dead (disabled button, no modal action) | The plan changes an existing host file, so the action is gated. Tick the acknowledgement in the dialog footer; the primary button stays disabled until then. Both actions push files, so both use the same gate. |
| Drift still shows after a deploy said it completed | Read the run log first: a real push ends with `✓ deploy complete`, and the host hash should then match the repo. The stack badge is a fleet sample; it refreshes on the next monitor interval (about 30 seconds), and the page re-reads its detail when the sync state moves. If the hash is still different, the run did not push. |
| A stack stays flagged **extra files** after deploy | Deploy never deletes host-only paths. Open the stack's **Files** tab, review the host-only list, and delete the stale path there; keep files a container still writes. |
| “Host key was not pinned” during onboarding | The verification step runs `ssh-keyscan` and writes `~/.ssh/known_hosts`; make sure the address/port is reachable and that `~/.ssh` is writable, then retry. |
| `docker compose` not found on the Pi | Install the Compose v2 plugin; the app calls `docker compose`, not `docker-compose`. |
| Compose validation fails | Usually a missing `.env` value or invalid YAML; the error is in the run log and deploy dialog. |
| Compose parse error in the console | The built-in parser is line-based and intentionally small. Keep the top-level `services:` block conventional; the console will not adopt unusual YAML shapes. |
| Stacks shows “Ignored nested stack layout” | Stack discovery is exactly `stacks/<host>/<stack>/<compose-file>`. Move the reported file up to that shape; files nested inside a valid stack are still pushed as assets. |
| Repos finds no projects | The configured folder is scanned recursively, but hidden and generated folders (`node_modules`, `.venv`, `build`, `dist`, `target`) are skipped, and nested projects inside a project are skipped unless that folder is marked **nested**. Then use **Manage projects…** to include the nested checkouts. A scan also stops at 20,000 folders or 500 projects per root and shows a warning; choose a smaller folder if that appears. |
| New file says it already exists | The path is unique per stack; pick another name or edit the existing file in the Files tab. |
| GitHub checks rate-limited | Add a GitHub token in Settings; Docker Hub needs none. |
| A release check fails with `Could not resolve host` (or every check fails at once) | The local resolver or network was briefly unavailable; this is not an upstream or pin problem. Each request now retries twice, and a failed check is retried after ten minutes instead of the six-hour cache TTL. Run **Check releases** (or `./hlc check-releases`) to retry immediately. A failed check never offers an update from cached data. |
| A release check says a GitHub repository “was not found” | GitHub returns 404 for a missing repository and for a private one. Add a token in Settings for a private repository, or correct the `owner/repository` in the update source. |
| A release check still fails for an image you deleted | Sources are checked only while their image is in a stack. The next check (or `./hlc check-releases`) drops cache entries for images that left the fleet, so the error clears itself; run it once after deleting a stack. |
| Update fails with `no matching manifest for linux/arm64/v8` | The upstream tag does not contain an image for that host's CPU yet (often a release still publishing its arm64 build). The compose files were already rolled back, so the running container is untouched. Rebuild/update the console: release checks index Docker Hub platforms per architecture and will not offer that tag to an arm64 host. If the official per-arch image exists (for example `arm64v8/caddy:2.11.9` while `library/caddy:2.11.9` is amd64-only), it is a valid temporary pin and the console tracks it as a normal Docker Hub source. Otherwise retry after upstream publishes the missing build. |
| Update rolls back even though every container says `running/healthy` | Verify also opens each published loopback TCP port. Look for `ports failing:` in the run log or `port probe failed:` in the error; a healthy container with a closed port fails by design. Check the compose `ports:` mapping and that the process listens on it. Builds before 2026-11-05 used a probe form that always reported failure for stacks with published ports; update to the fixed build. |
| Immich (or another pull) rolls back with `failed commit on ref ... rename ... no such file or directory` | The pull lost a containerd content-store race with another run's post-update cleanup on the same host (for example the `docker image prune -f` after a SearXNG update). Current builds serialise all Docker actions per host and refuse a second one with a 409 conflict. Rebuild/restart the app, wait for the active run, then retry the update. |
| n8n (or another large image) rolls back with `docker compose pull failed (rc=124)` after 600s | The pull used to have a fixed ten-minute wall clock; a normal n8n pull takes almost that and a small network slowdown pushes it over while Docker is still extracting. Pulls now have a ten-minute no-output window reset by progress and a one-hour ceiling. Rebuild/restart the app and retry. A stop that says `no output for 600s` means the pull really had stalled. |
| The update spinner disappears from Updates (or the stack pin row) while the run is still going | The pin was written before the pull finished, so the next state poll marked the target current and the row was filtered out as no longer actionable. Current builds keep the row and its inline spinner until the run is actually over. Rebuild/restart the app and reload the page; on an old build the run is still running — open it from Activity. |
| An n8n update takes about ten minutes on pi4 | Expected since the external task-runner sidecar was added: one update pulls two images, n8n (~358 MB arm64) and runners (~199 MB) compressed. In the 2026-12-17 successful run the download took ~1 minute, extraction ~8 minutes on the SD-booted Pi 4 (load 4–7, 40°C, not throttled), then recreate + health ~1 minute. Pre-sidecar single-image updates took ~5 minutes. Look for continuing `Extracting` lines; the quiet-window timeout now protects a pull that is still making progress. |
| CPU pegged at 100% and load spikes during or right after an update | Expected, not a runaway: `docker compose pull` downloads and decompresses the new image layers, so `dockerd` and `unpigz` hold the cores, and the recreated container then runs its own start-up work (migrations, index builds). On a Pi 4 that can last several minutes and the graph briefly reads 100%. It drops once the container reports `Up`; check `docker ps` and `top` before intervening, and only investigate if CPU stays pegged well after the stack is running again. |
| A run shows **interrupted** after restarting the console | Expected: runs live in the console process, so quitting mid-run kills them. The record and log stay on disk, and the next start paints the interrupted run as a chip; click it to read where it stopped. Nothing is lost from Activity. |
| An image survives **Reclaim space** | Check the run log first: an image tagged in more than one repository (`:2.33.2` plus `:latest` and `:lts`) used to be refused by `docker rmi <id>`. Current builds send every tag reference, so re-run Reclaim and the remaining tags go with it. If it still survives, the log carries the daemon's reason. |
| Reclaimable numbers freeze or show **~** during a reclaim | Expected: `docker system df` contends with the running `docker rmi` and can exceed the probe timeout. The console keeps the last good reading for up to fifteen minutes and labels it, then refreshes once the daemon is idle. Nothing is lost — the run log reports the bytes actually freed. |
| **Reclaim space** freed less than the sizes it listed | Expected: each image's size counts layers it shares with other images, so the listed sizes overlap. Docker reports the true reclaimable figure, and the run reports bytes freed from a before/after `docker system df`. An image that gained a container while the dialog was open is skipped and the log says so; removing a volume is never offered because it can hold stack data. |
| An image says **unmanaged** or its check fails | Open **Settings → Update sources**, pick the detected image, and add a Docker Hub or GitHub source. `quay.io` and private registries are deliberately not guessed. An image with a compose `build:` and a registry-less name is marked **built locally** (no upstream to check) unless you add a source. |
| A stack should be excluded from auto-update | Open the stack → **Safety & backup**, set the level to **critical**, and save. |
| Gitea says “not checked” after a commit | The console rechecks the affected project after a commit or GitHub push. If it still says not checked, press **Check Gitea**. |
| GitHub or Gitea says **skipped** | The destination was turned off for that project with the target button on the row (**Push and mirror destinations**). Open the same dialog and tick it to resume. Automatic Gitea skips (LFS, owner mismatch, invalid folder name, no branches) also show `skipped`; the reason is in the chip tooltip. |
| Local-only project has no Gitea target | A project without a GitHub origin is mirrored as `<gitea_owner>/<folder name>`. Rename the folder to a valid repository name, or create the empty Gitea project at that path once. A project with a GitHub origin whose owner differs from `gitea_owner` is not mirrored; use the matching owner or a Gitea-only checkout. |
| Gitea project missing / create fails | Push-to-create must be enabled for that Gitea owner, or create an empty project with the same owner/name once. A GitHub push alone does not create it, and a skipped Gitea destination is never created. |
| Gitea says token needed | Set it in Settings (source) or the app's ⌘, window (native app), or authenticate the git credential helper. |
| `Gitea URL must use https…` | Use an `https://` URL for a non-loopback Gitea, or set `HLC_GITEA_ALLOW_HTTP=1` only on a trusted network; the token travels as a header. |
| Gitea sync says the preview is stale | The refs changed between the background dry run and the push. Retry the Gitea action; the next dry run returns a fresh hash. The backend refuses a stale preview instead of force-pushing. |
| Repos says “unsafe local Git configuration” | The project defines an executable local config: `url.*.insteadOf`, a shell/absolute credential helper, a filter, gpg/include or a TLS/proxy override. Remove that project-local config (or use a terminal) before letting the console act on it. A normal `pushurl`, `core.hooksPath` or `osxkeychain` helper is fine. |
| A `.env` file is missing from the commit dialog | That is intentional: `.env`, `.env.*` and `*.env` are filtered server-side, even if the workspace `.gitignore` is incomplete. |
| Gitea says “unrelated history” | The local project was rewritten while the mirror still holds the old history. Rename the Gitea project to keep the old backup, or delete it and let push-to-create make a fresh mirror. |

## Current limits

These are deliberate product boundaries, not bugs to work around.

- **No Pi provisioning.** The app does not flash a Pi, install Docker, prepare
  the remote stack root, or discover hosts. Prepare each Pi first.
- **macOS only.** The native shell is AppKit, and the docs and tests assume
  macOS. The current `.app` is architecture-specific.
- **No notarized installer or auto-update.** The app is ad-hoc signed. There is
  no App Store, hosted download, or background update.
- **Loopback only.** Remote use is an SSH tunnel. There is no users-and-roles
  web service, shared server or RBAC.
- **No automatic data backups.** Updates snapshot repo files and roll compose
  back on failure. Databases are a deliberate action; a stack profile can enable
  PostgreSQL `pg_dumpall`, but other engines need your own routine.
- **No hand edits on the Pi.** The repo is desired state; every write goes
  through the diff and plan gate.
- **Tag-based release detection.** A registry re-push of the same tag with a new
  digest is not detected. Digest-pinned stacks are reported as digest-pinned.
- **Text stack files.** Files larger than 2 MB or non-UTF-8 are not pushed by the
  console. `.env` values are visible in the local file editor by design.
- **GitHub/Gitea, not a general Git host manager.** Repos pushes the
  current branch, mirrors to one configured Gitea owner (using the folder name
  for a project with no GitHub origin), and does not create GitHub repos,
  rebase, pull or manage pull requests. Either destination can be skipped per
  project.

## Reporting a problem

Include the app version, controller macOS version, whether you run from source
or the `.app`, the host alias (not its address if you prefer), the failing action,
and the last relevant lines from the run log. For security issues, follow
[SECURITY.md](../SECURITY.md) instead of opening a public issue.

## Related

- [First-time setup](getting-started.md)
- [Using the console](operations.md)
- [Homelab Console](console.md)
