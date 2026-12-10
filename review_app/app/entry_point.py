import argparse
import logging
import mimetypes
import secrets
import socket
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING

from review_app.app.media import set_media_dirs, setup_media_route
from review_app.app.project_picker import build_project_picker
from review_app.app.session_storage import configure_user_storage
from review_app.app.setup_wizard import setup_wizard
from review_app.app.state import (
    get_active_project_id,
    get_annotator_name,
    get_data_provider,
    get_language,
    is_dark_mode,
    load_settings_from_db,
    reset_app_state,
    set_active_project,
    set_dark_mode,
    set_data_provider,
    set_language,
)
from review_app.app.theme import apply_theme
from review_app.app.translations import t
from review_app.app.utils import backup_before_update_with_progress, ignore_deleted_client
from review_app.backend.path_matching import normalize_path_str
from review_app.backend.provider.local_data_provider import LocalDataProvider

if TYPE_CHECKING:
    from review_app.app.components.review_layout import ReviewLayout

logger = logging.getLogger(__name__)


def _setup_logging(user_data_dir: Path, dev_mode: bool) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-8s %(name)s: %(message)s", datefmt="%Y-%m-%dT%H:%M:%S"
    )
    fh = RotatingFileHandler(
        user_data_dir / "app.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if dev_mode:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
    # Suppress noisy third-party loggers
    logging.getLogger("nicegui").setLevel(logging.ERROR)
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)
    logging.getLogger("watchfiles").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)
    # Per-chunk upload spam: ~3.7k lines for a single large CSV.
    logging.getLogger("python_multipart").setLevel(logging.INFO)
    if not dev_mode:
        # Logs one line per saved annotation, so a bulk import alone can evict the whole
        # rotating log. Field logs are the only way we can diagnose import problems on
        # the annotators' machines, so keep it out of release builds.
        logging.getLogger("review_app.backend.provider.annotation_repository").setLevel(
            logging.INFO
        )

    def _excepthook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))

    def _thread_excepthook(args):
        if args.exc_type is SystemExit:
            return
        logger.critical(
            "Unhandled exception in thread %s",
            args.thread.name if args.thread else "unknown",
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook


# Register video mimetypes for both lower and uppercase extensions (camera traps often use .MP4)
for _ext, _mime in [
    (".mp4", "video/mp4"),
    (".avi", "video/x-msvideo"),
    (".mov", "video/quicktime"),
    (".mkv", "video/x-matroska"),
    (".webm", "video/webm"),
    (".wmv", "video/x-ms-wmv"),
    (".flv", "video/x-flv"),
]:
    mimetypes.add_type(_mime, _ext)
    mimetypes.add_type(_mime, _ext.upper())


def shared_header(
    show_drawer: bool = False,
    *,
    distance_shortcuts: bool = False,
    review_layout: "ReviewLayout | None" = None,
    show_project_picker: bool = False,
):
    from nicegui import ui

    apply_theme()

    # Register navigate handler per-page
    def handle_navigate(e):
        ui.navigate.to(e.args)

    ui.on("navigate", handle_navigate)

    dark = ui.dark_mode(value=is_dark_mode())

    def toggle_dark():
        new_val = not dark.value
        set_dark_mode(new_val)
        dark.value = new_val

    def set_lang(code):
        set_language(code)
        ui.run_javascript("window.location.reload()")

    # Define shortcuts dialog once per page
    with (
        ui.dialog() as shortcuts_dialog,
        ui.card()
        .classes("q-pa-lg relative" + (" gap-2" if distance_shortcuts else ""))
        .style("min-width: 420px; max-width: 560px"),
    ):
        ui.button(icon="close", on_click=shortcuts_dialog.close).props("flat round").classes(
            "absolute-top-right q-ma-sm"
        )
        ui.label(t("shortcuts_title")).classes("text-h6 q-mb-md q-mr-lg")

        def _shortcut_row(key: str, label: str):
            with ui.row().classes("w-full items-center justify-between q-py-xs"):
                ui.label(label).classes("text-body2")
                ui.badge(key).props("color=grey-9").classes("text-caption")

        ui.label(t("shortcuts_global")).classes("text-caption text-grey-5 text-uppercase q-mt-sm")
        ui.separator().classes("q-mb-xs")
        _shortcut_row(
            "Enter", t("distance_confirm_sample" if distance_shortcuts else "shortcut_submit_next")
        )
        _shortcut_row("N", t("shortcut_next_video"))
        _shortcut_row("P", t("shortcut_prev_video"))
        _shortcut_row(
            "A", t("distance_add_individual" if distance_shortcuts else "shortcut_add_species")
        )
        if distance_shortcuts:
            _shortcut_row("Ctrl+Enter", t("distance_apply_to_end"))
            _shortcut_row("R", t("distance_play_interval"))
            _shortcut_row("← / →", t("distance_sample_shortcut"))
            _shortcut_row("↑ / ↓", t("distance_reference_shortcut"))
            _shortcut_row("Tab", t("distance_cycle_references"))
        if not distance_shortcuts:
            _shortcut_row("M", t("review_later"))
            _shortcut_row("C", t("shortcut_clear_annotations"))
            _shortcut_row("1 – 9", t("shortcut_add_ai"))
            _shortcut_row("J / K", t("shortcut_next_annotation"))
            _shortcut_row("Tab", t("shortcut_enter_annotation"))
            _shortcut_row("X", t("shortcut_delete_annotation"))
            _shortcut_row("T", t("shortcut_focus_tags"))

        ui.label(
            t("distance_shortcuts_playback" if distance_shortcuts else "shortcuts_review")
        ).classes("text-caption text-grey-5 text-uppercase q-mt-md")
        ui.separator().classes("q-mb-xs")
        if distance_shortcuts:
            ui.label(t("distance_shortcuts_focus")).classes("text-caption text-grey-6 q-mb-xs")
        _shortcut_row("Space", t("shortcut_play_pause"))
        _shortcut_row("Shift + ← →" if distance_shortcuts else "← →", t("shortcut_seek"))
        _shortcut_row("S / D", t("shortcut_speed_up_down"))
        _shortcut_row("[ / ]", t("shortcut_brightness"))
        _shortcut_row("{ / }", t("shortcut_contrast"))
        _shortcut_row("Z", t("reset_zoom"))
        if not distance_shortcuts:
            _shortcut_row("R", t("shortcut_reset_filters"))
        _shortcut_row("F / Escape", t("shortcut_fullscreen"))

        def _restart_tour():
            from review_app.app.onboarding import show_tour

            shortcuts_dialog.close()
            show_tour(t)

        if not distance_shortcuts:
            ui.separator().classes("q-mt-md q-mb-sm")
            ui.button(
                t("tour_restart"),
                icon="travel_explore",
                on_click=_restart_tour,
            ).props("flat color=primary").classes("w-full")

    drawer = None

    def toggle_drawer():
        if drawer is not None:
            drawer.toggle()

    if show_drawer:
        drawer = ui.left_drawer(value=True).props("behavior=default").classes("q-pa-sm")

        with drawer:
            ui.label(t("filters_label")).classes("text-subtitle2 font-weight-medium q-mb-sm")

    header = ui.header().classes("bg-primary text-white")
    with header:
        with ui.row().classes("w-full items-center q-px-md no-wrap gap-2"):
            if show_drawer and review_layout is None:
                ui.button(icon="filter_list", on_click=toggle_drawer).props(
                    "flat round color=white"
                ).tooltip(t("filters_label"))
            _active_pid = get_active_project_id()
            _header_dp = get_data_provider()
            if _header_dp and get_annotator_name():
                project = _header_dp.get_project(_active_pid) if _active_pid else None
                project_dialog, refresh_projects = build_project_picker()
                if show_project_picker:
                    project_dialog.open()
                ui.button(
                    project.name if project else t("switch_project"),
                    icon="folder_special",
                    on_click=lambda: (refresh_projects(), project_dialog.open()),
                ).props("outline color=white dense icon-right=arrow_drop_down").classes(
                    "q-ml-sm text-caption q-px-sm"
                ).style("border-color: rgba(255, 255, 255, 0.5)").mark("project-picker")
            ui.space()
            with ui.row().classes("gap-2 items-center"):
                ui.button(t("nav_overview"), on_click=lambda: ui.navigate.to("/overview")).props(
                    "flat color=white"
                ).classes("gt-sm")
                ui.button(t("nav_review"), on_click=lambda: ui.navigate.to("/review")).props(
                    "flat color=white"
                ).classes("gt-sm")
                ui.button(
                    t("nav_distance"), on_click=lambda: ui.navigate.to("/distance-review")
                ).props("flat color=white").classes("gt-sm")
                ui.button(
                    t("nav_data_assignments"), on_click=lambda: ui.navigate.to("/data-assignments")
                ).props("flat color=white").classes("gt-sm")
                ui.button(t("nav_settings"), on_click=lambda: ui.navigate.to("/settings")).props(
                    "flat color=white"
                ).classes("gt-sm")
                with ui.button(icon="menu").props("flat round color=white").classes("lt-md"):
                    with ui.menu().props("auto-close"):
                        ui.menu_item(
                            t("nav_overview"), on_click=lambda: ui.navigate.to("/overview")
                        )
                        ui.menu_item(t("nav_review"), on_click=lambda: ui.navigate.to("/review"))
                        ui.menu_item(
                            t("nav_distance"), on_click=lambda: ui.navigate.to("/distance-review")
                        )
                        ui.menu_item(
                            t("nav_data_assignments"),
                            on_click=lambda: ui.navigate.to("/data-assignments"),
                        )
                        ui.menu_item(
                            t("nav_settings"), on_click=lambda: ui.navigate.to("/settings")
                        )

            ui.space()

            with ui.row().classes("gap-2 items-center q-ml-md"):
                _update_btn = (
                    ui.button(icon="system_update_alt")
                    .props("flat round color=amber-4")
                    .classes("hidden")
                )

                async def _check_update():
                    from nicegui import run

                    from review_app.app.update_checker import check_for_update

                    try:
                        result = await run.io_bound(check_for_update)
                        if result:
                            tag, url = result
                            _update_btn.tooltip(t("update_tooltip", version=tag.lstrip("v")))

                            async def _open_release(u=url):
                                if not await backup_before_update_with_progress():
                                    return
                                with ignore_deleted_client("open update release"):
                                    ui.run_javascript(f"window.open('{u}', '_blank')")

                            _update_btn.on("click", _open_release)
                            _update_btn.classes(remove="hidden")
                            _update_btn.text = t("update_tooltip", version=tag.lstrip("v"))
                    except Exception:
                        logger.exception("Update check failed")

                ui.timer(0, _check_update, once=True)

                annotator = get_annotator_name()

                def _do_logout():
                    from review_app.app.state import clear_session

                    clear_session(keep_prefs=True)
                    ui.navigate.to("/login")

                _current_lang = get_language()
                with (
                    ui.button(icon="account_circle")
                    .props("flat round color=white")
                    .tooltip(annotator or t("nav_settings"))
                ):
                    with ui.menu().props("auto-close"):
                        if annotator:
                            ui.menu_item(annotator).props("disabled")
                            ui.separator()

                        ui.item_label(t("language_label")).props("header").classes(
                            "text-caption text-grey"
                        )
                        for _code, _name in (("en", t("lang_en")), ("fr", t("lang_fr"))):
                            with ui.menu_item(on_click=lambda _e, c=_code: set_lang(c)):
                                with ui.row().classes("items-center gap-sm no-wrap w-full"):
                                    ui.icon(
                                        "check" if _code == _current_lang else "", size="xs"
                                    ).classes("text-primary").style("width: 18px")
                                    ui.label(_name)
                        ui.separator()

                        with ui.menu_item(on_click=toggle_dark):
                            with ui.row().classes("items-center gap-sm no-wrap w-full"):
                                ui.icon(
                                    "light_mode" if is_dark_mode() else "dark_mode", size="xs"
                                ).style("width: 18px")
                                ui.label(
                                    t("light_mode_label")
                                    if is_dark_mode()
                                    else t("dark_mode_label")
                                )
                        with ui.menu_item(on_click=shortcuts_dialog.open):
                            with ui.row().classes("items-center gap-sm no-wrap w-full"):
                                ui.icon("help_outline", size="xs").style("width: 18px")
                                ui.label(t("shortcuts_title"))

                        if annotator:
                            ui.separator()
                            with ui.menu_item(on_click=_do_logout):
                                with ui.row().classes("items-center gap-sm no-wrap w-full"):
                                    ui.icon("logout", size="xs").style("width: 18px")
                                    ui.label(t("login_logout"))

    if review_layout is not None:
        review_layout.attach(drawer, header)
    return drawer, toggle_drawer


def _check_port(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            raise OSError(
                f"Port {port} is already in use. Another instance may still be running. "
                f"Close it or pass --port to use a different port."
            )


class GUI:
    def __init__(self):
        self.dp = None
        self._startup_error: Exception | None = None

    def _activate_provider(self, dp: LocalDataProvider) -> None:
        load_settings_from_db(dp)
        set_media_dirs(
            [
                Path(normalize_path_str(directory.path))
                for project in dp.list_projects()
                for directory in dp.get_project_dirs(project.id)
            ]
        )
        set_data_provider(dp)
        self.dp = dp

    def _resume_after_restore(self, dp: LocalDataProvider) -> None:
        reset_app_state()
        self._activate_provider(dp)
        self._startup_error = None

    def main_page(self):
        from nicegui import ui

        if self._startup_error:
            ui.navigate.to("/db-error")
            return
        if not get_annotator_name():
            ui.navigate.to("/login")
            return
        dp = get_data_provider()
        project_id = get_active_project_id()
        if dp and project_id and dp.get_project(project_id):
            ui.navigate.to("/overview")
            return
        set_active_project(None)
        if dp and dp.list_projects():
            shared_header(show_project_picker=True)
        else:
            ui.navigate.to("/setup")

    async def login_page(self):
        from review_app.app.pages.login import setup_login

        await setup_login()

    def db_error_page(self):
        from nicegui import ui

        from review_app.app.components.database_recovery import build_backup_recovery
        from review_app.app.config import get_default_db_path

        if self._startup_error is None:
            ui.navigate.to("/")
            return

        shared_header()

        err = self._startup_error

        with (
            ui.column()
            .classes("w-full items-center justify-center q-pa-xl gap-4")
            .style("min-height: 80vh")
        ):
            ui.icon("error_outline", size="xl").classes("text-negative")
            ui.label("Could not open database").classes("text-h5 text-negative")
            ui.label(
                "The database failed to load, possibly due to a failed migration or corruption."
            ).classes("text-body1 text-grey-7 text-center")
            if err:
                ui.code(str(err)).classes("q-pa-md text-caption").style(
                    "max-width: 700px; white-space: pre-wrap; word-break: break-all"
                )

            ui.separator().style("max-width: 500px; width: 100%")
            ui.label(
                "You can delete the database and start fresh. "
                "A backup of the current database will be kept in the data folder."
            ).classes("text-body2 text-grey-6 text-center").style("max-width: 500px")

            def delete_and_restart():
                from review_app.backend.db.backup import quarantine_broken_db

                try:
                    quarantined = quarantine_broken_db()
                    if quarantined:
                        logger.info("Quarantined broken DB to %s", quarantined)
                except Exception:
                    logger.exception("quarantine_broken_db failed; deleting live DB anyway")
                    db_path = get_default_db_path()
                    if db_path.exists():
                        db_path.unlink()
                    from review_app.backend.db.backup import remove_db_sidecars

                    remove_db_sidecars(db_path)
                self._startup_error = None
                ui.navigate.to("/setup")

            build_backup_recovery(self._resume_after_restore)

            with ui.row().classes("gap-4 q-mt-sm"):
                ui.button(
                    "Delete database and start fresh",
                    icon="delete_forever",
                    on_click=delete_and_restart,
                ).props("color=negative")

    async def overview_page(self):
        from review_app.app.utils import require_open_project

        if not await require_open_project():
            return
        from review_app.app.pages.overview import setup_overview

        await setup_overview()

    async def deployments_page(self, review: str = "", deployment: str = "", view: str = ""):
        from review_app.app.utils import require_open_project

        if not await require_open_project():
            return
        from review_app.app.pages.deployments import setup_deployments

        await setup_deployments(
            deployment=deployment, tools=view == "tools", review_references=review == "references"
        )

    async def review_page(self):
        from review_app.app.utils import require_open_project

        if not await require_open_project():
            return
        from review_app.app.pages.review import setup_review

        await setup_review()

    async def data_assignments_page(self, area: str = "assignments"):
        from review_app.app.utils import require_open_project

        if not await require_open_project():
            return
        from review_app.app.pages.data_assignments import setup_data_assignments

        await setup_data_assignments(area)

    async def model_import_page(self):
        """Keep old bookmarks working without retaining a separate page package."""
        from nicegui import ui

        from review_app.app.utils import require_open_project

        if not await require_open_project():
            return
        ui.navigate.to("/data-assignments?area=add")

    async def distance_review_page(self):
        from review_app.app.utils import require_open_project

        if not await require_open_project():
            return
        from review_app.app.pages.distance_review import setup_distance_review

        await setup_distance_review()

    async def settings_page(self):
        from review_app.app.utils import require_login

        if not require_login():
            return
        from review_app.app.pages.settings import setup_settings

        await setup_settings()

    async def distribution_page(self):
        """Redirect the former allocation page into the assignment workspace."""
        from nicegui import ui

        from review_app.app.utils import require_open_project

        if not await require_open_project():
            return
        ui.navigate.to("/data-assignments?area=assignments")

    def setup_page(self):
        from nicegui import ui

        from review_app.app.utils import require_login

        if not require_login():
            return
        shared_header()

        def on_setup_complete():
            ui.navigate.to("/")

        setup_wizard(on_complete_callback=on_setup_complete)

    def _sync_videos(self, data_provider):
        from nicegui import run, ui

        progress = ui.linear_progress(value=0, show_value=False)
        status = ui.label(t("sync_starting"))

        def update_progress(current, total, filename):
            if total > 0:
                progress.value = current / total
                status.text = t("sync_processing", current=current, total=total, filename=filename)
            else:
                status.text = t("sync_scanning")

        async def do_sync():
            await run.io_bound(
                data_provider.sync_videos,
                progress_callback=update_progress,
                active_project_id=get_active_project_id(),
            )
            progress.value = 1.0
            status.text = t("sync_complete")
            ui.notify(t("sync_notify"), type="positive")

        ui.timer(0.1, do_sync, once=True)

    def start(self, dev_mode=False, port=8000, host="127.0.0.1", *, show_browser=True):
        from nicegui import app, ui

        from review_app.app.config import get_user_data_dir as _get_udd

        _udd = _get_udd()
        _udd.mkdir(parents=True, exist_ok=True)
        configure_user_storage(_udd)
        _setup_logging(_udd, dev_mode)

        from review_app import __version__

        logger.info(
            "Starting v%s (dev=%s, port=%d, host=%s, data_dir=%s)",
            __version__,
            dev_mode,
            port,
            host,
            _udd,
        )

        @app.on_page_exception
        def custom_error_page(exception: Exception):
            from traceback import format_exc

            from review_app.app.utils import user_error_message

            logger.exception("Unhandled page exception: %s", exception)

            with ui.column().classes("w-full h-screen items-center justify-center"):
                ui.icon("error_outline", size="xl").classes("text-negative q-mb-md")
                ui.label(t("something_wrong")).classes("text-h5 text-negative q-mb-sm")
                ui.label(user_error_message(exception)).classes("text-body1 q-mb-lg")
                if dev_mode:
                    ui.code(format_exc(chain=False)).classes("q-pa-md")
                ui.button(t("go_home_btn"), on_click=lambda: ui.navigate.to("/"), icon="home")

        ui.page("/")(self.main_page)
        ui.page("/login")(self.login_page)
        ui.page("/db-error")(self.db_error_page)
        ui.page("/overview")(self.overview_page)
        ui.page("/deployments")(self.deployments_page)
        ui.page("/review")(self.review_page)
        ui.page("/distance-review")(self.distance_review_page)
        ui.page("/setup")(self.setup_page)
        ui.page("/data-assignments")(self.data_assignments_page)
        ui.page("/model-import")(self.model_import_page)
        ui.page("/distribution")(self.distribution_page)
        ui.page("/settings")(self.settings_page)

        # Initialize data provider only if the DB already exists (i.e. app was set up before).
        # On fresh install the DB doesn't exist yet — the setup wizard creates it.
        from review_app.app.config import get_default_db_path, get_user_data_dir

        transcoded_cache = get_user_data_dir() / "transcoded_cache"
        transcoded_cache.mkdir(parents=True, exist_ok=True)
        app.add_media_files("/transcoded", transcoded_cache)

        thumbnails_dir = get_user_data_dir() / "thumbnails"
        thumbnails_dir.mkdir(parents=True, exist_ok=True)
        app.add_static_files("/thumbnails", str(thumbnails_dir))

        from review_app.backend.db.backup import recover_interrupted_restore

        try:
            recover_interrupted_restore()
            if get_default_db_path().exists():
                self._activate_provider(LocalDataProvider())
            else:
                logger.info("No existing database found — fresh install, launching setup wizard")
        except Exception as e:
            logger.exception("Could not initialize data provider at startup")
            self._startup_error = e

        setup_media_route()

        from review_app.app.config import get_user_data_dir

        _secret_path = get_user_data_dir() / ".storage_secret"
        if _secret_path.exists():
            storage_secret = _secret_path.read_text().strip()
        else:
            storage_secret = secrets.token_hex(32)
            get_user_data_dir().mkdir(parents=True, exist_ok=True)
            _secret_path.write_text(storage_secret)

        # Diagnostics for imports that finish server-side but leave the browser stuck on
        # the loading spinner. That happens when the client is deleted mid-session, which
        # only follows a dropped socket — but what drops it is not yet known. Validation
        # speed is ruled out: see tests/test_import_performance.py, where a threaded
        # validate of 205k rows keeps loop lag at ~15ms because CPython yields the GIL
        # every 5ms. These logs are here to identify the real trigger in the field: the
        # connect/disconnect/delete trail dates the death, the watchdog says whether a
        # stall (from swapping, or any future loop-blocking call) caused it.
        @app.on_connect
        def _log_client_connect(client):
            logger.info("Client connected: %s", client.id)

        @app.on_disconnect
        def _log_client_disconnect(client):
            logger.info(
                "Client disconnected: %s (deleted in %.0fs unless it reconnects)",
                client.id,
                client.page.resolve_reconnect_timeout(),
            )

        @app.on_delete
        def _log_client_delete(client):
            # The fatal one: past this point every callback still holding this client's
            # elements raises "has been deleted", so the page is a zombie even though
            # the browser still renders it.
            logger.warning("Client deleted: %s", client.id)

        @app.on_startup
        async def _watch_event_loop_lag():
            import asyncio
            import time

            from nicegui import background_tasks

            interval = 1.0
            # Well under the engine.io budget (ping_interval + ping_timeout, ~72s at
            # reconnect_timeout=60) so a stall big enough to drop a socket is obvious,
            # but high enough that ordinary work stays quiet.
            warn_at = 5.0

            async def _loop():
                while True:
                    before = time.monotonic()
                    await asyncio.sleep(interval)
                    lag = time.monotonic() - before - interval
                    if lag >= warn_at:
                        logger.warning("Event loop stalled %.1fs (sockets drop at ~72s)", lag)

            background_tasks.create(_loop(), name="event loop lag watchdog")

        @app.on_shutdown
        def _backup_on_shutdown():
            logger.info("Shutting down")
            if self.dp and self.dp.engine:
                # Skip when a recent backup exists — a multi-minute VACUUM+gzip on
                # huge databases makes users force-kill the app, which is exactly
                # when corruption happens.
                from review_app.backend.db.backup import backup_if_stale

                backup_if_stale(reason="shutdown")

        ui.run(
            title="Video Annotation",
            host=host,
            port=port,
            show=show_browser,
            reload=dev_mode,
            storage_secret=storage_secret,
            session_middleware_kwargs={"max_age": 90 * 24 * 60 * 60},
            # Heavy CSV imports (tens of thousands of rows) run pandas work that
            # holds the GIL for several seconds, stalling the event loop past the
            # 3s default. Without a longer window the browser socket is dropped
            # and the client deleted mid-import, so UI callbacks then crash with
            # "client ... has been deleted". Keep the client alive across the
            # stall and resend more buffered messages after reconnect.
            reconnect_timeout=60.0,
            message_history_length=10000,
        )


if __name__ in {"__main__", "__mp_main__"}:
    from multiprocessing import freeze_support

    freeze_support()

    parser = argparse.ArgumentParser()
    parser.add_argument("--dev", action="store_true", help="Enable dev mode with auto-reload")
    parser.add_argument(
        "--no-browser", action="store_true", help="Start the server without opening a browser"
    )
    parser.add_argument("--port", type=int, default=8000, help="Port to run the application on")
    parser.add_argument(
        "--host", default="127.0.0.1", help="Host to bind to (use 0.0.0.0 for network access)"
    )
    args, _ = parser.parse_known_args()

    gui = GUI()
    try:
        if __name__ == "__main__":
            _check_port(args.port)
        gui.start(
            dev_mode=args.dev, port=args.port, host=args.host, show_browser=not args.no_browser
        )
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        logging.getLogger(__name__).error("%s", exc)
        raise SystemExit(1) from None
