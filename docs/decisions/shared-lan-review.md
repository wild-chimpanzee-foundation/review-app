# Shared LAN Review App

**Status** · Deployment modes, backend, and data continuity agreed. The
standalone browser preview runs on loopback. The multi-user LAN pilot and
NiceGUI cutover remain open.

## Decision

Support standalone installations that run offline and shared installations
that serve browsers on the team's LAN. Both support core review workflows
without internet access. Cloud hosting and access from outside the site are
outside the current scope.

Keep the existing Python backend, FastAPI, and SQLite. Use one Python server
and one SQLite database for each installation. FastAPI serves the review API,
footage, and a compiled plain TypeScript frontend from the same address.
Browser code owns playback, seeking, keyboard shortcuts, and overlays. Python
owns review rules, permissions, and persistence. Revisit the backend if the
Windows installer trial or shared LAN pilot exposes a concrete requirement
the current stack cannot meet.

The shared project removes the main reason for assignment handoff on the LAN.
Coordinators allocate work, annotators save it directly to the project, and the
coordinator sees progress as it is saved. Completion requires no separate
approval. A Distance task still identifies one video and one target species.
Allocation determines which tasks appear in an annotator’s queue. Project access
determines which footage and annotations that person can access.

Keep explicit assignment handoff for annotators who work away from the shared
server. They can open an assignment locally, save progress offline, and return
it for coordinator acceptance into the originating project.
[Existing handoff workflow](assignment-handoff.md) · [Domain terms](../../GLOSSARY.md)

The replacement must migrate supported existing projects with editable
annotations, original authorship, footage links, and Distance references
intact. Verify the migration on a representative project and rehearse recovery
before switching users. [Database and recovery](database-and-recovery.md)

### Why this stack

| Decision | Reason |
| --- | --- |
| Plain TypeScript, built with Vite and pnpm | The video and overlay interactions already use browser APIs. The prototype can validate how well explicit page state scales before adding a UI framework. |
| FastAPI and the existing Python backend | Reuse the transactions, annotation rules, SQLite migrations, and FFmpeg integration. Moving the backend to PocketBase or another language would require migrating data and porting those rules. |
| SQLite in WAL mode on the server’s local disk | The pilot serves 5–10 annotators. Measure write contention before changing databases. Footage can live on server storage or a LAN share. |
| Default browser for standalone | A PyInstaller launcher can start the same server on loopback and open the bundled UI. This avoids shipping a separate desktop shell. |

## Implemented on the refactor branch

The branch starts at Distance `v2.0.0-alpha1`. The current launcher takes a
SQLite backup of the full source database into an isolated workspace. It reads
footage from the registered paths and stores edits and new video conversions in
the copy. It binds to loopback and uses a named local annotator profile.

The browser workspace supports project and task navigation, species and camera
filters, side-by-side video and reference playback, frame and keyboard navigation,
distance and visibility choices, individual anchors and attributes, sample
corrections, Apply to end, and task completion. Distance task writes check the
revision in the save transaction, and stale saves preserve the browser draft.

Chromium checks covered playback and navigation on a full database copy. A
separate walkthrough with generated footage covered editing and completion.
These checks establish the loopback prototype. The multi-user pilot still needs
validation. [Run instructions](../../README.md#distance-review-browser-prototype) ·
[Loopback server](../../review_app/lan/server.py) ·
[Distance Review workspace](../../frontend/src/features/distance-review/page.ts)

## LAN pilot

1. **Use a single writable database.** Upgrade a backup of the existing project
   and reconnect footage roots on the server. Verify annotation counts,
   attribution, and reference links before cutover.
2. **Add local accounts and live allocations.** Use the account model below.
   Reuse Species allocations and add live Distance allocations. Extend
   revision checks to Species Review.
3. **Use a trusted team LAN.** Serve the app over HTTP on the team's trusted
   network. Prefer a review network the team controls with a reserved LAN IP.
   If a pilot uses a team hotspot, check device-to-device reachability first.
4. **Validate with up to ten annotators.** Test login, media access, seeking,
   and saves with the WAN disconnected. Try two tabs editing the same task.
   Measure 95th-percentile save latency and `SQLITE_BUSY` errors during normal
   review and a representative bulk import. Address long transactions or
   import scheduling first. Revisit Postgres if ordinary saves still contend.
   [Database and recovery](database-and-recovery.md)

### User accounts and passwords

Use the same account identity and sign-in model in standalone and shared mode.
Each account has a stable internal identity and login username, and new review
work is attributed to that identity. Existing annotation author IDs remain
unchanged and can be mapped as legacy aliases to the account that owns that
work. This preserves historical attribution while letting the account carry
the person's current identity.

Anyone can register with a display name and password. Generate the username
from the display name and make it unique automatically. New shared accounts
start with no project grants, so an admin must grant access before the account
can review project data. Shared passwords require at least four characters.
Admins can set a new password directly for another account; do not issue
one-time setup or reset codes.

Standalone accounts use the same registration and session model, except their
password is optional. They are local to the loopback installation and can
access its projects. Their first-run display-name field starts blank. This
provides attribution, not proof of identity.

- Bootstrap the first admin on the server during setup; do not ship a default
  password. The bootstrap flow asks for a display name and password and derives
  its username the same way as other accounts. An admin assigns roles, grants
  projects, changes another account's password, and maps legacy annotator IDs
  to accounts. One account may own multiple legacy IDs; a legacy ID cannot be
  mapped to multiple accounts.
- Store passwords with scrypt. Standalone accounts may omit a password.
- Start with `admin` and `annotator` roles. Admins manage accounts, projects,
  imports, and allocations, and can review every project. Annotators can review
  only projects explicitly granted to their account. Enforce project access on
  every API operation, including catalog, review, and footage requests; hiding
  a project in the UI is not an access check.
- Disable accounts instead of deleting identities that have saved work.
  Disabling sign-in immediately revokes active sessions and prevents new
  sign-ins. Keep legacy author IDs and their mappings.
- Use revocable, server-side sessions in SQLite. The browser cookie contains
  only a random session token and uses `HttpOnly` and `SameSite`; set `Secure`
  whenever HTTPS is enabled. Expire sessions after a bounded lifetime and
  revoke them on sign-out, admin password change, or account disable.
- Registration and sign-in work over HTTP on the trusted team LAN.
  Deployments can also use HTTPS.
- Standalone launch remains loopback-only. It uses the same account sign-in
  model without requiring passwords and allows multiple local accounts. It
  does not expose shared-mode project grants or require shared credentials.

Sessions expire after 12 hours, shared passwords require at least four
characters, and sign-in is throttled after repeated failures.
Legacy author IDs are never rewritten during mapping.

## Retire NiceGUI after the workflow cutover

Bring the remaining workflows over to the browser UI before removing NiceGUI
from Python dependencies or the release bundle. This includes Species Review,
project and deployment setup, allocation and progress, import and export,
settings and database recovery, and the Distance controls still needed for
parity. Confirm which offline package workflows still need a browser
replacement.

The browser port supports assignment preparation, frozen ZIP download, offline
assignment open, and return preview and acceptance. Setup also opens existing
legacy ZIP bundles. The first new standalone release supports independent
local projects. Keep the existing desktop release available during cutover.
The browser PyInstaller build includes compiled frontend assets. The packaged
smoke opens a copied SQLite project, converts footage, and seeks in Chromium.
It passed on Linux and is configured for Windows and macOS in CI. The browser
also covers startup recovery in the standalone launcher.

A local shared-mode browser run with external HTTPS blocked verified sign-in,
granted footage access, admin-only assignment access, and sign-out. The
multi-device pilot with the WAN disconnected, concurrent saves and bulk-import
measurements, and a cross-machine offline handoff remain cutover gates.
[Desktop release workflow](../../.github/workflows/build.yml) ·
[Browser desktop CI](../../.github/workflows/ci.yml) ·
[Distance workflow reference](reference-based-distance-annotation.md)
