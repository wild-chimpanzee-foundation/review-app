# Shared LAN Review App

**Status** · Deployment modes, backend, and data continuity agreed. The
standalone browser preview runs on loopback. The multi-user LAN pilot and
NiceGUI cutover remain open.

## Decision

Support local installations that run offline and team installations that serve
browsers on the trusted LAN. Both use the same application, password-backed
profiles, permissions, and review workflows without internet access. Their only
runtime distinction is the server bind address: loopback for local access or
all interfaces for LAN access. Cloud hosting and access from outside the site
are outside the current scope.

Keep the existing Python backend, FastAPI, and SQLite. Use one Python server
and one SQLite database for each installation. FastAPI serves the review API,
footage, and a compiled plain TypeScript frontend from the same address.
Browser code owns playback, seeking, keyboard shortcuts, and overlays. Python
owns review rules, permissions, and persistence. Revisit the backend if the
Windows installer trial or LAN pilot exposes a concrete requirement the current
stack cannot meet.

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
| Default browser for local installations | A PyInstaller launcher can start the same server bound to loopback and open the bundled UI. The command-line server can bind to loopback or all interfaces; neither bind choice changes account or authorization behavior. |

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

### Unified profiles, permissions, and launch modes (planned)

**Decision:** remove the application-level distinction between standalone and
shared mode. Both launches use the same password-backed profiles, sessions,
roles, project grants, authorization checks, review behavior, database, and
recovery rules. The only deployment choice is the network bind address: loopback
(`127.0.0.1`) or all interfaces (`0.0.0.0`). Binding to all interfaces exposes
the same authenticated app to the LAN; it must not grant additional access or
change what a profile can do. Browser auto-open is a launcher convenience, not
an authorization mode.

All profiles require a password in both launch configurations. Store passwords
with scrypt, keep revocable server-side sessions in SQLite, and use the same
password validation, session expiry, throttling, and sign-out behavior. The
browser cookie contains only a random session token and uses `HttpOnly` and
`SameSite`; set `Secure` whenever HTTPS is enabled. Password changes and
account disable revoke active sessions. Do not retain a passwordless local
profile path or a special `local` role.

Use the same `admin` and `annotator` roles everywhere. The first admin is
created through a browser setup screen served on loopback. When launching with
a non-loopback bind address and no admin exists, complete that setup step on
loopback before starting the LAN listener; never expose an unclaimed bootstrap
screen to the LAN. Do not ship a default password. Generate usernames
uniquely from display names. After bootstrap, registered annotators have no
project access until an admin grants it. Admins manage profiles, projects,
imports, and allocations and can access every project. Annotators can access
only granted projects. Enforce grants on every API operation, including
catalog, review, footage, and imports; hiding a project in the UI is not an
access check. Registration and sign-in may use HTTP on a trusted LAN;
deployments can also use HTTPS.

Loopback users follow these same rules: they sign in with a password, an admin
manages the installation, and annotators need explicit project grants. Loopback
is a network exposure choice, not a bypass for authentication or authorization.
The packaged desktop launcher and the command-line server must enter the same
application and account lifecycle, differing only in their bind address and
whether the launcher opens a browser.

The passwordless local profiles in existing test workspaces are disposable and
are not a supported migration case. Do not add a password-conversion or
passwordless-compatibility flow for them; recreate test profiles as needed.
Keep historical annotation author IDs intact where retained data is used, but
do not treat a historical author ID as a sign-in profile or grant it access.

**Implementation plan:**

1. Replace the `shared`-mode branches in authentication, authorization, routers,
   and frontend role handling with the single account/grant policy above. Remove
   the `local` role and passwordless authentication/provisioning paths.
2. Add first-admin bootstrap to the browser account flow. Gate bootstrap on the
   absence of an admin and a loopback client connection. For a LAN launch,
   start the bootstrap UI on loopback first and bind the requested LAN address
   only after the initial admin exists.
3. Reduce launch configuration to an explicit bind host (loopback by default,
   all interfaces when requested); make the desktop launcher use the same
   profile, project-grant, and recovery behavior.
4. Update tests and user documentation to cover both bind addresses with the
   same role/grant expectations. Verify that remote clients cannot bootstrap,
   unauthenticated clients cannot access project data, and an ungranted
   annotator remains denied even when the app is bound to loopback.

Sessions expire after 12 hours, and sign-in is throttled after repeated
failures. Legacy author IDs are never rewritten.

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
