# Video Annotation Review App

A desktop app for manually reviewing camera trap footage and correcting AI model annotations. Built for small wildlife research teams.

## What it does

- **Import model results** — load AI species/behavior/blank predictions from CSV
- **Review videos** — step through footage with inline annotation controls, video player with brightness/contrast adjustment, and keyboard shortcuts
- **Correct and label** — confirm, override, or add species and behavior annotations per video
- **Track progress** — overview dashboard showing annotation coverage, species distributions, and per-camera stats
- **Export** — save reviewed annotations as CSV

Supports multiple projects, English/French UI, dark mode, and configurable confidence thresholds.

**[User documentation](https://wild-chimpanzee-foundation.github.io/review-app/)** (English / Français)

## Requirements

- Python 3.12+
- [`uv`](https://github.com/astral-sh/uv) installed
- `ffmpeg` on PATH (for video transcoding)

## Run from source

```bash
make dev
```

This enables hot reload. Use `make run` to run in native window mode (non-Linux).

## Build standalone executable

```bash
make build
```

Executable: `dist/VideoAnnotation/VideoAnnotation`

### Browser desktop preview

Run `make build-browser` with Node.js and pnpm installed to build
`dist/VideoAnnotationBrowser/VideoAnnotationBrowser` (`.exe` on Windows).
The executable bundles the TypeScript UI and opens it in your default browser
on `127.0.0.1:8765`. It creates a separate `browser-preview` folder in the app
data directory. Stop the server with Ctrl+C in its terminal.

To try an existing desktop project, copy its database into a new workspace on
the first launch. The app reads footage from the project's registered paths.
Edits, backups, logs, and new conversions are stored in the workspace.

```bash
dist/VideoAnnotationBrowser/VideoAnnotationBrowser \
  --workspace /path/to/preview-workspace \
  --source /path/to/review_data.db \
  --annotator Alice
```

Omit `--source` to reopen that workspace. Use `--no-browser` to open the URL
manually, or `--port` to choose another port. If the workspace database fails
to open, the launcher opens its database recovery page. Restore a backup or
confirm that you want an empty database. The staged restore preserves the
previous database, and startup details are in the workspace's `app.log`. The published desktop release
continues to provide the workflows listed in the [TypeScript port tracker](docs/decisions/typescript-port-tracker.md).

### Cross-platform builds via GitHub Actions

Push a version tag to trigger automated builds for Linux, Windows, and macOS:

```bash
git tag v1.0.0
git push origin v1.0.0
```

Executables appear in the **Releases** page after ~5–10 minutes.

## Data storage

Config and database are stored in platform-specific user directories:

| Platform | Path |
|----------|------|
| Linux | `~/.local/share/VideoAnnotation/` |
| macOS | `~/Library/Application Support/VideoAnnotation/` |
| Windows | `%LOCALAPPDATA%\VideoAnnotation\` |

The SQLite database (`review_data.db`), `config.yaml`, and NiceGUI browser-session files
(`nicegui/`) are written there — nothing is stored next to the executable. The selected
project is remembered per annotator name in the local database, across restarts and
logout/login—even when annotators share a browser. New annotators and those whose
remembered project was deleted start at the project picker. Browser cookies identify
the current login session, not ownership of the remembered project. `NICEGUI_STORAGE_PATH` can override the session
storage directory. Existing session files in the old working-directory `.nicegui/`
folder are copied on first use of the new default directory.

## Database Management

The app includes a built-in backup and restore system found under **Settings → Database Management**.

- **Automatic Backups** — Backups are created automatically on application startup, shutdown, and before risky operations (database reset, project deletion, or restoration).
- **Manual Backups** — Trigger a backup at any time and download the `.db` file directly.
- **Restoration** — Restore the database from a list of local backups. A safety backup of the current state is always created before restoration.
- **Retention** — The app keeps the last 5 backups plus one daily milestone for each of the last 7 days.

Backups are stored in the `backups/` subdirectory of the data folder.

## Model import CSV format

The app expects a CSV with one row per annotation:

```
video_uid,annotation_type,model_name,value_text,value_num,probability,t_start_sec,t_end_sec
CAM01/VIDEO_001.mp4,species,species_model_a,deer,,0.92,0,12.0
CAM01/VIDEO_001.mp4,behavior,behavior_model_a,reacts_to_camera,,0.83,0,12.0
CAM01/VIDEO_002.mp4,blank_non_blank,blank_model,blank,,0.98,0,
```

A template is available in the Import page. Long-format CSVs are auto-detected; wide-format CSVs (one column per model) can be mapped interactively.

## Species and behavior configuration

By default all species and behaviors from the bundled CSVs (`review_app/data/species.csv` and `review_app/data/behaviors.csv`) are available app-wide. Per-project overrides can be configured in **Settings → Advanced → Project Species & Behaviors**.

### Per-project species list

Select which species are available for annotation in a given project. When a project has a species list configured, only those species appear in the annotation dropdowns and filters. Other projects are unaffected.

### Per-project behaviors

For each species in the project, you can override which behavior options appear. If no override is set for a species, the global behaviors from `behaviors.csv` apply.

### Custom species and behaviors

Add one-off species or behaviors via the **+ Add** buttons. Custom entries are marked `is_custom = 1` in the database and are never overwritten by the bundled CSVs on restart.

### Bulk import via CSV

Upload a CSV to replace the project's species list or behavior assignments:

**Species CSV** — semicolon-separated, requires a `scientific_name` column:

```
scientific_name;name_en;name_fr;group_en;group_fr;iucn
Capreolus capreolus;Roe deer;Chevreuil;Deer;Cervidés;LC
```

**Behaviors CSV** — semicolon-separated, requires `scientific_name` and `key` columns. Use `*` as `scientific_name` to apply a behavior to every species in the project:

```
scientific_name;key;name_en;name_fr
*;does_not_react;Does not react;Ne réagit pas
*;reacts_to_camera;Reacts to camera;Réagit à la caméra
Capreolus capreolus;grazing;Grazing;Pâturage
```

Rows with a specific `scientific_name` are applied on top of any `*` rows for that species only.

## Browser review prototype

Run the browser review workspace on loopback in a new empty workspace, or copy
an existing desktop database into a new workspace. Choose a project in the
header, then open Species or Distance to review that project's videos.

```bash
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend run build
# Start with a new empty workspace and create an account in the browser
uv run python -m review_app.lan \
  --workspace "$HOME/review-app-browser-copy"
# Or copy an existing project database into a new workspace
uv run python -m review_app.lan \
  --source "$HOME/.local/share/VideoAnnotation/review_data.db" \
  --workspace "$HOME/review-app-desktop-copy" \
  --annotator Jonas
```

Open `http://127.0.0.1:8000`. A new or empty workspace initializes an empty
database; passing `--source` copies an existing database. Reuse the same
workspace path to reopen it. The launcher reads copied-project footage from its
registered paths. Annotation changes and newly converted videos are stored in
the workspace. Pass repeatable `--task DISTANCE_TASK_ID` options only if you
want to restrict the queue to specific tasks. The default queue includes all
eligible Distance work in the selected project.

On standalone first run, create an account with a display name; the username is
generated automatically and a password is optional. Sign out to switch between
local accounts. Each local account can access projects in that workspace.

The NiceGUI app continues to provide the full Import / Export workflow.

See [Shared LAN Review App](docs/decisions/shared-lan-review.md) for the
architecture decisions, pilot milestones, and NiceGUI cutover criteria.

### Compare NiceGUI and TypeScript pages

Use the comparison runner during the UI port. It builds the frontend, launches
both apps on loopback with isolated copies of the same database, and captures
paired screenshots for Overview, Species Review, Distance Review, and Settings.
It selects the same project in each app and aligns the Distance target species.
It does not write annotations to the source database.

```bash
make compare-ui
# Optional: choose the database and local account to seed
uv run --with selenium --with pillow python scripts/screenshots/compare.py \
  --source-db /path/to/review_data.db --annotator alice
```

The paired images and a `manifest.json` are written to `reports/ui-comparison/`. See the
[TypeScript port tracker](docs/decisions/typescript-port-tracker.md) for
page-by-page status and remaining work. Chromium and its WebDriver must be
available on `PATH`.

To start the account-backed shared mode, add `--shared` to the new-workspace
command. On the first launch, the server prompts in the terminal for the
first admin display name and password. It derives that account's username from
the display name. Other users register in the browser; an admin must grant
project access before they can review a project. It binds to all network interfaces by
default. Registration and sign-in work over HTTP on the trusted team LAN.
Use `--host` with the server's LAN address to listen on a specific interface.
HTTPS is optional. Admins can manage project grants, set another account's
password, and map existing annotation author IDs in **Manage accounts**. The
same operations are available through the FastAPI
admin endpoints documented at `/docs`. New review work uses the account's
stable identity; mapped legacy author IDs are retained unchanged.
