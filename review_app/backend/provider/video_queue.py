from __future__ import annotations

from typing import Any

import pandas as pd
from sqlalchemy import text

from review_app.backend.db.models import VIDEO_CAMERA_LABEL_SQL, reference_video_sql
from review_app.backend.provider.base import ProviderBase
from review_app.backend.utils import DEFAULT_REVIEW_THRESHOLD


class QueueMixin(ProviderBase):
    """Video queue building and filter options. Requires self.engine."""

    def has_model_annotations(self, video_id: str | None = None) -> bool:
        with self.engine.connect() as conn:
            if video_id is not None:
                row = conn.execute(
                    text("SELECT 1 FROM model_annotations WHERE video_id = :vid LIMIT 1"),
                    {"vid": video_id},
                ).fetchone()
            else:
                row = conn.execute(text("SELECT 1 FROM model_annotations LIMIT 1")).fetchone()
        return row is not None

    def get_queue_filter_options(self, active_project_id: str | None) -> dict[str, list[str]]:
        params: dict = {}
        vid_filter = ""
        io_exists = ""
        ma_exists = ""
        vl_exists = ""
        if active_project_id:
            params["pid"] = active_project_id
            vid_filter = "AND project_id = :pid"
            io_exists = "AND EXISTS (SELECT 1 FROM videos v WHERE v.video_id = io.video_id AND v.project_id = :pid)"
            ma_exists = "AND EXISTS (SELECT 1 FROM videos v WHERE v.video_id = ma.video_id AND v.project_id = :pid)"
            vl_exists = "AND EXISTS (SELECT 1 FROM videos v WHERE v.video_id = vl.video_id AND v.project_id = :pid)"

        with self.engine.connect() as conn:
            df = pd.read_sql(
                text(f"""
                    SELECT 'camera' AS source, val FROM (
                        SELECT d.deployment_id AS val FROM deployments d
                        WHERE EXISTS (SELECT 1 FROM videos v WHERE v.deployment_id = d.id)
                        {vid_filter}
                        UNION
                        SELECT folder_camera_label FROM videos
                        WHERE project_id IS NULL AND folder_camera_label IS NOT NULL {vid_filter}
                    )
                    UNION ALL
                    SELECT 'species', s.scientific_name FROM individual_observations io
                    JOIN species s ON s.id = io.species_id
                    WHERE io.species_id IS NOT NULL {io_exists}
                    GROUP BY s.scientific_name
                    UNION ALL
                    SELECT 'behavior', b.key FROM observation_tags ot
                    JOIN behaviors b ON b.id = ot.behavior_id
                    WHERE 1=1 {io_exists.replace("io.video_id", "ot.video_id")}
                    GROUP BY b.key
                    UNION ALL
                    SELECT 'possible_species', ma.value_text FROM model_annotations ma
                    WHERE ma.annotation_type IN ('species', 'object_detection') AND ma.value_text IS NOT NULL AND TRIM(ma.value_text) <> '' {ma_exists}
                    GROUP BY ma.value_text
                    UNION ALL
                    SELECT 'model_behavior', ma.value_text FROM model_annotations ma
                    WHERE ma.annotation_type = 'behavior' AND ma.value_text IS NOT NULL AND TRIM(ma.value_text) <> '' {ma_exists}
                    GROUP BY ma.value_text
                    UNION ALL
                    SELECT 'annotator', ann FROM (
                        SELECT labeled_by AS ann FROM individual_observations io
                        WHERE labeled_by IS NOT NULL AND labeled_by != '' {io_exists}
                        UNION
                        SELECT labeled_by FROM video_labels vl
                        WHERE labeled_by IS NOT NULL AND labeled_by != '' {vl_exists}
                    ) _ann GROUP BY ann
                    UNION ALL
                    SELECT 'tag', t.key FROM video_tags vt
                    JOIN tags t ON t.id = vt.tag_id
                    WHERE EXISTS (
                        SELECT 1 FROM videos v
                        WHERE v.video_id = vt.video_id {vid_filter}
                    )
                    GROUP BY t.key
                """),
                conn,
                params=params,
            )

        result: dict[str, list[str]] = {
            "camera_values": [],
            "species_values": [],
            "behavior_values": [],
            "possible_species_values": [],
            "model_behavior_values": [],
            "annotator_values": [],
            "tag_values": [],
        }
        for _, row in df.iterrows():
            source = str(row["source"])
            val = str(row["val"])
            if source == "camera":
                result["camera_values"].append(val)
            elif source == "species":
                result["species_values"].append(val)
            elif source == "behavior":
                result["behavior_values"].append(val)
            elif source == "possible_species":
                result["possible_species_values"].append(val)
            elif source == "model_behavior":
                result["model_behavior_values"].append(val)
            elif source == "annotator":
                result["annotator_values"].append(val)
            elif source == "tag":
                result["tag_values"].append(val)

        result["camera_values"].sort()
        result["species_values"].sort()
        result["behavior_values"].sort()
        result["possible_species_values"].sort()
        result["model_behavior_values"].sort()
        result["annotator_values"].sort()
        result["tag_values"].sort()

        return result

    def get_video_queue(
        self,
        filters: dict[str, Any],
        active_project_id: str | None,
        *,
        assigned_to_ids: set[str] | None = None,
    ) -> list[str]:
        # Safety invariant: only hardcoded SQL fragments and pre-validated keywords (ASC/DESC)
        # are interpolated into the query via f-strings. All user-supplied values must go
        # through bind params (the `params` dict). Do not interpolate filter values directly.
        search_raw = (filters.get("search_query") or "").strip().lower()
        selected_camera = filters.get("selected_camera", "All")
        selected_deployment = filters.get("selected_deployment", "All")
        selected_species = filters.get("selected_species") or []
        selected_possible_species = filters.get("selected_possible_species") or []
        selected_manual_blank = filters.get("selected_manual_blank", "All")
        selected_model_blank = filters.get("selected_model_blank", "All")
        selected_model_behavior = filters.get("selected_model_behavior") or []
        selected_behavior = filters.get("selected_behavior") or []
        selected_annotator = filters.get("selected_annotator") or []
        selected_multiple_annotators = bool(filters.get("selected_multiple_annotators", False))
        if isinstance(selected_species, str):
            selected_species = []
        if isinstance(selected_possible_species, str):
            selected_possible_species = []
        if isinstance(selected_behavior, str):
            selected_behavior = []
        if isinstance(selected_model_behavior, str):
            selected_model_behavior = []
        if isinstance(selected_annotator, str):
            selected_annotator = []
        selected_tags = filters.get("selected_tags") or []
        if isinstance(selected_tags, str):
            selected_tags = []
        selected_species_group = (filters.get("selected_species_group") or "").strip()
        selected_possible_species_group = (
            filters.get("selected_possible_species_group") or ""
        ).strip()
        selected_annotation_status = filters.get("selected_annotation_status", "All")
        selected_is_review_later = filters.get("selected_is_review_later", False)
        assigned_to_filter = (filters.get("assigned_to") or "").strip()
        selected_sort = filters.get("selected_sort", "camera")
        selected_sort_direction = filters.get("selected_sort_direction", "desc")
        sort_dir = "DESC" if selected_sort_direction == "desc" else "ASC"
        sort_dir_inv = "ASC" if selected_sort_direction == "desc" else "DESC"
        if sort_dir not in ("ASC", "DESC") or sort_dir_inv not in ("ASC", "DESC"):
            raise ValueError(f"Invalid sort direction: {selected_sort_direction!r}")
        web_safe_only = bool(filters.get("web_safe_only", False))
        selected_needs_review = filters.get("selected_needs_review", "All")
        blank_threshold = float(filters.get("blank_threshold", DEFAULT_REVIEW_THRESHOLD))
        species_threshold = float(filters.get("species_threshold", DEFAULT_REVIEW_THRESHOLD))

        params: dict[str, Any] = {}
        ctes: list[str] = []
        joins: list[str] = []
        where: list[str] = []

        where.append("v.is_missing = 0")

        if active_project_id:
            params["pid"] = active_project_id
            where.append("v.project_id = :pid")

        # Scope model_annotations CTEs to the active project: the table spans all
        # projects, and aggregating the others' rows multiplies queue latency.
        ma_project_filter = (
            "AND video_id IN (SELECT video_id FROM videos WHERE project_id = :pid)"
            if active_project_id
            else ""
        )
        v_project_filter = "WHERE v.project_id = :pid" if active_project_id else ""

        need_needs_review_filter = selected_needs_review != "All"
        if need_needs_review_filter:
            params["blank_thr"] = blank_threshold
            params["species_thr"] = species_threshold
            ctes.append(f"""
            nr_blank AS (
                SELECT video_id,
                    MAX(CASE WHEN LOWER(TRIM(value_text)) = 'blank'
                             THEN COALESCE(probability, 0.0) ELSE 0.0 END) AS blank_prob
                FROM model_annotations
                WHERE annotation_type = 'blank_non_blank' {ma_project_filter}
                GROUP BY video_id
            ),
            nr_species AS (
                SELECT video_id,
                    MAX(COALESCE(probability, 0.0))   AS max_sp,
                    COUNT(DISTINCT value_text)         AS distinct_species,
                    AVG(COALESCE(probability, 0.0))    AS avg_sp
                FROM model_annotations
                WHERE annotation_type = 'species' {ma_project_filter}
                GROUP BY video_id
            ),
            needs_review AS (
                SELECT v.video_id,
                    CASE
                        WHEN COALESCE(nb.blank_prob, 0.0) >= :blank_thr
                         AND COALESCE(ns.max_sp, 0.0) < :species_thr THEN 0
                        WHEN ns.distinct_species = 1 AND COALESCE(ns.avg_sp, 0.0) >= :species_thr THEN 0
                        ELSE 1
                    END AS needs_review_flag
                FROM videos v
                LEFT JOIN nr_blank nb ON nb.video_id = v.video_id
                LEFT JOIN nr_species ns ON ns.video_id = v.video_id
                {v_project_filter}
            )""")

        need_model_blank_filter = selected_model_blank != "All"
        if need_model_blank_filter:
            if "blank_thr" not in params:
                params["blank_thr"] = blank_threshold
            ctes.append(f"""
            model_blank AS (
                SELECT video_id,
                    CASE
                        WHEN LOWER(TRIM(value_text)) = 'non_blank' THEN 'non_blank'
                        WHEN COALESCE(probability, 0.0) >= :blank_thr THEN 'blank'
                        ELSE 'non_blank'
                    END AS result
                FROM (
                    SELECT video_id, value_text, probability,
                        ROW_NUMBER() OVER (
                            PARTITION BY video_id
                            ORDER BY COALESCE(probability, -1.0) DESC, updated_at DESC
                        ) AS rn
                    FROM model_annotations
                    WHERE annotation_type = 'blank_non_blank' {ma_project_filter}
                ) mb WHERE rn = 1
            )""")

        if need_needs_review_filter:
            joins.append("LEFT JOIN needs_review nr ON nr.video_id = v.video_id")
        if need_model_blank_filter:
            joins.append("LEFT JOIN model_blank mb_f ON mb_f.video_id = v.video_id")

        if search_raw:
            params["sq"] = f"%{search_raw}%"
            where.append("LOWER(v.video_path) LIKE :sq")

        if selected_camera != "All":
            params["camera"] = selected_camera
            if active_project_id:
                where.append("""
                    v.deployment_id = (
                        SELECT id FROM deployments WHERE project_id = :pid AND deployment_id = :camera
                    )""")
            else:
                where.append("""
                    (v.deployment_id IN (SELECT id FROM deployments WHERE deployment_id = :camera)
                    OR (v.project_id IS NULL AND v.folder_camera_label = :camera))""")

        if selected_deployment == "unresolved":
            where.append("v.deployment_id IS NULL")
        elif selected_deployment and selected_deployment != "All":
            params["deployment"] = selected_deployment
            where.append("v.deployment_id = :deployment")

        if selected_species:
            phs = ", ".join(f":sp{i}" for i in range(len(selected_species)))
            for i, v in enumerate(selected_species):
                params[f"sp{i}"] = v
            where.append(f"""
                EXISTS (
                    SELECT 1 FROM individual_observations io
                    JOIN species s ON s.id = io.species_id
                    WHERE io.video_id = v.video_id AND s.scientific_name IN ({phs})
                )""")

        if selected_possible_species:
            phs = ", ".join(f":ps{i}" for i in range(len(selected_possible_species)))
            for i, v in enumerate(selected_possible_species):
                params[f"ps{i}"] = v
            where.append(f"""
                EXISTS (
                    SELECT 1 FROM model_annotations ma
                    WHERE ma.video_id = v.video_id
                    AND ma.annotation_type IN ('species', 'object_detection')
                    AND ma.value_text IN ({phs})
                )""")

        if selected_possible_species_group:
            params["ps_group"] = selected_possible_species_group
            where.append("""
                EXISTS (
                    SELECT 1 FROM model_annotations ma
                    JOIN species s ON s.scientific_name = ma.value_text
                    WHERE ma.video_id = v.video_id
                    AND ma.annotation_type IN ('species', 'object_detection')
                    AND (s.group_en = :ps_group OR s.group_fr = :ps_group)
                )""")

        if selected_species_group:
            params["sp_group"] = selected_species_group
            where.append("""
                EXISTS (
                    SELECT 1 FROM individual_observations io
                    JOIN species s ON s.id = io.species_id
                    WHERE io.video_id = v.video_id
                    AND (s.group_en = :sp_group OR s.group_fr = :sp_group)
                )""")

        if selected_manual_blank == "Blank":
            where.append(
                "EXISTS (SELECT 1 FROM video_labels vl2 WHERE vl2.video_id = v.video_id AND vl2.is_blank = 1)"
            )
        elif selected_manual_blank == "Non-Blank":
            where.append(
                "EXISTS (SELECT 1 FROM video_labels vl2 WHERE vl2.video_id = v.video_id AND vl2.is_blank = 0)"
            )
        elif selected_manual_blank == "Unlabeled":
            where.append(
                "NOT EXISTS (SELECT 1 FROM video_labels vl2 WHERE vl2.video_id = v.video_id AND vl2.is_blank IS NOT NULL)"
            )

        if selected_model_blank == "Blank":
            where.append("mb_f.result = 'blank'")
        elif selected_model_blank == "Non-Blank":
            where.append("mb_f.result = 'non_blank'")
        elif selected_model_blank == "Unknown":
            where.append("mb_f.video_id IS NULL")

        if selected_behavior:
            phs = ", ".join(f":beh{i}" for i in range(len(selected_behavior)))
            for i, v in enumerate(selected_behavior):
                params[f"beh{i}"] = v
            where.append(f"""
                EXISTS (
                    SELECT 1 FROM observation_tags ot
                    JOIN behaviors b ON b.id = ot.behavior_id
                    WHERE ot.video_id = v.video_id AND b.key IN ({phs})
                )""")

        if selected_model_behavior:
            phs = ", ".join(f":mbeh{i}" for i in range(len(selected_model_behavior)))
            for i, v in enumerate(selected_model_behavior):
                params[f"mbeh{i}"] = v
            where.append(f"""
                EXISTS (
                    SELECT 1 FROM model_annotations ma
                    WHERE ma.video_id = v.video_id
                    AND ma.annotation_type = 'behavior'
                    AND ma.value_text IN ({phs})
                )""")

        if web_safe_only:
            where.append("v.is_web_safe = 1")

        if selected_needs_review == "Needs Review":
            where.append("nr.needs_review_flag = 1")
        elif selected_needs_review == "No Review":
            where.append("nr.needs_review_flag = 0")

        if selected_annotation_status == "Annotated":
            where.append(f"""
                (EXISTS (
                    SELECT 1 FROM video_labels vl2
                    WHERE vl2.video_id = v.video_id AND vl2.is_blank IS NOT NULL
                ) OR {reference_video_sql()})""")
        elif selected_annotation_status == "Not Annotated":
            where.append("""
                NOT EXISTS (
                    SELECT 1 FROM video_labels vl2
                    WHERE vl2.video_id = v.video_id
                    AND (vl2.is_blank IS NOT NULL OR vl2.review_later = 1)
                )""")
            where.append(f"NOT {reference_video_sql()}")
        if selected_is_review_later:
            where.append(
                "EXISTS (SELECT 1 FROM video_labels vl2 WHERE vl2.video_id = v.video_id AND vl2.review_later = 1)"
            )

        if selected_annotator:
            phs = ", ".join(f":ann{i}" for i in range(len(selected_annotator)))
            for i, v in enumerate(selected_annotator):
                params[f"ann{i}"] = v
            where.append(f"""
                (
                    EXISTS (
                        SELECT 1 FROM individual_observations io
                        WHERE io.video_id = v.video_id AND io.labeled_by IN ({phs})
                    )
                    OR EXISTS (
                        SELECT 1 FROM video_labels vl2
                        WHERE vl2.video_id = v.video_id AND vl2.labeled_by IN ({phs})
                    )
                )""")

        if selected_multiple_annotators:
            where.append("""
                (
                    SELECT COUNT(DISTINCT labeled_by)
                    FROM individual_observations io
                    WHERE io.video_id = v.video_id AND io.labeled_by IS NOT NULL
                ) > 1""")

        if assigned_to_filter:
            params["assigned_to"] = assigned_to_filter
            where.append("""
                EXISTS (
                    SELECT 1 FROM video_assignments va
                    WHERE va.video_id = v.video_id AND va.assigned_to = :assigned_to
                )""")

        if assigned_to_ids is not None:
            if not assigned_to_ids:
                return []
            placeholders = ", ".join(f":assigned_id{i}" for i in range(len(assigned_to_ids)))
            for i, assigned_to_id in enumerate(sorted(assigned_to_ids)):
                params[f"assigned_id{i}"] = assigned_to_id
            where.append(f"""
                EXISTS (
                    SELECT 1 FROM video_assignments va
                    WHERE va.video_id = v.video_id AND va.assigned_to IN ({placeholders})
                )""")

        if selected_tags:
            for i, v in enumerate(selected_tags):
                params[f"tag{i}"] = v
                where.append(f"""
                EXISTS (
                    SELECT 1 FROM video_tags vt
                    JOIN tags t ON t.id = vt.tag_id
                    WHERE vt.video_id = v.video_id AND t.key = :tag{i}
                )""")

        if selected_sort == "camera":
            camera_order = (
                f"{VIDEO_CAMERA_LABEL_SQL} {sort_dir}, " if selected_camera == "All" else ""
            )
            order_by = f"ORDER BY {camera_order}v.created_at ASC NULLS LAST"
        elif selected_sort == "unreviewed_first":
            order_by = f"""ORDER BY
                CASE WHEN {reference_video_sql()} OR EXISTS (
                    SELECT 1 FROM video_labels vl2
                    WHERE vl2.video_id = v.video_id AND vl2.is_blank IS NOT NULL
                ) THEN 1 ELSE 0 END {sort_dir_inv},
                v.video_path ASC"""
        elif selected_sort == "blank_prob":
            ctes.append(f"""
            blank_max_prob AS (
                SELECT video_id,
                    MAX(CASE
                        WHEN LOWER(TRIM(value_text)) = 'blank' THEN probability
                        WHEN LOWER(TRIM(value_text)) = 'non_blank' THEN 1.0 - probability
                        WHEN value_text IS NULL OR TRIM(value_text) = '' THEN probability
                        ELSE NULL
                    END) AS max_blank_prob
                FROM model_annotations
                WHERE annotation_type = 'blank_non_blank'
                {ma_project_filter}
                GROUP BY video_id
            )""")
            joins.append("LEFT JOIN blank_max_prob bmp ON bmp.video_id = v.video_id")
            order_by = f"ORDER BY bmp.max_blank_prob {sort_dir} NULLS LAST, v.video_path ASC"
        elif selected_sort == "species_prob":
            species_sort_filter = (
                selected_possible_species[0]
                if selected_possible_species
                else selected_species[0]
                if selected_species
                else None
            )
            if species_sort_filter is not None:
                params["species_sort_val"] = species_sort_filter
                ctes.append(f"""
            species_max_prob AS (
                SELECT video_id, SUM(COALESCE(probability, 0)) AS max_species_prob
                FROM model_annotations
                WHERE annotation_type IN ('species', 'object_detection')
                AND value_text = :species_sort_val {ma_project_filter}
                GROUP BY video_id
            )""")
            else:
                ctes.append(f"""
            species_max_prob AS (
                SELECT video_id, MAX(prob_sum) AS max_species_prob
                FROM (
                    SELECT video_id, SUM(COALESCE(probability, 0)) AS prob_sum
                    FROM model_annotations
                    WHERE annotation_type IN ('species', 'object_detection') {ma_project_filter}
                    GROUP BY video_id, value_text
                ) _sp
                GROUP BY video_id
            )""")
            joins.append("LEFT JOIN species_max_prob smp ON smp.video_id = v.video_id")
            order_by = f"ORDER BY smp.max_species_prob {sort_dir} NULLS LAST, v.video_path ASC"
        elif selected_sort == "random":
            order_by = "ORDER BY RANDOM()"
        else:
            order_by = "ORDER BY v.video_path ASC"

        cte_sql = ("WITH " + ",\n".join(ctes)) if ctes else ""
        join_sql = "\n".join(joins)
        where_sql = ("WHERE " + "\nAND ".join(where)) if where else ""

        sql = text(f"""
            {cte_sql}
            SELECT v.video_id
            FROM videos v
            {join_sql}
            {where_sql}
            {order_by}
        """)

        with self.engine.connect() as conn:
            rows = pd.read_sql(sql, conn, params=params)

        return [] if rows.empty else rows["video_id"].astype(str).tolist()
