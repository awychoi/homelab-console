# Using the console

This page covers the day-to-day surface after the first deploy: settings,
update sources, stack safety profiles, updates, Repos and workspace
backups. The first-run walkthrough is [First-time setup](getting-started.md);
the implementation reference is [Homelab Console](console.md).

## Where things live

| Path | What it is |
|---|---|
| `stacks/<host>/<stack>/` | The deployable copy: compose file, `.env`, configs. Pushed over SSH from here. |
| `scripts/hosts.json` | Fleet inventory. The console preserves fields added by other tools. |
| `.hlc/` | Gitignored local state: SQLite history, run logs, release cache, snapshots, workspace backups. |
| `.hlc/config.json` | Local settings, mode 600. May contain GitHub/Gitea tokens. |
| `.hlc/snapshots/` | Pre-update copies of repo stack files, mode 600. |
| `.hlc/runs/*.log` | Full log for every deploy/update/rollback run. |

The workspace is the desired state. The Pi is a replaceable runtime; the console
does not edit files on it by hand. Deploys start with a reviewed diff and a
mandatory plan hash; update and Gitea sync actions carry a review hash bound to
what the dialog showed.

## Settings

Open **Settings** in the left rail. Most defaults are usable for a first Pi.
Use the sticky **Jump to** bar at the top of the page to reach Appearance,
Collection, Sources, Console, Repos, Backup, Safety or Maintenance
directly; the active section follows you as you scroll.

### Dismissible banners

Banners and warning boxes on every page have a close control. The dismissal is
saved in `.hlc/config.json` (`dismissed_notices`) rather than browser storage,
so it survives polls, app restarts and the loopback port changing. The
nested-projects hint stays dismissed even after you include one of those
projects; most content-keyed warnings can return when their text changes (a new
error, a different host list). Status banners (queue progress, first snapshot),
the Gitea prune warning and warnings inside confirmation dialogs stay visible by
design. **Settings → Appearance → Restore dismissed banners** brings everything
back.

### Collection and updates

Each poll also reads the board model, CPU model and cores (`lscpu`), RAM and
swap capacity, and every mounted filesystem. The fleet card gives each real
filesystem its own bar, root first, so a NAS shows its SD card and its NVMe
mirror together; the full mount table is on the host page, and disk warnings
cover every mount.

- **Telemetry poll interval** — how often the SSH fleet probe runs.
- **Release check cache** — how long detected releases are reused.
- **History retention** — how many days of host/stack samples stay in SQLite.
- **Health verification timeout** — how long an update waits for containers and
  their ports after a recreate. The default is five minutes because the check
  now waits for the app inside the container to start listening, not just for
  Docker to report it running; slow starters (Immich with a database
  migration, n8n on a Pi) need that room. A container that enters a restart
  loop fails immediately instead of waiting it out.
- **Clean up images after a verified update** — once the health check passes,
  remove older tags of the image the update replaced (only tags no container
  references) and prune dangling layers. On by default. Everything it removes
  is re-pullable from its registry; a stopped-but-deployed stack keeps its
  image because the container reference is checked first.
- **Remote stack root** — where stacks are pushed on every host. Defaults to
  `/opt/stacks`. Changing it does not move existing stacks.
- **Check releases on start** — refresh the upstream cache at launch.
- **Enable automatic updates** — master switch for per-stack `auto` policies.
  Critical stacks are always excluded. Leave this off until you have watched a
  few manual updates.

### Update checks and sources

Docker Hub images are compared against the actual tag list. `lscr.io/linuxserver/*`
resolves to the Docker Hub `linuxserver/*` mirror. GHCR images use a known
GitHub source, an OCI `org.opencontainers.image.source` label when the container
exposes one, or a source you add.

Images on `quay.io` or a private registry are marked **unmanaged** rather than
guessed. A service that builds from a local `build:` context with a
registry-less image (for example `unjobs:local`) is marked **built locally**:
there is no upstream tag list to compare, so add a source only if the image is
also published to a registry. If an image is unmanaged or its check fails, add
a source.

A missing GitHub repository and a private one look the same to the anonymous
API (404). Add a GitHub token in Settings for a private repository; without one
the check reports that the repository was not found. Sources are only checked
while their image is in a stack, so removing a stack also removes its stale
release-check errors on the next refresh.

#### What an update source does

An update source is **metadata for the update checker**. It answers “where does
this image publish releases?” It does not edit the compose file, change an image
pin, pull an image, or deploy anything.

1. Open **Settings → Update sources**.
2. Find the image under **Detected images** and choose its action
   (**Add source**, **Add GitHub source**, or **Edit/Change source**), or use
   **Add update source** for an image that is not in the current stacks. The
   dialog opens with the current source prefilled.
3. Choose a source type:
   - **Docker Hub tags** — compare the image’s Docker Hub tag list. Use
     `owner/name`, or `library/name` for an official image.
   - **GitHub releases** — use GitHub releases/tags from `owner/repository`,
     with GitHub’s `v` tag convention.
   - **Compatibility-managed** — report the image, but never propose an update.
     Useful for a dependency that must follow its parent product’s matrix.
   - **No checks** — leave the image unmanaged and hide it from release checks.
4. Save. A custom source wins over the built-in catalog and auto-detection.

The card action opens the source dialog. Nothing is stored until you press
**Save source**. Sources are stored per image in `.hlc/config.json`; **Remove** deletes the override and the
image falls back to the catalog or automatic detection. The image in the stack
keeps its exact pinned reference either way.

A GitHub personal access token is optional and only raises the anonymous GitHub
API limit; Docker Hub checks need no token. Tokens are never returned by the API.

### Repos

Repos is optional and not needed to deploy to a Pi.

- Add one or more **Project folders**. Each is scanned **recursively** for git
  checkouts, including the folder itself. Hidden folders and generated folders
  such as `node_modules`, `.venv`, `build`, `dist` and `target` are skipped.
  By default the scan stops at a project and does not list its nested projects.
  Tick **nested** on a folder to keep scanning inside its projects and find
  those checkouts too; that is slower and can surface vendored clones.
- Added folders and **nested** ticks are local until you press **Save project
  settings** (or **Use these folders** in the setup card). The background poll
  keeps unsaved edits on screen, but they are not persisted until then.
- Use **Manage projects…** on the Projects page or in Settings to choose
  checkouts. A deselected project stays on disk but is hidden from Repos;
  ordinary new projects under the root are selected by default, while nested
  projects found by a deep scan start unchecked and must be included here.
  The selection is stored in `.hlc/config.json` and included in Backup &
  restore.
- A scan stops at 20,000 folders or 500 projects per root. The Projects page
  says so instead of silently returning a short list; narrow the folder if the
  warning appears.
- **Gitea URL** and **Gitea owner** are both empty by default. Filling both in
  enables the backup mirror and the **Check Gitea** actions. Leaving either
  empty disables them. Use `https://` for a non-loopback Gitea: the token is
  sent as a header. Plain `http://` is accepted only for loopback, or with
  `HLC_GITEA_ALLOW_HTTP=1` for a network you trust.
- Gitea is a backup, not a second push remote. It compares refs at startup,
  after a commit or GitHub push for the affected project, and on demand. Use
  **Check Gitea** then sync, or **Queue both**. Prune and force-update are
  configured in **Settings → Repos**; the destructive prune warning lives there,
  and a sync does not prompt again. With prune off, extra Gitea refs are left
  in place and do not mark the backup as behind.
- **Destinations are per project.** The target button on a Projects row opens
  **Push and mirror destinations**. Skipping GitHub keeps commits local and
  shows `skipped` instead of the ahead count; skipping Gitea shows `skipped`
  instead of `missing` or `behind` and stops its ref checks. Both choices are
  reversible in the same dialog, stored by project path in `repo_skips`, and
  included in Backup & restore. The queue and **Check Gitea** leave a skipped
  destination alone.
- A missing Gitea project relies on Gitea's push-to-create. When the project has
  a GitHub origin, its owner must match `gitea_owner`. A project with no GitHub
  origin (a local-only or Gitea-only project) is mirrored as
  `<gitea_owner>/<folder name>`; the folder must be a valid repository name.
  This means a project never pushed to GitHub can still be created in Gitea.
- **Apps and dependencies** are per project, not per root. The gear on a
  Projects row links one built `.app` bundle and the upstream `owner/name`
  repositories that bundle vendors. Suggestions come from a bounded scan of the
  project; the choice is confirmed once and stored per project path. The
  console launches the app and compares the newest GitHub release with the
  version the bundle reports in `Contents/Resources/homelab-app.json`; it never
  downloads or rebuilds anything. **Check app dependencies at startup** runs
  one cached lookup per launch, and **Check deps** on the Projects header runs
  it on demand. A bundle without that file shows *installed unknown* next to
  the newest release rather than a guessed "behind". See [App manifest](app-manifest.md).
- In the native app, the Gitea token is owned by the app: use
  **Homelab Console → Settings… (⌘,)** and it goes to the macOS Keychain. The web
  page hides the field and links there.

### Appearance

System (the default for a fresh install), Dark or Light. The choice is stored
server-side and mirrored in `localStorage` for a flash-free first paint.

## Stack safety and backup profiles

Every stack page has a **Safety & backup** card. It drives the update dialog,
the critical-stack gate and auto-update exclusion.

- **Update level** — `low`, `medium`, `high` or `critical`. Critical stacks are
  manual-only; bulk and auto-update skip them.
- **Data to check** — paths shown in the update dialog before an update.
- **Backup / pre-update note** — the instruction shown in the dialog. It is
  guidance only and runs nothing.
- **DNS-adjacent** — adds a short resolution warning to the dialog.
- **PostgreSQL dump** — optionally names a container, a user env key, a base
  directory env key, and the scheduled/console backup folders. The console then
  offers **Dump fresh copy on Pi** in the update dialog.

Profiles are stored per `host/stack` in `.hlc/config.json`. The built-in
defaults (including the Immich plan) are fallbacks; **Reset to built-in** removes
the workspace override. A profile never accepts an arbitrary shell command:
database dumps always use a validated `pg_dumpall` path and are PostgreSQL only.
Data volumes are never copied automatically.

## Deploys, drift and host files

- A deploy uploads every file in the stack's repo folder, including `.env` and
  configs.
- The **Files** tab has **New file**: enter a relative path such as
  `config/prometheus/prometheus.yml`, paste the contents, and create it. Parent
  folders are created automatically; `.env`, `.env.*` and `*.env` are written
  mode 600. The file stays in the repo until you deploy.
- The **Diff** tab fetches host file hashes, shows additions/changes and any
  host-only files, and returns the plan hash used by the deploy.
- A changed plan is rejected rather than applied blind. Overwriting host files
  requires the review gate. The acknowledgement checkbox lives in the dialog
  **footer**, next to the action button, so it stays visible under a long diff.
  **Push & up** and **Pull & recreate** both push the repo files, so both use
  the same gate; until it is ticked the primary button is disabled.
- Host-only files are listed separately and are never uploaded or deleted by a
  push. Remove stale runtime files deliberately from the stack's **Files** tab.
- **Folders** lists the host stack directory and bind mounts, with a **Terminal**
  action (the browser UI copies the SSH command instead).
- If the repo hash and host hash diverge, the stack is marked **drift**. The fix
  is a repo edit plus deploy, not an SSH edit. A comment-only edit still counts:
  the host file hashes differently until the new file is pushed.
- The badge is a fleet sample, not a synchronous result. A completed deploy
  pushes and verifies immediately, but the stack page can show the previous
  sample for the next monitor interval (about 30 seconds). The page re-reads its
  detail as soon as the sync state moves, so a successful deploy clears without
  a reload.
- Stacks live exactly at `stacks/<host>/<stack>/<compose-file>`. A compose file
  one directory deeper is not adopted; **Stacks** and `./hlc doctor` list
  those paths so you can move them. Files inside a valid stack (for example
  `config/docker-compose.yml`) are ordinary assets.

## Updates and rollback

The update flow is deliberately conservative:

```text
snapshot repo files
  -> rewrite the image pin (compose line or .env variable)
  -> validate compose in a staging dir on the Pi
  -> push
  -> pull only the affected services
  -> docker compose up -d
  -> wait for Docker health and loopback TCP checks
  -> clean up superseded images (optional, on by default)
  -> on failure: restore the snapshot, push, up again
```

- **A slow step still shows life.** Pull and recreate stream their output into
  the run log as it arrives, and print an `… still working` line with the
  elapsed time every 20 seconds while Docker is quiet, so a multi-minute image
  pull is visibly progressing instead of looking hung. The log is never
  buffered to the end of the command.
- **Progress, not a stopwatch, decides a pull is alive.** A pull has a
  ten-minute quiet window that every Docker progress line resets, with a
  one-hour ceiling as a backstop (recreate: a five-minute quiet window and a
  30-minute ceiling). A normal n8n pull can take close to ten minutes on a
  Pi; it must not be rolled back for still extracting. Only a pull that goes
  silent is stopped, and the log gives the reason.
- **One Docker operation at a time per host.** Starting an update, deploy,
  lifecycle action, rollback, rotation or reclaim while one of those is
  running on the same host is refused with a conflict; wait for it to finish.
  The stacks share one Docker daemon, and post-update image cleanup
  (`docker image rm` / `docker image prune`) can otherwise remove content a
  concurrent pull is still committing in containerd.
- **Runs start in the background, not in a popup.** Deploys, lifecycle actions
  and repo queues show a small status chip in the bottom-left corner: a pulsing
  dot, the current step and a clock that ticks every second even between log
  lines. Click the chip to raise the full live log; closing it only closes the
  window, and the chip keeps tracking and reports the outcome. Running work is
  also listed in Activity.
- **An update stays on its row.** Instead of a chip, the target's action button
  gets an inline spinner while the update runs; the button is disabled and
  clicking the spinner opens the live console. Start and completion toast
  notifications are suppressed, so streaming output cannot stack popups. A
  failed run leaves a clickable alert marker on the row.
  The new pin is written before the pull starts, so the next fleet poll can
  mark the target as current and clear its actions. That must not remove the
  row: the Updates table keeps the target and its spinner until the run is
  actually done, and the stack page's Pins & releases table keeps the same
  inline control.

- **Pins & releases** on the stack page shows the repo pin, running image and
  latest candidate. Docker Hub candidates are matched to the host's CPU
  architecture, so an amd64-only tag is not offered to an arm64 Pi; the page
  notes that the newer tag has no build for the host yet.
- **Updates** shows every actionable target with source, release age, safety and
  policy. Each actionable row has a **Release notes** button (also in the
  update dialog and the stack page's Pins & releases) that opens the candidate
  tag's GitHub release notes in the console. A breaking-changes heading gets a
  warning and a `breaking changes` badge; Docker Hub-only sources link to their
  source page instead. Rows are named by service, with the stack in the
  secondary line; services sharing one env pin (for example n8n + its runner
  on `N8N_VERSION`) collapse into one row so they update together.
  **Update all…** queues a serial fleet/host batch; the queue stops at the
  first failure and skips critical stacks.
- A per-stack policy can be `off`, `notify` or `auto`. `auto` is inert until
  **Enable automatic updates** is on in Settings. The sweeper updates at most one
  stack at a time, only when healthy and in sync, and applies a six-hour cooldown
  after a failure.
- **Green means containers *and* ports.** Verify waits for every expected
  container to be running/healthy, then connects to each published port from
  inside the container's own network. Docker's userland proxy answers a
  published port the moment a container starts, so the container address is
  what proves the app is actually listening — that is what stops an n8n update
  reporting done while it is still migrating. A closed port fails the update
  even when Docker health is green; the run log names the failing
  `service:port`.
- Immich's `IMMICH_VERSION` pair is collapsed into one env-pin update. Immich's
  Postgres/Redis are compatibility-managed only inside an Immich stack.
- Compose-only rollback is automatic. Data rollback is not: use the profile's
  backup note or dump.
- **There is no cancel button for a running update.** An update is a thread in
  the console backend, and quitting the app kills its SSH child without
  waiting for a rollback. To stop a pull, terminate the host's
  `docker compose pull` step; the non-zero exit enters the normal failure path
  and restores the snapshot. That only restores compose files — once a newer
  image has started migrating data, roll back with the matching database dump
  instead.

The detailed release rules are in
[Homelab Console → Updates](console.md#updates-that-verify-themselves).

## Docker storage and reclaiming space

Every host poll now reads `docker system df`, so the console can say how much
of a Pi's card Docker is holding and how much of it no container needs.

- The host page has a **Docker storage** section: total size, images in use
  versus present, build cache, stopped containers, and the unused images
  themselves (repository, tag, size, age). The fleet card shows a reclaimable
  symbol once a host has at least 500 MB to give back: a layers icon with the
  size next to it, its meaning in the tooltip.
- **Reclaim space** opens a review dialog that pre-selects the unused images
  and lists build cache and stopped containers as separate opt-ins. Nothing is
  deleted until you press the button, and the run log is streamed like any
  other run.
- Only images that no container references are offered, so running stacks are
  never touched. The selection is re-checked inside the run against a fresh
  `docker system df`: an image that gained a container while the dialog was
  open is skipped and the log says why.
- Removing an image deletes the local copy only. The next deploy or update
  pulls it again, so an update rollback that needs a removed tag costs a pull.
  Keep the last known-good tag if you want a fast offline rollback.
- **Volumes are shown but never removed.** An unused volume can hold data from
  a stack you removed, so the console reports it and leaves `docker volume rm`
  to you.
- **It frees the disk Docker lives on, nothing else.** The card names the
  filesystem(s) holding Docker's store (on a NAS with the containerd image
  store that is usually `/var/lib/containerd` on the OS disk, not the RAID).
  Reclaiming there returns space to that disk only.
- This is the backlog tool. A normal update already removes older tags of the
  *same* repository it just moved past (Settings → **Clean up images after a
  verified update**); use **Reclaim space** for the accumulation across every
  repo, for hosts that were updated outside the console, and for build cache.

## Repos

Repos is the local git half of the console, separate from the Pi fleet.
It scans each configured folder recursively for git checkouts and lets you
deselect the ones you do not want to manage.

- **Projects** lists branch/upstream, dirty files, commits ahead/behind
  origin, Gitea backup state, last commit and a GitHub link.
- **Commit** opens a checklist of changed and untracked files. Ignored and
  build-noise files start unchecked; nothing commits until you click.
- **Push** sends the current branch to GitHub, using your existing git
  credential helper. It never force-pushes and does not manage pull requests.
- **Check Gitea** compares local heads/tags with the configured mirror. The
  project’s Gitea action runs the dry run and syncs in one step; **Queue both**
  pushes GitHub (when ahead and not skipped), then mirrors to Gitea (unless
  skipped). A GitHub failure does not stop the Gitea backup.
- **Push and mirror destinations** (the target button on a row) skips GitHub or
  Gitea per project. A skipped destination shows `skipped` instead of its
  ahead/behind state and is left out of checks and the queue; choose it again
  there to resume. A project with no GitHub origin is mirrored to Gitea under
  its folder name, so it can stay Gitea-only.
- **Open in VS Code** uses `code -n`, with a fallback to the macOS application.

## Backup and restore

**Settings → Backup & restore** writes one zip containing `hosts.json`, every
stack file (including `.env` secrets), and all non-secret settings — including
project folders, project selections, update sources and safety profiles. Tokens and
`.hlc/` state are excluded.

The archive is mode 600 because it contains stack secrets. Treat it like the
`.env` files: keep it off shared storage and delete old copies.

Restore validates the archive, writes a `pre-restore-*.zip` into
`.hlc/backups/`, then replaces hosts, stacks and settings. Telemetry, run logs
and snapshots stay. Use **Choose file…** for a native picker, or type the
archive path.

## Next steps

- [Troubleshooting](troubleshooting.md) — common failures and current limits.
- [Homelab Console](console.md) — architecture, API and detailed behavior.
