"""Launch NiceGUI and the TypeScript rewrite against isolated DB copies and compare pages."""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from PIL import Image, ImageDraw, ImageFont
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from review_app.app.config import DEFAULT_DB_FILENAME, get_default_db_path  # noqa: E402
from review_app.backend.annotation_package.scope import AssignmentRequest  # noqa: E402
from review_app.backend.db.models import Video  # noqa: E402
from review_app.backend.provider.local_data_provider import LocalDataProvider  # noqa: E402

PAGE_PAIRS = (
    ("setup", "/setup", "/setup", "project-setup-page"),
    ("overview", "/overview", "/", "overview-page"),
    ("species-review", "/review", "/review", "species-review-page"),
    ("distance-review", "/distance-review", "/", "workspace"),
    ("settings", "/settings", "/", "settings-page"),
    ("deployments", "/deployments", "/deployments", "deployments-page"),
)
APP_LABELS = ("NiceGUI", "TypeScript rewrite")


def copy_database(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as src:
        with sqlite3.connect(destination) as dst:
            src.backup(dst)


def add_missing_directory_project(data_dirs: list[Path], media_root: Path) -> str:
    media_root.mkdir(parents=True)
    name = None
    try:
        for data_dir in data_dirs:
            provider = LocalDataProvider(data_dir=data_dir)
            try:
                project = provider.create_project("UI Compare Missing Folder", str(media_root))
                if name is None:
                    name = project.name
                elif project.name != name:
                    raise RuntimeError("The isolated comparison databases have different projects")
            finally:
                provider.engine.dispose()
    finally:
        shutil.rmtree(media_root, ignore_errors=True)
    if name is None:
        raise RuntimeError("Could not create the isolated missing-folder project")
    return name


def make_legacy_package_fixture(data_dir: Path, package_path: Path, media_root: Path) -> None:
    provider = LocalDataProvider(data_dir=data_dir)
    try:
        candidates = []
        for project in provider.list_projects():
            roots = [
                Path(directory.path)
                for directory in provider.get_project_dirs(project.id)
                if Path(directory.path).is_dir()
            ]
            if not roots:
                continue
            with provider.Session() as session:
                video_path = (
                    session.query(Video.video_path).filter_by(project_id=project.id).first()
                )
            if video_path and Path(video_path[0]).is_file():
                candidates.append(
                    (provider.get_project_video_count(project.id), project.id, video_path[0])
                )
        if not candidates:
            raise RuntimeError("The comparison database has no existing video for package setup")
        _, project_id, source_video = min(candidates)
        package_path.write_bytes(
            provider.export_project_bundle(
                project_id,
                include=["species", "tags", "model_annotations", "metadata"],
            )
        )
    finally:
        provider.engine.dispose()

    media_root.mkdir(parents=True)
    (media_root / Path(source_video).name).symlink_to(Path(source_video).resolve())


def make_assignment_package_fixture(
    data_dir: Path,
    nicegui_db: Path,
    package_path: Path,
    media_root: Path,
) -> None:
    provider = LocalDataProvider(data_dir=data_dir)
    try:
        candidates = []
        for project in provider.list_projects():
            roots = [
                row for row in provider.get_project_dirs(project.id) if Path(row.path).is_dir()
            ]
            if len(roots) != 1:
                continue
            for video_id in provider.get_assignment_video_ids(project.id):
                with provider.Session() as session:
                    video = session.get(Video, video_id)
                if video and Path(video.video_path).is_file():
                    candidates.append(
                        (provider.get_project_video_count(project.id), project, roots[0], video_id)
                    )
                    break
        if not candidates:
            raise RuntimeError(
                "The comparison database has no one-root project with existing footage for assignment setup"
            )
        _, project, root, video_id = min(candidates, key=lambda row: row[0])
        prepared = provider.prepare_assignment(
            project.id, AssignmentRequest("UI Compare Recipient", (video_id,))
        )
        raw = provider.export_assignment(prepared.id)
        package_path.write_bytes(raw)
        info = provider.inspect_assignment(raw)
        if set(info["roots"]) != {root.id}:
            raise RuntimeError(
                "The comparison assignment fixture spans an unexpected number of roots"
            )

        media_root.mkdir(parents=True)
        for relative_path in info["roots"][root.id]:
            source = (Path(root.path) / relative_path).resolve()
            if not source.is_file():
                raise RuntimeError(f"Assignment fixture footage is missing: {source}")
            target = media_root / relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(source, target)
            except OSError:
                shutil.copy2(source, target)
        if provider.check_assignment_media(raw, {root.id: str(media_root)}):
            raise RuntimeError(
                "The comparison assignment fixture does not resolve its packaged footage"
            )
    finally:
        provider.engine.dispose()

    # Keep both app databases identical, including the origin assignment used to make the fixture.
    copy_database(data_dir / DEFAULT_DB_FILENAME, nicegui_db)


def wait_for_server(url: str, process: subprocess.Popen, label: str) -> None:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"{label} exited with status {process.returncode}")
        try:
            with urllib.request.urlopen(url, timeout=2):
                return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.5)
    raise TimeoutError(f"{label} did not start at {url}")


def ensure_free_port(port: int) -> None:
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            raise RuntimeError(f"Port {port} is already in use; choose another port") from exc


def available_port(excluded: set[int]) -> int:
    while True:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port not in excluded:
            return port


def start_server(command: list[str], env: dict[str, str], log_path: Path) -> subprocess.Popen:
    log = log_path.open("w", encoding="utf-8")
    try:
        process = subprocess.Popen(
            command,
            cwd=REPO_ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        log.close()
    return process


def stop_server(process: subprocess.Popen | None) -> None:
    if process is None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        process.poll()  # Reap the group leader while checking for remaining child servers.
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        pass


def chrome_driver(width: int, height: int) -> webdriver.Chrome:
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--hide-scrollbars")
    options.add_argument(f"--window-size={width},{height}")
    options.add_argument("--force-device-scale-factor=1")
    for binary in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        path = shutil.which(binary)
        if path:
            options.binary_location = path
            break
    else:
        raise RuntimeError("No Chromium or Chrome binary found on PATH")
    return webdriver.Chrome(service=Service(), options=options)


def login_nicegui(driver: webdriver.Chrome, base_url: str, annotator: str) -> None:
    driver.get(f"{base_url}/login")
    wait = WebDriverWait(driver, 30)
    field = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "input")))
    field.click()
    field.send_keys(annotator)
    time.sleep(0.5)

    def click_continue(browser: webdriver.Chrome) -> bool:
        return bool(
            browser.execute_script(
                "const button = [...document.querySelectorAll('button')].find((item) => "
                "['continue', 'continuer'].includes(item.textContent.trim().toLowerCase())); "
                "if (!button) return false; button.click(); return true;"
            )
        )

    wait.until(click_continue)
    wait.until(lambda browser: "/login" not in browser.current_url)


def exercise_first_run_restore(
    original: webdriver.Chrome,
    rewrite: webdriver.Chrome,
    original_url: str,
    rewrite_url: str,
    backup_name: str,
    out_dir: Path,
    annotator: str,
) -> dict[str, object]:
    """Restore the same local backup from each app's first-run recovery screen."""
    login_nicegui(original, original_url, annotator)
    rewrite.get(f"{rewrite_url}/")
    wait_visible(rewrite, "project-setup-page")
    WebDriverWait(rewrite, 30).until(
        lambda browser: browser.execute_script(
            "return !document.getElementById('setup-welcome').hidden "
            "&& !document.getElementById('setup-continue').disabled;"
        )
    )
    old_wait = WebDriverWait(original, 30)
    old_wait.until(
        lambda browser: any(
            "welcome" in element.text.lower() or "video tools" in element.text.lower()
            for element in browser.find_elements(By.CSS_SELECTOR, ".q-page")
        )
    )
    old_continue = old_wait.until(
        lambda browser: browser.execute_script(
            "return [...document.querySelectorAll('.q-page button')].find((button) => "
            "button.getClientRects().length && !button.disabled && "
            "['next', 'suivant'].includes((button.innerText || button.textContent)"
            ".replace('arrow_forward', '').trim().toLowerCase())) || false;"
        )
    )
    old_wait.until(lambda _browser: old_continue.is_enabled())
    welcome_screens = capture_pair(
        original,
        rewrite,
        out_dir,
        Path("setup-recovery") / "welcome",
        labels=("NiceGUI first-run setup", "TypeScript first-run setup"),
    )
    old_continue.click()
    rewrite.find_element(By.ID, "setup-continue").click()
    old_wait.until(
        lambda browser: any(
            "How would you like to start?" in element.text
            for element in browser.find_elements(By.CSS_SELECTOR, ".q-page")
        )
    )
    wait_visible(rewrite, "setup-choice")
    old_restore_card = next(
        card
        for card in original.find_elements(By.CSS_SELECTOR, ".q-page .q-card")
        if card.is_displayed() and "Restore a Backup" in card.text
    )
    old_restore_card.click()
    rewrite.find_element(By.ID, "setup-restore").click()
    old_restore = old_wait.until(
        lambda browser: next(
            (
                button
                for button in browser.find_elements(By.CSS_SELECTOR, ".q-page button")
                if button.is_displayed()
                and (
                    button.get_attribute("title") == backup_name
                    or button.get_attribute("data-tooltip") == backup_name
                    or "restore" in button.text.lower()
                )
            ),
            False,
        )
    )
    new_restore = WebDriverWait(rewrite, 30).until(
        EC.element_to_be_clickable(
            (By.CSS_SELECTOR, f"#setup-backups button[title='{backup_name}']")
        )
    )
    options_screens = capture_pair(
        original,
        rewrite,
        out_dir,
        Path("setup-recovery") / "backup-options",
        labels=("NiceGUI available backup", "TypeScript available backup"),
    )
    old_restore.click()
    new_restore.click()
    alert = WebDriverWait(rewrite, 20).until(EC.alert_is_present())
    typescript_confirmation = alert.text
    alert.accept()

    def loaded_catalog(browser: webdriver.Chrome) -> list[dict[str, str]] | bool:
        try:
            data = browser.execute_async_script(
                "const done = arguments[arguments.length - 1]; "
                "fetch('/api/catalog').then(response => response.json()).then(data => done(data.projects)) "
                ".catch(() => done([]));"
            )
        except Exception:
            return False
        return data if data else False

    recovered_projects = WebDriverWait(rewrite, 60).until(loaded_catalog)
    selected_name = str(recovered_projects[0]["name"])
    select_typescript_project(rewrite, selected_name)
    select_nicegui_project(original, selected_name)
    return {
        "backup": backup_name,
        "restored_project": selected_name,
        "typescript_confirmed_restore": "restore" in typescript_confirmation.lower(),
        "projects_recovered_in_both_apps": True,
        **welcome_screens,
        **options_screens,
    }


def wait_visible(driver: webdriver.Chrome, element_id: str) -> None:
    WebDriverWait(driver, 30).until(
        lambda browser: browser.execute_script(
            "const e = document.getElementById(arguments[0]); "
            "return !!e && !e.hidden && e.getClientRects().length > 0;",
            element_id,
        )
    )


def rewrite_project_name(driver: webdriver.Chrome) -> str:
    name = WebDriverWait(driver, 30).until(
        lambda browser: browser.execute_script(
            "const select = document.getElementById('project'); "
            "return select?.selectedOptions[0]?.textContent?.trim() || null;"
        )
    )
    if not name:
        raise RuntimeError("The TypeScript app has no selected project to compare")
    return name


def select_nicegui_project(driver: webdriver.Chrome, name: str) -> None:
    wait = WebDriverWait(driver, 20)
    already_selected = driver.execute_script(
        "return [...document.querySelectorAll('.q-header button')].some((button) => "
        "button.innerText.includes(arguments[0]));",
        name,
    )
    if already_selected:
        return

    def open_project_picker(browser: webdriver.Chrome) -> bool:
        return bool(
            browser.execute_script(
                "if ([...document.querySelectorAll('.q-dialog')].some((dialog) => "
                "dialog.getClientRects().length)) return true; "
                "const button = document.querySelector('.q-header button'); "
                "if (!button) return false; button.click(); return true;"
            )
        )

    wait.until(open_project_picker)

    def choose_project(browser: webdriver.Chrome) -> bool:
        return bool(
            browser.execute_script(
                "const dialog = [...document.querySelectorAll('.q-dialog')].find((item) => "
                "item.getClientRects().length); "
                "if (!dialog) return false; "
                "const button = [...dialog.querySelectorAll('button')].find((item) => "
                "item.innerText.trim() === arguments[0]); "
                "if (!button) return false; button.click(); return true;",
                name,
            )
        )

    wait.until(choose_project)
    wait.until(
        lambda browser: browser.execute_script(
            "const header = [...document.querySelectorAll('.q-header button')].some((button) => "
            "button.innerText.includes(arguments[0])); "
            "const dialog = [...document.querySelectorAll('.q-dialog')].some((item) => "
            "item.getClientRects().length); return header && !dialog;",
            name,
        )
    )


def select_typescript_project(driver: webdriver.Chrome, name: str) -> None:
    wait = WebDriverWait(driver, 30)
    wait.until(
        lambda browser: browser.execute_script(
            "if (document.getElementById('project')?.selectedOptions[0]?.textContent?.trim() === arguments[0]) return true; "
            "const dialog = document.getElementById('project-picker-dialog'); "
            "if (!dialog?.open) document.getElementById('project-manage')?.click(); "
            "const project = [...document.querySelectorAll('#project-list button')].find((button) => button.textContent.trim() === arguments[0]); "
            "if (!project) return false; project.click(); return true;",
            name,
        )
    )


def exercise_project_delete(
    original: webdriver.Chrome,
    rewrite: webdriver.Chrome,
    project: dict[str, object],
    out_dir: Path,
) -> dict[str, object]:
    """Compare the delete confirmation and removal using the isolated fixture project."""
    name = str(project["name"])
    old_wait = WebDriverWait(original, 20)
    new_wait = WebDriverWait(rewrite, 20)

    old_wait.until(
        lambda browser: browser.execute_script(
            "if ([...document.querySelectorAll('.q-dialog')].some((item) => item.getClientRects().length)) return true; "
            "const button = document.querySelector('.q-header button'); "
            "if (!button) return false; button.click(); return true;"
        )
    )
    old_wait.until(
        lambda browser: browser.execute_script(
            "const dialog = [...document.querySelectorAll('.q-dialog')].find((item) => item.getClientRects().length); "
            "if (!dialog) return false; "
            "const project = [...dialog.querySelectorAll('button')].find((item) => item.innerText.trim() === arguments[0]); "
            "if (!project) return false; const row = project.closest('.q-row') || project.parentElement; "
            "const buttons = row.querySelectorAll('button'); "
            "if (buttons.length < 2) return false; buttons[1].click(); return true;",
            name,
        )
    )
    new_wait.until(
        lambda browser: browser.execute_script(
            "if (document.getElementById('project-picker-dialog')?.open) return true; "
            "document.getElementById('project-manage')?.click(); "
            "return document.getElementById('project-picker-dialog')?.open === true;"
        )
    )
    old_wait.until(
        lambda browser: browser.execute_script(
            "return [...document.querySelectorAll('.q-dialog')].filter((item) => item.getClientRects().length).length >= 2;"
        )
    )
    old_confirmation = original.execute_script(
        "return [...document.querySelectorAll('.q-dialog')].filter((item) => item.getClientRects().length)"
        ".map((item) => item.innerText).at(-1) || '';"
    )
    confirmations = capture_pair(
        original,
        rewrite,
        out_dir,
        Path("project-delete-confirmation"),
        labels=("NiceGUI delete confirmation", "TypeScript delete confirmation"),
    )

    rewrite.execute_script(
        "const button = document.querySelector(`[aria-label='Delete ${CSS.escape(arguments[0])}']`); button.click();",
        name,
    )
    alert = new_wait.until(EC.alert_is_present())
    new_confirmation = alert.text
    alert.accept()
    old_wait.until(
        lambda browser: browser.execute_script(
            "const dialogs = [...document.querySelectorAll('.q-dialog')].filter((item) => item.getClientRects().length); "
            "const confirmation = dialogs.at(-1); "
            "const button = [...confirmation.querySelectorAll('button')].find((item) => /delete|supprimer/i.test(item.innerText)); "
            "if (!button) return false; button.click(); return true;"
        )
    )

    def nicegui_project_absent(browser: webdriver.Chrome) -> bool:
        return bool(
            browser.execute_script(
                "const dialog = [...document.querySelectorAll('.q-dialog')].find((item) => item.getClientRects().length); "
                "return Boolean(dialog) && !dialog.innerText.includes(arguments[0]);",
                name,
            )
        )

    def typescript_project_absent(browser: webdriver.Chrome) -> bool:
        return bool(
            browser.execute_async_script(
                "const done = arguments[arguments.length - 1]; "
                "fetch('/api/catalog').then(response => response.json()) "
                ".then(data => done(!data.projects.some(row => row.name === arguments[0]))) "
                ".catch(() => done(false));",
                name,
            )
        )

    old_wait.until(nicegui_project_absent)
    new_wait.until(typescript_project_absent)
    original.switch_to.active_element.send_keys(Keys.ESCAPE)
    rewrite.execute_script("document.getElementById('project-picker-dialog')?.close();")
    return {
        "project": name,
        "nicegui_confirmed_empty_project": "no videos" in old_confirmation.lower()
        or "aucune vidéo" in old_confirmation.lower(),
        "typescript_confirmed_empty_project": "no videos" in new_confirmation.lower()
        or "aucune vidéo" in new_confirmation.lower(),
        "nicegui_confirms_video_files_untouched": "not affected" in old_confirmation.lower()
        or "pas affectés" in old_confirmation.lower(),
        "typescript_confirms_video_files_untouched": "not affected" in new_confirmation.lower()
        or "ne seront pas modifiés" in new_confirmation.lower(),
        "removed_from_both_catalogs": True,
        **confirmations,
    }


def fill_text_input(driver: webdriver.Chrome, selector: str, value: str) -> None:
    field = WebDriverWait(driver, 30).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, selector))
    )
    field.clear()
    field.send_keys(value)


def replace_text_input(driver: webdriver.Chrome, selector: str, value: str) -> None:
    field = WebDriverWait(driver, 30).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, selector))
    )
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", field)
    field.click()
    field.send_keys(Keys.CONTROL, "a")
    field.send_keys(Keys.BACKSPACE)
    field.send_keys(value)


def fill_nicegui_labelled_input(driver: webdriver.Chrome, label_text: str, value: str) -> None:
    def find_input(browser: webdriver.Chrome):
        for field in browser.find_elements(By.CSS_SELECTOR, ".q-dialog .q-field"):
            labels = field.find_elements(By.CSS_SELECTOR, ".q-field__label")
            if labels and labels[0].text.strip() == label_text:
                inputs = field.find_elements(By.CSS_SELECTOR, "input")
                if inputs:
                    return inputs[0]
        return False

    field = WebDriverWait(driver, 30).until(find_input)
    field.click()
    field.send_keys(Keys.CONTROL, "a")
    field.send_keys(Keys.BACKSPACE)
    field.send_keys(value)


def exercise_legacy_package_open(
    original: webdriver.Chrome,
    rewrite: webdriver.Chrome,
    package_path: Path,
    media_root: Path,
    restore_project: str,
    out_dir: Path,
) -> dict:
    project_name = "UI Compare Legacy Import"
    if not original.execute_script(
        "return [...document.querySelectorAll('.q-dialog')].some((item) => item.getClientRects().length);"
    ):
        original.find_element(By.CSS_SELECTOR, ".q-header button").click()
    WebDriverWait(original, 20).until(
        lambda browser: browser.execute_script(
            "return [...document.querySelectorAll('.q-dialog')].some((item) => "
            "item.getClientRects().length && item.innerText.includes('Switch project'));"
        )
    )
    click_text_contains(original, ".q-dialog button", "Open package")
    rewrite.execute_script(
        "if (!document.getElementById('project-picker-dialog')?.open) "
        "document.getElementById('project-manage')?.click();"
    )
    rewrite.find_element(By.ID, "project-open-package").click()

    old_upload = WebDriverWait(original, 30).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, ".q-dialog input[type='file']"))
    )
    old_upload.send_keys(str(package_path))
    new_upload = rewrite.find_element(By.ID, "package-file")
    rewrite.execute_script("arguments[0].value = '';", new_upload)
    new_upload.send_keys(str(package_path))

    WebDriverWait(original, 30).until(
        lambda browser: (
            "legacy" in browser.execute_script("return document.body.innerText").lower()
            and browser.find_elements(
                By.CSS_SELECTOR, '.q-dialog input[placeholder="/path/to/videos"]'
            )
        )
    )
    WebDriverWait(rewrite, 30).until(
        lambda browser: not browser.find_element(By.ID, "package-form").get_attribute("hidden")
    )

    fill_text_input(original, '.q-dialog input[placeholder="/path/to/videos"]', str(media_root))
    fill_text_input(original, '.q-dialog input[placeholder="e.g. PSS 2024"]', project_name)
    fill_text_input(rewrite, "#package-roots input", str(media_root))
    fill_text_input(rewrite, "#package-project-name", project_name)

    click_text_contains(original, ".q-dialog button", "Set up from bundle")
    WebDriverWait(rewrite, 30).until(
        lambda browser: browser.find_element(By.ID, "package-submit").is_enabled()
    )
    rewrite.find_element(By.ID, "package-submit").click()
    old_bundle_result = WebDriverWait(original, 120).until(
        lambda browser: next(
            (
                dialog.text
                for dialog in browser.find_elements(By.CSS_SELECTOR, ".q-dialog")
                if dialog.is_displayed() and "Go to Overview" in dialog.text
            ),
            False,
        )
    )
    click_text_contains(original, ".q-dialog button", "Go to Overview")

    type_bundle_result = ""
    try:
        alert = WebDriverWait(rewrite, 120).until(EC.alert_is_present())
        type_bundle_result = alert.text
        alert.accept()
    except Exception:
        pass
    WebDriverWait(rewrite, 60).until(
        lambda browser: browser.execute_script(
            "return document.getElementById('project')?.selectedOptions[0]?.textContent?.trim() === arguments[0];",
            project_name,
        )
    )
    WebDriverWait(original, 60).until(
        lambda browser: any(
            project_name in button.text
            for button in browser.find_elements(By.CSS_SELECTOR, ".q-header button")
        )
    )
    result = {
        "project": project_name,
        "nicegui_result": old_bundle_result,
        "typescript_result": type_bundle_result,
        **capture_pair(
            original,
            rewrite,
            out_dir,
            Path("project-package-open"),
            labels=("NiceGUI legacy package opened", "TypeScript legacy package opened"),
        ),
    }
    select_nicegui_project(original, restore_project)
    select_typescript_project(rewrite, restore_project)
    return result


def exercise_assignment_package_open(
    original: webdriver.Chrome,
    rewrite: webdriver.Chrome,
    package_path: Path,
    media_root: Path,
    restore_project: str,
    out_dir: Path,
    *,
    allow_missing: bool = False,
) -> dict:
    project_name = (
        "UI Compare Assignment Missing Media" if allow_missing else "UI Compare Assignment Import"
    )
    if not original.execute_script(
        "return [...document.querySelectorAll('.q-dialog')].some((item) => item.getClientRects().length);"
    ):
        original.find_element(By.CSS_SELECTOR, ".q-header button").click()
    WebDriverWait(original, 20).until(
        lambda browser: browser.execute_script(
            "return [...document.querySelectorAll('.q-dialog')].some((item) => "
            "item.getClientRects().length && item.innerText.includes('Switch project'));"
        )
    )
    click_text_contains(original, ".q-dialog button", "Open package")
    rewrite.execute_script(
        "if (!document.getElementById('project-picker-dialog')?.open) "
        "document.getElementById('project-manage')?.click();"
    )
    rewrite.find_element(By.ID, "project-open-package").click()

    old_upload = WebDriverWait(original, 30).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, ".q-dialog input[type='file']"))
    )
    old_upload.send_keys(str(package_path))
    new_upload = rewrite.find_element(By.ID, "package-file")
    rewrite.execute_script("arguments[0].value = '';", new_upload)
    new_upload.send_keys(str(package_path))

    WebDriverWait(original, 30).until(
        lambda browser: any(
            dialog.is_displayed()
            and "New working project name" in dialog.text
            and "Local footage folder 1" in dialog.text
            for dialog in browser.find_elements(By.CSS_SELECTOR, ".q-dialog")
        )
    )
    WebDriverWait(rewrite, 30).until(
        lambda browser: not browser.find_element(By.ID, "package-form").get_attribute("hidden")
    )

    fill_nicegui_labelled_input(original, "New working project name", project_name)
    fill_nicegui_labelled_input(original, "Local footage folder 1", str(media_root))
    WebDriverWait(original, 10).until(
        lambda browser: next(
            (
                field.get_attribute("value")
                for field in browser.find_elements(By.CSS_SELECTOR, ".q-dialog input")
                if field.get_attribute("value") == project_name
            ),
            False,
        )
    )
    fill_text_input(rewrite, "#package-roots input", str(media_root))
    fill_text_input(rewrite, "#package-project-name", project_name)

    click_text_contains(original, ".q-dialog button", "Open assignment")
    WebDriverWait(rewrite, 30).until(
        lambda browser: browser.find_element(By.ID, "package-submit").is_enabled()
    )
    rewrite.find_element(By.ID, "package-submit").click()
    if allow_missing:
        click_text_contains(original, ".q-dialog button", "Open with missing footage")
        WebDriverWait(rewrite, 30).until(
            lambda browser: (
                not browser.find_element(By.ID, "package-open-missing").get_attribute("hidden")
            )
        )
        rewrite.find_element(By.ID, "package-open-missing").click()
        alert = WebDriverWait(rewrite, 120).until(EC.alert_is_present())
        missing_alert = alert.text
        alert.accept()
    else:
        missing_alert = ""
    WebDriverWait(rewrite, 120).until(
        lambda browser: browser.execute_script(
            "return document.getElementById('project')?.selectedOptions[0]?.textContent?.trim() === arguments[0];",
            project_name,
        )
    )
    WebDriverWait(original, 120).until(
        lambda browser: any(
            project_name in button.text
            for button in browser.find_elements(By.CSS_SELECTOR, ".q-header button")
        )
    )
    nicegui_assignment_visible = original.execute_script(
        "return document.body.innerText.includes('Assignment #001 · Species · UI Compare Recipient · 1 assigned videos');"
    )
    typescript_assignment_visible = rewrite.execute_script(
        "return !document.getElementById('overview-working-assignment').hidden;"
    )
    return_result = rewrite.execute_async_script(
        "const done = arguments[arguments.length - 1]; "
        "fetch(`/api/overview/${encodeURIComponent(document.getElementById('project').value)}/assignment-return`) "
        ".then(async response => done({status: response.status, type: response.headers.get('content-type'), size: (await response.blob()).size})) "
        ".catch(error => done({error: String(error)}));"
    )
    if not nicegui_assignment_visible or not typescript_assignment_visible:
        raise RuntimeError(
            "The overview did not show the working assignment in both apps: "
            f"NiceGUI={nicegui_assignment_visible}, TypeScript={typescript_assignment_visible}"
        )
    if return_result.get("status") != 200 or return_result.get("size", 0) <= 0:
        raise RuntimeError(f"Assignment return download failed: {return_result!r}")
    result = {
        "project": project_name,
        "missing_footage_alert": missing_alert,
        "nicegui_assignment_visible": nicegui_assignment_visible,
        "typescript_assignment_visible": typescript_assignment_visible,
        "typescript_return_download": return_result,
        **capture_pair(
            original,
            rewrite,
            out_dir,
            Path(
                "project-assignment-open-missing-media"
                if allow_missing
                else "project-assignment-open"
            ),
            labels=(
                "NiceGUI assignment opened with missing footage"
                if allow_missing
                else "NiceGUI assignment package opened",
                "TypeScript assignment opened with missing footage"
                if allow_missing
                else "TypeScript assignment package opened",
            ),
        ),
    }
    select_nicegui_project(original, restore_project)
    select_typescript_project(rewrite, restore_project)
    return result


def exercise_manual_project_setup(
    original: webdriver.Chrome,
    rewrite: webdriver.Chrome,
    media_root: Path,
    restore_project: str,
    out_dir: Path,
) -> dict:
    project_name = "UI Compare Fresh Setup"
    original.get(f"{original.current_url.rsplit('/', 1)[0]}/setup")
    rewrite.get(f"{rewrite.current_url.rsplit('/', 1)[0]}/setup")
    old_path = '.q-page input[placeholder="/path/to/videos"]'
    old_name = '.q-page input[placeholder="e.g. PSS 2024"]'
    fill_text_input(original, old_path, str(media_root))
    replace_text_input(original, old_name, project_name)
    fill_text_input(rewrite, "#project-path", str(media_root))
    replace_text_input(rewrite, "#project-name", project_name)

    WebDriverWait(original, 60).until(
        lambda browser: (
            "deployments" in browser.find_element(By.CSS_SELECTOR, ".q-page").text.lower()
        )
    )
    rewrite.find_element(By.ID, "project-preview").click()
    wait_visible(rewrite, "project-preview-results")
    WebDriverWait(original, 60).until(
        lambda browser: any(
            button.is_displayed()
            and "Create project" in button.text
            and "reference folders" not in button.text.lower()
            and button.is_enabled()
            for button in browser.find_elements(By.CSS_SELECTOR, ".q-page button")
        )
    )
    WebDriverWait(rewrite, 30).until(
        lambda browser: browser.find_element(By.ID, "project-create").is_enabled()
    )

    WebDriverWait(original, 10).until(
        lambda browser: browser.execute_script(
            "const button = [...document.querySelectorAll('.q-page button')].find((item) => "
            "item.getClientRects().length && item.innerText.includes('Create project') "
            "&& !item.innerText.toLowerCase().includes('reference folders')); "
            "if (!button) return false; button.click(); return true;"
        )
    )
    rewrite.find_element(By.ID, "project-create").click()

    def old_setup_state(browser: webdriver.Chrome):
        if any(
            project_name in button.text
            for button in browser.find_elements(By.CSS_SELECTOR, ".q-header button")
        ):
            return {"active": True}
        for dialog in browser.find_elements(By.CSS_SELECTOR, ".q-dialog"):
            if not dialog.is_displayed():
                continue
            buttons = dialog.find_elements(By.CSS_SELECTOR, "button")
            completed = next(
                (button for button in buttons if "Go to Overview" in button.text), None
            )
            if completed:
                return {"completed": completed}
            retry = next((button for button in buttons if "Retry sync" in button.text), None)
            if retry:
                return {"error": dialog.text}
        return False

    old_state = WebDriverWait(original, 180).until(old_setup_state)
    if old_state.get("error"):
        raise RuntimeError(f"NiceGUI fresh project sync failed: {old_state['error']}")
    if old_state.get("completed"):
        old_state["completed"].click()
    WebDriverWait(original, 30).until(
        lambda browser: browser.execute_script(
            "return [...document.querySelectorAll('.q-header button')].some((button) => "
            "button.textContent.includes(arguments[0]));",
            project_name,
        )
    )
    WebDriverWait(rewrite, 180).until(
        lambda browser: browser.execute_script(
            "return !document.getElementById('overview-page').hidden;"
        )
    )
    selected_name = rewrite.execute_script(
        "return document.getElementById('project')?.selectedOptions[0]?.textContent?.trim() || null;"
    )
    if selected_name != project_name:
        raise RuntimeError(
            f"TypeScript selected {selected_name!r} after fresh project sync; expected {project_name!r}"
        )
    rewrite.execute_script(
        "const dialog = document.getElementById('setup-sync-complete'); "
        "if (dialog?.open) dialog.close();"
    )
    result = {
        "project": project_name,
        **capture_pair(
            original,
            rewrite,
            out_dir,
            Path("setup-fresh-project"),
            labels=("NiceGUI project created and synced", "TypeScript project created and synced"),
        ),
    }
    select_nicegui_project(original, restore_project)
    select_typescript_project(rewrite, restore_project)
    return result


def typescript_distance_species(driver: webdriver.Chrome) -> str:
    selector = driver.find_element(By.ID, "species")
    label = WebDriverWait(driver, 30).until(
        lambda browser: browser.execute_script(
            "const select = document.getElementById('species'); "
            "const option = select.value ? select.selectedOptions[0] : "
            "[...select.options].find(item => item.value && item.value !== 'All'); "
            "return option ? {value: option.value, label: option.textContent.trim()} : null;"
        )
    )
    Select(selector).select_by_value(label["value"])
    return label["label"].split(" (", 1)[0]


def select_nicegui_distance_species(driver: webdriver.Chrome, name: str) -> None:
    wait = WebDriverWait(driver, 30)
    selector = wait.until(
        EC.presence_of_element_located(
            (By.CSS_SELECTOR, '[data-testid="distance-target-species-empty"]')
        )
    )
    selector.click()

    def choose_species(browser: webdriver.Chrome) -> bool:
        return bool(
            browser.execute_script(
                "const item = [...document.querySelectorAll('.q-menu .q-item')].find((entry) => "
                "entry.innerText.trim().toLowerCase().includes(arguments[0].toLowerCase())); "
                "if (!item) return false; item.click(); return true;",
                name,
            )
        )

    try:
        wait.until(choose_species)
    except Exception as exc:
        menus = driver.execute_script(
            "return [...document.querySelectorAll('.q-menu')].filter((item) => "
            "item.getClientRects().length).map((item) => item.innerText.trim());"
        )
        raise RuntimeError(
            f"Could not select Distance species {name!r}; visible species options: {menus!r}"
        ) from exc
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".distance-queue-header")))


def click_text(driver: webdriver.Chrome, selector: str, text: str) -> None:
    def matching_element(browser: webdriver.Chrome):
        return next(
            (
                element
                for element in browser.find_elements(By.CSS_SELECTOR, selector)
                if element.is_displayed() and element.text.strip() == text
            ),
            False,
        )

    element = WebDriverWait(driver, 10).until(matching_element)
    driver.execute_script(
        "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});",
        element,
    )
    element.click()


def click_text_contains(driver: webdriver.Chrome, selector: str, text: str) -> None:
    def matching_element(browser: webdriver.Chrome):
        return next(
            (
                element
                for element in browser.find_elements(By.CSS_SELECTOR, selector)
                if element.is_displayed() and text in element.text.strip()
            ),
            False,
        )

    element = WebDriverWait(driver, 10).until(matching_element)
    driver.execute_script(
        "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});",
        element,
    )
    element.click()


def set_toggle(driver: webdriver.Chrome, selector: str, attribute: str, enabled: bool) -> None:
    wait = WebDriverWait(driver, 10)
    locator = (By.CSS_SELECTOR, selector)
    control = wait.until(EC.element_to_be_clickable(locator))
    expected = str(enabled).lower()

    def matches(element):
        if attribute == "checked":
            return element.is_selected() == enabled
        return element.get_dom_attribute(attribute) == expected

    if not matches(control):
        control.click()
    wait.until(lambda browser: matches(browser.find_element(*locator)))


def scroll_page(driver: webdriver.Chrome, screens: float, container: str | None = None) -> None:
    driver.execute_script(
        """
        const panel = arguments[1] && document.querySelector(arguments[1]);
        const target = panel && panel.scrollHeight > panel.clientHeight
            ? panel : document.scrollingElement;
        target.scrollTo({top: target.clientHeight * arguments[0], behavior: 'instant'});
        """,
        screens,
        container,
    )


def scroll_position(driver: webdriver.Chrome, container: str | None) -> dict:
    return driver.execute_script(
        """
        const panel = arguments[0] && document.querySelector(arguments[0]);
        return {
            page_y: window.scrollY,
            ...(panel && {panel_y: panel.scrollTop})
        };
        """,
        container,
    )


def capture_pair(
    original: webdriver.Chrome,
    rewrite: webdriver.Chrome,
    out_dir: Path,
    folder: Path,
    *,
    labels: tuple[str, str] = APP_LABELS,
) -> dict[str, str]:
    page_dir = out_dir / folder
    page_dir.mkdir(parents=True, exist_ok=True)
    old_image = page_dir / "nicegui.png"
    new_image = page_dir / "typescript.png"
    comparison = page_dir / "comparison.jpg"
    for driver, path in ((original, old_image), (rewrite, new_image)):
        driver.execute_cdp_cmd("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 1, "y": 1})
        driver.execute_script("document.activeElement?.blur();")
        if not driver.save_screenshot(str(path)):
            raise RuntimeError(f"Could not save screenshot to {path}")
    compose_pair(old_image, new_image, comparison, labels=labels)
    return {
        "nicegui_screenshot": str(old_image.relative_to(out_dir)),
        "typescript_screenshot": str(new_image.relative_to(out_dir)),
        "comparison_screenshot": str(comparison.relative_to(out_dir)),
    }


def set_nicegui_language(driver: webdriver.Chrome, choice: str, heading: str) -> None:
    wait = WebDriverWait(driver, 15)
    picker = (By.CSS_SELECTOR, ".q-page .q-select .q-field__control")
    wait.until(EC.element_to_be_clickable(picker)).click()
    click_text(driver, ".q-menu .q-item", choice)
    wait.until(
        lambda browser: any(
            element.text.strip() == heading
            for element in browser.find_elements(By.CSS_SELECTOR, ".q-page .text-h5")
        )
    )


def capture_states(
    original: webdriver.Chrome, rewrite: webdriver.Chrome, out_dir: Path, page: str
) -> list[dict]:
    states = []
    browsers = (original, rewrite)

    def capture(
        state: str,
        *,
        containers: tuple[str | None, str | None] = (None, None),
        labels: tuple[str, str] = APP_LABELS,
    ) -> None:
        print(f"  {page}/{state}", flush=True)
        time.sleep(0.35)  # Let drawers, expansions, and scroll positions settle.
        pair = capture_pair(original, rewrite, out_dir, Path(page) / state, labels=labels)
        result = {
            "state": state,
            **pair,
            "scroll": {
                app: scroll_position(browser, container)
                for app, browser, container in zip(("nicegui", "typescript"), browsers, containers)
            },
        }
        states.append(result)

    def draw_anchor_box(browser: webdriver.Chrome, selector: str) -> None:
        point = browser.execute_script(
            "const video = document.querySelector(arguments[0]); "
            "const r = video.getBoundingClientRect(); "
            "const scale = Math.min(r.width / video.videoWidth, r.height / video.videoHeight); "
            "const width = video.videoWidth * scale, height = video.videoHeight * scale; "
            "const cx = r.left + (r.width-width)/2 + width*.55; "
            "const cy = r.top + (r.height-height)/2 + height*.55; "
            "return {x1:cx-28,y1:cy-24,x2:cx+28,y2:cy+24};",
            selector,
        )
        browser.execute_cdp_cmd(
            "Input.dispatchMouseEvent",
            {
                "type": "mousePressed",
                "x": point["x1"],
                "y": point["y1"],
                "button": "left",
                "clickCount": 1,
            },
        )
        browser.execute_cdp_cmd(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseMoved",
                "x": point["x2"],
                "y": point["y2"],
                "button": "left",
                "buttons": 1,
            },
        )
        browser.execute_cdp_cmd(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseReleased",
                "x": point["x2"],
                "y": point["y2"],
                "button": "left",
                "clickCount": 1,
            },
        )

    containers = (
        (".q-drawer--left .q-drawer__content", "#species-filters")
        if page == "species-review"
        else (None, None)
    )
    for browser, container in zip(browsers, containers):
        scroll_page(browser, 0.8, container)
    capture("filters-scrolled" if page == "species-review" else "scrolled", containers=containers)
    for browser, container in zip(browsers, containers):
        scroll_page(browser, 0, container)

    if page in ("species-review", "distance-review"):
        distance = page == "distance-review"
        scope = "distance" if distance else "review"
        ts_layout = "#layout" if distance else "#species-review-page"
        for enabled in (False, True):
            set_toggle(
                original, f'[data-testid="{scope}-toggle-filters"]', "aria-pressed", enabled
            )
            set_toggle(
                rewrite, f'{ts_layout} [data-review-panel="filters"]', "aria-expanded", enabled
            )
            capture("filters-restored" if enabled else "filters-hidden")

        if distance:
            for enabled in (False, True):
                set_toggle(
                    original,
                    '[data-testid="distance-toggle-annotations"]',
                    "aria-pressed",
                    enabled,
                )
                set_toggle(
                    rewrite, f'{ts_layout} [data-review-panel="details"]', "aria-expanded", enabled
                )
                if not enabled:
                    capture("annotations-compact")
            for label, index in (("animal", 0), ("reference", 1)):
                selectors = (
                    ".distance-grid .distance-player details > summary",
                    "#workspace .comparison .player details > summary",
                )
                summaries = [
                    browser.find_elements(By.CSS_SELECTOR, selector)
                    for browser, selector in zip(browsers, selectors)
                ]
                if all(len(items) > index and items[index].is_displayed() for items in summaries):
                    for items in summaries:
                        items[index].click()
                    capture(f"{label}-image-controls")
                    for items in summaries:
                        items[index].click()

            old_next_task = original.find_elements(
                By.CSS_SELECTOR, '[data-distance-action="next"]'
            )
            new_next_task = rewrite.find_element(By.ID, "next-task")
            if old_next_task and old_next_task[0].is_enabled() and new_next_task.is_enabled():
                old_initial = original.execute_script(
                    "return document.querySelector('.distance-queue-header')?.innerText"
                )
                new_initial = rewrite.current_url
                old_next_task[0].click()
                new_next_task.click()
                WebDriverWait(original, 20).until(
                    lambda browser: browser.execute_script(
                        "const header = document.querySelector('.distance-queue-header')?.innerText;"
                        "return header && header !== arguments[0];",
                        old_initial,
                    )
                )
                WebDriverWait(rewrite, 20).until(
                    lambda browser: browser.current_url != new_initial
                )
                capture("next-task-selection")
                original.find_element(
                    By.CSS_SELECTOR, '[data-distance-action="task-absence"]'
                ).click()
                rewrite.find_element(By.ID, "task-absence").click()
                WebDriverWait(original, 15).until(
                    EC.visibility_of_element_located(
                        (By.CSS_SELECTOR, ".q-dialog[aria-modal=true]")
                    )
                )
                WebDriverWait(rewrite, 15).until(
                    EC.visibility_of_element_located((By.CSS_SELECTOR, "#dialog[open]"))
                )
                capture("task-absence-dialog")
                click_text(original, ".q-dialog button", "Cancel")
                rewrite.find_element(By.ID, "dialog-cancel").click()
                original.find_element(By.CSS_SELECTOR, '[data-distance-action="previous"]').click()
                rewrite.find_element(By.ID, "previous-task").click()
                WebDriverWait(original, 20).until(
                    lambda browser: (
                        browser.execute_script(
                            "return document.querySelector('.distance-queue-header')?.innerText"
                        )
                        == old_initial
                    )
                )
                WebDriverWait(rewrite, 20).until(
                    lambda browser: browser.current_url == new_initial
                )

            old_clock = original.find_elements(
                By.CSS_SELECTOR, '[data-testid="distance-clock-open"]'
            )
            if old_clock and old_clock[0].is_displayed():
                old_clock[0].click()
                rewrite.find_element(By.ID, "clock").click()
                WebDriverWait(original, 15).until(
                    EC.visibility_of_element_located(
                        (By.CSS_SELECTOR, '[data-distance-clock-dialog="true"]')
                    )
                )
                WebDriverWait(rewrite, 15).until(
                    EC.visibility_of_element_located((By.CSS_SELECTOR, "#dialog[open]"))
                )
                capture("clock-alignment-dialog")
                original.find_element(By.CSS_SELECTOR, ".q-dialog .distance-dialog button").click()
                rewrite.find_element(By.ID, "dialog-cancel").click()

            old_count = len(original.find_elements(By.CSS_SELECTOR, ".distance-individual-card"))
            new_count = len(
                rewrite.find_elements(By.CSS_SELECTOR, "#individuals .individual-card")
            )
            old_add = WebDriverWait(original, 10).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, '[data-distance-action="add"]'))
            )
            old_add.click()
            WebDriverWait(original, 15).until(
                EC.visibility_of_element_located((By.CSS_SELECTOR, ".q-dialog .distance-dialog"))
            )
            rewrite.find_element(By.ID, "add-individual").click()
            WebDriverWait(rewrite, 15).until(
                EC.visibility_of_element_located((By.CSS_SELECTOR, "#add-individual-dialog[open]"))
            )
            capture("add-individual-dialog")
            old_selects = original.find_elements(
                By.CSS_SELECTOR, ".q-dialog .distance-dialog .q-select .q-field__control"
            )
            new_tags = rewrite.find_elements(
                By.CSS_SELECTOR, "#add-individual-dialog .dialog-tag-picker > summary"
            )
            if len(old_selects) >= 4 and new_tags:
                old_selects[3].click()
                new_tags[0].click()
                capture("add-individual-tags-dropdown")
                new_tags[0].click()
            if len(old_selects) >= 4:
                old_selects[1].click()
                rewrite.execute_script(
                    "arguments[0].click()",
                    rewrite.find_element(
                        By.CSS_SELECTOR, "#add-individual-dialog #add-individual-age"
                    ),
                )
                capture("add-individual-age-dropdown")
                click_text(original, ".q-menu .q-item", "Infant")
                rewrite.execute_script(
                    "[...document.querySelectorAll('#add-individual-dialog [role=option]')]"
                    ".find(option => option.textContent.trim() === 'Infant')?.click()"
                )
                capture("add-individual-infant-selected")
            draw_anchor_box(original, ".q-dialog .distance-dialog .vp-video-container video")
            draw_anchor_box(rewrite, "#add-individual-dialog #animal")
            WebDriverWait(original, 10).until(
                lambda browser: browser.find_element(
                    By.CSS_SELECTOR, '[data-distance-dialog-action="confirm"]'
                ).is_enabled()
            )
            WebDriverWait(rewrite, 10).until(
                lambda browser: browser.find_element(By.ID, "add-individual-save").is_enabled()
            )
            capture("add-individual-box-drawn")
            old_selects[1].click()
            click_text(original, ".q-menu .q-item", "Adult")
            rewrite.execute_script(
                "arguments[0].click()",
                rewrite.find_element(
                    By.CSS_SELECTOR, "#add-individual-dialog #add-individual-age"
                ),
            )
            rewrite.execute_script(
                "[...document.querySelectorAll('#add-individual-dialog [role=option]')]"
                ".find(option => option.textContent.trim() === 'Adult')?.click()"
            )
            original.find_element(
                By.CSS_SELECTOR, ".q-dialog .distance-dialog .q-checkbox"
            ).click()
            rewrite.find_element(By.ID, "add-individual-carries").click()
            original.find_element(
                By.CSS_SELECTOR, '[data-distance-dialog-action="confirm"]'
            ).click()
            rewrite.find_element(By.ID, "add-individual-save").click()
            WebDriverWait(original, 30).until(
                lambda browser: (
                    len(browser.find_elements(By.CSS_SELECTOR, ".distance-individual-card"))
                    == old_count + 2
                )
            )
            WebDriverWait(rewrite, 30).until(
                lambda browser: (
                    len(browser.find_elements(By.CSS_SELECTOR, "#individuals .individual-card"))
                    == new_count + 2
                )
            )
            capture("individual-added-with-infant")
            WebDriverWait(original, 10).until(
                EC.invisibility_of_element_located((By.CSS_SELECTOR, ".q-dialog .distance-dialog"))
            )
            old_individual_tags = original.find_elements(
                By.CSS_SELECTOR, ".distance-individual-card .q-select .q-field__control"
            )
            new_individual_tags = rewrite.find_elements(
                By.CSS_SELECTOR, ".individual-card.active .individual-tag-picker > summary"
            )
            if len(old_individual_tags) >= 3 and new_individual_tags:
                old_individual_tags[2].click()
                new_individual_tags[0].click()
                capture("individual-tags-dropdown")
                new_individual_tags[0].click()
                old_individual_tags[0].click()
                rewrite.execute_script(
                    "arguments[0].click()",
                    rewrite.find_element(
                        By.CSS_SELECTOR,
                        ".individual-card.active .individual-attribute-dropdown [role=combobox]",
                    ),
                )
                capture("individual-age-dropdown")

            old_add_distance = WebDriverWait(original, 10).until(
                EC.element_to_be_clickable(
                    (By.CSS_SELECTOR, '[data-distance-action="add-distance"]')
                )
            )
            old_add_distance.click()
            rewrite.find_element(By.ID, "add-distance").click()
            WebDriverWait(original, 15).until(
                EC.visibility_of_element_located((By.CSS_SELECTOR, '.q-dialog[aria-modal="true"]'))
            )
            WebDriverWait(rewrite, 15).until(
                EC.visibility_of_element_located((By.CSS_SELECTOR, "#dialog[open]"))
            )
            capture("add-reference-frame-dialog")
            click_text(original, ".q-dialog button", "Cancel")
            rewrite.find_element(By.ID, "dialog-cancel").click()

            old_not_visible = original.find_element(
                By.CSS_SELECTOR, '[data-distance-skip-choice="not-visible"]'
            )
            old_not_visible.click()
            rewrite.find_element(By.ID, "not-visible").click()
            capture("not-visible-selection")
            original.find_element(By.CSS_SELECTOR, '[data-distance-skip-choice="absent"]').click()
            rewrite.find_element(By.ID, "absent").click()
            capture("absent-selection")

            old_zero = WebDriverWait(original, 10).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, '[data-reference-distance="0"]'))
            )
            old_zero.click()
            rewrite.find_element(By.CSS_SELECTOR, '#distance-choices [data-choice="zero"]').click()
            old_replay = original.find_elements(By.CSS_SELECTOR, '[data-distance-action="replay"]')
            new_replay = rewrite.find_element(By.ID, "replay")
            if old_replay and old_replay[0].is_enabled() and new_replay.is_enabled():
                players = [
                    (original, ".distance-grid .distance-panel video", old_replay[0]),
                    (rewrite, "#animal", new_replay),
                ]
                for browser, selector, replay_control in players:
                    browser.execute_script(
                        "window.compareReplayStarted = false;"
                        "document.querySelector(arguments[0]).addEventListener('playing', "
                        "() => { window.compareReplayStarted = true; }, {once: true});",
                        selector,
                    )
                    replay_control.click()
                for browser, _, _ in players:
                    WebDriverWait(browser, 10).until(
                        lambda driver: driver.execute_script("return window.compareReplayStarted;")
                    )
                capture("sample-playback")
                for browser, selector, _ in players:
                    WebDriverWait(browser, 10).until(
                        lambda driver: driver.execute_script(
                            "return document.querySelector(arguments[0])?.paused;", selector
                        )
                    )
            WebDriverWait(original, 10).until(
                EC.element_to_be_clickable(
                    (By.CSS_SELECTOR, ".distance-behavior-field .q-field__control")
                )
            ).click()
            rewrite.find_element(By.ID, "behaviors").click()
            capture("sample-behavior-dropdown")
            rewrite.find_element(By.ID, "behaviors").click()
            old_confirm = WebDriverWait(original, 10).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, '[data-distance-action="confirm"]'))
            )
            old_confirm.click()
            rewrite.find_element(By.ID, "confirm-sample").click()
            WebDriverWait(original, 15).until(
                EC.visibility_of_element_located(
                    (By.CSS_SELECTOR, '[data-distance-behavior-dialog="true"]')
                )
            )
            WebDriverWait(rewrite, 15).until(
                EC.visibility_of_element_located((By.CSS_SELECTOR, "#dialog[open]"))
            )
            capture("sample-behavior-confirmation")
            original.find_element(
                By.CSS_SELECTOR, '[data-distance-behavior-action="confirm"]'
            ).click()
            rewrite.find_element(By.ID, "dialog-confirm").click()
            WebDriverWait(original, 15).until(
                EC.invisibility_of_element_located(
                    (By.CSS_SELECTOR, '[data-distance-behavior-dialog="true"]')
                )
            )
            WebDriverWait(rewrite, 15).until(
                EC.invisibility_of_element_located((By.CSS_SELECTOR, "#dialog[open]"))
            )
            WebDriverWait(original, 15).until(
                EC.element_to_be_clickable(
                    (By.CSS_SELECTOR, '[data-distance-action="previous-sample"]')
                )
            ).click()
            WebDriverWait(rewrite, 15).until(
                EC.element_to_be_clickable((By.ID, "previous-sample"))
            ).click()
            WebDriverWait(rewrite, 15).until(
                lambda driver: driver.find_element(By.ID, "apply-to-end").is_enabled()
            )
            WebDriverWait(original, 15).until(
                EC.invisibility_of_element_located((By.CSS_SELECTOR, ".q-notification__wrapper"))
            )
            old_apply = WebDriverWait(original, 10).until(
                EC.element_to_be_clickable(
                    (By.CSS_SELECTOR, '[data-distance-action="apply-to-end"]')
                )
            )
            old_apply.click()
            rewrite.find_element(By.ID, "apply-to-end").click()
            WebDriverWait(original, 15).until(
                EC.visibility_of_element_located((By.CSS_SELECTOR, '.q-dialog[aria-modal="true"]'))
            )
            WebDriverWait(rewrite, 15).until(
                EC.visibility_of_element_located((By.CSS_SELECTOR, "#dialog[open]"))
            )
            capture("apply-to-end-dialog")
            click_text(original, ".q-dialog button", "Cancel")
            rewrite.find_element(By.ID, "dialog-cancel").click()
        else:
            for enabled in (False, True):
                set_toggle(
                    original, '[data-testid="review-toggle-navigation"]', "aria-pressed", enabled
                )
                set_toggle(
                    rewrite,
                    f'{ts_layout} [data-review-panel="navigation"]',
                    "aria-expanded",
                    enabled,
                )
                if not enabled:
                    capture("navigation-hidden")

    if page == "settings":
        expansion_labels = ".q-page .q-expansion-item .q-item__label"
        click_text(original, expansion_labels, "Advanced Settings")
        click_text(original, expansion_labels, "Blank Detection")
        rewrite_advanced = rewrite.find_elements(By.CSS_SELECTOR, ".settings-advanced > summary")
        if rewrite_advanced:
            rewrite_advanced[0].click()
        rewrite_thresholds = rewrite.find_elements(
            By.CSS_SELECTOR, "#settings-thresholds > summary"
        )
        if rewrite_thresholds:
            rewrite_thresholds[0].click()
        for browser, selector in (
            (original, ".q-page .q-expansion-item--expanded .q-slider"),
            (rewrite, "#threshold-blank"),
        ):
            slider = WebDriverWait(browser, 10).until(
                EC.visibility_of_element_located((By.CSS_SELECTOR, selector))
            )
            browser.execute_script(
                "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});",
                slider,
            )
        track = original.find_element(
            By.CSS_SELECTOR, ".q-page .q-expansion-item--expanded .q-slider__track"
        )
        track_y = original.execute_script(
            "const rect = arguments[0].getBoundingClientRect(); return rect.top + rect.height / 2;",
            track,
        )
        threshold = rewrite.find_element(By.ID, "threshold-blank")
        rewrite.execute_script(
            """
            const rect = arguments[0].getBoundingClientRect();
            window.scrollBy({top: rect.top + rect.height / 2 - arguments[1], behavior: 'instant'});
            """,
            threshold,
            track_y,
        )
        capture("ai-thresholds")
        readout = rewrite.find_element(By.ID, "threshold-blank-value")
        value = threshold.get_property("value")
        forward, backward = (
            (Keys.ARROW_LEFT, Keys.ARROW_RIGHT)
            if value == "1"
            else (
                Keys.ARROW_RIGHT,
                Keys.ARROW_LEFT,
            )
        )
        threshold.send_keys(forward)
        changed = threshold.get_property("value")
        assert changed != value and readout.get_property("value") == changed
        threshold.send_keys(backward)
        assert threshold.get_property("value") == readout.get_property("value") == value
        print("  Verified the threshold value follows keyboard changes.", flush=True)
        click_text(original, expansion_labels, "Blank Detection")
        click_text(original, expansion_labels, "Advanced Settings")
        if rewrite_thresholds:
            rewrite.execute_script("arguments[0].click();", rewrite_thresholds[0])
        if rewrite_advanced:
            rewrite.execute_script(
                "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});",
                rewrite_advanced[0],
            )
            rewrite_advanced[0].click()

        # Compare each advanced expansion independently, with its summary aligned
        # below the sticky application header. Keep the sections open only long
        # enough to capture them so later states start from the same layout.
        expanded_sections = (
            (
                "project-species",
                "Project Species & Behaviors",
                "#species-settings > summary",
            ),
            ("tags", "Tags", "#tags-settings > summary"),
            ("user-management", "User Management", "#user-settings > summary"),
            ("database-recovery", "Database Management", "#database-settings > summary"),
        )
        click_text(original, expansion_labels, "Advanced Settings")
        if rewrite_advanced:
            rewrite.execute_script("arguments[0].click();", rewrite_advanced[0])
        capture("advanced-settings")
        for state, label, rewrite_selector in expanded_sections:
            click_text(original, expansion_labels, label)
            rewrite_summary = (
                rewrite.find_elements(By.CSS_SELECTOR, rewrite_selector)
                if rewrite_selector
                else []
            )
            if rewrite_summary:
                rewrite_summary[0].click()
            time.sleep(0.35)
            original_summary = next(
                element
                for element in original.find_elements(By.CSS_SELECTOR, expansion_labels)
                if element.text.strip() == label and element.is_displayed()
            )
            for browser, summary in (
                (original, original_summary),
                (rewrite, rewrite_summary[0] if rewrite_summary else None),
            ):
                if summary is not None:
                    browser.execute_script(
                        "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});",
                        summary,
                    )
            if rewrite_summary:
                original_top, rewrite_top = (
                    browser.execute_script(
                        "return arguments[0].getBoundingClientRect().top;", summary
                    )
                    for browser, summary in (
                        (original, original_summary),
                        (rewrite, rewrite_summary[0]),
                    )
                )
                rewrite.execute_script(
                    """
                    const summary = arguments[2];
                    let scroller = summary.parentElement;
                    while (scroller && scroller !== document.body && scroller !== document.documentElement) {
                      const overflow = getComputedStyle(scroller).overflowY;
                      if (scroller.scrollHeight > scroller.clientHeight + 1 && /auto|scroll/.test(overflow)) break;
                      scroller = scroller.parentElement;
                    }
                    const delta = arguments[0] - arguments[1];
                    if (scroller && scroller !== document.body && scroller !== document.documentElement) {
                      scroller.scrollTop += delta;
                    } else {
                      document.scrollingElement.scrollTop += delta;
                    }
                    """,
                    rewrite_top,
                    original_top,
                    rewrite_summary[0],
                )
                for _ in range(3):
                    original_top, rewrite_top = (
                        browser.execute_script(
                            "return arguments[0].getBoundingClientRect().top;", summary
                        )
                        for browser, summary in (
                            (original, original_summary),
                            (rewrite, rewrite_summary[0]),
                        )
                    )
                    delta = rewrite_top - original_top
                    if abs(delta) < 1:
                        break
                    rewrite.execute_script(
                        "document.scrollingElement.scrollTop += arguments[0];", delta
                    )
                final_tops = (
                    browser.execute_script(
                        "return arguments[0].getBoundingClientRect().top;", summary
                    )
                    for browser, summary in (
                        (original, original_summary),
                        (rewrite, rewrite_summary[0]),
                    )
                )
                final_original_top, final_rewrite_top = final_tops
                print(
                    f"    {state} summary tops: {final_original_top:.1f}px / {final_rewrite_top:.1f}px",
                    flush=True,
                )
            capture(state)
            if state == "project-species":
                old_project_species = original.execute_script(
                    "const field = [...document.querySelectorAll('.q-page .q-expansion-item--expanded .q-select')]"
                    ".find(item => item.querySelector('.q-field__label')?.textContent.trim() === 'Enable Species'); "
                    "return [...(field?.querySelectorAll('.q-chip') || [])].map(chip => "
                    "chip.textContent.trim().match(/\\(([^()]+)\\)\\s*(?:cancel)?$/i)?.[1]).filter(Boolean);"
                )
                new_project_species = rewrite.execute_script(
                    "return [...document.querySelectorAll('#project-species option:checked')]"
                    ".map(option => option.value);"
                )
                if set(old_project_species) != set(new_project_species):
                    raise AssertionError(
                        "Project species selections differ: "
                        f"NiceGUI={len(old_project_species)}, TypeScript={len(new_project_species)}"
                    )
                print(
                    f"  Verified {len(old_project_species)} selected project species match.",
                    flush=True,
                )
                original_distance_heading = next(
                    element
                    for element in original.find_elements(
                        By.CSS_SELECTOR, ".q-page .text-subtitle1"
                    )
                    if element.text.strip() == "Distance Review" and element.is_displayed()
                )
                rewrite_distance_heading = rewrite.find_element(
                    By.CSS_SELECTOR, "#distance-settings h3"
                )
                for browser, heading in (
                    (original, original_distance_heading),
                    (rewrite, rewrite_distance_heading),
                ):
                    browser.execute_script(
                        "arguments[0].scrollIntoView({block: 'center', behavior: 'instant'});",
                        heading,
                    )
                rewrite.execute_script("window.scrollBy({top: -36, behavior: 'instant'});")
                capture("project-distance-review")
                old_distance_species = original.execute_script(
                    "const field = [...document.querySelectorAll('.q-page .q-expansion-item--expanded .q-select')]"
                    ".find(item => item.querySelector('.q-field__label')?.textContent.trim() === 'Species for Distance Review'); "
                    "return [...(field?.querySelectorAll('.q-chip') || [])].map(chip => "
                    "chip.textContent.trim().match(/\\(([^()]+)\\)\\s*(?:cancel)?$/i)?.[1]).filter(Boolean);"
                )
                new_distance_species = rewrite.execute_script(
                    "return [...document.querySelectorAll('#distance-species option:checked')].map(option => option.value);"
                )
                if set(old_distance_species) != set(new_distance_species):
                    raise AssertionError(
                        "Distance review species differ: "
                        f"NiceGUI={old_distance_species}, TypeScript={new_distance_species}"
                    )
                print(
                    f"  Verified {len(old_distance_species)} Distance species match.", flush=True
                )
            click_text(original, expansion_labels, label)
            if rewrite_summary:
                rewrite.execute_script("arguments[0].click();", rewrite_summary[0])

        click_text(original, expansion_labels, "Advanced Settings")
        if rewrite_advanced:
            rewrite.execute_script("arguments[0].click();", rewrite_advanced[0])

        for browser in browsers:
            scroll_page(browser, 0)

        for enabled in (True, False):
            set_toggle(original, '.q-page [role="switch"]', "aria-checked", enabled)
            set_toggle(rewrite, "#settings-theme", "checked", enabled)
            for browser, condition in (
                (original, "document.body.classList.contains('body--dark')"),
                (rewrite, "document.body.dataset.theme === 'dark'"),
            ):
                WebDriverWait(browser, 10).until(
                    lambda driver: driver.execute_script(f"return {condition}") == enabled
                )
            capture("dark-theme" if enabled else "light-theme-restored")

        set_nicegui_language(original, "Français", "Paramètres")
        language = Select(rewrite.find_element(By.ID, "settings-language"))
        language.select_by_value("fr")
        WebDriverWait(rewrite, 10).until(
            EC.text_to_be_present_in_element((By.CSS_SELECTOR, "#settings-page h1"), "Paramètres")
        )
        capture("french", labels=("NiceGUI (Français)", "TypeScript rewrite (Français)"))
        language.select_by_value("en")
        set_nicegui_language(original, "Anglais", "Settings")

    if page == "overview":

        def open_transfer_area(area: str) -> None:
            rewrite.find_element(By.ID, "data-transfer-open").click()
            Select(rewrite.find_element(By.ID, "transfer-area")).select_by_value(area)

        def open_model_import() -> None:
            open_transfer_area("add")
            rewrite.find_element(By.ID, "transfer-model").click()
            wait_visible(rewrite, "model-import-dialog")

        open_transfer_area("results")
        rewrite.execute_script(
            "window.__compareExport = null; const nativeFetch = window.fetch.bind(window); "
            "window.fetch = (...args) => nativeFetch(...args).then(async (response) => { "
            "if (String(args[0]).includes('/export?format=')) window.__compareExport = { "
            "ok: response.ok, status: response.status, type: response.headers.get('content-type'), "
            "disposition: response.headers.get('content-disposition'), "
            "body: await response.clone().text() }; return response; });"
        )
        Select(rewrite.find_element(By.ID, "transfer-dataset")).select_by_value("manual")
        rewrite.find_element(By.ID, "transfer-download").click()
        export_response = WebDriverWait(rewrite, 30).until(
            lambda browser: browser.execute_script("return window.__compareExport")
        )
        if not export_response["ok"] or "text/csv" not in export_response["type"]:
            raise RuntimeError(
                "Manual results export returned an unexpected response: "
                f"HTTP {export_response['status']} {export_response['type']}"
            )
        if not export_response["body"].strip():
            raise RuntimeError("Manual results export returned an empty CSV")
        print("  Verified manual results export returns a CSV download.", flush=True)
        Select(rewrite.find_element(By.ID, "transfer-dataset")).select_by_value("ai")
        rewrite.execute_script("window.__compareExport = null")
        rewrite.find_element(By.ID, "transfer-download").click()
        ai_export_response = WebDriverWait(rewrite, 30).until(
            lambda browser: browser.execute_script("return window.__compareExport")
        )
        if not ai_export_response["ok"] or "text/csv" not in ai_export_response["type"]:
            raise RuntimeError(
                "AI results export returned an unexpected response: "
                f"HTTP {ai_export_response['status']} {ai_export_response['type']}"
            )
        if (
            not ai_export_response["body"].strip()
            or "ai_annotations_" not in ai_export_response["disposition"]
        ):
            raise RuntimeError("AI results export returned an empty or incorrectly named CSV")
        print("  Verified AI results export returns a CSV download.", flush=True)
        open_transfer_area("add")
        rewrite.find_element(By.ID, "transfer-collection").click()
        wait_visible(rewrite, "collection-file")
        collection_name = f"Compare import {time.time_ns()}"
        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", encoding="utf-8", delete=False
        ) as csv_file:
            csv_file.write("scientific_name;english_name\nCompare species;Compare species\n")
            csv_path = Path(csv_file.name)
        try:
            rewrite.find_element(By.ID, "collection-file").send_keys(str(csv_path))
            rewrite.find_element(By.ID, "collection-name").send_keys(collection_name)
            rewrite.find_element(By.ID, "collection-import").click()
            WebDriverWait(rewrite, 30).until(
                lambda browser: browser.find_element(By.ID, "settings-status").text.startswith(
                    "Imported "
                )
            )
        finally:
            csv_path.unlink(missing_ok=True)
        print("  Verified species collection import saves the uploaded CSV.", flush=True)

        open_model_import()
        template = rewrite.execute_async_script(
            "const done = arguments[arguments.length - 1]; "
            "fetch('/api/model-import/template?project_id=' + encodeURIComponent(document.getElementById('project').value))"
            ".then(response => response.text()).then(done).catch(() => done(''));"
        )
        if not template or "video_path" not in template:
            raise RuntimeError("Model import template endpoint returned no CSV template")
        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", encoding="utf-8", delete=False
        ) as csv_file:
            csv_file.write(template)
            model_csv_path = Path(csv_file.name)
        try:
            rewrite.find_element(By.ID, "model-import-file").send_keys(str(model_csv_path))
            rewrite.find_element(By.ID, "model-import-preview").click()
            WebDriverWait(rewrite, 30).until(
                lambda browser: (
                    not browser.find_element(By.ID, "model-import-results").get_attribute("hidden")
                )
            )
            preview_summary = rewrite.find_element(By.ID, "model-import-summary").text
            if "0 valid" in preview_summary:
                raise RuntimeError(
                    f"Model import template produced no valid rows: {preview_summary}"
                )
            pending_mappings = rewrite.find_elements(
                By.CSS_SELECTOR, "#model-import-unmapped select[data-original-species]"
            )
            if pending_mappings:
                rewrite.execute_script(
                    "const mappings = [...document.querySelectorAll('#model-import-unmapped select[data-original-species]')]; "
                    "for (const mapping of mappings) mapping.selectedIndex = mapping.options.length - 1; "
                    "mappings[0]?.dispatchEvent(new Event('change', { bubbles: true }));"
                )
                WebDriverWait(rewrite, 30).until(
                    lambda browser: browser.find_element(By.ID, "model-import-submit").is_enabled()
                )
            rewrite.find_element(By.ID, "model-import-submit").click()
            WebDriverWait(rewrite, 60).until(
                lambda browser: (
                    (text := browser.find_element(By.ID, "model-import-status").text)
                    and text != "Importing model annotations…"
                )
            )
            import_status = rewrite.find_element(By.ID, "model-import-status").text
            if not import_status.startswith("Imported "):
                raise RuntimeError(f"Model annotation import failed: {import_status}")
        finally:
            model_csv_path.unlink(missing_ok=True)
        print("  Verified model template, validation, and annotation import.", flush=True)
        source_row = next(csv.DictReader(io.StringIO(template)))
        source_path = Path(source_row["video_path"])
        camera_alias = "external_" + "_".join(source_path.parts[-3:-1])
        renamed_path = f"{camera_alias}/{source_path.name}"
        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", encoding="utf-8", newline="", delete=False
        ) as csv_file:
            writer = csv.writer(csv_file)
            writer.writerow(
                [
                    "filepath",
                    "top_1_species_model_a",
                    "prob_species_model_a",
                    "count_species_model_a",
                ]
            )
            writer.writerow([renamed_path, "deer", "0.91", "2"])
            wide_csv_path = Path(csv_file.name)
        try:
            rewrite.find_element(By.ID, "model-import-close").click()
            open_model_import()
            rewrite.find_element(By.ID, "model-import-file").send_keys(str(wide_csv_path))
            WebDriverWait(rewrite, 10).until(
                lambda browser: browser.find_element(
                    By.ID, "model-import-wide-options"
                ).is_displayed()
            )
            rewrite.find_element(By.ID, "model-import-preview").click()
            WebDriverWait(rewrite, 30).until(
                lambda browser: (
                    not browser.find_element(By.ID, "model-import-results").get_attribute("hidden")
                )
            )
            wide_summary = rewrite.find_element(By.ID, "model-import-summary").text
            if "Matched 0 of" in wide_summary or "by camera and filename stem" not in wide_summary:
                raise RuntimeError(
                    f"Wide model CSV did not report camera/stem fallback: {wide_summary}"
                )
            wide_mappings = rewrite.find_elements(
                By.CSS_SELECTOR, "#model-import-unmapped select[data-original-species]"
            )
            if wide_mappings:
                rewrite.execute_script(
                    "const mappings = [...document.querySelectorAll('#model-import-unmapped select[data-original-species]')]; "
                    "for (const mapping of mappings) mapping.selectedIndex = mapping.options.length - 1; "
                    "mappings[0]?.dispatchEvent(new Event('change', { bubbles: true }));"
                )
                WebDriverWait(rewrite, 30).until(
                    lambda browser: browser.find_element(By.ID, "model-import-submit").is_enabled()
                )
            rewrite.find_element(By.ID, "model-import-submit").click()
            WebDriverWait(rewrite, 60).until(
                lambda browser: (
                    (text := browser.find_element(By.ID, "model-import-status").text)
                    and text != "Importing model annotations…"
                )
            )
            wide_import_status = rewrite.find_element(By.ID, "model-import-status").text
            if not wide_import_status.startswith("Imported "):
                raise RuntimeError(f"Wide model annotation import failed: {wide_import_status}")
        finally:
            wide_csv_path.unlink(missing_ok=True)
        print(
            "  Verified wide-format annotation mapping and camera/stem path fallback.", flush=True
        )

        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", encoding="utf-8", delete=False
        ) as csv_file:
            csv_file.write("unknown_column\nnot-a-model-row\n")
            invalid_csv_path = Path(csv_file.name)
        try:
            rewrite.find_element(By.ID, "model-import-close").click()
            open_model_import()
            rewrite.find_element(By.ID, "model-import-file").send_keys(str(invalid_csv_path))
            rewrite.find_element(By.ID, "model-import-preview").click()
            WebDriverWait(rewrite, 30).until(
                lambda browser: (
                    (text := browser.find_element(By.ID, "model-import-status").text)
                    and text != "Validating model CSV…"
                )
            )
            invalid_status = rewrite.find_element(By.ID, "model-import-status").text
            if "column" not in invalid_status.lower():
                raise RuntimeError(
                    f"Invalid model CSV did not show a validation error: {invalid_status}"
                )
        finally:
            invalid_csv_path.unlink(missing_ok=True)

        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", encoding="utf-8", delete=False
        ) as csv_file:
            csv_file.write(template)
            retry_csv_path = Path(csv_file.name)
        try:
            rewrite.find_element(By.ID, "model-import-close").click()
            open_model_import()
            rewrite.find_element(By.ID, "model-import-file").send_keys(str(retry_csv_path))
            rewrite.find_element(By.ID, "model-import-preview").click()
            WebDriverWait(rewrite, 30).until(
                lambda browser: (
                    not browser.find_element(By.ID, "model-import-results").get_attribute("hidden")
                )
            )
            retry_mappings = rewrite.find_elements(
                By.CSS_SELECTOR, "#model-import-unmapped select[data-original-species]"
            )
            if retry_mappings:
                rewrite.execute_script(
                    "const mappings = [...document.querySelectorAll('#model-import-unmapped select[data-original-species]')]; "
                    "for (const mapping of mappings) mapping.selectedIndex = mapping.options.length - 1; "
                    "mappings[0]?.dispatchEvent(new Event('change', { bubbles: true }));"
                )
                WebDriverWait(rewrite, 30).until(
                    lambda browser: browser.find_element(By.ID, "model-import-submit").is_enabled()
                )
            rewrite.find_element(By.ID, "model-import-submit").click()
            WebDriverWait(rewrite, 60).until(
                lambda browser: (
                    (text := browser.find_element(By.ID, "model-import-status").text)
                    and text != "Importing model annotations…"
                )
            )
            retry_status = rewrite.find_element(By.ID, "model-import-status").text
            if not retry_status.startswith("Imported "):
                raise RuntimeError(
                    f"Model import did not recover after validation error: {retry_status}"
                )
        finally:
            retry_csv_path.unlink(missing_ok=True)
        print(
            "  Verified validation error reporting and retry with a valid model CSV.", flush=True
        )

        invalid_rows = []
        for index in range(300):
            row = dict(source_row)
            row["video_path"] = f"missing/model-import-{index}.mp4"
            invalid_rows.append(row)
        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", encoding="utf-8", newline="", delete=False
        ) as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=source_row.keys())
            writer.writeheader()
            writer.writerows(invalid_rows)
            many_errors_path = Path(csv_file.name)
        try:
            rewrite.find_element(By.ID, "model-import-close").click()
            open_model_import()
            rewrite.find_element(By.ID, "model-import-file").send_keys(str(many_errors_path))
            rewrite.find_element(By.ID, "model-import-preview").click()
            WebDriverWait(rewrite, 30).until(
                lambda browser: (
                    not browser.find_element(By.ID, "model-import-results").get_attribute("hidden")
                )
            )
            error_items = rewrite.find_element(By.ID, "model-import-error-list").get_attribute(
                "textContent"
            )
            if "Additional invalid rows not shown: 50." not in error_items:
                raise RuntimeError(
                    f"Model import did not explain truncated errors: {error_items[-300:]}"
                )
        finally:
            many_errors_path.unlink(missing_ok=True)
        print(
            "  Verified bounded invalid-row details report the number of hidden errors.",
            flush=True,
        )

        padding = "x" * (32 * 1024)
        large_row = {
            **source_row,
            "annotation_type": "blank_non_blank",
            "value_text": "blank",
        }
        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", encoding="utf-8", newline="", delete=False
        ) as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=[*large_row.keys(), "padding"])
            writer.writeheader()
            for _ in range(320):
                writer.writerow({**large_row, "padding": padding})
            large_csv_path = Path(csv_file.name)
        try:
            if large_csv_path.stat().st_size < 10 * 1024 * 1024:
                raise RuntimeError("Large model-import fixture was smaller than 10 MiB")
            rewrite.find_element(By.ID, "model-import-close").click()
            open_model_import()
            rewrite.find_element(By.ID, "model-import-file").send_keys(str(large_csv_path))
            rewrite.find_element(By.ID, "model-import-preview").click()
            WebDriverWait(rewrite, 90).until(
                lambda browser: (
                    not browser.find_element(By.ID, "model-import-results").get_attribute("hidden")
                )
            )
            large_summary = rewrite.find_element(By.ID, "model-import-summary").text
            if "320 valid" not in large_summary:
                raise RuntimeError(
                    f"Large model CSV preview returned an unexpected result: {large_summary}"
                )
        finally:
            large_csv_path.unlink(missing_ok=True)
        print("  Verified a 10 MiB model CSV can be uploaded and previewed.", flush=True)

        with tempfile.NamedTemporaryFile("w+b", suffix=".csv", delete=False) as csv_file:
            csv_file.write(template.encode("utf-8"))
            csv_file.truncate(100 * 1024 * 1024 + 1)
            oversized_csv_path = Path(csv_file.name)
        try:
            rewrite.find_element(By.ID, "model-import-close").click()
            open_model_import()
            rewrite.find_element(By.ID, "model-import-file").send_keys(str(oversized_csv_path))
            WebDriverWait(rewrite, 10).until(
                lambda browser: browser.find_element(By.ID, "model-import-status").is_displayed()
            )
            oversized_status = rewrite.find_element(By.ID, "model-import-status").text
            if (
                "100 MiB" not in oversized_status
                or rewrite.find_element(By.ID, "model-import-preview").is_enabled()
            ):
                raise RuntimeError(
                    f"Oversized model CSV was not rejected before upload: {oversized_status}"
                )
        finally:
            oversized_csv_path.unlink(missing_ok=True)
        print("  Verified the 100 MiB model CSV limit is reported before upload.", flush=True)

        invalid_row = {
            **source_row,
            "annotation_type": "blank_non_blank",
            "model_name": "compare_model_a",
            "value_text": "blank",
            "probability": "1.5",
        }
        with tempfile.NamedTemporaryFile(
            "w", suffix=".csv", encoding="utf-8", newline="", delete=False
        ) as csv_file:
            writer = csv.DictWriter(csv_file, fieldnames=invalid_row.keys())
            writer.writeheader()
            writer.writerow(invalid_row)
            validation_error_path = Path(csv_file.name)
        try:
            rewrite.find_element(By.ID, "model-import-close").click()
            open_model_import()
            rewrite.find_element(By.ID, "model-import-file").send_keys(str(validation_error_path))
            rewrite.find_element(By.ID, "model-import-preview").click()
            WebDriverWait(rewrite, 30).until(
                lambda browser: (
                    not browser.find_element(By.ID, "model-import-results").get_attribute("hidden")
                )
            )
            typescript_error_summary = rewrite.find_element(By.ID, "model-import-summary").text
            typescript_error_rows = rewrite.find_element(
                By.ID, "model-import-error-list"
            ).get_attribute("textContent")
            if (
                "1 invalid" not in typescript_error_summary
                or "Probability must be between 0 and 1" not in typescript_error_rows
            ):
                raise RuntimeError(
                    "TypeScript model import did not show the invalid-probability row: "
                    f"{typescript_error_summary}; {typescript_error_rows}"
                )

            original_location = urlsplit(original.current_url)
            original.get(
                f"{original_location.scheme}://{original_location.netloc}/data-assignments?area=add"
            )
            WebDriverWait(original, 30).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, ".q-page .q-uploader"))
            )
            upload_controls = original.find_elements(
                By.CSS_SELECTOR, ".q-page .q-uploader input[type='file']"
            )
            if not upload_controls:
                raise RuntimeError("NiceGUI model import did not render a CSV upload control")
            upload_controls[0].send_keys(str(validation_error_path))
            try:
                WebDriverWait(original, 10).until(
                    lambda browser: any(
                        button.is_displayed()
                        and button.text.strip().splitlines()[-1]
                        in {"Validate CSV", "Valider le CSV"}
                        for button in browser.find_elements(By.CSS_SELECTOR, ".q-page button")
                    )
                )
            except Exception as exc:
                upload_state = original.execute_script(
                    "return {text: document.querySelector('.q-page')?.innerText || '', "
                    "uploaders: [...document.querySelectorAll('.q-page .q-uploader')].map(item => item.innerText)};"
                )
                raise RuntimeError(
                    f"NiceGUI model upload did not reach validation: {upload_state}"
                ) from exc
            original.execute_script(
                "const labels = ['Validate CSV', 'Valider le CSV']; "
                "[...document.querySelectorAll('.q-page button')].find(button => "
                "button.getClientRects().length && labels.some(label => button.innerText.trim().endsWith(label)))?.click();"
            )
            WebDriverWait(original, 30).until(
                lambda browser: (
                    "Probability must be between 0 and 1"
                    in browser.find_element(By.CSS_SELECTOR, ".q-page").text
                    or "La probabilité doit être entre 0 et 1"
                    in browser.find_element(By.CSS_SELECTOR, ".q-page").text
                )
            )
            original_error_text = original.find_element(By.CSS_SELECTOR, ".q-page").text
            if not any(
                message in original_error_text
                for message in (
                    "1 rows have validation errors",
                    "1 lignes ont des erreurs de validation",
                )
            ):
                raise RuntimeError(
                    f"NiceGUI model import did not report one invalid row: {original_error_text[-500:]}"
                )
            original.execute_script("window.scrollTo(0, document.body.scrollHeight)")
            rewrite.find_element(By.CSS_SELECTOR, "#model-import-errors summary").click()
            pair = capture_pair(
                original,
                rewrite,
                out_dir,
                Path("overview") / "model-import-invalid-row",
                labels=("NiceGUI model import", "TypeScript model import"),
            )
            states.append(
                {
                    "state": "model-import-invalid-row",
                    **pair,
                    "scroll": {
                        "nicegui": scroll_position(original, None),
                        "typescript": scroll_position(rewrite, None),
                    },
                }
            )
        finally:
            validation_error_path.unlink(missing_ok=True)
        print("  Compared invalid model-row feedback in NiceGUI and TypeScript.", flush=True)

    return states


def capture_pages(
    original: webdriver.Chrome,
    rewrite: webdriver.Chrome,
    original_url: str,
    rewrite_url: str,
    out_dir: Path,
    annotator: str,
    pages: set[str],
    legacy_package: Path,
    package_media_root: Path,
    assignment_package: Path,
    assignment_media_root: Path,
    restore_backup_name: str,
    requested_project: str | None,
) -> None:
    restore_result = exercise_first_run_restore(
        original,
        rewrite,
        original_url,
        rewrite_url,
        restore_backup_name,
        out_dir,
        annotator,
    )
    if requested_project:
        select_nicegui_project(original, requested_project)
        select_typescript_project(rewrite, requested_project)
    project_name = rewrite_project_name(rewrite)
    print(f"Comparing project: {project_name}", flush=True)

    manifest_pages = []
    for name, old_path, new_path, new_element in PAGE_PAIRS:
        if name not in pages:
            continue
        print(f"Capturing {name}…", flush=True)
        original.get(f"{original_url}{old_path}")
        if name == "distance-review":
            rewrite.find_element(By.ID, "distance-open").click()
            species_name = typescript_distance_species(rewrite)
            select_nicegui_distance_species(original, species_name)
        elif name == "settings":
            rewrite.find_element(By.ID, "settings-open").click()
        elif name == "deployments":
            rewrite.find_element(By.ID, "overview-open").click()
            WebDriverWait(rewrite, 30).until(
                EC.element_to_be_clickable((By.ID, "overview-view-deployments"))
            ).click()
        elif name == "setup":
            rewrite.get(f"{rewrite_url}{new_path}")
        elif new_path != "/":
            rewrite.get(f"{rewrite_url}{new_path}")

        WebDriverWait(original, 30).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, ".q-page"))
        )
        wait_visible(rewrite, new_element)
        if name == "deployments":
            WebDriverWait(original, 30).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, ".q-page .q-tab"))
            )
            WebDriverWait(rewrite, 30).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "#deployments-content > *"))
            )
        time.sleep(1.5)
        manifest_pages.append(
            {
                "page": name,
                "nicegui_route": old_path,
                "typescript_route": new_path,
                **capture_pair(original, rewrite, out_dir, Path(name)),
                "states": []
                if name == "setup"
                else capture_states(original, rewrite, out_dir, name),
            }
        )

        if name == "setup":
            manifest_pages[-1]["first_run_restore"] = restore_result

        if name == "setup":
            rewrite.find_element(By.ID, "species-open").click()
            WebDriverWait(rewrite, 30).until(
                lambda browser: browser.execute_script(
                    "return document.getElementById('project-setup-page').hidden "
                    "&& !document.getElementById('species-review-page').hidden;"
                )
            )
            manifest_pages[-1]["setup_navigation_closes_page"] = True
            rewrite.get(f"{rewrite_url}{new_path}")
            wait_visible(rewrite, "project-setup-page")
            setup_data = rewrite.execute_async_script(
                "const done = arguments[arguments.length - 1]; "
                "fetch('/api/settings?project_id=' + encodeURIComponent(document.getElementById('project').value)) "
                ".then(response => response.json()).then(done).catch(() => done(null));"
            )
            setup_directory = next(
                (
                    row["path"]
                    for row in (setup_data or {}).get("project", {}).get("directories", [])
                    if row.get("exists")
                ),
                None,
            )
            if setup_directory:
                rewrite.find_element(By.ID, "project-path").send_keys(setup_directory)
                rewrite.find_element(By.ID, "project-preview").click()
                wait_visible(rewrite, "project-preview-results")
                old_path_input = WebDriverWait(original, 20).until(
                    EC.presence_of_element_located(
                        (By.CSS_SELECTOR, '.q-page input[placeholder="/path/to/videos"]')
                    )
                )
                original.execute_script(
                    "arguments[0].scrollIntoView({block: 'center'});", old_path_input
                )
                old_path_input.send_keys(setup_directory)
                WebDriverWait(original, 30).until(
                    lambda browser: (
                        "deployments"
                        in browser.find_element(By.CSS_SELECTOR, ".q-page").text.lower()
                    )
                )
                time.sleep(0.5)
                manifest_pages[-1]["folder_preview"] = capture_pair(
                    original,
                    rewrite,
                    out_dir,
                    Path("setup") / "folder-preview",
                    labels=("NiceGUI setup preview", "TypeScript setup preview"),
                )
            original.get(f"{original_url}/overview")
            rewrite.get(f"{rewrite_url}/")
            wait_visible(rewrite, "overview-page")
            project_button = WebDriverWait(original, 20).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, ".q-header button"))
            )
            project_button.click()
            rewrite.find_element(By.ID, "project-manage").click()
            time.sleep(0.5)
            manifest_pages[-1]["project_picker"] = capture_pair(
                original,
                rewrite,
                out_dir,
                Path("project-picker-open"),
                labels=("NiceGUI project picker", "TypeScript project picker"),
            )
            picker_data = rewrite.execute_async_script(
                "const done = arguments[arguments.length - 1]; "
                "fetch('/api/catalog').then(response => response.json()).then(done).catch(() => done(null));"
            )
            selected = rewrite.execute_script(
                "return document.getElementById('project')?.selectedOptions[0]?.textContent?.trim() || null;"
            )
            target = next(
                (
                    row
                    for row in (picker_data or {}).get("projects", [])
                    if row["name"].startswith("UI Compare Missing Folder")
                ),
                None,
            ) or next(
                (
                    row
                    for row in (picker_data or {}).get("projects", [])
                    if row["name"] != selected
                ),
                None,
            )
            if target:
                target_settings = rewrite.execute_async_script(
                    "const done = arguments[arguments.length - 1]; "
                    "fetch('/api/settings?project_id=' + encodeURIComponent(arguments[0])) "
                    ".then(response => response.json()).then(done).catch(() => done(null));",
                    target["id"],
                )
                missing_dirs = [
                    row["path"]
                    for row in (target_settings or {}).get("project", {}).get("directories", [])
                    if not row.get("exists")
                ]
                print(
                    f"Checking project switch to {target['name']} "
                    f"({len(missing_dirs)} missing media directories)…",
                    flush=True,
                )
                if selected == target["name"]:
                    select_nicegui_project(original, project_name)
                    select_typescript_project(rewrite, project_name)
                select_nicegui_project(original, target["name"])
                select_typescript_project(rewrite, target["name"])
                wait_visible(rewrite, "overview-page")
                warning_visible = rewrite.execute_script(
                    "return !document.getElementById('project-warning').hidden;"
                )
                if missing_dirs:
                    time.sleep(0.5)
                nicegui_warning_visible = bool(
                    missing_dirs
                    and original.execute_script(
                        "return document.body.textContent.includes(arguments[0]);",
                        missing_dirs[0],
                    )
                )
                manifest_pages[-1]["project_switch"] = {
                    "project": target["name"],
                    "missing_directories": missing_dirs,
                    "nicegui_warning_visible": nicegui_warning_visible,
                    "typescript_warning_visible": warning_visible,
                    **capture_pair(
                        original,
                        rewrite,
                        out_dir,
                        Path("project-picker-switched"),
                        labels=("NiceGUI switched project", "TypeScript switched project"),
                    ),
                }
                select_nicegui_project(original, selected)
                select_typescript_project(rewrite, selected)
                if "setup" in pages and not target.get("video_count", 0):
                    print("Comparing project deletion confirmation…", flush=True)
                    manifest_pages[-1]["project_delete"] = exercise_project_delete(
                        original, rewrite, target, out_dir
                    )
                    original.get(f"{original_url}/overview")
                    rewrite.get(f"{rewrite_url}/")
                    wait_visible(rewrite, "overview-page")
            else:
                original.switch_to.active_element.send_keys(Keys.ESCAPE)
                rewrite.switch_to.active_element.send_keys(Keys.ESCAPE)
            if "setup" in pages:
                print("Opening a legacy package in both apps…", flush=True)
                manifest_pages[-1]["legacy_package_open"] = exercise_legacy_package_open(
                    original,
                    rewrite,
                    legacy_package,
                    package_media_root,
                    project_name,
                    out_dir,
                )
                print("Opening an assignment package in both apps…", flush=True)
                manifest_pages[-1]["assignment_package_open"] = exercise_assignment_package_open(
                    original,
                    rewrite,
                    assignment_package,
                    assignment_media_root,
                    project_name,
                    out_dir,
                )
                print("Checking assignment open with missing footage…", flush=True)
                manifest_pages[-1]["assignment_package_open_missing_media"] = (
                    exercise_assignment_package_open(
                        original,
                        rewrite,
                        assignment_package,
                        assignment_media_root / "missing-root",
                        project_name,
                        out_dir,
                        allow_missing=True,
                    )
                )
                print("Comparing fresh project creation and sync…", flush=True)
                manifest_pages[-1]["fresh_project_setup"] = exercise_manual_project_setup(
                    original,
                    rewrite,
                    package_media_root,
                    project_name,
                    out_dir,
                )

    # The catalog runs last, so the detail view can use a real card from the same
    # project and group in both apps.
    cards = (
        original.find_elements(By.CSS_SELECTOR, '.q-page a[href*="/deployments?deployment="]')
        if "deployments" in pages
        else []
    )
    first_card = next((card for card in cards if card.is_displayed()), None)
    if first_card is not None:
        href = urlsplit(first_card.get_dom_attribute("href"))
        deployment = parse_qs(href.query)["deployment"][0]
        path = f"/deployments?{urlencode({'deployment': deployment})}"
        print(f"Capturing deployment-detail ({deployment})…", flush=True)
        original.get(f"{original_url}{path}")
        WebDriverWait(rewrite, 30).until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, f'.deployments-grid a[href="{path}"]'))
        ).click()
        WebDriverWait(original, 30).until(
            EC.visibility_of_element_located((By.CSS_SELECTOR, ".q-page .text-h5"))
        )
        wait_visible(rewrite, "deployments-page")
        WebDriverWait(rewrite, 30).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "#deployments-content > *"))
        )
        time.sleep(1.5)
        manifest_pages.append(
            {
                "page": "deployment-detail",
                "deployment_id": deployment,
                "nicegui_route": path,
                "typescript_route": path,
                **capture_pair(original, rewrite, out_dir, Path("deployment-detail")),
                "states": [],
            }
        )
        folder_buttons = rewrite.find_elements(By.CSS_SELECTOR, ".deployment-folder-card button")
        if folder_buttons:
            click_text(original, ".q-page button", "Review folder")
            WebDriverWait(original, 20).until(
                EC.text_to_be_present_in_element((By.CSS_SELECTOR, ".q-page"), "Folder to match")
            )
            folder_buttons[0].click()
            WebDriverWait(rewrite, 15).until(
                EC.visibility_of_element_located(
                    (By.CSS_SELECTOR, "dialog.deployment-clip-dialog[open]")
                )
            )
            WebDriverWait(rewrite, 20).until(
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, ".deployment-assignment-preview tbody tr")
                )
            )
            video_selectors = (".q-page video", "dialog.deployment-clip-dialog video")
            for browser, selector in zip((original, rewrite), video_selectors):
                WebDriverWait(browser, 20).until(
                    lambda driver: driver.execute_script(
                        """
                        const videos = document.querySelectorAll(arguments[0]);
                        return [...videos].every(video =>
                            video.hidden || video.readyState >= 2 || video.error);
                        """,
                        selector,
                    )
                )
            rewrite.execute_script(
                "document.querySelector('.deployment-clip-dialog').scrollTop = 0"
            )
            manifest_pages[-1]["states"].append(
                {
                    "state": "folder-review",
                    **capture_pair(
                        original, rewrite, out_dir, Path("deployment-detail/folder-review")
                    ),
                }
            )
            path_selectors = (
                '[data-testid="deployment-review-path-comparison"]',
                ".deployment-path-comparison:not([hidden])",
            )
            path_cards = [
                browser.find_elements(By.CSS_SELECTOR, selector)
                for browser, selector in zip((original, rewrite), path_selectors)
            ]
            if all(matches and matches[0].is_displayed() for matches in path_cards):
                for browser, matches in zip((original, rewrite), path_cards):
                    browser.execute_script(
                        "arguments[0].scrollIntoView({block: 'start'})", matches[0]
                    )
                manifest_pages[-1]["states"].append(
                    {
                        "state": "folder-path-comparison",
                        **capture_pair(
                            original,
                            rewrite,
                            out_dir,
                            Path("deployment-detail/folder-path-comparison"),
                        ),
                        "scroll": {
                            "nicegui": scroll_position(original, None),
                            "typescript": scroll_position(rewrite, ".deployment-clip-dialog"),
                        },
                    }
                )
            click_text(rewrite, "dialog.deployment-clip-dialog button", "Manage deployments")
            print("  Verified folder footage comparison and assignment preview.", flush=True)
        edit_buttons = [
            button
            for button in rewrite.find_elements(
                By.CSS_SELECTOR, ".deployment-detail-actions button"
            )
            if button.text.strip() == "Edit deployment"
        ]
        if edit_buttons:
            edit_buttons[0].click()
            WebDriverWait(rewrite, 15).until(
                EC.visibility_of_element_located(
                    (By.CSS_SELECTOR, 'dialog[open] input[name="deployment_id"][readonly]')
                )
            )
            rewrite.find_element(By.ID, "dialog-cancel").click()
            print("  Verified Edit deployment preserves the deployment identifier.", flush=True)
        review_button = next(
            (
                button
                for button in rewrite.find_elements(
                    By.CSS_SELECTOR, ".deployment-detail-actions button"
                )
                if button.text.strip() == "Open review" and button.is_enabled()
            ),
            None,
        )
        if review_button is not None:
            review_button.click()
            WebDriverWait(rewrite, 30).until(
                lambda browser: (
                    browser.find_element(By.ID, "species-deployment").get_property("value")
                    == deployment
                    and urlsplit(browser.current_url).path == "/review"
                )
            )
            print("  Verified Open review keeps the selected deployment filter.", flush=True)
    elif "deployments" in pages:
        print(
            "Skipping deployment-detail because the selected project has no deployment cards.",
            flush=True,
        )

    manifest = {
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "annotator": annotator,
        "project": project_name,
        "viewport": original.get_window_size(),
        "pages": manifest_pages,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def compose_pair(
    old_path: Path,
    new_path: Path,
    destination: Path,
    *,
    labels: tuple[str, str] = APP_LABELS,
) -> None:
    old_image = Image.open(old_path).convert("RGB")
    new_image = Image.open(new_path).convert("RGB")
    header_height = 42
    canvas = Image.new(
        "RGB",
        (
            old_image.width + new_image.width,
            max(old_image.height, new_image.height) + header_height,
        ),
        "#f3f4f6",
    )
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 16)
    except OSError:
        font = ImageFont.load_default()
    draw.text((16, 12), labels[0], fill="#111827", font=font)
    draw.text((old_image.width + 16, 12), labels[1], fill="#111827", font=font)
    canvas.paste(old_image, (0, header_height))
    canvas.paste(new_image, (old_image.width, header_height))
    canvas.save(destination, quality=88)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-db", type=Path, default=get_default_db_path())
    parser.add_argument("--annotator", default="alice")
    parser.add_argument("--project", help="Project name to select in both applications")
    parser.add_argument(
        "--nicegui-port", type=int, default=0, help="Port (default: choose a free port)"
    )
    parser.add_argument(
        "--typescript-port", type=int, default=0, help="Port (default: choose a free port)"
    )
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=900)
    parser.add_argument("--out-dir", type=Path, default=REPO_ROOT / "reports/ui-comparison")
    parser.add_argument(
        "--page",
        action="append",
        choices=[name for name, *_ in PAGE_PAIRS],
        help="Capture only this page and its interaction states. Repeat for multiple pages.",
    )
    args = parser.parse_args()

    source_db = args.source_db.expanduser().resolve()
    if not source_db.is_file():
        parser.error(f"Source database not found: {source_db} (pass --source-db PATH)")
    if args.nicegui_port < 0 or args.typescript_port < 0:
        parser.error("Ports must be non-negative")
    if args.nicegui_port and args.nicegui_port == args.typescript_port:
        parser.error("The applications must use different ports")
    if args.nicegui_port:
        ensure_free_port(args.nicegui_port)
    else:
        args.nicegui_port = available_port(set())
    if args.typescript_port:
        ensure_free_port(args.typescript_port)
    else:
        args.typescript_port = available_port({args.nicegui_port})

    subprocess.run(["pnpm", "--dir", "frontend", "run", "build"], cwd=REPO_ROOT, check=True)
    args.out_dir = args.out_dir.expanduser().resolve()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    print(
        f"Starting NiceGUI on 127.0.0.1:{args.nicegui_port} and TypeScript on "
        f"127.0.0.1:{args.typescript_port}",
        flush=True,
    )

    old_server = new_server = None
    with tempfile.TemporaryDirectory(prefix="review-ui-compare-") as temp_name:
        temp = Path(temp_name)
        old_data_home = temp / "nicegui-data"
        old_db = old_data_home / "VideoAnnotation" / DEFAULT_DB_FILENAME
        new_workspace = temp / "typescript-workspace"
        seed_old = temp / "restore-seed-nicegui"
        seed_new = temp / "restore-seed-typescript"
        seed_old.mkdir()
        seed_new.mkdir()
        new_workspace.mkdir()
        seed_old_db = seed_old / DEFAULT_DB_FILENAME
        seed_new_db = seed_new / DEFAULT_DB_FILENAME
        copy_database(source_db, seed_old_db)
        copy_database(source_db, seed_new_db)
        add_missing_directory_project([seed_old, seed_new], temp / "ui-compare-media-root")
        pages = set(args.page or (name for name, *_ in PAGE_PAIRS))
        legacy_package = temp / "legacy-project-bundle.zip"
        package_media_root = temp / "legacy-import-media"
        assignment_package = temp / "assignment-setup-package.zip"
        assignment_media_root = temp / "assignment-import-media"
        if "setup" in pages:
            make_legacy_package_fixture(seed_new, legacy_package, package_media_root)
            make_assignment_package_fixture(
                seed_new, seed_old_db, assignment_package, assignment_media_root
            )
        restore_backup_name = (
            f"review_backup_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.db"
        )
        restore_backup_path_old = old_db.parent / "backups" / restore_backup_name
        restore_backup_path_new = new_workspace / "backups" / restore_backup_name
        copy_database(seed_old_db, restore_backup_path_old)
        copy_database(seed_new_db, restore_backup_path_new)
        for data_dir in (old_db.parent, new_workspace):
            empty_provider = LocalDataProvider(data_dir=data_dir)
            empty_provider.engine.dispose()
        (new_workspace / ".distance-prototype").touch()

        old_env = os.environ.copy()
        old_env["XDG_DATA_HOME"] = str(old_data_home)
        old_env["NICEGUI_STORAGE_PATH"] = str(temp / "nicegui-storage")
        try:
            old_server = start_server(
                [
                    "uv",
                    "run",
                    "python",
                    "-m",
                    "review_app.app.entry_point",
                    "--no-browser",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(args.nicegui_port),
                ],
                old_env,
                args.out_dir / "nicegui.log",
            )
            new_server = start_server(
                [
                    "uv",
                    "run",
                    "python",
                    "-m",
                    "review_app.lan",
                    "--workspace",
                    str(new_workspace),
                    "--annotator",
                    args.annotator,
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(args.typescript_port),
                ],
                os.environ.copy(),
                args.out_dir / "typescript.log",
            )
            old_url = f"http://127.0.0.1:{args.nicegui_port}"
            new_url = f"http://127.0.0.1:{args.typescript_port}"
            wait_for_server(old_url, old_server, "NiceGUI")
            wait_for_server(new_url, new_server, "TypeScript rewrite")
            original = chrome_driver(args.width, args.height)
            rewrite = chrome_driver(args.width, args.height)
            try:
                capture_pages(
                    original,
                    rewrite,
                    old_url,
                    new_url,
                    args.out_dir,
                    args.annotator,
                    pages,
                    legacy_package,
                    package_media_root,
                    assignment_package,
                    assignment_media_root,
                    restore_backup_name,
                    args.project,
                )
            finally:
                original.quit()
                rewrite.quit()
        finally:
            stop_server(new_server)
            stop_server(old_server)

    print(f"Screenshots saved to {args.out_dir}")


if __name__ == "__main__":
    main()
