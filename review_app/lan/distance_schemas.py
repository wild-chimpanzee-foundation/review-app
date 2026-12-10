"""OpenAPI response schemas for the Distance review API."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class DistanceResponse(BaseModel):
    model_config = ConfigDict(extra="allow")


class ProjectSummary(DistanceResponse):
    id: str
    name: str
    video_count: int


class BehaviorSummary(DistanceResponse):
    id: str
    name: str
    name_en: str
    name_fr: str | None
    key: str


class TagSummary(DistanceResponse):
    id: str
    name: str
    name_en: str
    name_fr: str | None
    eligible: bool
    video_eligible: bool
    species_individual_eligible: bool
    distance_individual_eligible: bool


class CatalogResponse(DistanceResponse):
    annotator: str
    username: str | None
    projects: list[ProjectSummary]
    behaviors: list[BehaviorSummary]
    tags: list[TagSummary]


class TaskSummary(DistanceResponse):
    id: str
    name: str
    camera: str | None
    species_id: str
    species: str
    species_fr: str | None
    scientific_name: str
    status: Literal["not_started", "in_progress", "completed"]


class TargetSpecies(DistanceResponse):
    id: str
    name: str


class MediaFrame(DistanceResponse):
    id: str
    reference_video_id: str
    offset_ms: int
    playback_offset_ms: float | None
    distance_m: float
    mask: dict[str, Any] | None
    import_id: str | None


class MediaReference(DistanceResponse):
    id: str
    name: str
    frames: list[MediaFrame]


class DistanceTaskDetail(TaskSummary):
    task: dict[str, Any]
    review: dict[str, Any] | None
    offsets: list[int]
    samples: list[dict[str, Any]]
    active_individual_id: str | None
    individuals: list[dict[str, Any]]
    references: list[MediaReference]
    revision: str
    project_id: str
    duration: float | None
    video_created_at: str | None
    fps: float | None
    playback_offsets: dict[int | str, float | None]
    camera_times: dict[int | str, str]


class MediaInfo(DistanceResponse):
    fps: float | None


class ConversionResult(DistanceResponse):
    fps: float | None
