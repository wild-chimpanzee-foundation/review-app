from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from sqlalchemy import text

from review_app.backend.db.models import (
    VIDEO_CAMERA_LABEL_SQL,
    reference_only_video_sql,
    reference_video_sql,
)
from review_app.backend.path_matching import normalize_path_str
from review_app.backend.provider.base import ProviderBase
from review_app.backend.utils import bind_id_list

logger = logging.getLogger(__name__)

# Saved attribution across both review workflows, including setup/completion work.
_ANNOTATOR_WORK_SOURCES = (
    ("video_labels", "labeled_by"),
    ("individual_observations", "labeled_by"),
    ("distance_individuals", "labeled_by"),
    ("distance_individuals", "completed_by"),
    ("distance_samples", "labeled_by"),
    ("distance_individual_tags", "tagged_by"),
    ("distance_review_tasks", "verified_by"),
    ("distance_review_tasks", "completed_by"),
)
_ANNOTATOR_WORK_SQL = " UNION ALL ".join(
    f"SELECT {column} AS name FROM {table}" for table, column in _ANNOTATOR_WORK_SOURCES
)


def safe_species_export_folder(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\s]+', "_", name).strip("_.") or "unknown"


def write_video_allocations(conn, project_id, allocations, cleared):
    """Replace selected allocations using the caller's transaction."""
    affected = [*cleared, *(video_id for ids in allocations.values() for video_id in ids)]
    if not affected:
        return 0
    params = {"project_id": project_id}
    id_list = bind_id_list(params, "video_ids", affected)
    project_ids = set(
        conn.execute(
            text(
                f"SELECT video_id FROM videos WHERE project_id = :project_id AND video_id IN {id_list}"
            ),
            params,
        ).scalars()
    )
    if project_ids != set(affected):
        raise ValueError("Every selected video must belong to the source project")
    conn.execute(text(f"DELETE FROM video_assignments WHERE video_id IN {id_list}"), params)
    now = datetime.now(timezone.utc).isoformat()
    rows = [
        {"vid": video_id, "annotator": annotator, "now": now}
        for annotator, ids in allocations.items()
        for video_id in ids
    ]
    if rows:
        conn.execute(
            text("""
                INSERT OR REPLACE INTO video_assignments (video_id, assigned_to, assigned_at)
                VALUES (:vid, :annotator, :now)
            """),
            rows,
        )
    return len(rows)


class AssignmentMixin(ProviderBase):
    """Work distribution: annotator registry and camera-based video assignment."""

    # ── Annotator registry ────────────────────────────────────────────────────

    def get_all_annotators(self) -> list[str]:
        with self.engine.connect() as conn:
            rows = conn.execute(text("SELECT name FROM annotators ORDER BY name")).fetchall()
        return [r[0] for r in rows]

    def get_annotator_active_project(self, name: str) -> str | None:
        """Return this annotator's last project, ignoring deleted projects."""
        with self.engine.connect() as conn:
            return conn.execute(
                text(
                    "SELECT p.id FROM app_settings s JOIN projects p ON p.id = s.value "
                    "WHERE s.key = :key"
                ),
                {"key": f"annotator_active_project:{name}"},
            ).scalar_one_or_none()

    def set_annotator_active_project(self, name: str, project_id: str | None) -> None:
        """Persist one preference per exact annotator name without a schema change."""
        with self.engine.begin() as conn:
            key = f"annotator_active_project:{name}"
            if project_id is None:
                conn.execute(text("DELETE FROM app_settings WHERE key = :key"), {"key": key})
                return
            if not conn.execute(
                text("SELECT id FROM projects WHERE id = :id"), {"id": project_id}
            ).first():
                raise ValueError("Project not found")
            conn.execute(
                text(
                    "INSERT INTO app_settings (key, value) VALUES (:key, :value) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                ),
                {"key": key, "value": project_id},
            )

    def add_annotator(self, name: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO annotators (name, created_at) VALUES (:name, :now) "
                    "ON CONFLICT(name) DO NOTHING"
                ),
                {"name": name, "now": now},
            )

    def add_annotators_bulk(self, conn, names) -> None:
        """Register several annotators inside the caller's transaction."""
        rows = [{"name": n} for n in sorted({n for n in names if n})]
        if not rows:
            return
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            text(
                "INSERT INTO annotators (name, created_at) VALUES (:name, :now) "
                "ON CONFLICT(name) DO NOTHING"
            ),
            [{**r, "now": now} for r in rows],
        )

    def set_assignments_bulk(self, conn, assignments: dict[str, str]) -> None:
        """Upsert one assignment row per video inside the caller's transaction.

        assignments: {video_id: annotator}. Annotators are registered first so the
        assigned_to foreign key always resolves.
        """
        if not assignments:
            return
        self.add_annotators_bulk(conn, assignments.values())
        now = self._utcnow_dt().isoformat()
        conn.execute(
            text(
                "INSERT OR REPLACE INTO video_assignments (video_id, assigned_to, assigned_at) "
                "VALUES (:vid, :annotator, :now)"
            ),
            [{"vid": v, "annotator": a, "now": now} for v, a in assignments.items()],
        )

    def remove_annotator(self, name: str) -> None:
        with self.engine.begin() as conn:
            # Lock before checking so another writer cannot add work between the
            # eligibility check and deletion (sqlite3 does not begin on SELECT).
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            if conn.execute(
                text(f"SELECT 1 FROM ({_ANNOTATOR_WORK_SQL}) WHERE name = :name LIMIT 1"),
                {"name": name},
            ).first():
                raise ValueError("Annotators with saved work cannot be removed")
            conn.execute(
                text("DELETE FROM distance_review_progress WHERE annotator_name = :name"),
                {"name": name},
            )
            conn.execute(
                text("DELETE FROM video_assignments WHERE assigned_to = :name"), {"name": name}
            )
            conn.execute(text("DELETE FROM annotators WHERE name = :name"), {"name": name})
            conn.execute(
                text("DELETE FROM app_settings WHERE key = :key"),
                {"key": f"annotator_active_project:{name}"},
            )

    def get_annotator_annotation_counts(self) -> dict[str, int]:
        """Count saved attribution in ordinary and Distance review across projects.

        Includes verification, tagging, and completion credits so users who only
        performed those tasks are also protected from deletion. Selection-only
        progress is not saved annotation work.
        """
        sql = text(f"""
            SELECT name, COUNT(*) AS total FROM ({_ANNOTATOR_WORK_SQL})
            WHERE name IS NOT NULL AND name != ''
            GROUP BY name
        """)
        with self.engine.connect() as conn:
            rows = conn.execute(sql).fetchall()
        return {r[0]: int(r[1]) for r in rows}

    # ── Camera stats ──────────────────────────────────────────────────────────

    def get_camera_stats(self, project_id: str) -> list[dict]:
        """Return per-camera video count and total hours for the project."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(f"""
                    SELECT
                        {VIDEO_CAMERA_LABEL_SQL} AS camera_id,
                        COUNT(*) AS video_count,
                        COALESCE(SUM(duration_sec), 0) / 3600.0 AS hours
                    FROM videos v
                    WHERE project_id = :pid AND camera_id IS NOT NULL
                    GROUP BY camera_id
                    ORDER BY video_count DESC
                """),
                {"pid": project_id},
            ).fetchall()
        return [{"camera_id": r[0], "video_count": r[1], "hours": round(r[2], 2)} for r in rows]

    # ── Distribution algorithm ────────────────────────────────────────────────

    def get_video_chunks(
        self,
        project_id: str,
        max_hours_per_chunk: float = float("inf"),
        only_unlabeled: bool = False,
    ) -> list[dict]:
        """Return consecutive video chunks for Species work across all cameras.

        Each camera's videos are ordered by video_path and accumulated into
        chunks of at most max_hours_per_chunk hours. When max_hours_per_chunk
        is infinite, one chunk per camera is returned (identical to the old
        camera-level behaviour).

        When only_unlabeled is True, videos that already have a row in
        video_labels are excluded — useful for redistribution mid-project.

        Returns a list of dicts with keys:
          chunk_id, camera_id, label, video_ids, video_count, hours
        """
        unlabeled_filter = (
            "AND NOT EXISTS (SELECT 1 FROM video_labels WHERE video_id = v.video_id)"
            if only_unlabeled
            else ""
        )
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(f"""
                    SELECT v.video_id, {VIDEO_CAMERA_LABEL_SQL} AS camera_id, COALESCE(v.duration_sec, 0) AS dur
                    FROM videos v
                    WHERE v.project_id = :pid AND v.deployment_id IS NOT NULL
                    AND NOT {reference_only_video_sql()}
                    {unlabeled_filter}
                    ORDER BY camera_id, v.video_path
                """),
                {"pid": project_id},
            ).fetchall()

        # Group by camera_id preserving order
        from collections import defaultdict

        by_camera: dict[str, list[tuple[str, float]]] = defaultdict(list)
        for video_id, camera_id, dur in rows:
            by_camera[camera_id].append((video_id, dur / 3600.0))

        chunks: list[dict] = []
        for camera_id, videos in by_camera.items():
            camera_chunks: list[list[tuple[str, float]]] = []
            current: list[tuple[str, float]] = []
            current_hours = 0.0
            for vid_id, h in videos:
                if current and current_hours + h > max_hours_per_chunk:
                    camera_chunks.append(current)
                    current = []
                    current_hours = 0.0
                current.append((vid_id, h))
                current_hours += h
            if current:
                camera_chunks.append(current)

            n = len(camera_chunks)
            for i, chunk_vids in enumerate(camera_chunks):
                chunk_id = camera_id if n == 1 else f"{camera_id}::{i}"
                label = camera_id if n == 1 else f"{camera_id} ({i + 1}/{n})"
                vid_ids = [v[0] for v in chunk_vids]
                hours = round(sum(v[1] for v in chunk_vids), 2)
                chunks.append(
                    {
                        "chunk_id": chunk_id,
                        "camera_id": camera_id,
                        "label": label,
                        "video_ids": vid_ids,
                        "video_count": len(vid_ids),
                        "hours": hours,
                    }
                )
        return chunks

    def auto_distribute(self, project_id: str, annotator_names: list[str]) -> dict[str, list[str]]:
        """Greedily assign cameras to annotators to balance total hours.

        Sorts cameras by video_count DESC, then assigns each to the annotator
        with the fewest hours so far (standard list-scheduling heuristic).
        Returns {annotator_name: [camera_id, ...]}.
        """
        if not annotator_names:
            return {}
        cameras = self.get_camera_stats(project_id)
        loads: dict[str, float] = {n: 0.0 for n in annotator_names}
        assignment: dict[str, list[str]] = {n: [] for n in annotator_names}
        for cam in cameras:
            least_loaded = min(loads, key=lambda n: loads[n])
            assignment[least_loaded].append(cam["camera_id"])
            loads[least_loaded] += cam["hours"]
        return assignment

    def auto_distribute_flexible(
        self, project_id: str, annotator_names: list[str]
    ) -> tuple[dict[str, list[str]], list[dict]]:
        """Chunk-aware greedy distribution that splits large cameras and balances
        both video count and hours.

        Uses average camera duration as the chunk size threshold so cameras
        above average are split, giving the greedy step finer resolution.
        Assigns greedily to the annotator with the lowest combined normalised
        load (equal weight on video count and hours), then refines the result
        with pairwise swap optimisation until no swap improves balance.

        Returns ({annotator: [chunk_id, ...]}, chunks).
        """
        if not annotator_names:
            return {}, []
        n = len(annotator_names)
        # First pass: one chunk per unlabeled camera, used to size the threshold.
        unlabeled_by_camera = self.get_video_chunks(project_id, float("inf"), only_unlabeled=True)
        if not unlabeled_by_camera:
            return {name: [] for name in annotator_names}, []
        total_unlabeled_hours = sum(c["hours"] for c in unlabeled_by_camera)
        total_unlabeled_videos = sum(c["video_count"] for c in unlabeled_by_camera)
        avg_camera_hours = total_unlabeled_hours / len(unlabeled_by_camera)
        target_per_annotator = total_unlabeled_hours / n
        # Use the smaller of the two so that:
        # - on a fresh project avg_camera_hours wins → same behaviour as before
        # - near project end target_per_annotator wins → cameras are split finely
        #   enough to fill all annotators even when little work remains
        max_chunk_hours = max(1.0 / 60, min(avg_camera_hours, target_per_annotator))
        # Second pass: actually chunk at the computed threshold.
        chunks = self.get_video_chunks(project_id, max_chunk_hours, only_unlabeled=True)
        # Sort largest-video-count chunks first for better greedy packing
        chunks_sorted = sorted(chunks, key=lambda c: c["video_count"], reverse=True)
        target_videos = total_unlabeled_videos / n if total_unlabeled_videos else 1
        target_hours = total_unlabeled_hours / n if total_unlabeled_hours else 1
        video_loads: dict[str, int] = {name: 0 for name in annotator_names}
        hour_loads: dict[str, float] = {name: 0.0 for name in annotator_names}
        assignment: dict[str, list[str]] = {name: [] for name in annotator_names}
        for chunk in chunks_sorted:
            least_loaded = min(
                annotator_names,
                key=lambda name: (
                    video_loads[name] / target_videos + hour_loads[name] / target_hours
                ),
            )
            assignment[least_loaded].append(chunk["chunk_id"])
            video_loads[least_loaded] += chunk["video_count"]
            hour_loads[least_loaded] += chunk["hours"]
        assignment = self._swap_optimize(
            assignment, chunks, annotator_names, target_videos, target_hours
        )
        return assignment, chunks

    @staticmethod
    def _swap_optimize(
        assignment: dict[str, list[str]],
        chunks: list[dict],
        annotator_names: list[str],
        target_videos: float,
        target_hours: float,
    ) -> dict[str, list[str]]:
        """Improve greedy assignment via exhaustive pairwise swaps.

        Repeatedly finds the single chunk-swap between any two annotators that
        most reduces the combined normalised imbalance (video range + hour range,
        both divided by their respective targets), and applies it. Stops when no
        swap improves the score.
        """
        chunk_map = {c["chunk_id"]: c for c in chunks}
        video_loads: dict[str, int] = {
            n: sum(chunk_map[c]["video_count"] for c in cids) for n, cids in assignment.items()
        }
        hour_loads: dict[str, float] = {
            n: sum(chunk_map[c]["hours"] for c in cids) for n, cids in assignment.items()
        }

        def imbalance(vl: dict, hl: dict) -> float:
            return (max(vl.values()) - min(vl.values())) / target_videos + (
                max(hl.values()) - min(hl.values())
            ) / target_hours

        ann_pairs = [
            (a, b) for i, a in enumerate(annotator_names) for b in annotator_names[i + 1 :]
        ]

        improved = True
        while improved:
            improved = False
            current = imbalance(video_loads, hour_loads)
            best = current
            best_swap: tuple | None = None

            for ann_a, ann_b in ann_pairs:
                for cid_a in assignment[ann_a]:
                    ca = chunk_map[cid_a]
                    for cid_b in assignment[ann_b]:
                        cb = chunk_map[cid_b]
                        dv = cb["video_count"] - ca["video_count"]
                        dh = cb["hours"] - ca["hours"]
                        new_vl = dict(video_loads)
                        new_hl = dict(hour_loads)
                        new_vl[ann_a] += dv
                        new_vl[ann_b] -= dv
                        new_hl[ann_a] += dh
                        new_hl[ann_b] -= dh
                        score = imbalance(new_vl, new_hl)
                        if score < best:
                            best = score
                            best_swap = (ann_a, ann_b, cid_a, cid_b, dv, dh)

            if best_swap:
                ann_a, ann_b, cid_a, cid_b, dv, dh = best_swap
                assignment[ann_a].remove(cid_a)
                assignment[ann_b].remove(cid_b)
                assignment[ann_a].append(cid_b)
                assignment[ann_b].append(cid_a)
                video_loads[ann_a] += dv
                video_loads[ann_b] -= dv
                hour_loads[ann_a] += dh
                hour_loads[ann_b] -= dh
                improved = True

        return assignment

    def get_chunk_assignment_map(
        self, project_id: str, chunks: list[dict]
    ) -> dict[str, str | None]:
        """Return {chunk_id: annotator | None} for the given chunks.

        None means the chunk is unassigned or split across multiple annotators.
        """
        if not chunks:
            return {}
        with self.engine.connect() as conn:
            result = {}
            for chunk in chunks:
                vids = chunk["video_ids"]
                if not vids:
                    result[chunk["chunk_id"]] = None
                    continue
                params: dict = {}
                id_list = bind_id_list(params, "vids", vids)
                rows = conn.execute(
                    text(f"""
                        SELECT assigned_to, COUNT(*) AS cnt
                        FROM video_assignments
                        WHERE video_id IN {id_list}
                        GROUP BY assigned_to
                    """),
                    params,
                ).fetchall()
                if len(rows) == 1 and rows[0][1] == len(vids):
                    result[chunk["chunk_id"]] = rows[0][0]
                else:
                    result[chunk["chunk_id"]] = None
        return result

    def apply_chunk_assignment(
        self,
        project_id: str,
        chunk_assignment: dict[str, list[str]],
        chunks: list[dict],
        clear_chunk_ids: list[str] | None = None,
    ) -> int:
        """Write VideoAssignment rows for a chunk-based assignment.

        chunk_assignment maps annotator → [chunk_id].
        clear_chunk_ids lists chunks to unassign.
        Returns total rows inserted.
        """
        chunk_map = {c["chunk_id"]: c for c in chunks}
        allocations = {
            annotator: [video_id for cid in chunk_ids for video_id in chunk_map[cid]["video_ids"]]
            for annotator, chunk_ids in chunk_assignment.items()
        }
        cleared = [
            video_id for cid in clear_chunk_ids or [] for video_id in chunk_map[cid]["video_ids"]
        ]
        with self.engine.begin() as conn:
            return write_video_allocations(conn, project_id, allocations, cleared)

    def apply_distribution(
        self,
        project_id: str,
        assignment: dict[str, list[str]],
        clear_cameras: list[str] | None = None,
    ) -> int:
        """Write VideoAssignment rows for the given camera→annotator mapping.

        Replaces any existing assignments for cameras mentioned in the mapping.
        `clear_cameras` lists cameras explicitly unassigned (assigned to nobody);
        their existing rows are deleted and no new row is inserted.
        Returns the total number of video rows assigned.
        """
        now = datetime.now(timezone.utc).isoformat()
        total = 0
        all_cameras = list(
            {cam for cams in assignment.values() for cam in cams} | set(clear_cameras or [])
        )
        with self.engine.begin() as conn:
            if all_cameras:
                params: dict = {"pid": project_id}
                cam_list = bind_id_list(params, "cams", all_cameras)
                conn.execute(
                    text(f"""
                        DELETE FROM video_assignments
                        WHERE video_id IN (
                            SELECT video_id FROM videos v
                            WHERE project_id = :pid AND {VIDEO_CAMERA_LABEL_SQL} IN {cam_list}
                        )
                    """),
                    params,
                )
            for annotator_name, camera_ids in assignment.items():
                if not camera_ids:
                    continue
                params = {"pid": project_id, "annotator": annotator_name, "now": now}
                cam_list = bind_id_list(params, "cams", camera_ids)
                rows = conn.execute(
                    text(f"""
                        INSERT OR REPLACE INTO video_assignments (video_id, assigned_to, assigned_at)
                        SELECT video_id, :annotator, :now
                        FROM videos v
                        WHERE project_id = :pid AND {VIDEO_CAMERA_LABEL_SQL} IN {cam_list}
                    """),
                    params,
                )
                total += rows.rowcount
        return total

    # ── Query helpers ─────────────────────────────────────────────────────────

    def get_assignment_summary(self, project_id: str) -> list[dict]:
        """Return Species video and Distance task progress for each assigned annotator."""
        with self.engine.connect() as conn:
            # Distance handoffs populate local video assignments for their working scope.
            species_rows = (
                conn.execute(
                    text(f"""
                    SELECT
                        va.assigned_to AS annotator,
                        COUNT(DISTINCT v.deployment_id) AS cameras,
                        COUNT(*) AS video_count,
                        ROUND(COALESCE(SUM(v.duration_sec), 0) / 3600.0, 2) AS hours,
                        COUNT(DISTINCT CASE WHEN vl.is_blank IS NOT NULL OR {reference_video_sql()}
                            THEN v.video_id END) AS labeled,
                        COUNT(DISTINCT CASE WHEN vl.is_blank = 1 THEN v.video_id END) AS blank,
                        COUNT(DISTINCT CASE WHEN vl.is_blank = 0 THEN v.video_id END) AS non_blank
                    FROM video_assignments va
                    JOIN videos v ON v.video_id = va.video_id
                    LEFT JOIN video_labels vl ON vl.video_id = v.video_id
                    WHERE v.project_id = :pid
                        AND v.video_id NOT IN (
                            SELECT m.local_id
                            FROM handoff_assignments h
                            JOIN json_each(h.scope, '$.work_keys') work
                            JOIN handoff_identity_maps m ON m.handoff_id = h.id
                                AND m.kind = 'video' AND m.portable_id = work.value
                            WHERE h.project_id = :pid AND h.stage = 'distance'
                                AND h.role = 'working'
                        )
                    GROUP BY va.assigned_to
                    ORDER BY va.assigned_to
                """),
                    {"pid": project_id},
                )
                .mappings()
                .all()
            )
            # A repeated handout to the same recipient still delegates the same task.
            distance_rows = (
                conn.execute(
                    text("""
                    WITH assigned_tasks AS (
                        SELECT DISTINCT
                            CASE WHEN h.role = 'working' THEN COALESCE(va.assigned_to, h.recipient)
                                 ELSE h.recipient END AS annotator,
                            work.value AS video_id, h.target_species,
                            task.completed_at IS NOT NULL AS completed
                        FROM handoff_assignments h
                        JOIN json_each(h.scope, '$.work_keys') work
                        LEFT JOIN handoff_identity_maps m ON m.handoff_id = h.id
                            AND m.kind = 'video' AND m.portable_id = work.value
                        LEFT JOIN species s ON s.scientific_name = h.target_species
                        LEFT JOIN distance_review_tasks task ON task.video_id = m.local_id
                            AND task.species_id = s.id
                        LEFT JOIN video_assignments va ON va.video_id = m.local_id
                        WHERE h.project_id = :pid AND h.stage = 'distance'
                    )
                    SELECT annotator, COUNT(*) AS distance_total,
                        SUM(completed) AS distance_completed
                    FROM assigned_tasks
                    GROUP BY annotator
                """),
                    {"pid": project_id},
                )
                .mappings()
                .all()
            )

        species = {row["annotator"]: row for row in species_rows}
        distance = {row["annotator"]: row for row in distance_rows}
        defaults = dict(
            cameras=0,
            video_count=0,
            hours=0,
            labeled=0,
            blank=0,
            non_blank=0,
            distance_total=0,
            distance_completed=0,
        )
        return [
            defaults
            | {"annotator": name}
            | dict(species.get(name, {}))
            | dict(distance.get(name, {}))
            for name in sorted(species.keys() | distance.keys())
        ]

    def clear_all_assignments(self, project_id: str) -> int:
        """Delete all video assignments for the project. Returns number of rows removed."""
        with self.engine.begin() as conn:
            result = conn.execute(
                text("""
                    DELETE FROM video_assignments
                    WHERE video_id IN (
                        SELECT video_id FROM videos WHERE project_id = :pid
                    )
                """),
                {"pid": project_id},
            )
        return result.rowcount

    def get_assigned_video_ids(self, project_id: str, annotator_name: str) -> list[str]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("""
                    SELECT va.video_id FROM video_assignments va
                    JOIN videos v ON v.video_id = va.video_id
                    WHERE v.project_id = :pid AND va.assigned_to = :name
                """),
                {"pid": project_id, "name": annotator_name},
            ).fetchall()
        return [r[0] for r in rows]

    def get_camera_assignment_map(self, project_id: str) -> dict[str, str | None]:
        """Return {camera_id: assigned_to | None} for all cameras in the project."""
        cameras = {c["camera_id"]: None for c in self.get_camera_stats(project_id)}
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(f"""
                    SELECT DISTINCT {VIDEO_CAMERA_LABEL_SQL} AS camera_id, va.assigned_to
                    FROM video_assignments va
                    JOIN videos v ON v.video_id = va.video_id
                    WHERE v.project_id = :pid AND v.deployment_id IS NOT NULL
                """),
                {"pid": project_id},
            ).fetchall()
        for camera_id, assigned_to in rows:
            cameras[camera_id] = assigned_to
        return cameras

    def get_assigned_annotators(self, project_id: str) -> list[str]:
        """Return a sorted list of annotator names who have at least one video assignment in the project."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                text("""
                    SELECT DISTINCT va.assigned_to
                    FROM video_assignments va
                    JOIN videos v ON v.video_id = va.video_id
                    WHERE v.project_id = :pid AND va.assigned_to IS NOT NULL
                """),
                {"pid": project_id},
            ).fetchall()
        return sorted([r[0] for r in rows])

    def export_annotator_videos(
        self,
        project_id: str,
        progress_callback=None,
        max_workers: int = 4,
        output_dir: str | None = None,
        annotators: list[str] | None = None,
    ) -> list[dict]:
        """Copy each annotator's assigned videos into a folder under output_dir.

        Defaults to <first_project_dir>/annotator_exports/ when output_dir is None.
        Folders are created at <output_dir>/<annotator_name>/ preserving the camera
        subfolder structure. Files are copied in parallel using a thread pool.

        progress_callback(done: int, total: int) is called after each file is copied.

        Returns a list of {annotator, path, video_count} dicts for each folder written.
        """
        import shutil
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from pathlib import Path

        dirs = self.get_project_dirs(project_id)
        if not dirs:
            raise RuntimeError("Project has no video directory configured.")
        project_root = Path(normalize_path_str(dirs[0].path))
        if output_dir:
            exports_root = Path(output_dir)
        else:
            exports_root = project_root / "annotator_exports"

        try:
            exports_root.mkdir(parents=True, exist_ok=True)
            # Test directory writability up front
            test_file = exports_root / ".write_test"
            test_file.touch()
            test_file.unlink()
        except Exception as exc:
            raise PermissionError(f"Output directory '{exports_root}' is not writable: {exc}")

        with self.engine.connect() as conn:
            rows = conn.execute(
                text("""
                    SELECT va.assigned_to, v.video_path
                    FROM video_assignments va
                    JOIN videos v ON v.video_id = va.video_id
                    WHERE v.project_id = :pid AND v.is_missing = 0
                    ORDER BY va.assigned_to, v.video_path
                """),
                {"pid": project_id},
            ).fetchall()

        annotator_filter = set(annotators) if annotators else None
        by_annotator: dict[str, list[str]] = {}
        for annotator, video_path in rows:
            if annotator_filter is not None and annotator not in annotator_filter:
                continue
            by_annotator.setdefault(annotator, []).append(video_path)

        def _safe_dirname(name: str) -> str:
            import re

            return re.sub(r'[<>:"/\\|?*\s]+', "_", name).strip("_") or "unknown"

        # Build dest dirs and (src, dest) copy list up front
        results = []
        copy_tasks: list[tuple[Path, Path]] = []
        missing_count = 0
        for annotator, paths in by_annotator.items():
            safe_name = _safe_dirname(annotator)
            dest_dir = exports_root / safe_name
            dest_dir.mkdir(exist_ok=True)
            copied_in_annotator = 0
            for video_path in paths:
                src = Path(normalize_path_str(video_path))
                if not src.exists():
                    missing_count += 1
                    continue
                try:
                    rel = src.relative_to(project_root)
                except ValueError:
                    rel = Path(src.name)
                dest = dest_dir / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                copy_tasks.append((src, dest))
                copied_in_annotator += 1
            if copied_in_annotator > 0:
                results.append(
                    {
                        "annotator": annotator,
                        "path": str(dest_dir),
                        "video_count": copied_in_annotator,
                    }
                )

        if not copy_tasks:
            if missing_count > 0:
                raise FileNotFoundError(
                    f"Failed to copy: All {missing_count} assigned video files are missing on disk."
                )
            else:
                raise ValueError("No videos found to export for the selected annotators.")

        total = len(copy_tasks)
        done = 0
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(shutil.copy2, src, dest): (src, dest) for src, dest in copy_tasks
            }
            for future in as_completed(futures):
                future.result()
                done += 1
                if progress_callback:
                    progress_callback(done, total)

        logger.info(
            "Exported %d files across %d annotators → %s", total, len(results), exports_root
        )
        return results

    def get_species_video_export_sources(
        self, project_id: str, species_names: list[str], *, include_missing: bool = False
    ):
        """Return the annotated video rows and registered roots used by Species export."""
        from pathlib import Path

        selected_species = list(dict.fromkeys(str(name) for name in species_names if name))
        if not selected_species:
            raise ValueError("Select at least one species to export.")
        dirs = self.get_project_dirs(project_id)
        if not dirs:
            raise RuntimeError("Project has no video directory configured.")
        project_roots = [Path(normalize_path_str(directory.path)) for directory in dirs]
        params: dict = {"pid": project_id, "include_missing": include_missing}
        species_filter = bind_id_list(params, "species_names", selected_species)
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(f"""
                    SELECT DISTINCT s.scientific_name, v.video_id, v.video_path, v.is_missing
                    FROM individual_observations io
                    JOIN species s ON s.id = io.species_id
                    JOIN videos v ON v.video_id = io.video_id
                    WHERE v.project_id = :pid AND (:include_missing OR v.is_missing = 0)
                      AND s.scientific_name IN {species_filter}
                    ORDER BY s.scientific_name, v.video_path
                """),
                params,
            ).fetchall()
        return selected_species, project_roots, rows

    def export_videos_by_species(
        self,
        project_id: str,
        species_names: list[str],
        species_folder_names: dict[str, str] | None = None,
        progress_callback=None,
        max_workers: int = 4,
        output_dir: str | None = None,
    ) -> dict:
        """Copy manually annotated videos into one folder per selected species."""
        import shutil
        from concurrent.futures import ThreadPoolExecutor, as_completed
        from pathlib import Path

        selected_species, project_roots, rows = self.get_species_video_export_sources(
            project_id, species_names
        )
        # Keep generated copies outside the recursively scanned video tree;
        # otherwise the next project sync would add them as new videos.
        default_exports_root = project_roots[0].parent / f"{project_roots[0].name}_species_exports"
        exports_root = Path(output_dir) if output_dir else default_exports_root
        export_dir = exports_root / datetime.now().strftime("species_export_%Y-%m-%d_%H-%M-%S_%f")

        folder_names = species_folder_names or {}
        copy_tasks: list[tuple[Path, Path]] = []
        species_counts = {name: 0 for name in selected_species}
        missing_count = 0
        for species_name, _video_id, video_path, _missing in rows:
            src = Path(normalize_path_str(video_path))
            if not src.is_file():
                missing_count += 1
                continue
            rel = None
            for root in project_roots:
                try:
                    rel = src.relative_to(root)
                    break
                except ValueError:
                    continue
            if rel is None:
                rel = Path(src.name)
            species_dir = safe_species_export_folder(folder_names.get(species_name, species_name))
            copy_tasks.append((src, export_dir / species_dir / rel))
            species_counts[species_name] += 1

        if not copy_tasks:
            if missing_count:
                raise FileNotFoundError(
                    f"Failed to copy: All {missing_count} matching video files are missing on disk."
                )
            raise ValueError("No manually annotated videos match the selected species.")

        try:
            export_dir.mkdir(parents=True, exist_ok=False)
        except Exception as exc:
            raise PermissionError(f"Output directory '{exports_root}' is not writable: {exc}")

        total = len(copy_tasks)
        done = 0
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {}
            for src, dest in copy_tasks:
                dest.parent.mkdir(parents=True, exist_ok=True)
                futures[pool.submit(shutil.copy2, src, dest)] = (src, dest)
            for future in as_completed(futures):
                future.result()
                done += 1
                if progress_callback:
                    progress_callback(done, total)

        logger.info("Exported %d species video copies to %s", total, export_dir)
        return {
            "path": str(export_dir),
            "video_count": total,
            "missing_count": missing_count,
            "species_counts": species_counts,
        }
