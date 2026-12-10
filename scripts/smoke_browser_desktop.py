"""Smoke-test a frozen browser desktop build against a disposable SQLite project."""

import argparse
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import Request, urlopen

from review_app.backend.provider.local_data_provider import LocalDataProvider


def seed_project(root: Path) -> tuple[Path, str, str]:
    camera = root / "footage" / "camera"
    camera.mkdir(parents=True)
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=25",
            "-t",
            "2",
            "-c:v",
            "mpeg4",
            str(camera / "clip.mp4"),
        ],
        check=True,
        timeout=30,
    )
    provider = LocalDataProvider(data_dir=root / "source")
    try:
        project = provider.create_project("Packaged smoke", str(camera.parent))
        provider.add_annotator("Smoke Reviewer")
        provider.sync_videos(video_dir=camera.parent, active_project_id=project.id)
        (video_id,) = provider.get_video_queue({}, active_project_id=project.id)
        return provider.db_path, project.id, video_id
    finally:
        provider.engine.dispose()


def wait_for_url(log: Path, process: subprocess.Popen) -> str:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        output = log.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"Browser is running at (http://127\.0\.0\.1:[0-9]+)", output)
        if match:
            return match.group(1)
        if process.poll() is not None:
            raise RuntimeError(f"Launcher exited with {process.returncode}\n{output}")
        time.sleep(0.1)
    raise RuntimeError(f"Launcher did not start\n{output}")


def check_browser_seek(url: str, media_url: str) -> None:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    options = Options()
    options.add_argument("--headless=new")
    with webdriver.Chrome(options=options) as browser:
        browser.set_script_timeout(20)
        browser.get(url)
        result = browser.execute_async_script(
            """
            const [source, done] = arguments;
            const video = document.createElement('video');
            video.muted = true;
            video.autoplay = false;
            video.preload = 'auto';
            video.addEventListener('loadedmetadata', () => { video.currentTime = 1.25; });
            video.addEventListener('seeked', () => done(video.currentTime));
            video.addEventListener('error', () => done(video.error.message));
            document.body.append(video);
            video.src = source;
            """,
            media_url,
        )
        assert isinstance(result, (float, int)) and abs(result - 1.25) < 0.125, result


def smoke(executable: Path, root: Path) -> None:
    source, project_id, video_id = seed_project(root)
    workspace = root / "packaged"
    log = root / "launcher.log"
    command = [
        str(executable),
        "--workspace",
        str(workspace),
        "--source",
        str(source),
        "--annotator",
        "Smoke Reviewer",
        "--port",
        "0",
        "--no-browser",
    ]
    with (
        log.open("wb") as output,
        subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT) as process,
    ):
        try:
            url = wait_for_url(log, process)
            with urlopen(f"{url}/", timeout=10) as response:
                html = response.read().decode()
                asset = re.search(r'<script[^>]+src="(/assets/[^"]+\.js)"', html)
                assert asset, "Bundled page does not load a compiled module"
            with urlopen(f"{url}{asset.group(1)}", timeout=10) as response:
                assert response.read(), "Bundled TypeScript module is empty"
            with urlopen(f"{url}/api/catalog", timeout=10) as response:
                catalog = json.load(response)
                assert catalog["annotator"] == "Smoke Reviewer"
                assert any(project["id"] == project_id for project in catalog["projects"])
            video_url = f"{url}/api/species-review/videos/{video_id}"
            query = f"?project_id={project_id}"
            for after_conversion in (False, True):
                if after_conversion:
                    convert = Request(
                        f"{video_url}/convert{query}",
                        data=b"{}",
                        headers={"Content-Type": "application/json"},
                    )
                    with urlopen(convert, timeout=60) as response:
                        assert json.load(response)["ok"]
                media = Request(f"{video_url}/media{query}", headers={"Range": "bytes=128-255"})
                with urlopen(media, timeout=10) as response:
                    assert response.status == 206 and len(response.read()) == 128
                    assert response.headers["Content-Range"].startswith("bytes 128-255/")
            assert len(list((workspace / "transcoded_cache").glob("*.mp4"))) == 1
            check_browser_seek(url, f"{video_url}/media{query}")
        finally:
            process.terminate()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="review-desktop-smoke-") as directory:
        smoke(args.executable.resolve(strict=True), Path(directory))
    print(
        "Bundled site, copied project, range requests, footage conversion and Chromium seeking passed."
    )


if __name__ == "__main__":
    main()
