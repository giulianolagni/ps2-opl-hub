# ps2-opl-hub

Manages a PlayStation 2 library over the network, for OPL (Open PS2 Loader) and wLaunchELF.
Architecture, environment variables and the `data/` layout are documented in `README.md`.

## Not validated yet

- Nothing has run against a real PS2 or SD card, only a simulated FTP server and temporary
  folders.
- The Docker images have never been built. The Docker tests read the files or simulate
  commands, so a green run does not prove that the images start, that OPL negotiates SMBv1 or
  that UDPBD works.
- The API has no authentication and the frontend has no tests.
- `COV`, `COV2`, `BG` and `SCR` are JPEG, but OPL's `ethGetImage` only opens `.png`: these
  images may not show up over the network even when `has_cover=True`. Whether to switch to PNG
  is undecided.

## Commands

```bash
bash scripts/check.sh       # everything: dependencies, frontend build and pytest (Linux and Git Bash)
```

Single test file, from the repository root:

```bash
backend/.venv/bin/python -m pytest backend/tests/test_zso.py          # Linux
backend/.venv/Scripts/python -m pytest backend/tests/test_zso.py      # Windows
```

There is no linter. `npm run typecheck` in `frontend/` checks types without building.

- Don't run two pytest sessions in parallel: `.pytest_tmp` is wiped on every run.
- The server smoke test is skipped without `frontend/dist`, which is why `check.sh` builds first.
- The API only serves the frontend if `frontend/dist/index.html` exists at startup.
- In development only `http://localhost:5173` may write to the API, so the Vite port is fixed.

Running the app with the default configuration processes the real `data/inbox` and **deletes the
originals** after installing them. To experiment, point `PS2HUB_INBOX_DIR`, `PS2HUB_SMB_DIR`,
`PS2HUB_BACKUPS_DIR`, `PS2HUB_DATABASE_PATH`, `PS2HUB_ART_CACHE_DIR`,
`PS2HUB_METADATA_CACHE_DIR` and `PS2HUB_RUNTIME_SETTINGS_PATH` at a temporary folder, and leave
`PS2HUB_PS2_IP` and `PS2HUB_MX4SIO_MOUNT_DIR` empty. `data/` has no copy in git.

## Git and commits

- Write commit messages, PR titles and descriptions, and documentation in English, using
  Conventional Commits (`feat:`, `fix:`, `chore:`, `ci:`, `docs:`, `refactor:`, `test:`).
- This applies going forward: never rewrite history to translate old commits.
- Never add `Co-Authored-By` trailers or AI tool footers.

## Autonomous delivery

- Complete tasks end-to-end on a feature branch, never pushing directly to `main`: run
  `scripts/check.sh`, commit, push, open a PR (`gh pr create`), wait for CI
  (`gh pr checks --watch`), merge once it is green (`gh pr merge --merge --delete-branch`) and
  sync local `main` (`git switch main && git pull origin main`).
- A task is ready to merge when `scripts/check.sh` passes, new behavior has a test, and the PR
  states what could not be validated (hardware, Docker).
- Don't hand the user a list of `!` shell commands for routine git, PR, merge or release steps
  that `.claude/settings.json` allows. Stop and ask only when CI still fails after fix attempts,
  a destructive operation is genuinely needed, or an explicit safety rule blocks the action.

## Domain rules

### Inbox and library

- Installation is all-or-nothing and never overwrites: the original is deleted right after, so a
  failure halfway would lose the game.
- Invalid content goes to `inbox/erro/`. Environment failures (`OSError`, SQLite) leave the file
  in the inbox, because the file is not at fault.
- The watcher also scans the folder every 5 s: file events don't cross Docker Desktop bind mounts.
- Media type: above 700 MiB is DVD; otherwise `CD-XA001` in the PVD means CD. A BIN with
  2352-byte sectors is always CD. OPL looks for each type in its own folder.
- A failed artwork lookup doesn't affect installation, and enrichment never overwrites existing
  artwork, which the user may have picked.
- CFG precedence: overrides > existing file > catalog. OPL mode N is bit `1 << (N-1)` of
  `$Compatibility`; ZSO always sets bit 1.

### FTP (wLaunchELF's `ps2ftpd`)

- The server accepts one connection at a time. Everything goes through the `Ps2FtpClient` lock;
  sequences use `client.session()`, which is not reentrant. The lock lives in the process, so keep
  a single service instance and a single `uvicorn` worker.
- `mx4sio`, `bdm` and `mass` are blocked because accessing them can crash the console's IOP. Every
  remote path goes through `validate_ps2_path`. Files that merely contain "mx4sio" in their name
  (`mx4sio_bd.irx`) are allowed.
- Server replies are unreliable: `CWD` returns 250 for a missing folder and an interrupted upload
  may return 226. Check existence with `LIST` and verify every upload (size; for OPL, also SHA-256
  by reading it back).
- A backup is only valid with `manifest.json`, written last so that incomplete copies are
  detectable. Restoring requires `confirm=True` and doesn't delete files missing from the backup.

### MX4SIO

- The card is mounted on the computer, never accessed over FTP.
- Nothing is written unless `.mx4sio-sync.json` exists at the card's root: this is what prevents
  writing to the wrong disk.
- Order: validate path and marker, back up `VMC/*.bin`, copy. Nothing is deleted from the card.

### API and frontend

- Don't register a handler for `ValueError`: it would disguise bugs as client errors. Only project
  exceptions map to HTTP statuses, in `api/errors.py`.
- Publish SSE events only from the event loop: `asyncio.Queue` is not thread-safe.
- Writes with another site's `Origin` get a 403, because CORS doesn't stop form submissions.
- `data/runtime_settings.json` takes precedence over `.env`. Only `RUNTIME_FIELDS` go there;
  secrets use `SecretStr` and never appear in logs or responses.
- `frontend/src/api/types.ts` mirrors the backend schemas: change both together.
- SSE events are named, so `onmessage` never receives them: use `addEventListener` on the single
  `EventSource` in `hooks/useEvents.tsx`.
- Cover, CFG and title arrive after the `inbox` `done` event, so the library reloads a few times
  afterwards.
- In `PATCH /api/settings` and `.cfg` updates, send only what changed, to avoid pinning defaults.

### Docker

- SMBv1 is insecure and only present because OPL requires it: it stays in the `ps2-smb` container,
  which mounts only `data/PS2SMB`. Don't enable it on the host or expose it to the internet.
- The app and Samba write to `data/PS2SMB` with the same `PS2HUB_PUID`/`PS2HUB_PGID`; otherwise
  neither can modify the other's files.
- Official OPL doesn't support UDPBD; the `udpbd` profile is experimental.

## Conventions

- Identifiers and new documentation are in English; code comments and docstrings are in Portuguese.
- Paths from outside (API, archives, FTP, `SYSTEM.CNF`, `.cue`) are untrusted: resolve them and
  require `is_relative_to(base)` before touching the disk. Never call `extractall()` without
  validating each member, as `core/archive.py` does.
- Relative paths in the configuration are anchored at the repository root, so they don't depend on
  where the process was started.
- Pass an explicit `encoding` when reading or writing text: the Windows default is not UTF-8.
- Importing a module doesn't create folders or open connections, so tests never touch real data.
- Tests use `tmp_path`, with no network and no `.env`. Game images are copyrighted and never
  committed: generate them with `tests/fixtures/iso_builder.py`.
- New Python dependencies go in both `backend/pyproject.toml` and `backend/requirements.txt`: CI
  uses the former and Docker the latter.
- New `PS2HUB_*` variables also go in `.env.example` (a test enforces it). Claude has no access to
  `.env*` files: give the maintainer the line to add.
