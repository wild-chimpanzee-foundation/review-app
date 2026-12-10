"""Validated commands for the browser Distance Review workspace."""

from datetime import datetime, timedelta
from math import floor
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from review_app.backend.db.models import DistanceIndividual
from review_app.backend.provider.distance_identities import (
    create_distance_individual,
    delete_distance_individual,
    set_distance_individual_anchor,
    set_distance_individual_attributes,
)
from review_app.backend.provider.distance_references import (
    configure_reference_distance,
    delete_reference_frame,
    update_reference_frame_position,
)
from review_app.backend.provider.distance_review import (
    finish_video,
    record_absence,
    verify_recording_time,
)


class Edit(BaseModel):
    revision: str


class IndividualEdit(Edit):
    individual_id: str


class Attributes(BaseModel):
    age: str | None = None
    sex: str | None = None
    tag_ids: list[str] = Field(default_factory=list)


class AnchorEdit(IndividualEdit):
    kind: Literal["anchor"]
    offset_ms: int = Field(ge=0)
    anchor: dict[str, float]


class AddIndividual(Edit, Attributes):
    kind: Literal["add-individual"]
    offset_ms: int = Field(ge=0)
    anchor: dict[str, float]
    create_infant: bool = False


class UpdateIndividual(IndividualEdit, Attributes):
    kind: Literal["attributes"]


class RemoveIndividual(IndividualEdit):
    kind: Literal["delete-individual"]


class SampleEdit(IndividualEdit):
    kind: Literal["sample", "apply-to-end"]
    offset_ms: int = Field(ge=0)
    reference_frame_id: str | None = None
    skip_reason: Literal["individual absent", "midpoint not visible"] | None = None
    zero_distance: bool = False
    behavior_ids: list[str] = Field(default_factory=list)
    infant_id: str | None = None
    create_infant: bool = False


class ClockEdit(Edit):
    kind: Literal["clock"]
    playback_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    opening_even: bool = False
    camera_time: datetime | None = None
    reset_tracks: bool = False


class ReferenceEdit(Edit):
    kind: Literal["reference"]
    reference_id: str
    playback_ms: float = Field(ge=0, allow_inf_nan=False)
    distance_m: float = Field(gt=0, allow_inf_nan=False)


class ReferencePositionEdit(Edit):
    kind: Literal["move-reference"]
    frame_id: str
    playback_ms: float = Field(ge=0, allow_inf_nan=False)


class RetireReferenceEdit(Edit):
    kind: Literal["retire-reference"]
    frame_id: str


class CompleteEdit(Edit):
    kind: Literal["finish", "absence"]
    reject_ai: bool = False


TaskEdit = Annotated[
    AnchorEdit
    | AddIndividual
    | UpdateIndividual
    | RemoveIndividual
    | SampleEdit
    | ClockEdit
    | ReferenceEdit
    | ReferencePositionEdit
    | RetireReferenceEdit
    | CompleteEdit,
    Field(discriminator="kind"),
]


def _sample_choices(edit, state):
    samples = state["samples"]
    current = next(
        (
            row
            for row in samples
            if row["individual_id"] == edit.individual_id and row["offset_ms"] == edit.offset_ms
        ),
        None,
    )
    if (
        current
        and current["carried_by_individual_id"]
        and (
            edit.kind != "sample"
            or edit.infant_id
            or edit.create_infant
            or edit.reference_frame_id != current["reference_frame_id"]
            or edit.skip_reason != current["skip_reason"]
            or edit.zero_distance != (current["distance_m"] == 0)
        )
    ):
        raise ValueError("Edit inherited distance and visibility on the carrier's sample")
    if sum((bool(edit.reference_frame_id), edit.zero_distance, bool(edit.skip_reason))) != 1:
        raise ValueError("Choose one reference distance or visibility outcome")
    frames = {frame["id"] for ref in state["references"] for frame in ref["frames"]}
    if edit.reference_frame_id and edit.reference_frame_id not in frames:
        # Keep a retired frame only when resaving its existing measurement.
        if (
            edit.kind != "sample"
            or not current
            or current["reference_frame_id"] != edit.reference_frame_id
        ):
            raise HTTPException(404, "Reference frame not found in this task")
    return dict(
        reference_frame_id=edit.reference_frame_id,
        distance_m=0 if edit.zero_distance else None,
        skip_reason=edit.skip_reason,
        behavior_ids=edit.behavior_ids,
        infant_id=edit.infant_id,
        create_infant=edit.create_infant,
        creation_offset_ms=edit.offset_ms,
    )


def apply_edit(provider, session, task, state, edit: TaskEdit, annotator: str):
    now = provider._utcnow_dt
    if isinstance(edit, IndividualEdit):
        individual = session.get(DistanceIndividual, edit.individual_id)
        if individual is None or individual.task_id != task.id:
            raise HTTPException(404, "Individual not found in this task")
    if isinstance(edit, AnchorEdit):
        set_distance_individual_anchor(
            session,
            now,
            individual.id,
            edit.offset_ms,
            anchor=edit.anchor,
            labeled_by=annotator,
        )
    elif isinstance(edit, AddIndividual):
        if not task.verified_at:
            raise ValueError("Align the camera clock before adding an individual")
        create_distance_individual(
            session,
            now,
            task.id,
            task.species_id,
            edit.offset_ms,
            anchor=edit.anchor,
            age=edit.age,
            sex=edit.sex,
            tag_ids=edit.tag_ids,
            labeled_by=annotator,
            create_infant=edit.create_infant,
        )
    elif isinstance(edit, UpdateIndividual):
        set_distance_individual_attributes(
            session,
            now,
            individual.id,
            age=edit.age,
            sex=edit.sex,
            tag_ids=edit.tag_ids,
            labeled_by=annotator,
        )
    elif isinstance(edit, RemoveIndividual):
        delete_distance_individual(session, individual.id)
    elif isinstance(edit, SampleEdit):
        choices = _sample_choices(edit, state)
        writer = (
            provider._apply_distance_to_end
            if edit.kind == "apply-to-end"
            else provider._save_distance_sample
        )
        writer(session, individual.id, edit.offset_ms, **choices, labeled_by=annotator)
    elif isinstance(edit, ClockEdit):
        if task.alignment_mode == "imported" and task.verified_at:
            raise ValueError("This task uses its imported sampling schedule")
        anchor = floor(edit.playback_ms) if edit.playback_ms is not None else None
        timestamp = edit.camera_time
        if timestamp and (
            anchor is None or timestamp.tzinfo or timestamp.microsecond or timestamp.second % 2
        ):
            raise ValueError("Enter the visible even whole-second camera timestamp")
        verify_recording_time(
            session,
            now,
            task.id,
            timestamp - timedelta(milliseconds=anchor) if timestamp else None,
            annotator,
            alignment_mode="simplified",
            clock_anchor_offset_ms=anchor,
            clock_anchor_playback_ms=edit.playback_ms,
            opening_even_second=edit.opening_even if anchor is None else False,
            reset_tracks=edit.reset_tracks,
        )
    elif isinstance(edit, ReferenceEdit):
        if edit.reference_id not in {row["id"] for row in state["references"]}:
            raise HTTPException(404, "Reference clip not found in this task")
        configure_reference_distance(
            session,
            edit.reference_id,
            floor(edit.playback_ms + 0.5),
            edit.distance_m,
            playback_offset_ms=edit.playback_ms,
        )
    elif isinstance(edit, (ReferencePositionEdit, RetireReferenceEdit)):
        frame_ids = {frame["id"] for ref in state["references"] for frame in ref["frames"]}
        if edit.frame_id not in frame_ids:
            raise HTTPException(404, "Reference frame not found in this task")
        if isinstance(edit, RetireReferenceEdit):
            delete_reference_frame(session, edit.frame_id)
        else:
            try:
                update_reference_frame_position(
                    session,
                    edit.frame_id,
                    floor(edit.playback_ms + 0.5),
                    playback_offset_ms=edit.playback_ms,
                )
            except IntegrityError as exc:
                raise HTTPException(
                    422, "A frame already exists at that distance and position"
                ) from exc
    elif edit.kind == "finish":
        finish_video(session, task.id, annotator, now())
    else:
        record_absence(session, task.id, annotator, now(), reject_ai=edit.reject_ai)
