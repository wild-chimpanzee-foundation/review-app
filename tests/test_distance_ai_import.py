"""AI package imports preserve source-frame proposals and independent human reviews."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from nicegui import app, ui
from nicegui.elements.upload_files import SmallFileUpload
from nicegui.testing import User
from review_app.app.pages.data_assignments.imports._distance_ai_tab import setup_distance_ai_tab
from review_app.app.pages.distance_review.page import DistanceReviewPage
from review_app.app.translations import t
from review_app.backend.db.models import (
    Base,
    DistanceImport,
    DistanceIndividual,
    DistanceSample,
    ReferenceFrame,
    Video,
)
from review_app.backend.distance_ai_package import (
    COLUMNS,
    mask_bounding_box,
    read_distance_ai_package,
)
from sqlalchemy import event

pytest_plugins = ["nicegui.testing.user_plugin"]


@pytest.fixture
def ai_package(distance_data):
    dp = distance_data["dp"]
    project = distance_data["project"]
    root = Path(distance_data["directory"].path)
    # Keep unrelated human evidence on the other video; the imported video starts fresh.
    dp.delete_distance_individual(distance_data["individual"]["id"])
    from review_app.backend.db.models import DistanceReviewTask

    with dp.Session.begin() as session:
        session.query(DistanceReviewTask).filter_by(video_id=distance_data["videos"][0]).delete()
    distance_data["individual"] = dp.create_distance_individual(
        distance_data["videos"][1],
        distance_data["species_id"],
        500,
        anchor=distance_data["anchor"],
        labeled_by="alice",
    )
    with dp.Session.begin() as session:
        animal = session.get(Video, distance_data["videos"][0])
        animal_path = str(Path(animal.video_path).relative_to(root))
        session.add(
            Video(
                video_id="ai-reference-video",
                project_id=project.id,
                folder_camera_label="cam_x",
                deployment_id=animal.deployment_id,
                video_path=str(root / "cam_x" / "patrol.mp4"),
                duration_sec=10,
            )
        )
    dp.set_video_tags("ai-reference-video", ["reference_video"])
    return {
        "manifest.json": {
            "format": "distance-ai",
            "version": 1,
            "source_id": "test-pipeline",
            "run_id": "run-1",
            "model": {"name": "test-model", "version": None},
            "timing_basis": "video_playback_seconds",
        },
        "reference_frames.csv": [
            {
                "reference_id": "ref-1",
                "video_path": "cam_x/patrol.mp4",
                "time_s": "2.125125000",
                "known_distance_m": "3.5",
                "mask_path": "masks/ref.json",
            }
        ],
        "individuals.csv": [
            {"individual_id": "track-1", "video_path": animal_path, "species": "deer"}
        ],
        "predictions.csv": [
            {
                "prediction_id": "prediction-1",
                "individual_id": "track-1",
                "time_s": "1.250000001",
                "predicted_distance_m": "2.696",
                "suggested_reference_id": "ref-1",
                "mask_path": "masks/animal.json",
            },
            {
                "prediction_id": "prediction-2",
                "individual_id": "track-1",
                "time_s": "2.250000001",
                "predicted_distance_m": "3.1",
                "suggested_reference_id": "ref-1",
                "mask_path": "masks/animal.json",
            },
        ],
        "masks/ref.json": {"size": [2, 3], "counts": [0, 2, 4]},
        "masks/animal.json": {"size": [2, 3], "counts": "024"},
    }


def package_zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in files.items():
            if name.endswith(".csv"):
                out = io.StringIO(newline="")
                writer = csv.DictWriter(out, fieldnames=COLUMNS[name])
                writer.writeheader()
                writer.writerows(value)
                data = out.getvalue()
            elif isinstance(value, (dict, list)):
                data = json.dumps(value)
            else:
                data = value
            archive.writestr(name, data)
    return buffer.getvalue()


def snapshot(dp, tables=None):
    with dp.engine.connect() as conn:
        return {
            table: sorted(conn.exec_driver_sql(f'SELECT * FROM "{table}"').all())
            for table in tables or Base.metadata.tables
        }


def imported_state(distance_data):
    return distance_data["dp"].get_distance_review_state(distance_data["videos"][0], "alice")


def imported_sample(distance_data, offset_ms=1250):
    return next(
        row for row in imported_state(distance_data)["samples"] if row["offset_ms"] == offset_ms
    )


def test_preview_and_import_create_pending_samples_with_provenance(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    before = snapshot(dp)
    data = package_zip(ai_package)
    preview = dp.preview_distance_ai_package(project_id, data)
    assert snapshot(dp) == before
    assert preview["errors"] == [] and preview["matched_videos"] == 2
    assert preview["new_reference_frames"] == 1
    assert preview["preview"][0]["time_s"] == 1.250000001
    result = dp.import_distance_ai_package(project_id, data)
    saved = dp.get_distance_import(project_id, result["import_id"])
    assert saved["manifest"] == ai_package["manifest.json"]
    prediction = saved["predictions"][0]
    assert prediction["predicted_distance_m"] == 2.696
    assert prediction["mask"] == ai_package["masks/animal.json"]
    assert dp.list_distance_imports(project_id)[0]["id"] == result["import_id"]
    state = imported_state(distance_data)
    assert state["offsets"] == [250, 1250, 2250, 3250, 4250, 5250, 6250, 7250, 8250, 9250]
    assert preview["scheduled_samples"] == 10
    assert preview["inferred_absences"] == 8
    assert state["review"]["alignment_mode"] == "imported"
    assert 1.250000001 in state["review"]["imported_sample_times_s"]
    assert state["review"]["started_at"] is None
    assert state["review"]["completed_at"] is None
    assert state["review"]["recorded_start"] is None
    sample = imported_sample(distance_data)
    assert sample["status"] == "pending"
    assert sample["ai_original"]["time_s"] == 1.250000001
    assert sample["ai_original"]["predicted_distance_m"] == 2.696
    assert all(
        sample[key] is None
        for key in (
            "distance_m",
            "reference_frame_id",
            "skip_reason",
            "labeled_at",
            "labeled_by",
        )
    )
    assert sample["behavior_ids"] == []
    assert sample["suggestion"]["distance_m"] == 3.5
    identity = dp.list_distance_individuals(distance_data["videos"][0])[0]
    assert identity["review_status"] == "not_started"
    assert identity["first_seen_playback_ms"] == pytest.approx(1250.000001)
    assert identity["ai_original"]["individual_id"] == "track-1"
    assert identity["age"] is None and identity["sex"] is None
    with dp.Session() as session:
        frame = session.get(ReferenceFrame, saved["references"][0]["reference_frame_id"])
        assert frame.offset_ms == 2125 and frame.playback_offset_ms == 2125.125
        assert frame.mask == ai_package["masks/ref.json"]
        assert frame.import_id == result["import_id"]
    for table in ("individual_observations", "video_labels", "video_tags", "model_annotations"):
        assert snapshot(dp, [table])[table] == before[table]


def test_mixed_species_import_keeps_schedules_and_replacements_task_scoped(
    distance_data, ai_package
):
    from copy import deepcopy

    from review_app.backend.db.models import IndividualObservation, Species
    from review_app.backend.distance_timing import infer_imported_schedule

    dp, project = distance_data["dp"], distance_data["project"]
    video_id = distance_data["videos"][0]
    with dp.Session.begin() as session:
        fox_id = session.query(Species).filter_by(scientific_name="fox").one().id
        session.add(IndividualObservation(video_id=video_id, id=1001, species_id=fox_id, count=1))
    files = deepcopy(ai_package)
    files["individuals.csv"].append(
        {**files["individuals.csv"][0], "individual_id": "fox-1", "species": "fox"}
    )
    for index, time in enumerate((1.5, 3.5)):
        files["predictions.csv"].append(
            {
                **files["predictions.csv"][0],
                "individual_id": "fox-1",
                "prediction_id": f"fox-p{index}",
                "time_s": str(time),
            }
        )
    expected = {
        distance_data["species_id"]: infer_imported_schedule([[1.250000001, 2.250000001]], 10)[0],
        fox_id: infer_imported_schedule([[1.5, 3.5]], 10)[0],
    }
    package = package_zip(files)
    preview = dp.preview_distance_ai_package(project.id, package)
    assert preview["errors"] == []
    assert preview["scheduled_samples"] == sum(map(len, expected.values()))
    assert preview["inferred_absences"] == preview["scheduled_samples"] - 4
    assert {row["species"]: row["cadence_s"] for row in preview["sampling"]} == {
        "deer": 1,
        "fox": 2,
    }
    dp.import_distance_ai_package(project.id, package)
    tasks = {
        row["species_id"]: row["task_id"]
        for row in dp.get_distance_video_queue(project.id)
        if row["video_id"] == video_id
    }
    for species_id, schedule in expected.items():
        state = dp.get_distance_review_state(tasks[species_id], "alice")
        assert state["review"]["imported_sample_times_s"] == schedule
        assert len(state["samples"]) == len(schedule)
        assert [sample["ai_original"]["time_s"] for sample in state["samples"]] == schedule
    fox_before = dp.get_distance_review_state(tasks[fox_id], "alice")
    # Replacing only the deer draft must leave the fox draft and its schedule intact.
    replacement = package_zip(ai_package)
    assert dp.preview_distance_ai_package(project.id, replacement)["replace_video_ids"] == [
        video_id
    ]
    dp.import_distance_ai_package(project.id, replacement, replace_video_ids=[video_id])
    assert dp.get_distance_review_state(tasks[fox_id], "alice") == fox_before
    assert (
        dp.get_distance_review_state(tasks[distance_data["species_id"]], "alice")["review"][
            "imported_sample_times_s"
        ]
        == expected[distance_data["species_id"]]
    )


def test_ai_import_cannot_overwrite_absence_without_alignment(distance_data, ai_package):
    dp = distance_data["dp"]
    dp.record_distance_task_absence(distance_data["videos"][0], "alice")
    before = imported_state(distance_data)
    package = package_zip(ai_package)
    assert dp.preview_distance_ai_package(distance_data["project"].id, package)["errors"]
    with pytest.raises(ValueError, match="cannot overwrite"):
        dp.import_distance_ai_package(distance_data["project"].id, package)
    assert imported_state(distance_data) == before


def test_absence_requires_explicit_ai_rejection_and_retains_provenance(distance_data, ai_package):
    dp, project = distance_data["dp"], distance_data["project"]
    files = ai_package
    dp.import_distance_ai_package(project.id, package_zip(files))
    video_id = distance_data["videos"][0]
    state = dp.get_distance_review_state(video_id, "alice")
    task_id = state["task"]["id"]
    with pytest.raises(ValueError, match="Explicitly reject"):
        dp.record_distance_task_absence(task_id, "alice")
    assert dp.get_distance_review_state(task_id, "alice") == state
    dp.record_distance_task_absence(task_id, "alice", reject_ai=True)
    after = dp.get_distance_review_state(task_id, "alice")
    assert after["samples"] == []
    assert dp.list_distance_individuals(task_id) == []
    assert after["task"]["completion_outcome"] == "absent"
    assert after["task"]["rejected_ai"][0]["original"]
    assert after["task"]["rejected_ai"][0]["author"] == "alice"
    assert dp.list_distance_imports(project.id)


def test_pending_samples_do_not_count_as_review_or_graph_answers(distance_data, ai_package):
    from review_app.app.pages.distance_review.tracks import track_options

    dp, video_id = distance_data["dp"], distance_data["videos"][0]
    dp.import_distance_ai_package(distance_data["project"].id, package_zip(ai_package))
    state = imported_state(distance_data)
    identity = dp.list_distance_individuals(video_id)[0]
    with pytest.raises(ValueError, match="every scheduled sample"):
        dp.finish_distance_individual(identity["id"], "alice")
    with pytest.raises(ValueError, match="every scheduled sample"):
        dp.finish_distance_video(video_id, "alice")
    page = DistanceReviewPage.__new__(DistanceReviewPage)
    page.samples, page.individual_id = state["samples"], identity["id"]
    page.offsets = state["offsets"]
    assert page.reviewed_offsets() == set()
    assert page.sample_status_label(1250) == t("distance_unreviewed")
    options = track_options([identity], state["samples"], state["offsets"], 10, identity["id"])
    assert options["series"][0]["data"] == [[offset / 1000, None] for offset in state["offsets"]]
    assert options["series"][1]["data"] == []
    assert len(options["series"][2]["data"]) == len(state["offsets"])
    assert dp.list_distance_individuals(video_id)[0]["review_status"] == "not_started"


def test_confirmation_preserves_original_ai_values(distance_data, ai_package):
    dp, video_id = distance_data["dp"], distance_data["videos"][0]
    dp.import_distance_ai_package(distance_data["project"].id, package_zip(ai_package))
    sample = imported_sample(distance_data)
    identity = dp.list_distance_individuals(video_id)[0]
    dp.save_distance_sample(
        identity["id"],
        1250,
        reference_frame_id=sample["suggestion"]["reference_frame_id"],
        labeled_by="alice",
    )
    confirmed = imported_sample(distance_data)
    assert confirmed["id"] == sample["id"]
    assert confirmed["status"] == "annotated" and confirmed["distance_m"] == 3.5
    assert confirmed["labeled_by"] == "alice" and confirmed["labeled_at"] is not None
    assert confirmed["ai_original"] == sample["ai_original"]
    assert confirmed["ai_original"]["predicted_distance_m"] == 2.696
    assert imported_state(distance_data)["review"]["started_at"] is not None
    assert dp.list_distance_individuals(video_id)[0]["ai_original"] == identity["ai_original"]


def test_exact_times_survive_import_and_seeking(distance_data, ai_package):
    ai_package["predictions.csv"].append(
        dict(
            ai_package["predictions.csv"][0],
            prediction_id="later",
            time_s="4.123456789",
        )
    )
    dp = distance_data["dp"]
    dp.import_distance_ai_package(distance_data["project"].id, package_zip(ai_package))
    state = imported_state(distance_data)
    assert {1250, 2250, 4123}.issubset(state["offsets"])
    assert state["offsets"][-1] == 9250
    page = DistanceReviewPage.__new__(DistanceReviewPage)
    page.queue, page.index = [{"video_id": distance_data["videos"][0], "duration_sec": 10}], 0
    page.review, page.animal_frame_rate = state["review"], 24
    for offset, precise in [(1250, 1250.000001), (4123, 4123.456789)]:
        assert page.sample_frame_offset(offset) == pytest.approx(precise, abs=1e-7)
        assert page.sample_seek_offset(offset) == pytest.approx(precise, abs=1e-7)


def test_repeat_import_is_true_noop_even_after_edits_and_deletions(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    first = dp.import_distance_ai_package(project_id, package_zip(ai_package))
    identity = dp.list_distance_individuals(distance_data["videos"][0])[0]
    dp.set_distance_individual_attributes(
        identity["id"],
        age="Adult",
        sex="Female",
        tag_ids=[],
        labeled_by="alice",
    )
    saved = dp.get_distance_import(project_id, first["import_id"])
    dp.delete_reference_frame(saved["references"][0]["reference_frame_id"])
    dp.delete_distance_individual(identity["id"])
    before = snapshot(dp)
    ai_package["README.md"] = "Documentation and ZIP compression do not affect identity."
    retry = dp.import_distance_ai_package(project_id, package_zip(ai_package))
    assert retry["already_imported"] and retry["import_id"] == first["import_id"]
    assert snapshot(dp) == before


def test_only_untouched_drafts_can_be_replaced_and_old_import_stays_noop(
    distance_data, ai_package
):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    video_id = distance_data["videos"][0]
    original = package_zip(ai_package)
    first = dp.import_distance_ai_package(project_id, original)
    old_id = dp.list_distance_individuals(video_id)[0]["id"]
    ai_package["predictions.csv"][0].update(time_s="3.75", predicted_distance_m="9.1")
    changed = package_zip(ai_package)
    preview = dp.preview_distance_ai_package(project_id, changed)
    assert preview["errors"] == [] and preview["replace_video_ids"] == [video_id]
    before = snapshot(dp)
    for ids in (None, ["another-video"]):
        with pytest.raises(ValueError, match="confirm replacement"):
            dp.import_distance_ai_package(project_id, changed, replace_video_ids=ids)
        assert snapshot(dp) == before
    second = dp.import_distance_ai_package(project_id, changed, replace_video_ids=[video_id])
    assert second["reused_reference_frames"] == 1
    assert dp.list_distance_individuals(video_id)[0]["id"] != old_id
    assert 3750 in imported_state(distance_data)["offsets"]
    assert 1250 not in imported_state(distance_data)["offsets"]
    assert imported_state(distance_data)["samples"][0]["status"] == "pending"
    assert (
        dp.get_distance_import(project_id, first["import_id"])["predictions"][0][
            "predicted_distance_m"
        ]
        == 2.696
    )
    before = snapshot(dp)
    assert dp.import_distance_ai_package(project_id, original)["already_imported"]
    assert snapshot(dp) == before


@pytest.mark.parametrize("edit", ["attributes", "anchor", "sample", "completed", "manual"])
def test_human_work_cannot_be_overwritten_even_with_confirmation(distance_data, ai_package, edit):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    video_id = distance_data["videos"][0]
    if edit == "manual":
        dp.verify_distance_recording_time(video_id, datetime(2024, 1, 1), "alice")
    else:
        dp.import_distance_ai_package(project_id, package_zip(ai_package))
        identity = dp.list_distance_individuals(video_id)[0]
        if edit in ("attributes", "completed"):
            dp.set_distance_individual_attributes(
                identity["id"],
                age="Adult",
                sex="Unknown",
                tag_ids=[],
                labeled_by="alice",
            )
        if edit == "anchor":
            dp.set_distance_individual_anchor(
                identity["id"],
                1250,
                anchor=distance_data["anchor"],
                labeled_by="alice",
            )
        if edit in ("sample", "completed"):
            frame_id = imported_sample(distance_data)["suggestion"]["reference_frame_id"]
            dp.save_distance_sample(
                identity["id"], 1250, reference_frame_id=frame_id, labeled_by="alice"
            )
        if edit == "completed":
            for offset in imported_state(distance_data)["offsets"]:
                if offset != 1250:
                    dp.save_distance_sample(
                        identity["id"], offset, skip_reason="individual absent", labeled_by="alice"
                    )
            dp.finish_distance_video(video_id, "alice")
    ai_package["manifest.json"]["run_id"] = "changed"
    before = snapshot(dp)
    assert dp.preview_distance_ai_package(project_id, package_zip(ai_package))["errors"]
    with pytest.raises(ValueError, match="cannot overwrite"):
        dp.import_distance_ai_package(
            project_id, package_zip(ai_package), replace_video_ids=[video_id]
        )
    assert snapshot(dp) == before


def test_import_rechecks_human_edits_after_preview(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    dp.import_distance_ai_package(project_id, package_zip(ai_package))
    ai_package["manifest.json"]["run_id"] = "new"
    data = package_zip(ai_package)
    assert dp.preview_distance_ai_package(project_id, data)["replace_video_ids"]
    identity = dp.list_distance_individuals(distance_data["videos"][0])[0]
    dp.set_distance_individual_attributes(
        identity["id"],
        age="Adult",
        sex="Unknown",
        tag_ids=[],
        labeled_by="bob",
    )
    before = snapshot(dp)
    with pytest.raises(ValueError, match="cannot overwrite"):
        dp.import_distance_ai_package(project_id, data, replace_video_ids=distance_data["videos"])
    assert snapshot(dp) == before


def test_failure_after_draft_replacement_rolls_back_atomically(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    dp.import_distance_ai_package(project_id, package_zip(ai_package))
    ai_package["manifest.json"]["run_id"] = "new"
    before = snapshot(dp)

    def fail(*args):
        raise RuntimeError("interrupted pending insert")

    event.listen(DistanceSample, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError, match="interrupted"):
            dp.import_distance_ai_package(
                project_id,
                package_zip(ai_package),
                replace_video_ids=distance_data["videos"],
            )
    finally:
        event.remove(DistanceSample, "before_insert", fail)
    assert snapshot(dp) == before


@pytest.mark.parametrize("reviewed", [False, True])
def test_delete_distance_ai_annotations_are_project_scoped(distance_data, ai_package, reviewed):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    video_id = distance_data["videos"][0]
    data = package_zip(ai_package)
    dp.import_distance_ai_package(project_id, data)
    other = dp.create_project("Other", "/other")
    dp.delete_distance_ai_annotations(other.id)
    assert len(dp.list_distance_imports(project_id)) == 1

    if reviewed:
        identity = dp.list_distance_individuals(video_id)[0]
        dp.save_distance_sample(
            identity["id"],
            1250,
            reference_frame_id=imported_sample(distance_data)["suggestion"]["reference_frame_id"],
            labeled_by="alice",
        )

    dp.delete_distance_ai_annotations(project_id)

    assert dp.list_distance_imports(project_id) == []
    state = imported_state(distance_data)
    if reviewed:
        assert state["review"]["import_id"] is None
        sample = imported_sample(distance_data)
        assert sample["status"] == "annotated" and sample["distance_m"] == 3.5
        assert sample["ai_original"] is None and sample["suggestion"] is None
        assert dp.list_distance_individuals(video_id)[0]["ai_original"] is None
    else:
        assert dp.list_distance_individuals(video_id) == []
        assert state["samples"] == []
        assert state["review"] is None
        assert not dp.preview_distance_ai_package(project_id, data)["errors"]


def test_project_scoping_and_delete_cascades(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    result = dp.import_distance_ai_package(project_id, package_zip(ai_package))
    other = dp.create_project("Other", "/other")
    assert dp.list_distance_imports(other.id) == []
    with pytest.raises(ValueError, match="not found"):
        dp.get_distance_import(other.id, result["import_id"])
    assert dp.preview_distance_ai_package(other.id, package_zip(ai_package))["errors"]
    dp.delete_project(project_id)
    with dp.Session() as session:
        assert session.query(DistanceImport).count() == 0
        assert session.query(DistanceSample).count() == 0


def test_missing_species_requires_mapping_before_import(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    ai_package["individuals.csv"][0]["species"] = "Unknown scientific species"
    before = snapshot(dp)
    assert (
        "Add/map species"
        in dp.preview_distance_ai_package(project_id, package_zip(ai_package))["errors"][0]
    )
    with pytest.raises(ValueError, match="Add/map species"):
        dp.import_distance_ai_package(project_id, package_zip(ai_package))
    assert snapshot(dp) == before


@pytest.mark.parametrize("mask", [None, {"size": [2, 3], "counts": [6]}])
def test_missing_usable_mask_keeps_pending_individual_without_invented_box(
    distance_data, ai_package, mask
):
    if mask is None:
        for row in ai_package["predictions.csv"]:
            row["mask_path"] = ""
    else:
        ai_package["masks/animal.json"] = mask
    dp = distance_data["dp"]
    dp.import_distance_ai_package(distance_data["project"].id, package_zip(ai_package))
    identity = dp.list_distance_individuals(distance_data["videos"][0])[0]
    assert all(identity[f"anchor_{key}"] is None for key in ("x", "y", "width", "height"))
    assert imported_state(distance_data)["samples"][0]["status"] == "pending"


@pytest.mark.parametrize("suggested,expected", [("", 7), ("ref-1", 3.5)])
def test_suggestion_uses_reference_or_nearest_distance(
    distance_data, ai_package, suggested, expected
):
    ai_package["reference_frames.csv"].append(
        dict(
            ai_package["reference_frames.csv"][0],
            reference_id="ref-2",
            time_s="4.5",
            known_distance_m="7",
        )
    )
    ai_package["predictions.csv"][0].update(
        predicted_distance_m="6.9", suggested_reference_id=suggested
    )
    distance_data["dp"].import_distance_ai_package(
        distance_data["project"].id, package_zip(ai_package)
    )
    sample = imported_sample(distance_data)
    assert sample["suggestion"]["distance_m"] == expected
    assert sample["ai_original"]["predicted_distance_m"] == 6.9
    assert sample["distance_m"] is None


async def wait_for_enabled_import(user):
    for _ in range(100):
        if all(
            button.enabled
            for button in user.find(t("distance_ai_import"), kind=ui.button).elements
        ):
            return
        await asyncio.sleep(0.02)
    pytest.fail("Distance import remained disabled")


async def test_upload_preview_import_and_saved_package_ui(user: User, distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id

    @ui.page("/test-ai-import")
    async def page():
        app.storage.user["active_project_id"] = project_id
        await setup_distance_ai_tab(dp, ui.dialog())

    await user.open("/test-ai-import")
    upload = next(e for e in user.client.elements.values() if isinstance(e, ui.upload))
    with user:
        await upload.handle_uploads(
            [SmallFileUpload("proposals.zip", "application/zip", package_zip(ai_package))]
        )
    await user.should_see(t("distance_ai_import"))
    assert dp.list_distance_imports(project_id) == []
    user.find(t("distance_ai_import"), kind=ui.button).click()
    await user.should_see(t("distance_ai_imported"), retries=20)
    assert len(dp.list_distance_imports(project_id)) == 1
    user.find(t("distance_ai_view_run"), kind=ui.button).click()
    await user.should_see(t("distance_ai_saved_preview"), retries=20)
    with user:
        await upload.handle_uploads([SmallFileUpload("broken.zip", "application/zip", b"broken")])
    await user.should_see("Invalid or unsupported AI Distance ZIP")
    await user.should_not_see(t("distance_ai_import"))
    assert len(dp.list_distance_imports(project_id)) == 1


async def test_ui_requires_draft_replacement_confirmation(user: User, distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    dp.import_distance_ai_package(project_id, package_zip(ai_package))
    ai_package["manifest.json"]["run_id"] = "new"

    @ui.page("/test-ai-replace")
    async def page():
        app.storage.user["active_project_id"] = project_id
        await setup_distance_ai_tab(dp, ui.dialog())

    await user.open("/test-ai-replace")
    upload = next(e for e in user.client.elements.values() if isinstance(e, ui.upload))
    with user:
        await upload.handle_uploads(
            [SmallFileUpload("proposals.zip", "application/zip", package_zip(ai_package))]
        )
    await user.should_see(t("distance_ai_replace_warning"))
    assert all(not e.enabled for e in user.find(t("distance_ai_import"), kind=ui.button).elements)
    user.find(t("distance_ai_replace_confirm"), kind=ui.checkbox).click()
    await wait_for_enabled_import(user)
    user.find(t("distance_ai_import"), kind=ui.button).click()
    await user.should_see(t("distance_ai_imported"), retries=20)
    assert len(dp.list_distance_imports(project_id)) == 2


def test_ai_import_matches_distance_when_multiple_frames_share_timestamp(
    distance_data, ai_package
):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    reference = dp.register_reference_video(
        project_id, "cam_x", str(Path(distance_data["directory"].path) / "cam_x/patrol.mp4")
    )
    unrelated = dp.add_reference_frame(reference["id"], 2125, 10, playback_offset_ms=2125.125)
    matching = dp.add_reference_frame(reference["id"], 2125, 3.5, playback_offset_ms=2125.125)
    ai_package["reference_frames.csv"].append(
        {**ai_package["reference_frames.csv"][0], "reference_id": "ref-2", "known_distance_m": "7"}
    )
    data = package_zip(ai_package)
    preview = dp.preview_distance_ai_package(project_id, data)
    assert preview["errors"] == []
    assert preview["reused_reference_frames"] == 1
    assert preview["new_reference_frames"] == 1
    result = dp.import_distance_ai_package(project_id, data)
    frames = dp.list_reference_frames(reference["id"])
    assert {frame["distance_m"] for frame in frames} == {3.5, 7, 10}
    assert {frame["offset_ms"] for frame in frames} == {2125}
    assert next(frame for frame in frames if frame["id"] == unrelated["id"]) == unrelated
    saved = dp.get_distance_import(project_id, result["import_id"])["references"]
    assert (
        next(row for row in saved if row["reference_id"] == "ref-1")["reference_frame_id"]
        == matching["id"]
    )


def test_ai_import_rejects_duplicate_video_distance_timestamp_before_writing(
    distance_data, ai_package
):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    ai_package["reference_frames.csv"].append(
        {**ai_package["reference_frames.csv"][0], "reference_id": "ref-2", "time_s": "2.125375"}
    )
    data = package_zip(ai_package)
    before = snapshot(dp)
    assert any(
        "same video/distance/timestamp" in error
        for error in dp.preview_distance_ai_package(project_id, data)["errors"]
    )
    with pytest.raises(ValueError, match="same video/distance/timestamp"):
        dp.import_distance_ai_package(project_id, data)
    assert snapshot(dp) == before


def test_ai_import_keeps_same_distance_at_distinct_timestamps(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    reference = dp.register_reference_video(
        project_id, "cam_x", str(Path(distance_data["directory"].path) / "cam_x/patrol.mp4")
    )
    original = dp.add_reference_frame(reference["id"], 2125, 3.5, playback_offset_ms=2125.125)
    ai_package["reference_frames.csv"].append(
        {**ai_package["reference_frames.csv"][0], "reference_id": "ref-2", "time_s": "4.5"}
    )
    ai_package["predictions.csv"][1]["suggested_reference_id"] = "ref-2"
    data = package_zip(ai_package)
    preview = dp.preview_distance_ai_package(project_id, data)
    assert preview["reference_conflicts"] == []
    dp.import_distance_ai_package(project_id, data)
    first, second = dp.list_reference_frames(reference["id"])
    assert first["id"] == original["id"]
    assert second["offset_ms"] == 4500 and second["distance_m"] == first["distance_m"]
    with dp.Session() as session:
        samples = session.query(DistanceSample).all()
        assert {
            row.ai_original["reference_frame_id"]
            for row in samples
            if row.ai_original and row.ai_original.get("reference_frame_id")
        } == {first["id"], second["id"]}


@pytest.mark.parametrize(
    "original_blank", [None, True, False], ids=["unreviewed", "blank", "nonblank"]
)
def test_missing_species_are_accepted_and_idempotent(distance_data, ai_package, original_blank):
    from review_app.backend.db.models import (
        DistanceReviewTask,
        IndividualObservation,
        ModelAnnotation,
        VideoLabel,
    )

    dp, project_id = distance_data["dp"], distance_data["project"].id
    video_id = distance_data["videos"][0]
    with dp.Session.begin() as session:
        session.query(IndividualObservation).filter_by(video_id=video_id).delete()
        session.query(DistanceReviewTask).filter_by(video_id=video_id).delete()
    if original_blank is not None:
        dp.update_manual_review(
            video_id, [], is_blank=original_blank, labeled_by="alice", active_project_id=project_id
        )
        dp.set_review_later(video_id)
    data = package_zip(ai_package)
    before = snapshot(dp)
    preview = dp.preview_distance_ai_package(project_id, data)
    assert len(preview["missing_species_labels"]) == 1
    assert snapshot(dp) == before
    assert dp.add_distance_ai_species_annotations(project_id, data) == 1
    accepted = snapshot(dp)
    assert dp.add_distance_ai_species_annotations(project_id, data) == 0
    assert snapshot(dp) == accepted
    with dp.Session() as session:
        observation = session.query(IndividualObservation).filter_by(video_id=video_id).one()
        assert observation.species_id == distance_data["species_id"]
        assert observation.count is None
        assert observation.labeled_by == "Distance AI: test-model"
        assert observation.labeled_at is not None
        label = session.get(VideoLabel, video_id)
        assert label.is_blank is False
        assert label.review_later is (original_blank is not None)
        if original_blank is False:
            assert label.labeled_by == "alice"
        else:
            assert label.labeled_by == observation.labeled_by
            assert label.labeled_at == observation.labeled_at
        assert session.query(ModelAnnotation).filter_by(video_id=video_id).count() == 0
    assert dp.preview_distance_ai_package(project_id, data)["errors"] == []
    dp.import_distance_ai_package(project_id, data)


def test_accepting_package_species_preserves_existing_annotations(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    before = snapshot(dp)
    assert dp.add_distance_ai_species_annotations(project_id, package_zip(ai_package)) == 0
    assert snapshot(dp) == before


def test_import_can_prepare_disabled_species_atomically(distance_data, ai_package):
    from review_app.backend.db.models import DistanceReviewTask, IndividualObservation

    dp, project_id = distance_data["dp"], distance_data["project"].id
    video_id = distance_data["videos"][0]
    with dp.Session.begin() as session:
        session.query(IndividualObservation).filter_by(video_id=video_id).delete()
        session.query(DistanceReviewTask).filter_by(video_id=video_id).delete()
    dp.set_distance_review_requirements(project_id, "deer", require_age=True, require_sex=False)
    dp.set_distance_review_species(project_id, ["fox"])
    data = package_zip(ai_package)
    before = snapshot(dp)
    preview = dp.preview_distance_ai_package(project_id, data)
    assert preview["disabled_species"] == ["deer"]
    assert len(preview["missing_species_labels"]) == 1
    with pytest.raises(ValueError, match="Enable 'deer'"):
        dp.import_distance_ai_package(project_id, data)

    invalid = {
        **ai_package,
        "predictions.csv": [
            {**ai_package["predictions.csv"][0], "time_s": 999},
            *ai_package["predictions.csv"][1:],
        ],
    }
    with pytest.raises(ValueError, match="outside the video duration"):
        dp.import_distance_ai_package(project_id, package_zip(invalid), prepare_species=True)
    assert snapshot(dp) == before
    assert set(dp.get_distance_review_species(project_id)) == {"fox"}

    result = dp.import_distance_ai_package(project_id, data, prepare_species=True)
    assert result["individuals"] == 1
    assert dp.get_distance_review_species(project_id)["deer"] == {
        "require_age": True,
        "require_sex": False,
    }
    assert "fox" in dp.get_distance_review_species(project_id)
    assert dp.import_distance_ai_package(project_id, data, prepare_species=True)[
        "already_imported"
    ]


def test_reference_overwrite_requires_consent_and_clears_affected_measurements(
    distance_data, ai_package
):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    reference = dp.register_reference_video(
        project_id, "cam_x", str(Path(distance_data["directory"].path) / "cam_x/patrol.mp4")
    )
    frame = dp.add_reference_frame(reference["id"], 2125, 3.5, playback_offset_ms=2125.375)
    individual = distance_data["individual"]
    dp.verify_distance_recording_time(distance_data["videos"][1], datetime(2024, 1, 1), "alice")
    dp.save_distance_sample(
        individual["id"],
        2000,
        reference_frame_id=frame["id"],
        behavior_ids=[distance_data["behavior_id"]],
        labeled_by="alice",
    )
    data = package_zip(ai_package)
    before = snapshot(dp)
    preview = dp.preview_distance_ai_package(project_id, data)
    assert preview["reference_conflicts"][0]["affected_samples"] == 1
    assert preview["reference_conflicts"][0]["existing_time_s"] == 2.125375
    assert snapshot(dp) == before
    with pytest.raises(ValueError, match="Conflicting prepared reference"):
        dp.import_distance_ai_package(project_id, data)
    assert snapshot(dp) == before
    result = dp.import_distance_ai_package(
        project_id, data, reference_overwrite_token=preview["reference_overwrite_token"]
    )
    with dp.Session() as session:
        updated = session.get(ReferenceFrame, frame["id"])
        assert updated.playback_offset_ms == pytest.approx(2125.125)
        assert updated.mask == ai_package["masks/ref.json"]
        assert updated.import_id == result["import_id"]
        assert session.query(DistanceSample).filter_by(reference_frame_id=frame["id"]).count() == 0
        assert session.get(DistanceIndividual, individual["id"]) is not None
    assert dp.preview_distance_ai_package(project_id, data)["already_imported"]


def test_reference_overwrite_rejects_new_measurements_after_confirmation(
    distance_data, ai_package
):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    reference = dp.register_reference_video(
        project_id, "cam_x", str(Path(distance_data["directory"].path) / "cam_x/patrol.mp4")
    )
    frame = dp.add_reference_frame(reference["id"], 2125, 3.5)
    data = package_zip(ai_package)
    preview = dp.preview_distance_ai_package(project_id, data)
    assert preview["reference_conflicts"][0]["affected_samples"] == 0
    dp.verify_distance_recording_time(distance_data["videos"][1], datetime(2024, 1, 1), "alice")
    dp.save_distance_sample(
        distance_data["individual"]["id"], 2000, reference_frame_id=frame["id"], labeled_by="alice"
    )
    before = snapshot(dp)
    with pytest.raises(ValueError, match="Reference overwrite preview is stale"):
        dp.import_distance_ai_package(
            project_id, data, reference_overwrite_token=preview["reference_overwrite_token"]
        )
    assert snapshot(dp) == before
    refreshed = dp.preview_distance_ai_package(project_id, data)
    assert refreshed["reference_conflicts"][0]["affected_samples"] == 1
    assert refreshed["reference_overwrite_token"] != preview["reference_overwrite_token"]


def test_reference_overwrite_requires_new_confirmation_after_review_completion(
    distance_data, ai_package
):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    video_id = distance_data["videos"][1]
    individual_id = distance_data["individual"]["id"]
    reference = dp.register_reference_video(
        project_id, "cam_x", str(Path(distance_data["directory"].path) / "cam_x/patrol.mp4")
    )
    frame = dp.add_reference_frame(reference["id"], 2125, 3.5)
    dp.verify_distance_recording_time(video_id, datetime(2024, 1, 1), "alice")
    dp.set_distance_individual_attributes(individual_id, age="Adult", sex="Female", tag_ids=[])
    offsets = dp.get_distance_review_state(video_id, "alice")["offsets"]
    dp.save_distance_sample(
        individual_id, offsets[0], labeled_by="alice", reference_frame_id=frame["id"]
    )
    for offset in offsets[1:]:
        dp.save_distance_sample(
            individual_id, offset, labeled_by="alice", skip_reason="individual absent"
        )
    data = package_zip(ai_package)
    preview = dp.preview_distance_ai_package(project_id, data)
    assert preview["reference_conflicts"][0]["completed_reviews"] == []

    dp.finish_distance_video(video_id, "alice")
    completed = dp.get_distance_review_state(video_id, "alice")["review"]["completed_at"]
    with pytest.raises(ValueError, match="Reference overwrite preview is stale"):
        dp.import_distance_ai_package(
            project_id, data, reference_overwrite_token=preview["reference_overwrite_token"]
        )
    assert dp.get_distance_review_state(video_id, "alice")["review"]["completed_at"] == completed

    refreshed = dp.preview_distance_ai_package(project_id, data)
    review = refreshed["reference_conflicts"][0]["completed_reviews"]
    assert review == [
        {"video_path": dp.get_video_detail(video_id)["video_path"], "species": "deer"}
    ]
    dp.import_distance_ai_package(
        project_id, data, reference_overwrite_token=refreshed["reference_overwrite_token"]
    )
    assert dp.get_distance_review_state(video_id, "alice")["review"]["completed_at"] is None


def test_failed_reference_overwrite_rolls_back(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    reference = dp.register_reference_video(
        project_id, "cam_x", str(Path(distance_data["directory"].path) / "cam_x/patrol.mp4")
    )
    frame = dp.add_reference_frame(reference["id"], 2125, 3.5)
    dp.verify_distance_recording_time(distance_data["videos"][1], datetime(2024, 1, 1), "alice")
    dp.save_distance_sample(
        distance_data["individual"]["id"], 2000, reference_frame_id=frame["id"], labeled_by="alice"
    )
    before = snapshot(dp)

    def fail(*args):
        raise RuntimeError("interrupted overwrite")

    data = package_zip(ai_package)
    preview = dp.preview_distance_ai_package(project_id, data)
    event.listen(DistanceSample, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError, match="interrupted overwrite"):
            dp.import_distance_ai_package(
                project_id, data, reference_overwrite_token=preview["reference_overwrite_token"]
            )
    finally:
        event.remove(DistanceSample, "before_insert", fail)
    assert snapshot(dp) == before


@pytest.mark.parametrize("prepare_on_import", [False, True])
async def test_ui_accept_missing_species_enables_distance_import(
    user: User, distance_data, ai_package, prepare_on_import
):
    from review_app.backend.db.models import (
        DistanceReviewTask,
        IndividualObservation,
        ModelAnnotation,
    )

    dp, project_id = distance_data["dp"], distance_data["project"].id
    video_id = distance_data["videos"][0]
    with dp.Session.begin() as session:
        session.query(IndividualObservation).filter_by(video_id=video_id).delete()
        session.query(DistanceReviewTask).filter_by(video_id=video_id).delete()
    if prepare_on_import:
        dp.set_distance_review_species(project_id, ["fox"])

    @ui.page("/test-ai-species-suggestions")
    async def page():
        app.storage.user["active_project_id"] = project_id
        await setup_distance_ai_tab(dp, ui.dialog())

    await user.open("/test-ai-species-suggestions")
    upload = next(e for e in user.client.elements.values() if isinstance(e, ui.upload))
    with user:
        await upload.handle_uploads(
            [SmallFileUpload("proposals.zip", "application/zip", package_zip(ai_package))]
        )
    if prepare_on_import:
        await user.should_see(t("distance_ai_prepare_species"))
        user.find(t("distance_ai_prepare_species"), kind=ui.checkbox).click()
        assert "deer" not in dp.get_distance_review_species(project_id)
    else:
        await user.should_see(t("distance_ai_add_species"))
        user.find(t("distance_ai_add_species"), kind=ui.button).click()
        await user.should_see(t("distance_ai_species_added"), retries=20)
    await wait_for_enabled_import(user)
    user.find(t("distance_ai_import"), kind=ui.button).click()
    await user.should_see(t("distance_ai_imported"), retries=20)
    assert "deer" in dp.get_distance_review_species(project_id)
    with dp.Session() as session:
        assert session.query(ModelAnnotation).filter_by(video_id=video_id).count() == 0
        assert session.query(IndividualObservation).filter_by(video_id=video_id).count() == 1


async def test_ui_reference_overwrite_requires_confirmation(user: User, distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    reference = dp.register_reference_video(
        project_id, "cam_x", str(Path(distance_data["directory"].path) / "cam_x/patrol.mp4")
    )
    frame = dp.add_reference_frame(reference["id"], 2125, 3.5)

    @ui.page("/test-ai-overwrite")
    async def page():
        app.storage.user["active_project_id"] = project_id
        await setup_distance_ai_tab(dp, ui.dialog())

    await user.open("/test-ai-overwrite")
    upload = next(e for e in user.client.elements.values() if isinstance(e, ui.upload))
    with user:
        await upload.handle_uploads(
            [SmallFileUpload("proposals.zip", "application/zip", package_zip(ai_package))]
        )
    await user.should_see(t("distance_ai_overwrite_warning"))
    assert all(not e.enabled for e in user.find(t("distance_ai_import"), kind=ui.button).elements)
    user.find(t("distance_ai_overwrite_confirm"), kind=ui.checkbox).click()
    await wait_for_enabled_import(user)
    dp.update_reference_frame_position(frame["id"], 2125, playback_offset_ms=2125.25)
    user.find(t("distance_ai_import"), kind=ui.button).click()
    await user.should_see(
        t(
            "import_failed",
            error="Reference overwrite preview is stale. Review the current impact and confirm again.",
        ),
        retries=20,
    )
    await user.should_see(
        t(
            "distance_ai_reference_conflict",
            video_path="cam_x/patrol.mp4",
            distance_m=3.5,
            existing_time_s=2.12525,
            imported_time_s=2.125125,
            affected_samples=0,
        ),
        retries=20,
    )
    assert all(not e.enabled for e in user.find(t("distance_ai_import"), kind=ui.button).elements)
    user.find(t("distance_ai_overwrite_confirm"), kind=ui.checkbox).click()
    await wait_for_enabled_import(user)
    user.find(t("distance_ai_import"), kind=ui.button).click()
    await user.should_see(t("distance_ai_imported"), retries=20)


def test_import_revalidates_calibration_after_preview(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    data = package_zip(ai_package)
    assert dp.preview_distance_ai_package(project_id, data)["errors"] == []
    reference = dp.register_reference_video(
        project_id, "cam_x", str(Path(distance_data["directory"].path) / "cam_x" / "patrol.mp4")
    )
    dp.add_reference_frame(reference["id"], 2125, 3.5, playback_offset_ms=2125.375)
    before = snapshot(dp)
    with pytest.raises(ValueError, match="Conflicting prepared reference"):
        dp.import_distance_ai_package(project_id, data)
    assert snapshot(dp) == before


def test_failed_write_rolls_back_references_and_run(distance_data, ai_package):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    before = snapshot(dp)

    def fail(*args):
        raise RuntimeError("test interrupted prediction insert")

    event.listen(DistanceSample, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError, match="interrupted"):
            dp.import_distance_ai_package(project_id, package_zip(ai_package))
    finally:
        event.remove(DistanceSample, "before_insert", fail)
    assert snapshot(dp) == before


@pytest.mark.parametrize("problem", ["unmatched", "duration", "deployment", "untagged", "missing"])
def test_invalid_project_matches_cannot_partially_import(distance_data, ai_package, problem):
    dp, project_id = distance_data["dp"], distance_data["project"].id
    if problem == "unmatched":
        ai_package["individuals.csv"][0]["video_path"] = "cam_x/not-present.mp4"
    elif problem == "duration":
        ai_package["predictions.csv"][0]["time_s"] = "10.0"
    elif problem == "untagged":
        dp.set_video_tags("ai-reference-video", [])
    else:
        with dp.Session.begin() as session:
            video = session.get(Video, "ai-reference-video")
            if problem == "deployment":
                video.deployment_id = None
            else:
                video.is_missing = True
    before = snapshot(dp)
    assert dp.preview_distance_ai_package(project_id, package_zip(ai_package))["errors"]
    with pytest.raises(ValueError):
        dp.import_distance_ai_package(project_id, package_zip(ai_package))
    assert snapshot(dp) == before


@pytest.mark.parametrize(
    "problem",
    [
        "version",
        "timing",
        "negative_time",
        "nan_distance",
        "duplicate_prediction",
        "missing_track",
        "missing_reference",
        "missing_mask",
        "bad_rle",
        "unsafe_mask_path",
    ],
)
def test_malformed_packages_are_rejected_without_writes(distance_data, ai_package, problem):
    row = ai_package["predictions.csv"][0]
    if problem == "version":
        ai_package["manifest.json"]["version"] = 2
    elif problem == "timing":
        ai_package["manifest.json"]["timing_basis"] = "camera_timestamp"
    elif problem == "negative_time":
        row["time_s"] = "-1"
    elif problem == "nan_distance":
        row["predicted_distance_m"] = "NaN"
    elif problem == "duplicate_prediction":
        ai_package["predictions.csv"].append(dict(row))
    elif problem == "missing_track":
        row["individual_id"] = "missing"
    elif problem == "missing_reference":
        row["suggested_reference_id"] = "missing"
    elif problem == "missing_mask":
        del ai_package["masks/animal.json"]
    elif problem == "bad_rle":
        ai_package["masks/animal.json"]["counts"] = [2, 1]
    else:
        row["mask_path"] = "../mask.json"
    dp = distance_data["dp"]
    before = snapshot(dp)
    with pytest.raises(ValueError):
        dp.import_distance_ai_package(distance_data["project"].id, package_zip(ai_package))
    assert snapshot(dp) == before


@pytest.mark.parametrize(
    "counts,expected",
    [
        ([0, 2, 4], {"x": 0, "y": 0, "width": 1 / 3, "height": 1}),
        ([1, 3, 2], {"x": 0, "y": 0, "width": 2 / 3, "height": 1}),
        ("312", {"x": 1 / 3, "y": 0.5, "width": 1 / 3, "height": 0.5}),
        ([0, 6], {"x": 0, "y": 0, "width": 1, "height": 1}),
        ([6], None),
    ],
)
def test_mask_boxes_use_coco_column_major_pixel_extents(counts, expected):
    box = mask_bounding_box({"size": [2, 3], "counts": counts})
    assert box == pytest.approx(expected) if expected is not None else box is None


def test_zip_paths_and_corruption_are_rejected(ai_package):
    with pytest.raises(ValueError, match="ZIP"):
        read_distance_ai_package(b"not a zip")
    ai_package["../escape.json"] = {}
    with pytest.raises(ValueError, match="Unsafe"):
        read_distance_ai_package(package_zip(ai_package))


def test_missing_predictions_are_pending_absent_for_every_individual(distance_data, ai_package):
    ai_package["individuals.csv"].append(
        dict(ai_package["individuals.csv"][0], individual_id="track-2")
    )
    for row in list(ai_package["predictions.csv"]):
        ai_package["predictions.csv"].append(
            dict(
                row,
                individual_id="track-2",
                prediction_id="second-" + row["prediction_id"],
                time_s=str(float(row["time_s"]) + 3),
            )
        )
    dp = distance_data["dp"]
    dp.import_distance_ai_package(distance_data["project"].id, package_zip(ai_package))
    state = imported_state(distance_data)
    assert state["offsets"][0] == 250 and state["offsets"][-1] == 9250
    identities = dp.list_distance_individuals(distance_data["videos"][0])
    assert len(state["samples"]) == len(state["offsets"]) * len(identities)
    for individual in identities:
        rows = [r for r in state["samples"] if r["individual_id"] == individual["id"]]
        assert len([r for r in rows if r["ai_original"].get("prediction_id")]) == 2
        assert all(r["status"] == "pending" and r["labeled_at"] is None for r in rows)
        for row in rows:
            if row["ai_original"].get("inferred"):
                assert row["suggestion"]["skip_reason"] == "individual absent"
                assert row["reference_frame_id"] is None and row["distance_m"] is None
    first = state["samples"][0]
    dp.save_distance_sample(
        first["individual_id"],
        first["offset_ms"],
        skip_reason="individual absent",
        labeled_by="alice",
    )
    confirmed = next(r for r in imported_state(distance_data)["samples"] if r["id"] == first["id"])
    assert confirmed["status"] == "skipped"
    assert confirmed["ai_original"] == first["ai_original"]


@pytest.mark.parametrize("shared", [False, True])
def test_browser_package_import_preview_confirm_and_inspect(
    distance_data, ai_package, monkeypatch, shared
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from review_app.lan import access, distance_ai_import_api

    dp, project_id = distance_data["dp"], distance_data["project"].id
    app = FastAPI()
    role = "annotator"

    @app.middleware("http")
    async def set_account(request, call_next):
        request.state.account = type("Account", (), {"role": role})()
        return await call_next(request)

    monkeypatch.setattr(access, "account_projects", lambda *_: {project_id})
    app.include_router(
        distance_ai_import_api.build_distance_ai_import_router(lambda: dp, shared=shared)
    )
    client = TestClient(app)
    url = f"/api/distance-ai-import/{project_id}"
    files = {"file": ("distance.zip", package_zip(ai_package), "application/zip")}

    if shared:
        assert client.get(f"{url}/runs").status_code == 403
        assert client.post(f"{url}/preview", files=files).status_code == 403
        assert client.post(f"{url}/apply", files=files).status_code == 403
        role = "admin"

    preview = client.post(f"{url}/preview", files=files)
    assert preview.json()["predictions"] == 2
    assert client.get(f"{url}/runs").json() == []
    first = client.post(f"{url}/apply", files=files)
    assert first.status_code == 200
    import_id = first.json()["import_id"]
    assert client.post(f"{url}/apply", files=files).json()["import_id"] == import_id
    original = client.get(f"{url}/runs/{import_id}").json()
    assert original["rows"][0]["time_s"] == 1.250000001
    assert original["rows"][0]["mask_path"] == "masks/animal.json"

    ai_package["manifest.json"]["run_id"] = "run-2"
    ai_package["reference_frames.csv"][0]["time_s"] = "2.125375"
    changed = {"file": ("distance.zip", package_zip(ai_package), "application/zip")}
    preview = client.post(f"{url}/preview", files=changed).json()
    assert preview["replace_video_ids"] == [distance_data["videos"][0]]
    assert preview["reference_conflicts"]
    options = {
        "replace_video_ids": preview["replace_video_ids"],
        "reference_overwrite_token": preview["reference_overwrite_token"],
    }
    assert client.post(f"{url}/apply", files=changed).status_code == 422
    stale = client.post(
        f"{url}/apply", files=changed, data={**options, "reference_overwrite_token": "stale"}
    )
    assert stale.status_code == 409
    assert len(client.get(f"{url}/runs").json()) == 1
    assert client.post(f"{url}/apply", files=changed, data=options).status_code == 200
    assert len(client.get(f"{url}/runs").json()) == 2
    assert client.get(f"{url}/runs/{import_id}").json() == original
