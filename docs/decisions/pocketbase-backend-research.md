# PocketBase backend and desktop packaging

**Research note · 2026-12-09**

The [accepted architecture](shared-lan-review.md#decision) keeps Python,
FastAPI, and SQLite. Revisit these alternatives if the Windows installer trial
or shared LAN pilot exposes a requirement the current stack cannot meet.

A custom Go application using PocketBase as a library can serve the compiled
TypeScript UI, run Review App's domain logic, and own its SQLite database. The
same executable can run a shared LAN server or launch an offline local workspace
in the default browser. A Tauri window can host that local UI if the desktop
release needs a dedicated window. [PocketBase Go framework](https://pocketbase.io/docs/go-overview/) ·
[Go embedded files](https://pkg.go.dev/embed) · [Tauri sidecars](https://v2.tauri.app/develop/sidecar/)

## TypeScript cutover

The current tracker still lists model CSV import, distribution and setup bundle
workflows, and startup database recovery as unported. Assignment planning,
delivery, return, and workload and progress are partial, as are the deployment
folder review queue and unavailable-reference handling. Walk through the
represented setup, review, overview, and Settings workflows against the same
data. Check saved results and offline package round trips alongside the UI
comparisons. The accepted TypeScript workflows and their FastAPI behavior form
the baseline for the backend port. [TypeScript port tracker](typescript-port-tracker.md) ·
[NiceGUI cutover criteria](shared-lan-review.md#retire-nicegui-after-the-workflow-cutover)

## Backend scope after TypeScript parity

Keep the frontend's relative URL, payload, and error contracts while replacing
FastAPI with custom Go routes. Port the operations that join several records or
touch the filesystem, including revision-checked saves, assignment changes,
bulk imports and package application, folder matching and relinking, footage
probing and conversion, and backup and recovery. Each review mutation should
check project access and revision within the operation that commits the edit.
PocketBase's `RunInTransaction` supports this shape and still allows only one
writer at a time. Keep conversion and other long-running work outside the write
transaction. [Frontend API client](../../frontend/src/shared/http.ts) ·
[Current Distance save](../../review_app/lan/server.py#L588) ·
[PocketBase Go routing](https://pocketbase.io/docs/go-routing/) ·
[PocketBase transaction API](https://pocketbase.io/docs/go-database/#transaction)

Port the Species queue, label saves and tags, the Distance timing, reference,
sample and completion rules, and the project, deployment and vocabulary
operations that feed them. Preserve the existing Distance conflict response
and draft handling. The shared LAN plan also calls for revision checks on
Species saves and live Distance allocations. Keep the offline handout and
return formats compatible, including frozen media scope, existing IDs,
repeat-import behavior and the return conflict choices. Use the existing
workflow tests and fixture databases to check behavior across both backends.
[Species save](../../review_app/lan/species_review_api.py#L232) ·
[Distance edits](../../review_app/lan/edits.py) ·
[Shared LAN pilot](shared-lan-review.md#lan-pilot) ·
[Assignment round-trip tests](../../tests/test_assignment_handoff_roundtrip.py)

Use Go for the first implementation. PocketBase's JavaScript extensions can
define routes, hooks, and migrations, but the embedded engine needs ordinary
JavaScript output and has its own runtime APIs. Node and browser dependencies
only work if they avoid those environments' APIs. Go gives the app direct
control over SQLite, HTTP range responses, filesystem access, and subprocess
lifecycle. [PocketBase extension comparison](https://pocketbase.io/docs/use-as-framework/) ·
[JavaScript runtime limitations](https://pocketbase.io/docs/js-overview/#caveats-and-limitations) ·
[Go HTTP range support](https://pkg.go.dev/net/http#ServeContent) ·
[Go subprocess API](https://pkg.go.dev/os/exec)

### Data cutover

Keep the existing relational shape for densely linked review and handoff tables
in the first Go release. PocketBase can run SQL alongside its collections.
Adopt collections selectively where they remove enough code to justify the
change. A legacy SQLite file needs a staged importer even if much of the
schema carries over. PocketBase initializes and versions its own database and
has no generic importer for existing app data. [Current schema](../../tests/fixtures/schema_snapshot.sql) ·
[PocketBase Go database API](https://pocketbase.io/docs/go-database/) ·
[PocketBase migrations](https://pocketbase.io/docs/go-migrations/) ·
[PocketBase import/export FAQ](https://pocketbase.io/faq/)

1. Make a consistent snapshot of the source and verify its version. Normalize
   supported legacy versions in the staging copy. The published Python upgrader
   could be a one-time migration tool during rollout. A Python-free installer
   that directly accepts older backups needs an equivalent supported upgrade
   path. [SQLite backup API](https://www.sqlite.org/backup.html) ·
   [Review App migration runner](../../review_app/backend/db/migrations.py)
2. Initialize the target in a separate workspace and copy records in dependency
   order. Preserve existing IDs where the schema permits. For any table mapped
   to a collection, keep an explicit legacy-ID mapping through all references.
   Verify annotation attribution and aliases, task-to-reference links,
   allocations, paths, and archive and return-package identities. In collection
   mappings, account for zero defaults on typed fields. For example, an
   unmeasured distance and a measured zero are distinct states today.
   [Existing schema](../../tests/fixtures/schema_snapshot.sql) ·
   [Distance sample constraints](../../review_app/backend/db/models.py#L673) ·
   [Assignment handoff](assignment-handoff.md) ·
   [PocketBase collections](https://pocketbase.io/docs/collections/)
3. Check integrity, foreign keys, counts by project, review/export parity,
   footage resolution, and a fresh-machine restore before publishing the new
   workspace. Rehearse on typical 500 MB–1 GB databases with embedded assignment
   ZIPs. Retain the source for rollback and define how edits made after cutover
   would be recovered. [Review App database and recovery](database-and-recovery.md)

PocketBase's ZIP backups snapshot its full data directory, including local
uploads. Registered footage, external conversion caches, and any assignment
archives moved outside that directory need their own recovery plan. Keep the
app's recovery UI and operator-facing retention, pre-operation backups, and
relinking behavior. Measure save latency during bulk import and backup on the
LAN pilot. PocketBase uses SQLite WAL and offers no built-in PostgreSQL backend
if the app outgrows SQLite's write concurrency. [PocketBase backup and restore](https://pocketbase.io/docs/going-to-production/#backup-and-restore) ·
[PocketBase database FAQ](https://pocketbase.io/faq/) ·
[Review App recovery requirements](database-and-recovery.md)

### Accounts, live progress, and footage

PocketBase supports password login with a unique username, but its default API
uses stateless auth tokens and has no server-side logout. Preserve Review App's
`HttpOnly` cookie sessions, immediate revocation, project grants, legacy
aliases, and admin-issued setup and reset codes if following the existing LAN
decision. Port the app-owned session endpoints and check access on custom
routes, including media and exports. If clients later use collection APIs,
configure their list/view/write rules separately. Built-in PocketBase
superusers bypass those rules, so an app coordinator role should remain an app
role. [Shared LAN account design](shared-lan-review.md#user-accounts-and-passwords) ·
[PocketBase authentication](https://pocketbase.io/docs/authentication/) ·
[PocketBase API rules](https://pocketbase.io/docs/api-rules-and-filters/)

PocketBase can push collection record changes via server-sent events. That
could refresh progress or queues once a write commits. Existing app-owned SQL
changes do not automatically emit record events. If adding a live feed for
those writes, publish project-scoped notifications after commit and refetch
on reconnect. Keep stale-write checks on the save route.
[PocketBase realtime API](https://pocketbase.io/docs/api-realtime/) ·
[Custom realtime messages](https://pocketbase.io/docs/go-realtime/) ·
[Raw SQL and hooks](https://pocketbase.io/docs/go-database/#transaction)

Keep footage on registered local disks or LAN shares. Serve it by authorized
clip or reference ID through a same-origin route that supports HTTP ranges and
seeking. PocketBase file fields store uploads and have a separate protected-file
token flow, which would change how the browser accesses video. Port the
`ffprobe` and `ffmpeg` workflows for sync, thumbnails, and conversion. For a
fully offline installer, ship both tested executables for each target. Current
conversion calls `libx264`, which makes the FFmpeg build GPL when enabled.
Check redistribution terms for the selected builds.
[Current footage route](../../review_app/lan/server.py#L639) ·
[Current video tools](../../review_app/backend/video_tools.py) ·
[Current H.264 conversion](../../review_app/backend/provider/video.py#L602) ·
[Go HTTP range support](https://pkg.go.dev/net/http#ServeContent) ·
[PocketBase file storage](https://pocketbase.io/docs/files-handling/) ·
[FFmpeg x264 configuration](https://ffmpeg.org/general.html#x264) ·
[FFmpeg redistribution guidance](https://www.ffmpeg.org/legal.html)

## Desktop distribution

| Option | Packaging |
| --- | --- |
| Default browser | Build Vite, embed the result in the Go binary, and serve it on loopback. Package the executable and video tools per OS and architecture. This follows the current browser desktop preview with a Go runtime in place of PyInstaller. [Current launcher](../../review_app/lan/desktop.py) · [Go embed](https://pkg.go.dev/embed) · [PocketBase static routing](https://pocketbase.io/docs/go-routing/#serving-static-directory) |
| Tauri v2 | Put the Go backend in `bundle.externalBin` with a platform- and architecture-specific sidecar file. Start it from the shell, wait for the local server, and open the server's URL in the Tauri window. The UI, REST API, and media then share one HTTP origin. Tauri uses OS-specific webviews, so test codec support, frame-seeking and reference playback on each target. [Tauri sidecars](https://v2.tauri.app/develop/sidecar/) · [Tauri webview URL](https://docs.rs/tauri/latest/tauri/enum.WebviewUrl.html) · [Platform webviews](https://v2.tauri.app/reference/webview-versions/) |
| Electron | Bundle the same Go executable as a packaged resource, launch it from the main process, and load its loopback URL in a `BrowserWindow`. Electron ships Chromium and Node.js, which makes the browser engine consistent across builds and adds a runtime to distribute. [Electron introduction](https://www.electronjs.org/docs/latest) · [BrowserWindow](https://www.electronjs.org/docs/latest/api/browser-window) · [Electron Forge packaging](https://www.electronforge.io/config/configuration) |

For standalone, bind to `127.0.0.1`, use the platform's user-data directory, and
make the launcher own startup, readiness, port selection, single-instance
handling and shutdown. Preserve named local profiles and request protections.
Keep LAN launch a separate explicit mode with shared accounts and HTTPS for
regular use. Build native artifacts for the current Windows, macOS, and Linux
release targets and exercise offline first launch, relinking, seeking,
transcoding, and reopening an existing workspace. A Tauri release also needs
sidecar lifecycle tests and distribution signing as appropriate for each target.
If the Windows installer must work offline on machines without WebView2,
bundle the offline runtime installer.
[Current launcher](../../review_app/lan/desktop.py) ·
[Shared LAN deployment](shared-lan-review.md#lan-pilot) ·
[Desktop release workflow](../../.github/workflows/build.yml) ·
[PocketBase health endpoint](https://pocketbase.io/docs/api-health/) ·
[Tauri distribution](https://v2.tauri.app/distribute/) ·
[Tauri Windows offline installer](https://v2.tauri.app/distribute/windows-installer/#offline-installer)

The first prototype can combine an imported project, the existing TypeScript
Distance page, one authorized seekable media route, a revision-checked save,
and a loopback launch. This tests the main migration and packaging assumptions
before taking on the remaining workflows. Pin PocketBase and rehearse upgrades
and restores with each planned update. The upstream documentation currently
lists v0.43.1 and cautions that breaking changes and manual migrations can occur
before v1.0. [PocketBase compatibility policy](https://pocketbase.io/docs/)
