# TypeScript UI Port Tracker

This tracker compares the NiceGUI routes with the browser rewrite in
`frontend/`. Status describes workflow coverage, not whether the rewrite is
ready to replace NiceGUI. Record a page as complete only after its workflows
and data behavior have been checked against the NiceGUI page.

Read the [TypeScript frontend guidance](../../CONTRIBUTING.md#typescript-frontend)
before changing a ported workflow.

Use `make compare-ui` to launch both apps against isolated copies of the same
database with headless Chromium, then write paired screenshots under
`reports/ui-comparison/`. The NiceGUI server starts with `--no-browser`. Each page
folder contains `nicegui.png`, `typescript.png`, and `comparison.jpg`.
Interaction states use the same files inside named subfolders. The runner
captures scrolled views, review filters and panels toggled open and closed,
AI review thresholds, and Settings in dark mode, restored light mode, and
French. The French pair exercises the language preference in both apps.
The runner selects the same project in both apps and the same target species
for Distance Review. It also compares the deployment catalog and opens the
same deployment in both detail views when the project has deployment cards.
The focused Distance Review run captures the add-individual dialogue, open age
and tag menus, box drawing, and the result of creating an individual with an
infant in both isolated databases. It also opens the sample behavior picker,
behavior confirmation, camera timestamp alignment, add-reference-frame
dialogue, and apply-to-end overwrite dialogue in both apps. The visibility
controls are captured in both selected states, and the add-reference dialog's
default whole-meter distance is compared side by side.
The setup comparison also switches to a disposable project whose media folder
is missing, then restores the original project. Its paired capture is in
`reports/ui-comparison/project-picker-switched/`. The NiceGUI page requests a
missing-folder notification; differences in toast visibility and timing are
not treated as parity gaps.
For a focused deployment and Distance Review run, use
`make compare-ui COMPARE_UI_ARGS='--page deployments --page distance-review'`.
This includes folder review and path comparison, the compact annotation panel,
and image controls for each Distance Review player when footage is available.
`manifest.json` records the selected project and deployment, routes, image
paths, and scroll positions for each interaction state.
Pass `--source-db PATH` to compare a different database, `--project NAME` to select
the same named project in both apps, or `--annotator NAME` to use a different
local profile. Screenshots are evidence for visual review;
they do not automatically validate workflow parity.

## Browser routing and page lifecycle

The browser router owns navigation and history. Feature code lives under
`frontend/src/features/`, with workspace and session setup under
`frontend/src/app/`. A Distance Review URL uses
`/distance-review?task=<task UUID>`. The task identifies the project, animal
video, and target species. Opening a task link selects its project when the
account has access and the task is available in the queue.

Standalone and shared Chromium runs with generated footage verified direct
Settings and Distance URLs, Species Back and Forward with a selected video,
Distance task URLs across project switches, and updates to the URL when
advancing or returning in the queue. The runs also exercised the three
Distance choices, keyboard navigation, sample save, playback cleanup,
session expiry, and rapid reopening while a previous Distance request was
still pending.

## Page status

| NiceGUI page | TypeScript page | Status | Still needed |
| --- | --- | --- | --- |
| `/login` | Accounts use shared registration and session flows; standalone permits passwordless accounts | Partial | Walk through blank first-run registration, username generation and collisions, passwordless multi-account switching, shared password sign-in, zero project grants on registration, admin project assignment and password reset, logout, and preservation of existing authorship in both modes. |
| `/` project picker | Project selector and project manager | Partial | Project switching, creation, package opening, and backed-up deletion are represented. Switching returns to the workspace and records the active project locally and as most-recent in the database. Legacy and assignment package opening have now been walked through in both apps. Assignment opening also verifies the working-assignment overview and a successful return ZIP download. A missing-footage assignment was opened in both apps through the explicit continue path. Paired Chromium confirmed empty-project restore and project deletion confirmation. A disposable browser test removed a media root between creation and sync, then recovered through Retry video sync after reconnecting it. |
| `/setup` setup wizard | Project setup page | Partial | Fresh project creation and initial sync were directly compared, along with navigation from setup to Species review; TypeScript now hides the setup page on that transition. Paired Chromium restored the same local backup from first-run setup and selected the restored project in both apps. Future-schema backups are disabled. Legacy package open matched on fixture video sync and imported species, model annotation, and metadata counts; it also rejects folders without supported videos. Assignment package sync was compared for a single media root, including explicit missing-footage open, and its overview handoff card and return ZIP endpoint are verified. Package flows report sync progress and can retry, map package identities, and report missing assignment footage and legacy import counts. Setup and Settings share a centered video-sync progress popout. Setup places the four result counts in its Project set up dialog, while Settings keeps them in the popout; compare progress, error, and completion states against NiceGUI in both entry points. The create-and-review action opens the flagged folder queue after sync. A disposable browser test confirmed the unmatched-reference warning and handoff to the folder review queue after sync. Multiple media roots are unsupported and are outside the parity scope. |
| `/overview` | Overview | Partial | Summary cards, annotation progress, species progress, and filtered review links are represented. The paired run exercised both results CSV downloads. Overview and Import / Export use the same assignment workload table. The browser camera map uses the shared provider coordinates and Leaflet. A disposable Chromium check verified offline markers, the workload card, and leaving and reopening Overview. OpenStreetMap tiles are opt-in. Check deployment and missing-footage actions with the matched project. |
| `/deployments` | Deployment catalog, details, and folder review | Partial | The catalog, metadata editor, deployment-filtered Species queue, side-by-side folder comparison, suggested matches, path highlighting, and preview/apply assignment are available. Folder review still needs the NiceGUI queue and unavailable-reference handling. |
| `/review` | Species Review | Partial | Species observation cards no longer expose behavior or individual-tag controls; their save payload omits both while the backend preserves existing stored values when omitted. Distance Review keeps its behavior and tag controls. The video tag control follows NiceGUI's active removable chips, fuzzy-search dropdown, Enter for a single match, Backspace removal, immediate save, and tag colors/icons. Still compare these interactions in Chromium and walk through queue filters, manual and AI annotations, review-later, assignment restrictions, keyboard controls, media conversion, and empty/error states. |
| `/distance-review` | Distance Review | Partial | The TypeScript selector now loads enabled, manually annotated target species from the same project-scoped provider used by NiceGUI, rather than inferring choices from currently available task rows. This keeps an eligible species selectable when all its footage is temporarily unavailable or lacks a deployment. Assignment copies restrict choices to species in their frozen task scope. Reopening Distance Review refreshes tasks so Species annotations and reference-video tag changes are reflected. The queue still requires a target species before showing tasks. The add-individual dialogue keeps the animal player in the modal, supports box drawing, age, sex, tags, and infant creation; attribute and tag menus are compared open, and the focused run creates a parent and infant in both isolated databases. The behavior picker and confirmation, clock alignment dialog, add-reference-frame dialog, both visibility selections, and apply-to-end overwrite dialog are captured in both apps. The clock dialog now uses the larger custom player and NiceGUI-style frame, timestamp correction, and estimate controls; it opens at the video midpoint. Its updated layout and interactions still need a paired Chromium comparison. Paired Chromium advanced and returned to the original task, played a sample interval, and reached sample save. A generated-footage Chromium run verified saved clock alignment, reference creation, moving and retiring frames, and absence completion. Focused API regressions verify sample correction, apply-to-end, completion, stale-edit rejection, and preserving measurements after retiring a reference frame. |
| `/data-assignments` | Dedicated Import / Export page | Partial | The TypeScript browser app opens the dedicated page at `/data-assignments`; the action chooser dialog belongs to the desktop/NiceGUI flow. Chromium verified both results CSV downloads, species collection import, and model import through the new entry point. On a disposable project with saved Distance samples, Chromium verified preview, selection, filter validation, and a TSV download that matched the provider output byte for byte. Focused API tests cover standalone access and shared admin-only export. Chromium verified video metadata template download, immediate import of a standard CSV, and external column mapping with matched/unmatched counts and EPSG reprojection. Metadata uploads use the browser port’s 100 MiB CSV limit. Chromium verified AI Distance ZIP validation and retry, missing Species label acceptance, pending-sample import, saved prediction inspection, and confirmation of both draft replacement and reference overwrite. The API tests cover stale overwrite rejection, repeated import, and shared admin access. Chromium verified existing Species annotation import from external and app-exported CSVs, including column and species mapping, filtering, preview invalidation, and append with historical authorship preserved. Focused API tests exercise standalone and shared admin access and replace versus append for blank-video rows. Species CSV uploads use the browser port’s 100 MiB CSV limit. A read-only Assignments area shows the provider workload summary for Species videos and Distance tasks. Chromium verified its empty state and navigation on a disposable project. Focused API tests verify the shared admin-only gate, empty response, and frozen assignment ZIP download against provider bytes. Chromium verified return upload, preview, and acceptance on a disposable origin and working project. Assignment preparation and Species footage ZIP export are implemented. Chromium prepared and downloaded a frozen Distance assignment, and downloaded a Species footage archive with the expected folder and manifest. Distance species assignment, Species export, and Species import now use the shared searchable checkbox picker instead of native modifier-key selection. The frontend build passes; browser layout and interaction comparison remains to be captured. Focused API tests compare the exported footage bytes against the desktop provider output. |
| `/model-import` | Model import dialog from Import / Export | Partial | Chromium verified template download, normalized CSV validation/import, wide-format annotation mapping, and camera/stem path fallback with a visible fallback summary. An invalid CSV shows a validation error, and a subsequent valid CSV imports successfully. A 10 MiB CSV preview succeeds; API parsing, normalization, validation, and import run in a worker thread, and the bounded error list reports how many rows it omits. A bad probability row is compared against NiceGUI; see [paired validation state](../../reports/ui-comparison/overview/model-import-invalid-row/comparison.jpg). The 100 MiB preflight limit is verified in Chromium. Compare NiceGUI's upload-size behavior and larger files directly. |
| `/distribution` | Import / Export → Assignments | Partial | Matches the NiceGUI redirect and reuses the assignment, return, and CSV exchange workflows. The setup page handles assignment and legacy bundles through the same provider. Offline handoff on an independently installed coordinator and reviewer setup remains a cutover check. |
| `/settings` | Settings | Partial | Paired Chromium compared project species, Distance targets, tags, user management, recovery controls, thresholds including keyboard changes, dark/light themes, and French. Project species and Distance targets now share a searchable checkbox picker with explicit select-all and clear actions, avoiding modifier-key selection and long chip walls. The Add custom tag dialog now supports Video, Species individual, and Distance individual scopes, plus an optional Lucide icon; the API preserves the existing video-only default for older callers. Frontend build passes; the new tag creation flow has not yet been compared in Chromium or against NiceGUI. Settings uses the shared video-sync popout described under Setup; compare progress, error, and full result counts against NiceGUI. Verify the remaining settings mutations on a disposable project, including reset, log download, and directory updates. |
| `/db-error` | Standalone startup recovery | Deferred for shared mode | The recovery page remains part of the standalone desktop launcher. Shared mode does not expose a recovery page; proper shared-mode recovery integration is deferred. |

## Import / Export: assignment and footage contracts

The TypeScript app routes uploads and downloads through `shared/http.ts`.
Uploads use multipart fields or the existing JSON contract for collection CSVs.
Manual and AI Results CSV exports use native HTTP attachments from the download
button. Firefox and Chromium saved both files with Blob URLs disabled, and
Chromium verified the same flow in shared mode. Other downloads and the
browser-generated collection template use the shared Blob download helper.
Chromium also verified the collection template download and both metadata and
collection CSV uploads in standalone and shared mode. The
assignment package and return API tests currently fail during archive preparation
because the deployment snapshot omits the required `folder_reviews` field.

This section records the source workflows and API contracts. The
endpoints are project-scoped and should use the existing shared-mode
admin gate used by assignment summaries and exports. Standalone mode keeps the
same endpoints without account authorization. In shared mode, recipient choices
must be project-authorized accounts; do not create an arbitrary annotator label
that has no account or project grant.

### Prepare assignments

The NiceGUI workflow has Species and Distance stages, followed by review and
package preparation.

- **Species selection:** Start from the current allocation, split each camera
  chunk by its existing recipient, and include eligible videos omitted from
  camera chunks in an “other videos” group. Show videos, cameras, hours, and
  unknown durations. The user can set or clear a recipient per group, select
  recipients for auto-distribution, and run the existing flexible distribution
  algorithm. Auto-distribution returns a draft mapping and chunks; it does not
  itself persist allocations.
- **Distance selection:** Choose one or more eligible target species. For each,
  preview the eligible task videos and show camera, recorded time, availability,
  unknown-time count, and unresolved-camera count. An optional shared daily
  time window can be overridden per species. Changing a time field invalidates
  that species’ preview. A prepared request contains the exact IDs in the
  refreshed preview, the target species, and the effective time window. Missing
  footage remains in the selected scope.
- **Review and prepare:** Group requests by recipient and show the workload for
  every request. Reject empty requests and recipients that are no longer valid.
  Prepare each assignment separately and report success, missing footage, or an
  error per item so a failed item can be retried. Species preparation freezes
  the package and updates live video allocations in the same provider
  transaction. Distance preparation freezes the selected work and its required
  reference footage without changing Species allocation. Once prepared, offer
  the saved assignment details and a package download. The current NiceGUI page
  can write several package files to a chosen server-side folder; the browser
  port should download a ZIP containing the individual assignment ZIPs instead
  of accepting a server filesystem path.
- **Recipient creation:** NiceGUI can add a free-form annotator name while
  preparing. The shared TypeScript workflow should use the account-management
  flow and only offer recipients who have project access. Standalone can retain
  the existing local annotator list.

API surface (all under `/api/overview/{project_id}`):

| Method and path | Contract |
| --- | --- |
| `GET /assignments/preparation-options?lang=en` | Return valid recipients, current Species work groups (stable group ID, label, video IDs, recipient, workload), any unallocated video IDs to clear when applying the revised allocation, and Distance target-species options. Include missing media in assignment groups where the provider does. |
| `POST /assignments/recipients` | Standalone only. Accept `{ "name": "..." }` and register the local annotator through `add_annotator`. In shared mode, use the existing account-management endpoint and require the account to have project access. |
| `POST /assignments/auto-distribute` | Accept `{ "recipients": ["..."] }`; return the provider’s draft chunk-to-recipient mapping and chunk IDs/video IDs/workloads. This is a preview operation and must not mutate saved allocations. |
| `POST /assignments/distance-selection` | Accept `{ "target_species": "...", "start_time": "HH:MM|null", "end_time": "HH:MM|null" }`; return exact eligible videos plus unknown-time and unresolved-camera counts, matching`preview_assignment_distance_selection`. |
| `POST /assignments/prepare` | Accept an ordered batch of `{ "stage": "species|distance", "recipient": "...", "video_ids": ["..."], "target_species": "...|null", "start_time": "...|null", "end_time": "...|null" }` requests and optional `clear_video_ids` for the Species allocation update. Return one outcome per input request, including prepared assignment ID, video count, missing IDs, or a safe error. Each item commits independently, matching the current provider calls; retries must target failed items only. Validate every ID against the project and revalidate recipient, stage, target species, and preview scope at preparation time. |
| `POST /assignments/packages` | Accept `{ "assignment_ids": ["..."] }`; validate that every ID is an active origin assignment in this project and return a ZIP whose entries are the frozen assignment package ZIPs. This replaces NiceGUI’s server-folder destination for the browser workflow. |

`GET /assignments` and `GET /assignments/{assignment_id}/package` already exist
for the read-only assignment summary and a single frozen package download. The
new endpoints should share their project authorization behavior and return
validation failures as `422`, stale/changed scope as `409`, missing project or
assignment as `404`, and shared non-admin access as `403`.

### Export Species footage

NiceGUI offers the manually annotated species found in the project, localized
display names, a select-all action, and an optional destination directory. It
copies available videos into one sanitized species folder per selected species,
preserving each video’s relative path under its registered project root. Its
default destination is a timestamped folder beside the first video root so a
later project sync does not ingest the copies. Missing files are skipped when
other files can be copied; an all-missing selection is an error. A browser
cannot select a directory on the server, so the TypeScript port should deliver
the same folder structure as a browser-downloaded ZIP and include a summary of
copied and missing files. Keep the export admin-only in shared mode.

API surface (under `/api/overview/{project_id}`):

| Method and path | Contract |
| --- | --- |
| `GET /species-video-export/options?lang=en` | Return only species present in manual annotation records, with scientific key, localized display label, and the sanitized folder label used for output. |
| `POST /species-video-export` | Accept `{ "species_names": ["..." ] }`; validate non-empty, project-scoped species selection, then return a downloadable ZIP grouped by folder label and relative source path. Report copied and missing counts in response headers or a manifest in the archive. Fail if no matching annotated videos or if all matching files are unavailable. Do not accept an arbitrary server output path. |

The ZIP implementation must avoid loading all source footage into memory at
once, preserve the provider’s distinct-video selection, and ensure the archive
cannot contain paths outside the registered project roots. Compare archive
contents against `export_videos_by_species` on a disposable project before
calling this workflow complete.

## Shared cutover work

- [ ] Complete the page walkthroughs above and turn discovered gaps into scoped tasks.
- [ ] Verify keyboard, loading, empty, error, and confirmation states at the same viewport and with the same project.
- [ ] Confirm offline behavior and package import/export needs before retiring the desktop pages.
- [ ] Update the status and remaining-work entry as each page changes; link the relevant comparison screenshot or issue.
- [ ] Keep NiceGUI until required workflows have TypeScript replacements and existing project data has passed cutover checks.

The LAN migration decision lists the cutover criteria and offline workflows:
[Shared LAN Review App](shared-lan-review.md#retire-nicegui-after-the-workflow-cutover).

## todos from manual review

- [x] Never show internal user IDs in the frontend; show usernames instead and require a username for every account. Assignment, Species Review attribution, account, and package labels now use usernames.
- [x] Add a shared, fixed toast stack for browser notifications across the TypeScript pages. It supports severity, translation, screen reader announcements, dismissal, progress messages, and placement over dialogs and fullscreen review. Routine status and error feedback no longer changes page layout.
- [ ] Add an “Assigned to” filter to Species Review and integrate it with “Assigned to me”.
- [ ] In Distance Review, show selected individual tags in the individual dropdown, as with per-frame behavior.
- [ ] Add dark/light mode to the profile menu alongside the language selector.
- [x] Compare the TypeScript “Sync videos” flow against the NiceGUI workflow; it now shares a TypeScript helper and progress popout across Setup and Settings and reports all four result counts. See Setup and Settings above.
- [x] Restyle multi-select dropdowns and lists centrally, including project assignment and Distance-eligible species selection.
- [x] Implement the TypeScript Species Review video tag picker behavior: removable chips, search, keyboard toggles, immediate save, colors, and icons.
- [x] Compare the TypeScript Species Review video tag picker against NiceGUI in Chromium.
- [x] Allow promoting annotators to admins from the TypeScript account manager.
- [x] Keep Settings annotator cleanup for unused standalone profiles; shared accounts are managed through the account manager and cannot be deleted from Settings.
- [x] Give Overview, Species Review, Distance Review, and Settings stable browser paths (`/overview`, `/review`, `/distance-review`, `/settings`) and restore those pages on back/forward navigation. Frontend build passes; direct-link/browser navigation still needs a Chromium smoke check.
- [x] Share the review toolbar, sidebar layout, video queue styling, and focus controls between Species and Distance Review. Navigation toggles the queue, while Focus hides the app header and restores the previous layout on exit. Species annotation tools stay available and Distance details switch to the compact rail. Browser verification is pending. The paired screenshot runner stopped during first-run restore before reaching either review page.
- [x] Use the slider, Previous and Next buttons, and the P/N shortcuts for video queue navigation in both browser reviews. Species shows its queue position as text, while Distance shows the current filename as text.
