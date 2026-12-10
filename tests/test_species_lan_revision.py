from __future__ import annotations

import pytest
from fastapi import HTTPException
from review_app.lan.species_review_api import (
    ReviewLaterChange,
    ReviewSave,
    VideoTagChange,
    build_species_review_router,
)
from starlette.requests import Request


def _request(role="admin"):
    return Request(
        {
            "type": "http",
            "state": {"account": type("Account", (), {"name": "reviewer", "role": role})()},
        }
    )


def _detail(provider, project_id, video_id):
    router = build_species_review_router(lambda: provider, shared=True, annotator=None)
    endpoint = next(
        route.endpoint
        for route in router.routes
        if route.path == "/api/species-review/videos/{video_id}"
    )
    return endpoint(video_id, project_id, _request())


def _save_endpoint(provider, *, shared=True):
    router = build_species_review_router(lambda: provider, shared=shared, annotator="desktop")
    return next(
        route.endpoint
        for route in router.routes
        if route.path == "/api/species-review/videos/{video_id}" and "POST" in route.methods
    )


def test_shared_stale_draft_conflicts_and_winner_is_preserved(provider_with_project):
    provider, project, _directory = provider_with_project
    video_id = provider.get_video_queue({}, active_project_id=project.id)[0]
    first = _detail(provider, project.id, video_id)
    second = _detail(provider, project.id, video_id)
    assert first["review_revision"] == second["review_revision"]
    save = _save_endpoint(provider)
    winner = ReviewSave(project_id=project.id, is_blank=True, revision=first["review_revision"])
    save(video_id, winner, _request())

    stale_draft = ReviewSave(
        project_id=project.id, is_blank=False, revision=second["review_revision"]
    )
    with pytest.raises(HTTPException) as conflict:
        save(video_id, stale_draft, _request())
    assert conflict.value.status_code == 409
    assert "reload" in conflict.value.detail.lower()
    assert "draft" in conflict.value.detail.lower()
    assert provider.get_video_detail(video_id)["is_blank"] is True


def test_metadata_toggles_do_not_refresh_stale_annotation_draft(provider_with_project):
    provider, project, _directory = provider_with_project
    video_id = provider.get_video_queue({}, active_project_id=project.id)[0]
    stale = _detail(provider, project.id, video_id)
    save = _save_endpoint(provider)
    save(
        video_id,
        ReviewSave(project_id=project.id, is_blank=True, revision=stale["review_revision"]),
        _request(),
    )

    router = build_species_review_router(lambda: provider, shared=True, annotator=None)
    bookmark = next(
        route.endpoint for route in router.routes if route.path.endswith("/review-later")
    )
    assert bookmark(video_id, project.id, ReviewLaterChange(value=True), _request()) == {
        "value": True
    }
    tag_key = provider.get_all_tags()[0]["key"]
    toggle = next(route.endpoint for route in router.routes if route.path.endswith("/tags"))
    assert toggle(video_id, project.id, VideoTagChange(key=tag_key, present=True), _request())[
        "tags"
    ]

    with pytest.raises(HTTPException) as conflict:
        save(
            video_id,
            ReviewSave(project_id=project.id, is_blank=False, revision=stale["review_revision"]),
            _request(),
        )
    assert conflict.value.status_code == 409
    assert provider.get_video_detail(video_id)["is_blank"] is True


def test_omitted_metadata_does_not_conflict_with_metadata_changes(provider_with_project):
    provider, project, _directory = provider_with_project
    video_id = provider.get_video_queue({}, active_project_id=project.id)[0]
    stale = _detail(provider, project.id, video_id)
    router = build_species_review_router(lambda: provider, shared=True, annotator=None)
    bookmark = next(
        route.endpoint for route in router.routes if route.path.endswith("/review-later")
    )
    bookmark(video_id, project.id, ReviewLaterChange(value=True), _request())
    _save_endpoint(provider)(
        video_id,
        ReviewSave(project_id=project.id, is_blank=True, revision=stale["review_revision"]),
        _request(),
    )
    assert provider.get_video_detail(video_id)["is_blank"] is True


def test_shared_clear_all_preserves_omitted_review_later(provider_with_project):
    provider, project, _directory = provider_with_project
    video_id = provider.get_video_queue({}, active_project_id=project.id)[0]
    save = _save_endpoint(provider)
    initial = _detail(provider, project.id, video_id)
    save(
        video_id,
        ReviewSave(project_id=project.id, is_blank=True, revision=initial["review_revision"]),
        _request(),
    )
    stale = _detail(provider, project.id, video_id)

    router = build_species_review_router(lambda: provider, shared=True, annotator=None)
    bookmark = next(
        route.endpoint for route in router.routes if route.path.endswith("/review-later")
    )
    bookmark(video_id, project.id, ReviewLaterChange(value=True), _request())

    save(
        video_id,
        ReviewSave(
            project_id=project.id,
            selections=[],
            is_blank=None,
            revision=stale["review_revision"],
        ),
        _request(),
    )
    detail = provider.get_video_detail(video_id)
    assert detail["is_blank"] is None
    assert bool(detail["review_later"])


def test_malformed_revision_token_is_safe(provider_with_project):
    provider, project, _directory = provider_with_project
    video_id = provider.get_video_queue({}, active_project_id=project.id)[0]
    save = _save_endpoint(provider)
    with pytest.raises(HTTPException) as malformed:
        save(video_id, ReviewSave(project_id=project.id, revision="☃"), _request())
    assert malformed.value.status_code == 409


def test_repeated_tag_set_preserves_original_attribution(provider_with_project):
    provider, project, _directory = provider_with_project
    video_id = provider.get_video_queue({}, active_project_id=project.id)[0]
    tag_key = provider.get_all_tags()[0]["key"]
    assert provider.set_video_tag(video_id, tag_key, True, "first-reviewer") is True
    with provider.engine.connect() as conn:
        before = conn.exec_driver_sql(
            "SELECT tagged_by, tagged_at FROM video_tags vt JOIN tags t ON t.id = vt.tag_id "
            "WHERE vt.video_id = ? AND t.key = ?",
            (video_id, tag_key),
        ).one()
    assert provider.set_video_tag(video_id, tag_key, True, "retry-reviewer") is True
    with provider.engine.connect() as conn:
        after = conn.exec_driver_sql(
            "SELECT tagged_by, tagged_at FROM video_tags vt JOIN tags t ON t.id = vt.tag_id "
            "WHERE vt.video_id = ? AND t.key = ?",
            (video_id, tag_key),
        ).one()
    assert tuple(after) == tuple(before)
    assert provider.set_video_tag(video_id, tag_key, False, "retry-reviewer") is False
    assert provider.set_video_tag(video_id, tag_key, False, "retry-reviewer") is False


def test_shared_save_requires_revision_but_standalone_remains_compatible(provider_with_project):
    provider, project, _directory = provider_with_project
    video_id = provider.get_video_queue({}, active_project_id=project.id)[0]
    shared_save = _save_endpoint(provider)
    with pytest.raises(HTTPException) as missing:
        shared_save(video_id, ReviewSave(project_id=project.id, is_blank=True), _request())
    assert missing.value.status_code == 409

    standalone_save = _save_endpoint(provider, shared=False)
    assert standalone_save(
        video_id, ReviewSave(project_id=project.id, is_blank=True), _request()
    ) == {"ok": True}
    assert provider.get_video_detail(video_id)["is_blank"] is True
