# Homelab Console

<img src="assets/logo.svg" alt="Homelab Console" width="377">

A local web app for the Mac with two workspaces: **Pi fleet** (status,
guided ed25519 onboarding, reviewable deploys, upstream release checks and
opt-in updates) and **Repos** (the local git checkouts, their GitHub and Gitea
destinations and a project dashboard).

![Fleet dashboard, dark theme](assets/screenshots/fleet.png)

<sub>Screenshots are generated from the sanitized demo workspace in
`docs/assets/screenshots/demo/`; every address is documentation-only.</sub>

**New here?** Start with [First-time setup](getting-started.md), then
[Using the console](operations.md) and
[Troubleshooting](troubleshooting.md). This page is the implementation
reference: architecture, behavior, API, configuration and limits.

It is not a Portainer clone. The workspace under `stacks/` is still the
desired state, the Mac still pushes to the Pis, and nothing on a Pi is edited
by hand. The console wraps that contract in a visual control plane:

```text
   Mac                                                Pis
┌──────────────────────────────┐        ┌──────────────────────────────┐
│  stacks/<host>/<service>/     │  SSH   │  /opt/stacks/<service>/      │
│  docker-compose.yml + configs │ ─────► │  docker compose up -d        │
│  git                           │  tar   │  containers + host state     │
│  .hlc/ telemetry + snapshots  │ ◄───── │  uptime, temp, throttle, ... │
└──────────────────────────────┘  probe └──────────────────────────────┘
```

## Quick start

Requirements: macOS with `git`, `ssh`, `ssh-keygen`, `ssh-keyscan`, and
Python 3.10+; each Pi needs `ssh`, `python3` and Docker/Compose. The console
uses only the standard library, and the native app bundles Python.

```sh
./hlc                 # start on http://127.0.0.1:8765 and open a browser
./hlc status          # one-shot terminal fleet snapshot
./hlc doctor          # tools, keys, hosts.json and SSH reachability
./hlc check-releases  # refresh GitHub/Docker Hub and print update targets
./hlc serve --port 8766 --no-browser
```

The launcher prefers `.venv/bin/python`, then `python3`. The server binds
`127.0.0.1`; for remote use, tunnel it (`ssh -L 8765:127.0.0.1:8765 <mac>`).

The full fresh-install path — Pi prerequisites, **Choose Workspace…**, the
first host and first deploy — is in
[First-time setup](getting-started.md).

<details>
<summary>Startup and warm-up behavior</summary>

The console is a long-lived server, so "startup" means process start. On
launch it runs the expensive checks once, in parallel: the SSH fleet probe, the
local project scan, and one Gitea ref comparison queued behind the first scan.
The browser shows a progress screen listing those three tasks instead of empty
tiles filling in one at a time; `/api/state.warmup` drives it.

The gate is deliberately soft. It releases when every task is terminal **or
after 12 seconds**, so an unreachable Pi cannot hold the UI hostage, and each
check is independently time-boxed. Failures are terminal too: a Gitea outage
shows an amber row and then the dashboard's attention list, not a stuck splash.
If the startup Gitea check reports errors it retries once after 30 seconds, so
a cold-launch network blip does not leave a stale "unreachable" until you
click. Unreachable details include the address the app resolved, which is the
fastest way to spot a terminal-vs-app DNS disagreement.
The Gitea task appears only when a project folder is configured, the Gitea URL and
owner are set, and `gitea_check_on_start` is on; a missing token is fine because
the credential helper is a supported auth path. The per-project ref probes run
four at a time, which puts a ten-project check under three seconds on a modern Mac.

After startup the cheap local project scan keeps polling and the fleet keeps its
telemetry heartbeat; the network Gitea check is startup, post-action, or manual.

</details>

### Run as a macOS app

`desktop/build_app.sh` produces `Homelab Console.app`: a **Swift** shell
(AppKit + WKWebView) that owns a native window, the menus and the backend's
lifecycle. The Python console runs as a child process built by PyInstaller, so
PyInstaller is a build-time dependency only and the console stays stdlib-only.

The shell picks a free loopback port, starts `serve --no-browser`, waits for
`/api/health`, then loads the page in the webview. Closing the console window
hides the app but keeps the shell and backend child running, so clicking the
Dock icon restores the same page; **Quit (⌘Q)** terminates the child. There is
no login item, menu-bar extra or always-on daemon. A crash or Force Quit is
covered by a parent watchdog in the backend, so no server is left holding a
port. Logs: `~/Library/Logs/Homelab Console/sidecar.log` and
`<workspace>/.hlc/logs/console.log`.

Signing defaults to ad-hoc; see
[Build and sign it yourself](building.md). The Gitea token moves to the
macOS Keychain in app mode (the shell passes `HLC_GITEA_TOKEN` with `HLC_APP=1`),
so Settings hides the token field.

<details>
<summary>Workspace fallback and bundle contents</summary>

A Finder-launched app has no checkout next to it, so `_find_repo()` falls back
to a workspace under `~/Library/Application Support/Homelab Console/workspace`
and creates `stacks/`, `scripts/hosts.json`, `.gitignore` and `.hlc/` there.
Use **Homelab Console → Choose Workspace…** to pick an existing workspace; the
shell writes the pointer and restarts the backend. `HLC_WORKSPACE` and
`HLC_REPO` do the same from a terminal.

The bundle carries `LICENSE`, `NOTICE`, its own
[third-party notices](../THIRD_PARTY_NOTICES.md) and full license texts under
`Contents/Resources/licenses/`, plus `BUILD_INFO.txt` with the build's
Python/OpenSSL/SQLite/PyInstaller versions.

</details>

Signing internals, workspace precedence and the shell's limits are in
[macOS app bundle](macos-app.md).

### Appearance

The console ships with three appearance modes, chosen from the top-bar control
or **Settings → Appearance**:

| Mode | Look |
|---|---|
| **System** (default) | Follows the macOS appearance and switches live when the OS does |
| **Dark** | Deep slate surfaces, soft white text, blue primary actions, amber for updates and warnings |
| **Light** | White/cool-white surfaces, blue primary actions, amber accents, dark text |

A fresh install follows macOS. The choice is stored server-side in
`.hlc/config.json`, so a reload or another tab picks it up; `localStorage`
mirrors it for a flash-free first paint. The top-bar button cycles
System → Dark → Light.

![Fleet dashboard, light theme](assets/screenshots/fleet-light.png)

![Repos overview, light theme](assets/screenshots/repo-street-light.png)

### Layout, mobile and accessibility

<details>
<summary>Rail behavior, responsive breakpoints, keyboard and screen-reader support</summary>

The shell has three parts: a persistent left rail, a slim top bar for context
and fleet-wide actions, and one content column capped at 1500px. The rail is
split into two workspaces at the top — **Pi fleet** and **Repos** — with
the active workspace's views below and universal **Activity** / **Settings**
pinned at the bottom. The workspace switch preserves the last workspace while
you are in the universal pages. The **Pi fleet** workspace badge counts
available updates; the **Fleet** view below it keeps the online/total host
count, and **Repos** counts projects needing attention. The top bar
is context-aware: releases are a Pi action and are hidden in Repos, where
the refresh button becomes **Refresh projects**; host and stack pages put the
actual host/stack name in the crumb and in the window title.

Settings is long by design, so its sticky **Jump to** bar exposes Appearance,
Collection, Sources, Console, Repos, Backup, Safety and Maintenance without
a detour through the page. The active chip follows scrolling; clicking a chip
pins it so the last sections at the bottom of the page cannot leave an earlier
chip highlighted.

<img src="assets/screenshots/mobile-fleet.png" alt="Fleet on a phone" width="390"> The top bar reads like
`homelab / Repos / Projects`, so the workspace and view are always
explicit.

Narrow screens adapt rather than hiding controls:

- At 900px the two-workspace rail is replaced by one compact rail: every Pi and
  Repos view is one click away, with a short visible label under each icon
  (`Overview` / `Pulse` / `Projects` for the three Repos views) plus the full
  accessible name and native tooltip. Short windows reduce item padding so the rail still fits.
- At 700px the top-bar actions (theme, check releases, refresh) become larger
  icon buttons with the same accessible names and native tooltips.
- At 600px stat tiles pack two-up, key/value rows stack, and the attention list
  becomes stacked rows with their own Open buttons.
- The Stacks table becomes stacked stack cards at 900px so status, sync, images,
  updates and actions stay reachable without sideways scrolling. Between 901
  and 1280px the Images column is folded under the stack name, and the
  Projects table becomes stacked project cards at 700px so dirty/Gitea chips and
  actions stay reachable.
- The Repos dashboard health cards stack to one column at 700px.

Keyboard and assistive-tech support is part of the shell:

- A skip link jumps straight to the content, and every interactive control has
  a visible `:focus-visible` ring.
- Dialogs are labelled, trap focus, make the background inert, close on Escape
  and return focus to the control that opened them.
- Tabs expose `aria-selected` and respond to arrow keys; host filters and
  theme choices expose `aria-pressed`. The settings jump bar exposes
  `aria-current="location"`. Icon-only controls carry both `aria-label` and
  `title`.
- Toasts announce through `role="status"` / `role="alert"`, carry a dismiss
  button, and pause their timer while hovered or focused. Charts and uptime
  strips have descriptive labels, and `prefers-reduced-motion` disables
  transitions.
- Muted and semantic text is tuned per theme for AA contrast instead of being
  derived from opacity; the dim tokens are deliberately different in dark and
  light, and primary-button labels switch ink/white with the accent surface.

</details>

### Local state

On first launch the console creates a gitignored `.hlc/` state directory:

| Path | Contents |
|---|---|
| `.hlc/console.db` | SQLite telemetry samples, events, runs, policies |
| `.hlc/config.json` | local settings (mode 600; may contain GitHub/Gitea tokens) |
| `.hlc/cache/releases.json` | upstream release cache |
| `.hlc/runs/*.log` | full logs for every deploy/update/rollback |
| `.hlc/snapshots/` | pre-update copies of stack files (mode 600) |

### Backup and restore

**Settings → Backup & restore** writes one zip of `hosts.json`, every stack
file (including `.env`-family secrets) and all non-secret settings; tokens and
`.hlc/` state are excluded. Restore validates the archive, writes a
`pre-restore-*.zip` into `.hlc/backups/`, then replaces hosts, stacks and
settings. The archive is mode 600. Full behavior:
[Using the console → Backup and restore](operations.md#backup-and-restore).

### Credential rotation

A workspace can declare rotatable secrets in `scripts/rotation.json`; the
stack page then grows a **Secrets** tab. Rotation is a plan, not a command:

1. **Plan** — the console generates a 24-character password (or takes one you
   type) and derives the value that will be written. For `env` that is the
   password itself; for `copyparty-accounts` it is an argon2 verifier produced
   by the pinned image, with the password on **stdin** so it never reaches
   argv, `ps` or a log line.
2. **Review** — the dialog shows the generated password once (it is never
   stored), the exact line that changes, and a review hash bound to the file's
   current content. An edit in between is rejected, not silently merged.
3. **Apply** — the file is written mode 600, the stack is pushed and
   restarted, and health is checked. If the stack does not come back, the
   console restores the previous content, redeploys it, and reports the
   failure instead of leaving the service locked out.

Only files the console already treats as secret can be rewritten, and only
values that pass a strict shape check reach the file. Database-internal
credentials (for example immich's `DB_PASSWORD`) are deliberately not
rotatable: they must also change inside the database.

## The mental model, kept intact

- **The repo is desired state.** The console writes compose files in
  `stacks/<host>/<service>/` first, shows a diff, then streams a tar to
  `/opt/stacks/<service>/` on the host.
- **Every write is gated.** Overwriting a host file requires reviewing the
  plan; the API rejects a missing or stale plan hash, and update actions carry a
  review hash bound to the target/value. Destructive changes need approval.
- **Host-only files are not destroyed by a push.** Extra files on a Pi
  (runtime state, old configs) are listed as *extra* and left untouched. This
  is deliberately more forgiving than the CLI's remote-only gate; they are
  still surfaced in Files, where you can remove them deliberately.
- **No hand edits on the Pi.** If drift is detected, the host file's hash no
  longer matches the repo and the stack is marked *drift*. The fix is a repo
  edit plus deploy — not an SSH edit.
- **Secrets stay gitignored.** `.env`, `.env.*` and `*.env` files are pushed
  to the Pi but never committed, and the same guard covers private keys,
  keystores and credential files (`*.pem`, `*.key`, `id_ed25519`,
  `credentials.json`, `.netrc`, …). They are hidden from the file list, the
  commit dialog refuses them, and `tools/secret_scan.sh` gates CI.
  `.hlc/` only ever contains secret material in mode-600 files inside a
  gitignored directory.
- **Rotation is a plan, not a shell.** Secrets declared in
  `scripts/rotation.json` are rewritten by a fixed mechanism — the request
  never names a path, a file or a command, the plaintext is shown once, and a
  failed restart restores the previous credential.

## What it does

### Fleet and service monitoring

- Live SSH probe per host with cached snapshots (default every 30s).
- Uptime, CPU temperature, throttling flags decoded from `vcgencmd
  get_throttled`, load, memory, disk, Docker/Compose versions, Tailscale
  identity, NTP, failed units, RAID state and listener ports.
- Hardware specs: board model, CPU model and core count (`lscpu`, falling back
  to the CPU part number), RAM and swap capacity, and architecture. The host
  page lists them as chips under the title and in the **System** card.
- Every real filesystem gets its own bar on the fleet card and the host page,
  root first and then any data volume, labelled with its mount — a NAS shows
  its SD card and its NVMe mirror side by side. `/boot` is never a volume. The
  host page's storage tile headlines the largest of them, and warnings still
  scan every mount. Capacity sits beside each reading (`905 MB`, `916G`,
  `4 cores`).
- Container state, Docker health, restart counts, OOM kills, image tags and
  digests, and the compose project they belong to.
- Docker disk use from `docker system df`: total size, and the images, build
  cache and stopped containers that no container references. Unused images are
  listed with repository, tag, size and age.
- Per-stack status: `up`, `degraded`, `down`, `not deployed`, plus repo sync
  state: `synced`, `drift`, `extra`, `unknown`. The badge follows the latest
  fleet sample, so it can trail a just-completed deploy by one poll (about 30s);
  the stack page re-reads its detail when that state moves.
- Host-only directories under `/opt/stacks` are surfaced as unmanaged.
- 24h samples power availability strips and temperature sparklines.

![Stacks](assets/screenshots/services.png)

### Docker storage and reclaim

The collector runs `docker system df` and `docker system df -v` alongside the
rest of the probe, so storage costs one extra sub-second command per host and
degrades to `supported: false` on a host without Docker. Both calls use the
JSON output; older Docker builds that lack `--format` on `system df` still
yield the four totals from the plain table, just not the per-image list.

The card names the filesystems Docker actually writes to — `data-root` from
`docker info`, plus `/var/lib/containerd` when the containerd image store is in
use — with that filesystem's used and free space. `docker system df` and every
reclaim only cover Docker's own store, so on a host whose media lives on a
separate mount (a NAS with its library on a RAID volume) reclaiming returns
space to the OS disk, never to the data volume.

`reclaimable` is Docker's own sum for images, build cache, stopped containers
and unused volumes. The console reports the **volumes** part but never removes
volumes, because an unused volume can hold data from a stack that was deleted.

**Reclaim space** posts the reviewed selection and starts a `reclaim` run:

```text
re-read docker system df
  -> drop ids that are no longer unused (log why)
  -> docker container prune -f        (if selected)
  -> docker builder prune -f          (if selected)
  -> docker rmi <ids…> in batches of 10
  -> re-read docker system df, report bytes freed and what remains
```

Only ids that appear in the *unused* list are sent, and the run intersects the
request with a fresh reading, so a container that started in the meantime
keeps its image. `docker rmi` is the final guard: Docker refuses to remove an
image a container references. Per-image failures are logged and the run fails
only when nothing at all was freed.

Images are listed once per image id, not once per tag: `portainer/agent` may
carry `:2.33.2`, `:latest` and `:lts` at the same time. Docker refuses
`docker rmi <id>` while an image is tagged in more than one repository, so the
run sends every tag reference it found via `docker images --no-trunc`. That is
what lets a multi-tag image be reclaimed in one pass instead of one tag per
run.

`docker system df` contends with an active `docker rmi` and can take ten
seconds to answer. When the probe misses that window, the collector stops after
the first slow call rather than spending the rest of its budget, and the
monitor reuses the previous reading for up to fifteen minutes, marking it
stale. The UI shows a `~` on the fleet chip and "last read …" on the host page
instead of blanking the panel in the middle of a reclaim.

### Stack files and folders

Deploy uploads **every file in the stack's repo folder** — the compose file,
`.env`, and any configs next to it. The **Files** tab creates files at any
relative path (parent folders are automatic, `.env`-family files are mode 600);
the **Folders** tab lists host paths and bind mounts with a **Terminal** action.
Stack discovery is exactly `stacks/<host>/<stack>/<compose-file>`; a compose
file one directory deeper is reported, not adopted.

<details>
<summary>Files, host-only paths and the Folders tab</summary>

The **Files** tab can create a new text file at any relative path; parent
folders are created automatically, and `.env`, `.env.*` and `*.env` files are
written mode 600. This is how service configs (`prometheus.yml`,
`mosquitto.conf`, a `Caddyfile`, and so on) get into the repo without leaving
the app. Unsaved edits survive the console's background refresh, and saving
keeps the editor's scroll and caret in place; switching files or sections asks
before discarding a dirty editor.

The tab also lists *host-only paths*: files that exist only on the Pi (old
configs, runtime state). They are never uploaded and never deleted by a deploy.
Each one can be removed deliberately (with a confirmation), or all at once,
which is how stale runtime directories get cleaned up. The fleet's “extra files”
attention now opens this tab directly instead of the stack overview.

The **Folders** tab lists the host stack directory and every bind mount exposed
by the running containers, with a **Terminal** button that opens an SSH session
at that path. Empty `/opt/stacks` directories in Attention & notes get the same
Terminal action, so an empty `vaultwarden/` can be inspected and removed without
a separate SSH login. The native shell writes a temporary `.command` file and
opens it with Terminal — no Automation permission. In the browser UI there is
no native bridge, so the SSH command is copied to the clipboard instead.

Nested directories below the stack are ordinary files and are pushed with it,
but a compose file one directory deeper is not adopted as a second stack.
**Stacks** shows an “Ignored nested stack layout” warning for compose files
outside the contract, and `./hlc doctor` reports the same paths.

</details>

### Repos

![Repos overview](assets/screenshots/repo-street.png)

The **Repos** workspace has three views: **Overview** answers "what needs me now?",
**Pulse** answers "what is changing over time?", and **Projects** is where you
commit, push and mirror. The UI calls each managed checkout a **project**; the
HTTP API and git commands still use repository terminology.

- **Overview** keeps the fleet totals, GitHub/Gitea/VS Code/queue health, a
  14-day commit pulse, the action queue and the latest commit in each repo.
  Backup coverage shows *synced / eligible* rather than a bare "0", so an
  unconfigured or ineligible Gitea is not mistaken for a failing backup.
  Connectivity is probed when the page opens, on demand and after a push/sync;
  the Gitea ref comparison runs at startup, after a local commit/push, and on
  demand — never on a timer.
- **Pulse** adds commit cadence, freshness, remote/backup coverage and quiet
  projects: commits in the last 7 and 30 days, active projects,
  median/oldest last commit, a 14-day bar chart, the most active projects,
  a GitHub/upstream/fetch/Gitea/clean-tree coverage breakdown, recent commits
  and projects with no commit or working-tree edit for 90 days.
  **Check refs** on the coverage card runs the same read-only Gitea comparison
  as Overview.
- **Projects** lists branch/upstream, dirty files, conflicts, ahead/behind,
  Gitea state and last commit. **Commit** stages only the checked paths
  (`.env`-family files and ignored paths are refused); **Push** sends the
  current branch with your credential helper; **Check Gitea** compares refs, and
  the Gitea action runs the dry run and mirrors heads/tags in one step;
  **Queue both** runs GitHub → Gitea serially. The **target** button on a row
  skips either destination for that project (reversibly); a skipped row shows
  `skipped` instead of `N ahead` or `behind`, and is left out of checks and the
  queue. A project action that is running
  keeps its chip disabled and spinning across background polls, so a slow push
  or mirror cannot be clicked twice; the same project waits for the first
  action to finish. Background polls only replace the view when the snapshot
  changes; relative times refresh in place. A project action patches only the
  affected row and the summary counts, so a sync does not recreate (or flash)
  the whole table.
  **Open in VS Code** launches `code -n`, and the play button next to it opens
  the app linked to the project.

![Project pulse metrics](assets/screenshots/repo-pulse.png)

Activity numbers come from local git history. The backend caches each repo's
commit counts by branch tip for five minutes, so the 10-second status scan does
not re-walk history on every tick. "Last touched" is the newer of the last
commit and the mtime of dirty paths (at most 50 stats, no git process); that is
why an actively edited but rarely committed repo is not called dormant. A
"behind origin" count is only as fresh as the last fetch, and the coverage card
shows the age of the newest `FETCH_HEAD` so the number can be trusted. No fetch,
pull, network call or destructive git action is performed by Pulse.

<details>
<summary>Project discovery, Gitea auth and sync details</summary>

- Scans every configured project folder **recursively** for git checkouts,
  including the configured folder itself, so a folder of projects and a single
  project folder both work. Hidden folders, dependency/build folders
  (`node_modules`, `.venv`, `build`, `dist`, `target`, …) and nested checkouts
  inside an already-found project are skipped unless the folder is marked
  **nested**; then the walk continues inside projects and lists those checkouts
  as separate projects. Nested projects start unselected and are opted in from
  **Manage projects…**. Scans stop at 20,000 folders and 500 projects per root,
  and the Projects page shows a warning when a cap ended the walk. Use
  **Manage projects…** to deselect individual checkouts; they stay on disk but
  disappear from Repos.
  Folders are empty until chosen in Settings or the Projects setup card;
  add as many as needed, with **Choose folders…** for a native multi-select or
  by typing a path.
- The **Projects** view lists every project: branch/upstream, dirty files,
  commits ahead/behind origin, Gitea backup state, last commit and direct
  GitHub link. The GitHub column is the accurate state (`7 ahead`, `up to
  date`, `2 behind`, `local only`); **Push** is the action that sends the
  current branch. A repo with no upstream still reports ahead/behind against
  `origin/<branch>` when that ref exists.
- **Destinations are per project and reversible.** The target button on a row
  (or the `skipped` chip) opens **Push and mirror destinations**. Skipping
  GitHub leaves local commits unpushed without changing the remote, so the row
  says `skipped` rather than `N ahead`; skipping Gitea stops its ref checks and
  shows `skipped` rather than `missing` or `behind`. Skipped destinations stay
  out of **Check Gitea** and the queue until resumed. The choice is stored by
  absolute project path in `repo_skips`, so it survives a restart and is
  included in Backup & restore.
- The dashboard highlights up to nine tasks that need action and offers
  **Review** shortcuts into the filtered Projects table. Conflicts, local
  changes, push work and backup gaps are called out; dirty items include staged,
  unstaged, new and ignored counts plus the last touched age. A repo with
  commits behind origin shows a download icon and an **Updates** filter, based
  on the last fetch, and the fetch age is shown in Pulse coverage.
- **Open in VS Code** launches `code -n` with the repo path; the app falls
  back to the macOS application path if the `code` shell command is missing.
- **Apps and dependencies** are optional per project and never touch git. The
  gear on a project row links one `.app` bundle and lists the upstream
  repositories that bundle vendors. Discovery is a bounded walk inside the
  project (bundles are leaves, hidden and dependency folders are skipped) and
  the result is a suggestion only — the operator confirms a bundle once, and
  the choice is stored per project path. The play button launches the stored
  bundle with `open -a`; a bundle that disappeared is labelled "missing"
  instead of launching something else. Upstream versions come from the GitHub
  releases API (tag fallback, six-hour cache, five-minute retry after a
  failure) and the installed version comes from
  `Contents/Resources/homelab-app.json` inside the bundle, so an app that
  self-updates and rewrites that file clears the flag with no console action.
  A bundle without the manifest shows *installed unknown* beside the newest
  release, never "behind". The
  console never downloads, builds or updates an app; see
  [App manifest](app-manifest.md) for the contract.
- **Commit** opens a checklist of changed and untracked files with an editable
  message. A rename is listed once as `new ← old` and commits with both sides,
  so Git records the move (plus further edits) instead of a new copy; a staged
  deletion commits the same way. Paths matching `.gitignore` are hidden from
  selection, including tracked files that later became ignored; the API rejects
  them too. Build noise (`__pycache__`, `.pyc`, `.DS_Store`, `node_modules`,
  `.venv`) starts unchecked. Nothing is committed until you click; no
  auto-commit and no bulk commit.
- **Push** sends only the current branch to GitHub, setting upstream on the
  first push and never forcing. Authentication is the operator's existing git
  credential helper; the console never stores or uses a GitHub token for
  pushes. Private repos open normally through the browser session. Pushing the
  branch behind an open pull request updates that PR normally; the console does
  not create or manage PRs, and for a fork `origin` must point at the fork you
  can write to.
- **Gitea** is a backup mirror: `Check Gitea` compares local heads/tags with
  the remote on demand. The Gitea action on a project runs its dry run and
  applies the all-heads/all-tags push in one step, without a confirmation
  dialog; the backend still rejects a stale preview. **Prune** and **force**
  are configured once in **Settings → Repos**; enabling prune shows the
  destructive warning there. With prune off, extra refs on Gitea are left in
  place and do not count as out of sync. Missing Gitea projects rely on
  push-to-create. A project with a GitHub origin targets
  `<gitea_owner>/<github repo>` and the origin owner must match `gitea_owner`;
  a project without a GitHub origin (local-only, or hosted elsewhere) targets
  `<gitea_owner>/<folder name>`, so it can be backed up without ever being
  pushed to GitHub. LFS, shallow and unrelated-history projects are skipped
  with a reason; the duplicate-history check runs before any write.
- **Queue both** is a serial queue: GitHub push (when the current branch is
  ahead and GitHub is not skipped), then Gitea mirror (unless Gitea is
  skipped), per project. If GitHub fails, Gitea is still backed up and the
  queue continues. A manually skipped destination is reported as `skipped`
  and never attempted. The full run is streamed in the usual run log and the
  queue card retains per-project GitHub/Gitea results.
- Automatic Gitea ref checks (`gitea_check_on_start`) run **once at startup**,
  queued behind the first local scan, and recheck the **affected project after a
  commit or GitHub push**; **Check Gitea** always works on demand. There is no
  timer and no background Gitea network loop. Local dirty/ahead status refreshes
  every 10 seconds (configurable). A startup check does not need a stored token:
  the credential helper is used when the token setting is empty.
  Gitea auth precedence is `HLC_GITEA_TOKEN`, `GITEA_TOKEN`, the token in
  `.hlc/config.json` (mode 600, never returned by the API), then the git
  credential helper. In the native app the token lives in the macOS Keychain;
  the shell passes it as `HLC_GITEA_TOKEN`.

</details>

### Guided ed25519 onboarding

![Host onboarding](assets/screenshots/onboarding.png)

Alias → fingerprint verification → key install (one-time password, or the
manual command when password auth is off) → side-effect-free SSH probe.
`~/.ssh/config` is updated by default, with a backup. The walkthrough is in
[First-time setup](getting-started.md).

The host entry is written to `scripts/hosts.json` — the same file the retired
`deploy.py`, `fleet_run.py` and `update_run.py` runners read — with only additive
fields (`port`, `key`, `role`, `tags`, `added`). Unknown metadata and the
`location_` marker are preserved.

### Deploy with a real gate

- Diff view per file with added/changed/extra classification.
- The deploy button sends the plan hash; if anything changed, the server
  returns 409 and the UI re-reviews instead of deploying blind. A request without
  a plan hash is rejected.
- Destructive changes require an explicit checkbox in the dialog footer;
  add-only files flow.
- Compose is validated with `docker compose config --quiet` in a **temp
  staging directory** on the host *before* `/opt/stacks` is touched.
- Push is a tar stream, then `docker compose up -d --remove-orphans`.
- The tar is unpacked into a staging directory and every destination is
  probed for replaceability before the live stack is touched, so a refused
  write cannot leave a half-pushed stack. If a container has chowned its
  bind mount (SearXNG's entrypoint does this by default when it runs as
  root), the console repairs ownership with passwordless `sudo chown` and
  says so in the run log; without sudo it stops with the offending paths and
  the exact repair command. A failed push therefore reports whether anything was
  written, and the update rollback re-pushes only when it was.
- "Pull & recreate" refreshes images; "Restart" and "Down" never push files.

### Updates that verify themselves

The update flow is:

```text
snapshot repo files
  -> rewrite the pin (compose image line or .env variable)
  -> validate compose in a staging dir on the host
  -> push
  -> pull only the affected services
  -> docker compose up -d
  -> wait for Docker health + loopback TCP checks
  -> on failure: restore snapshot, push, up again
```

- **Green means containers and their ports.** Every expected container must be
  `running` (and `healthy` where a healthcheck exists), then the gate opens a
  TCP connection to each published port. The probe connects and closes
  immediately (`exec 3<>/dev/tcp/...`), so a container that is "healthy" while
  its port is closed fails verification — and the run log names the exact
  `service:port` under `ports failing:`.
- **A slow pull is not a failed pull.** The pull budget is a no-output
  window: every line of Docker progress resets the ten-minute quiet timer, and
  a one-hour ceiling stops a pull that never ends. Recreate gets a five-minute
  quiet window and 30-minute ceiling. The old fixed ten-minute wall clock
  could cancel an n8n pull while it was still extracting.
- **Docker work is exclusive per host.** One update, deploy, lifecycle
  action, rollback, rotation or reclaim may run on a host at a time; another
  start gets a 409 conflict with the active run id. Stacks on the same host
  share a Docker daemon, and the image cleanup after a successful update
  (`docker image rm` and `docker image prune -f`) must never overlap another
  stack's pull: containerd can otherwise fail its layer commit with
  `rename … no such file or directory`. Different hosts, and read-only work,
  are unaffected.
- **The probe goes to the container, not the proxy.** Docker's userland proxy
  answers a published port as soon as the container starts, so a loopback
  connect proves nothing about the process inside; n8n reported "complete" a
  second after `Started` and only began serving a minute later. The gate
  inspects the container's bridge address and connects to `container_ip:
  container_port`, which succeeds only once the app itself is listening. A
  host-network or address-less container falls back to the published port.
- Critical stacks require an explicit backup acknowledgement. The stack's
  **Safety & backup** profile supplies the data paths, the pre-update note,
  and an optional PostgreSQL dump plan. The update dialog shows the latest
  scheduled backup (name, size, age and exact time) alongside any
  console-created copy; **Dump fresh copy on Pi** streams `pg_dumpall` into the
  configured console folder, validates it, and keeps it on the Pi for a local
  restore.
- **Read the release notes before choosing to update.** Every actionable
  update row, the update dialog and the stack page's **Pins & releases**
  table have a **Release notes** button. It opens the candidate tag's release
  notes in a scrollable modal. GitHub-backed sources (such as Immich) flag a
  breaking-changes heading with a warning and a small **breaking changes**
  badge on the update row; Docker Hub-only sources explain that notes are not
  available and link to their source page. Links open in the browser; raw
  HTML in a release body is escaped, with GitHub image tags turned into
  links. The body is cached by the release check (older caches are rechecked
  once), and a missing cached entry is fetched for the exact tag on demand.
- **Update all…** queues available updates for one Pi or the whole fleet. The
  queue is serial: the next update starts only after the previous run has
  passed its health checks. Critical stacks are excluded and must be applied
  individually; the queue stops at the first failure and skips the rest.
- While a single update runs, its row carries a spinner beside the disabled
  action button. Click the spinner to review the live console; there is no
  background chip or completion toast for update runs. A failed run leaves an
  alert marker on the row so the log is one click away. The pin is written
  before the pull finishes, so the very next state poll can mark the target
  as current and clear its actions; the row and spinner stay in the table
  until the tracker dismisses them after the run (and the stack page's pin
  table keeps the same control). The progress does not disappear just
  because the desired pin now matches.
- **Data volumes are never backed up automatically.** The UI states what to
  snapshot; compose files are what roll back automatically.

<details>
<summary>Pins, compatibility-managed images and release age</summary>

- A shared env pin is updated once and covers every service that references
  it (for example Immich's `IMMICH_VERSION` server + machine-learning pair, or
  n8n + its runner on `N8N_VERSION`). Those services collapse into one Updates
  row named `service + service`, with `shared N8N_VERSION` in the subtext, so
  the app and runner move together.
- Update rows are **service-first**: the bold label is the service (or the
  services sharing a pin), and the small line names the host and stack. This
  keeps two services from the same stack from looking like a duplicate stack.
- Compatibility-managed images are reported, never proposed as updates.
  Immich's Postgres and Redis are managed only inside an Immich stack; a
  Redis image used by any other stack is checked normally.
- The Latest column shows when the candidate release was published, using the
  Docker Hub tag timestamp or the GitHub release date, so a release can be
  judged by age as well as version.
- The built-in Immich profile remains the default for a stack named `immich`.
  Any other stack can be marked critical and given its own PostgreSQL plan
  without editing Python.

</details>

### Auto-update policies

- Per-stack policy: `off`, `notify` or `auto`.
- `auto` is inert until **Enable automatic updates** is on in Settings.
- The sweeper runs at most one update at a time, only for stacks that are
  healthy and in sync, skips critical stacks, and applies a six-hour cooldown
  after a failed attempt.
- Every attempt is recorded in Activity and in the policy row
  (`last_applied_version`, `last_error`).

### Release intelligence

<details>
<summary>Docker Hub tags, CPU filtering, GHCR sources and the release cache</summary>

- Docker Hub images are compared against the **actual tag list**, not GitHub
  release names. Variant awareness means an `-alpine` pin is compared against
  `-alpine` tags; arch/builder/nightly/rc tags are filtered out.
- **Candidates are filtered by the target host's CPU.** Docker Hub's tag
  metadata lists the platforms in each image, and the console indexes them per
  architecture (from the host's `uname -m`). A tag that exists for amd64 but
  not arm64 is shown with a “has no arm64 build” note and is never offered as
  an update on that host. If a newer compatible tag exists, it is proposed
  instead. This prevents a push that can only fail at
  `docker compose pull` with `no matching manifest`.
- GHCR products with a known source (Immich) use GitHub releases, preserving
  the tag's `v` convention. An `org.opencontainers.image.source` label is used
  when the running container exposes one.
- `lscr.io/linuxserver/*` images resolve to their Docker Hub
  `linuxserver/*` mirror. Other registries (`quay.io`, private registries) are
  marked unmanaged rather than guessed as Docker Hub.
- Official per-architecture Docker Hub images (`arm64v8/caddy`,
  `amd64/nginx`, …) stay Docker Hub sources even though their OCI label points
  at the upstream GitHub project. The same catalog override applies to
  `n8nio/runners`: its OCI label points at the n8n application's GitHub
  releases (`n8n@x.y.z`), but the image tags come from Docker Hub and must
  match the n8n app version.
- A service with a compose `build:` and a registry-less image (for example
  `image: unjobs:local`) is marked **built locally** and is not guessed as a
  Docker Hub image. An explicit registry (`ghcr.io/...`) still gets a normal
  release source, and a custom source always wins.
- **Settings → Update sources** adds or overrides a source per image
  (`dockerhub`, `github`, `managed`, or `unknown`). Custom sources win over the
  catalog and auto-detection. The Settings page lists detected images with a
  source dialog for each, including a likely GitHub repository suggestion for
  GHCR images.
- A missing or private GitHub repository is reported as such (“was not found —
  private repositories need a GitHub token in Settings”) instead of the
  misleading “no releases or tags”.
- SearXNG calendar tags and n8n's hash-suffixed tags are handled explicitly.
- Images with no update source are marked unmanaged rather than guessed.
- `:latest`/unpinned images are flagged separately with two safe actions:
  pin to latest stable, or pin to the digest of the image that is currently
  running.
- Latest release age comes from the Docker Hub tag `last_updated` timestamp,
  or GitHub's `published_at`; cached entries are refreshed once if they lack
  age metadata.
- Cache TTL is six hours by default; the global **Check releases** action
  forces a refresh. Connection-level failures (DNS, TLS, reset) are retried
  twice in the request, and a check that still fails is retried after ten
  minutes instead of waiting out the six-hour TTL, so one resolver blip cannot
  pin “check failed” on Updates for hours. An HTTP status (404, 403, rate
  limit) is authoritative and is never retried as if it were a network error.
  A GitHub token is optional but raises the anonymous API
  limit. Page-specific release-check buttons were removed so there is exactly
  one release-check control.
- The cache is scoped to the current fleet: when an image leaves every stack
  (a deleted stack or a changed source), its cache entry is dropped on the
  next refresh. A deleted stack therefore stops contributing errors to
  **Check releases**, and a changed source type is re-checked immediately
  instead of serving the previous upstream's value for up to six hours.

</details>

### Runs and the console process

A run is a thread inside the console backend, so **quitting or crashing the
console ends every run in flight**. There is no daemon behind the app and no
remote supervisor: the SSH child is killed with the process. What survives is
the record and the log file.

On the next start the console closes those rows as `interrupted`, writes a
`run` event naming each one, and paints them as chips in the bottom-left corner.
Clicking a chip opens that run's log from disk — the modal
reads `/api/runs/<id>` when there is no live stream — so you can see exactly
how far the reclaim or update got before it was cut off.

Activity keeps the same rows forever; the chips only cover the runs that were
alive when the process last exited.

### Activity and git hygiene

- Health transitions, release detections, deploys, updates, rollback and
  commits are recorded. Every run has a full log.
- Deploys, lifecycle actions and repo queues are tracked by a background
  status chip rather than a modal. The chip keeps the elapsed time live and
  raises the full log when clicked; runs started elsewhere (another tab or
  before a page reload) are picked up from the console's run list.
- An update run stays on its own row instead of raising a global chip. While
  it runs, a spinner sits next to that target's action button (the button is
  disabled) and clicking the spinner opens the live console. There is no start
  or completion toast, so a long streaming update cannot stack popups; a
  failure leaves a clickable alert marker inline with its log.
- The workspace repository panel shows branch, last commit and dirty files under
  `stacks/` + `scripts/hosts.json`.
- **Commit changes** writes a local git commit of exactly those paths. It never
  commits `.env`-family files, never pushes, and never runs without your click.

## Safety & security

- Server binds loopback only and rejects a foreign `Host` header, so a
  DNS-rebinding page cannot read the SPA token. Every API call needs the
  per-process `X-HLC-Token`; mutating requests also reject cross-origin browser
  requests. SSE uses a short-lived, run-scoped `stream_token`, not the session
  token in a URL.
- HTML is served with a strict CSP (`script-src 'self'`, `base-uri 'none'`,
  `form-action 'none'`, `object-src 'none'`), no external assets, no CDN, no
  analytics. Host-derived fields are escaped.
- SSH arguments are built as argument vectors with `shlex.quote`; host aliases,
  users, ports and stack names are validated before use. Onboarding requires
  explicit fingerprint verification and pins the key in `known_hosts`.
- File reads and writes are confined to the stack directory; symlinks, path
  traversal and unsafe compose `env_file` paths are rejected. Compose files are
  parse-validated before save.
- Deploys require a reviewed plan hash. Update actions require a review hash
  bound to the target/value; Gitea force/prune syncs require the dry-run hash.
- Passwords are used once for `authorized_keys` installation and never stored
  or logged. Manual key installation is always offered as a fallback.
- The API has no arbitrary command runner. The native Terminal bridge accepts
  only a main-frame message from the console origin, and external URLs open in
  the default browser rather than the privileged webview.
- Repos rejects dangerous project-local Git configuration, disables
  `core.fsmonitor` and hooks for its Git calls, and scopes the Gitea
  Authorization header to the configured Gitea base. Redirects never carry
  credentials. Gitea must use HTTPS off loopback (or set
  `HLC_GITEA_ALLOW_HTTP=1` for a trusted network).
- `.env` contents are visible in the local file editor (that is the point);
  the token gate and loopback bind are the boundary. The workspace and Repo
  street commit actions filter `.env`-family files server-side.

## Deliberate limits

- **No automatic data backups.** The console snapshots repo files before an
  update; it never copies data volumes. A stack profile can enable a Pi-local
  PostgreSQL `pg_dumpall` from the update dialog (Immich is the built-in
  default; other stacks can add their own plan). Non-Postgres state still
  needs your own routine.
- **Text files only.** Stack files larger than 2 MB or non-UTF-8 are not pushed
  by the console; the CLI can still handle unusual stacks.
- **Tag-based update detection.** A registry re-push of the same tag with a new
  digest is not detected. Digest-pinned stacks are reported as digest-pinned.
- **App provenance is split.** Update sources describe where release checks
  look, and stack profiles describe safety and backups, but the console does
  not yet join them into an app view with build lane, version policy and
  migration state. See [App releases (proposal)](app-releases.md).
- **Single operator, local.** No users, no auth server, no remote access. Use
  an SSH tunnel for remote use.
- **Repos is GitHub/Gitea, not a general Git host manager.** It pushes
  the current branch to GitHub when the project has an origin and GitHub is not
  skipped, and mirrors heads/tags to one configured Gitea owner. A project
  without a GitHub origin uses its folder name for the Gitea target, so it can
  be Gitea-only. It does not create GitHub repos, manage branches, rebase, pull,
  or force-push GitHub. Either destination can be skipped per project.
- **Gitea is a backup, not a second push URL.** The console never edits
  `remote.origin.pushurl`; ordinary `git push` stays GitHub-only.
- **No auto-commit.** The commit dialog stages only the checked paths and
  leaves local commits for you to push. Gitignored paths are not offered.
- **Connectivity is a probe, not a health daemon.** The repo overview makes a
  short HTTPS request to `github.com` and the Gitea version endpoint when it
  opens, on demand, and after a GitHub push or Gitea sync. Gitea ref comparison
  runs once at startup, for the repo just committed or pushed, and on explicit
  request; there is no background Gitea loop.
- **Docker only.** Tailscale, fstab and other native substrate stay with
  `tailscale_run.py` and the runbooks.
- **Removing a host** removes the inventory entry; stack files and the Pi are
  untouched, and its `~/.ssh/config` stanza is left in place.

## Repository layout

```text
app/
├── homelab_console/
│   ├── config.py                # repo/state paths, settings, session token
│   ├── hosts.py                 # hosts.json round-trip + ~/.ssh/config editing
│   ├── sshkeys.py               # ed25519 generation, fingerprints, key install
│   ├── remote.py                # one-SSH-call telemetry + file reader
│   ├── stacks.py                # compose parsing, hashing, diff, tar push
│   ├── releases.py              # Docker Hub/GitHub checks, version logic
│   ├── updates.py               # pin rewrite, snapshots, health, rollback
│   ├── backups.py               # on-demand pg_dumpall from a stack profile
│   ├── appbackup.py             # workspace backup/restore archive
│   ├── store.py                 # SQLite history, events, runs, policies
│   ├── monitor.py               # fleet snapshot assembly
│   ├── runner.py                # background runs + auto-update sweep
│   ├── app_service.py           # composition root
│   ├── server.py                # loopback HTTP API + SPA host
│   ├── cli.py                   # serve/status/doctor/check-releases
│   ├── repos.py                 # repo discovery, status, GitHub push, Gitea sync
│   ├── profiles.py              # per-stack safety/backup defaults + validation
│   ├── util.py                  # paths, child env, atomic writes
│   └── templates.py             # starter stacks
├── web/                         # vanilla ES modules, no build step
│   ├── js/views/repo-street.js  # Repos overview + GitHub/Gitea health
│   ├── js/views/repo-pulse.js   # commit cadence, freshness and coverage
│   ├── js/repoMetrics.js        # shared repo metric calculations and charts
│   └── js/views/repos.js        # projects table and queue UI
└── tests/                       # stdlib unittest suite
```

The root `./hlc` shell launcher sets `PYTHONPATH` and execs the package.

## HTTP API (summary)

All requests must carry a loopback (or explicitly allowed) `Host` header. Every
endpoint except `GET /api/health` also requires `X-HLC-Token`; mutating requests
must carry a same-origin `Origin`. SSE uses a short-lived, run-scoped
`stream_token`, not the session token in a URL.

<details>
<summary>Endpoint summary</summary>

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/bootstrap` | app/hosts/SSH/git/settings/initial state |
| GET | `/api/state` | cached fleet snapshot + activity + runs |
| POST | `/api/refresh` | wake the monitor |
| GET/POST | `/api/hosts` | list / add host |
| PATCH/DELETE | `/api/hosts/<alias>` | edit / remove |
| POST | `/api/hosts/<alias>/test` | SSH probe |
| POST | `/api/hosts/<alias>/reclaim` | remove reviewed unused Docker data (202 run; image ids only) |
| GET | `/api/hosts/<alias>/terminal?path=…` | build an interactive SSH command for a host folder |
| GET/POST | `/api/ssh/*` | keys, fingerprint, trust, install |
| GET | `/api/stacks/<host>/<name>` | stack detail with files |
| GET | `/api/stacks/<host>/<name>/plan` | live diff + plan hash |
| POST | `/api/stacks/<host>/<name>/deploy` | gated deploy (202 run; `plan_hash` required) |
| POST | `/api/stacks/<host>/<name>/lifecycle` | up/down/restart |
| GET/POST | `/api/stacks/<host>/<name>/database-backups` | list scheduled/console dumps · run a Pi-local fresh copy |
| PUT | `/api/stacks/<host>/<name>/file` | create or edit one repo file (`create: true` refuses overwrite) |
| POST | `/api/stacks/<host>/<name>/remote-files/delete` | remove explicitly listed host-only files |
| POST | `/api/stacks` | create a stack from compose |
| GET/POST | `/api/updates[...]` | targets, check, apply (`review_hash` required) |
| GET | `/api/updates/release-notes?host=…&stack=…&service=…` | candidate release notes + breaking-changes flag |
| GET/POST | `/api/updates/bulk[/<id>]` | queue / inspect serial bulk updates |
| GET/POST | `/api/policies` | off/notify/auto |
| GET | `/api/activity`, `/api/runs/<id>` | audit trail |
| GET | `/api/runs/<id>/stream-token` | short-lived, run-scoped SSE token |
| GET | `/api/runs/<id>/stream?stream_token=…` | SSE log stream |
| GET/POST | `/api/git`, `/api/git/commit` | status / local commit |
| GET | `/api/repos` | project snapshot (also in `/api/state`) |
| GET | `/api/repos/discovered` | every discovered repo plus its selected state |
| GET | `/api/repos/<id>/apps` | linked app plus the bundles found in that project |
| POST | `/api/repos/<id>/app` | link an app (`{"path": "..."}`, empty to clear) |
| POST | `/api/repos/<id>/app/open` | launch the linked app |
| POST | `/api/repos/<id>/dependencies` | replace the tracked upstream repositories |
| POST | `/api/repos/<id>/skips` | skip GitHub/Gitea for one project (`{"skipped": ["gitea"]}`; `[]` resumes) |
| POST | `/api/repos/dependencies/check` | refresh newest releases for every tracked dependency |
| POST | `/api/repos/selection` | save per-root repo exclusions |
| POST | `/api/repos/refresh` | rescan local project status |
| POST | `/api/repos/gitea/check` | start an on-demand Gitea ref check |
| POST | `/api/repos/connectivity/check` | probe github.com and the Gitea version endpoint |
| POST | `/api/repos/<id>/open` | open the repo in a new VS Code window |
| POST | `/api/repos/<id>/commit` | commit selected files with a message |
| POST | `/api/repos/<id>/push` | push the current branch to GitHub |
| POST | `/api/repos/<id>/gitea/dry-run` | preview a Gitea mirror |
| POST | `/api/repos/<id>/gitea/sync` | apply a Gitea mirror (`review_hash` from the dry run required) |
| POST | `/api/repos/push-both` | queue GitHub → Gitea for selected repos |
| GET | `/api/repos/queue/<id>` | inspect a queue |
| POST | `/api/backup` | write a workspace archive to a path |
| POST | `/api/backup/restore` | restore hosts, stacks and settings |
| GET/POST | `/api/release-sources` | list/save/remove per-image update sources |
| GET/POST | `/api/stacks/<host>/<name>/profile` | read/save/reset a stack's safety and backup profile |
| GET/POST | `/api/settings`, `/api/system` | configuration / diagnostics |

</details>

## Configuration

Persisted in `.hlc/config.json` (mode 600) and editable in Settings.

<details>
<summary>Settings keys and environment overrides</summary>

| Key | Default | Notes |
|---|---|---|
| `poll_interval_s` | 30 | telemetry cadence (10–600) |
| `release_ttl_s` | 21600 | release cache (min 15 min) |
| `release_sources` | `{}` | per-image source overrides; edited in Settings or API |
| `stack_profiles` | `{}` | per-`host/stack` safety, backup note and PostgreSQL plan |
| `history_days` | 30 | sample retention |
| `health_timeout_s` | 300 | ready timeout after deploy/update (30–600) |
| `remote_root` | `/opt/stacks` | host-side stack root |
| `auto_update_enabled` | false | master switch for `auto` policies |
| `check_releases_on_start` | true | refresh cache at launch |
| `github_token` | empty | optional; never returned by the API |
| `gitea_token` | empty | optional; never returned by the API; env or git helper can supply it |
| `repo_roots` | empty | checkout folders scanned recursively; add in Settings |
| `repo_deep_roots` | `[]` | roots that also scan inside projects for nested checkouts |
| `repo_root` | empty | legacy alias for the first entry of `repo_roots` |
| `repo_exclusions` | `{}` | per-root projects hidden from Repos |
| `repo_nested_selected` | `{}` | nested projects opted into Repos |
| `repo_apps` | `{}` | project path → linked `.app` bundle |
| `repo_dependencies` | `{}` | project path → `[{ "repo": "owner/name" }]` |
| `repo_skips` | `{}` | project path → skipped destinations (`["github"]`, `["gitea"]`, or both) |
| `dependencies_check_on_start` | true | one cached upstream release lookup at startup |
| `dismissed_notices` | `{}` | page banners/warnings closed by the operator; restored from Appearance |
| `gitea_url` | empty | backup server base URL; empty disables Gitea |
| `gitea_owner` | empty | must match the GitHub owner when a GitHub origin exists; local-only projects use the folder name; empty disables Gitea |
| `gitea_timeout_s` | 120 | push/fetch timeout; ref checks cap at 15s |
| `gitea_prune` | true | delete Gitea refs absent locally; warning shown in Settings |
| `gitea_force` | true | allow rewritten history to update Gitea |
| `gitea_check_on_start` | true | automatic startup and post-action Gitea ref checks |
| `repo_poll_interval_s` | 10 | local dirty/ahead scan interval (5–120) |
| `theme` | `dark` | `dark`, `light` or `system` |

Environment overrides: `HLC_REPO`, `HLC_WORKSPACE`, `HLC_DATA_DIR`,
`HLC_STATE_DIR`, `HLC_PORT`, `HLC_HOST`, `HLC_ALLOWED_HOSTS` (comma-separated
Host values for a deliberate non-loopback bind), `HLC_TOKEN`, `HLC_OFFLINE=1`,
`HLC_SSH_DIR`, `HLC_SSH_CONTROL_DIR`,
`HLC_GITHUB_TOKEN` / `GITHUB_TOKEN` / `GH_TOKEN`, and
`HLC_GITEA_TOKEN` / `GITEA_TOKEN` (they override the stored Gitea token).
`HLC_GITEA_ALLOW_HTTP=1` permits plain-HTTP Gitea off loopback; the token is
sent as a header, so prefer HTTPS.

</details>

## Development

```sh
.venv/bin/python -m unittest discover -s app/tests -v
```

The suite is stdlib-only (277 tests) and covers compose parsing, nested file
creation, stack-file saves with base hashes, stack-layout warnings, plan
hashing, pin rewriting, host round-trips,
SSH config edits, version selection, managed targets, release-age metadata,
source normalization/overrides, per-stack safety profiles, database-dump
listing, path safety, snapshots, recursive project discovery and selection, and
the Repos workspace: porcelain-v2 status, selective commits, ignored tracked paths,
ahead/behind-origin reporting, connectivity probes, one-repo post-action Gitea
checks, VS Code launch, Gitea create/update/prune/force (including prune-off
extras), Gitea-only targets and per-project destination skips, unrelated-history
and LFS skips, token masking, the queue failure
policy and the encoded-id HTTP route. There is no build step; edit `app/web/`, reload the page, and the server
serves the new modules with `no-cache` (the HTML is served `no-store`).

### UI conventions

<details>
<summary>Shared primitives, CSS tokens and adding a stack starter</summary>

The SPA is deliberately small, so shared primitives carry the consistency:

- `web/js/ui.js` owns icons, toasts, modals, run streaming, formatting and the
  `plural()` helper. Add a new icon to `ICONS` rather than reaching for an
  external set.
- `web/js/markdown.js` renders the safe subset of GitHub release-note
  Markdown used by the reader modal. It escapes raw HTML and only emits
  `http(s)` links; add formatting here, not as one-off `innerHTML` in a view.
- `web/js/runwatch.js` owns background run tracking. Non-update runs get the
  bottom-left chip; update runs register against their host/stack/service and
  render the inline `.run-inline` spinner on the owning row instead. Both paths
  keep their own SSE stream, so a run stays visible while no log window is
  open; opening the log attaches a second stream and closing it does not
  disturb the tracker.
- `web/js/views/common.js` owns `pageHead`, `statTile`, empty states, status
  pills and the resource thresholds (`memTone`, `diskTone`, `loadTone`). Use
  those helpers; do not duplicate thresholds or inline severity colours.
- CSS lives in `web/style.css` and uses the tokens declared at the top. Add
  both dark and light values when introducing a colour. `--dim` is tuned per
  theme for contrast, not derived from opacity.
- Use `.hint` for supporting copy, `.back-link` for detail-page returns,
  `.text-warn` / `.text-bad` for inline severity, and the `.empty*` variants
  for empty states. All-caps is reserved for labels (stat labels, table
  headers, mini-labels) and compact pills/badges; copy and controls use
  sentence case.
- Counts are sentences: use `ui.plural(1, 'update')` instead of `1 update(s)`.
  Tabs use `role="tab"` + `aria-selected`; filters use `aria-pressed`.
- Keep inline styles for genuinely dynamic values only (chart height, bar
  width, legend swatches). Layout and colour belong in the stylesheet.
- Async button state belongs in `ctx.uiState`, not only on the button node:
  a poll may replace the view HTML when the snapshot changed, and a DOM-only
  spinner would disappear mid-action and hand the operator a second click
  target. Repos renders its pending chips from `uiState.repoActions` so a poll
  keeps the same disabled "Syncing…" button until the request settles.
- Never store mount-only bookkeeping in a DOM attribute (for example
  `button.dataset.bound = '1'`). `renderCurrent()` compares the serialized DOM
  with the next render string, so an attribute that exists only after
  `mount()` makes an unchanged view look dirty on every poll and replaces it —
  a visible page flash. Keep bind state in a `WeakSet` or module variable.
- Put relative times through `ui.agoHtml()`, which marks the text with
  `data-rel-time`. `renderCurrent()` ignores that text when comparing the view
  and `updateChrome()` refreshes it after each poll, so "checked 12s ago"
  becoming "checked 24s ago" does not replace the page.
- A view that changes often can export `patch(root, html, ctx, params)`.
  `renderCurrent()` tries it before falling back to an `innerHTML` replacement;
  return `false` when the tree shape cannot be reconciled. Repos patches text
  and attributes in place and replaces only changed project rows keyed by
  `data-repo-id`, so a Gitea sync does not recreate the table or lose its
  listeners, hover and scroll position.
- `app.js` skips a view repaint between `pointerdown` and the click that
  follows `pointerup`. Replacing the element under the pointer makes the
  browser cancel the click entirely. A skipped data-only poll is left for the
  next tick; only a route change is replayed, so the poll cannot reset a busy
  button that the click just set.

Add a stack starter by appending to `homelab_console/templates.py`.
Update sources and safety/backup profiles are local console settings in
`.hlc/config.json`; edit them in **Settings → Update sources** and on the
stack's **Safety & backup** card. They are included in Backup & restore, but
they are not committed with `stacks/`. The built-in `CATALOG` in
`releases.py` and the built-in profiles in `profiles.py` are defaults, not the
only supported images.

</details>

## Troubleshooting

Common failures and current limits are in
[Troubleshooting](troubleshooting.md); `./hlc doctor` and the logs under
`.hlc/` answer most of the rest.

## Relationship to the previous CLI runners

<details>
<summary>Differences from the retired deploy/update runners</summary>

Earlier builds shipped `scripts/deploy.py` and `scripts/update_run.py` as the
actuators. They are retired: the workspace keeps only `scripts/hosts.json`, and
the console performs the same repo → `/opt/stacks` contract plus monitoring,
release intelligence and snapshots. A workspace still pushes `.env`-family
files and never commits them. The deliberate differences from the old runners
are:

1. Remote-only files are informational (still listed) rather than a blocking
   gate, because runtime state directories are normal on these hosts.
2. Pre-update snapshots live in gitignored `.hlc/snapshots/`, not `backups/`,
   and are compose-file snapshots only.

</details>

## License

Homelab Console is licensed under the
[Apache License, Version 2.0](../LICENSE). Copyright 2026 awychoi; see
[NOTICE](../NOTICE).

The bundle embeds Python and native libraries; their notices and full texts are
in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) and
[`licenses/`](../licenses/).

Unless required by applicable law or agreed to in writing, software distributed
under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
CONDITIONS OF ANY KIND, either express or implied. See the License for the
specific language governing permissions and limitations under the License.
