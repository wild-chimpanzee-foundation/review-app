from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import Connection, text

from review_app.backend.provider.base import ProviderBase
from review_app.backend.utils import bind_id_list

logger = logging.getLogger(__name__)


def custom_tag_key(name_en: str, name_fr: str | None = None) -> str:
    key_source = name_en.strip() or (name_fr.strip() if name_fr else "")
    key = re.sub(r"[^a-z0-9_]", "", key_source.lower().replace(" ", "_").replace("-", "_"))
    if not key:
        raise ValueError(f"Cannot derive a valid key from tag names: {name_en!r}, {name_fr!r}")
    return key


class TagMixin(ProviderBase):
    """Tag management. Requires self.engine."""

    def _ensure_reference_video_tag(self) -> None:
        """Ensure built-ins and individual-tag eligibility on fresh and upgraded databases."""
        with self.engine.begin() as conn:
            for key, name_en, name_fr, color, icon in (
                ("reference_video", "Reference Video", "Vidéo de référence", "indigo", "bookmark"),
                ("injured", "Injured", "Animal blessé", "red", "healing"),
                ("disease", "Disease", "Animal malade", "deep-orange", "sick"),
            ):
                conn.execute(
                    text(
                        "INSERT OR IGNORE INTO tags "
                        "(id, key, name_en, name_fr, color, icon, is_custom, video_eligible, "
                        "species_individual_eligible, distance_individual_eligible) "
                        "VALUES (:id, :key, :name_en, :name_fr, :color, :icon, 0, 1, :species, :distance)"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "key": key,
                        "name_en": name_en,
                        "name_fr": name_fr,
                        "color": color,
                        "icon": icon,
                        "species": key in {"injured", "disease"},
                        "distance": key in {"injured", "disease"},
                    },
                )
            conn.execute(
                text(
                    "UPDATE tags SET individual_eligible = 1 "
                    "WHERE is_custom = 0 AND key IN ('injured', 'disease')"
                )
            )
            # These legacy custom tags describe video/import metadata, not animals.
            # Older databases used to make every existing custom tag eligible.
            conn.execute(
                text(
                    "UPDATE tags SET individual_eligible = 0 "
                    "WHERE lower(trim(key)) IN ('comments', 'import_tags')"
                )
            )

    def get_all_tags(self) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT id, key, name_en, name_fr, color, icon, is_custom, "
                    "individual_eligible, video_eligible, species_individual_eligible, "
                    "distance_individual_eligible FROM tags ORDER BY is_custom, key"
                )
            ).fetchall()
        return [
            {
                "id": r[0],
                "key": r[1],
                "name_en": r[2],
                "name_fr": r[3],
                "color": r[4],
                "icon": r[5],
                "is_custom": bool(r[6]),
                "individual_eligible": bool(r[9] or r[10]),
                "video_eligible": bool(r[8]),
                "species_individual_eligible": bool(r[9]),
                "distance_individual_eligible": bool(r[10]),
            }
            for r in rows
        ]

    def get_video_tags(self, video_id: str) -> list[str]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT t.key FROM video_tags vt "
                    "JOIN tags t ON t.id = vt.tag_id "
                    "WHERE vt.video_id = :vid"
                ),
                {"vid": video_id},
            ).fetchall()
        return [r[0] for r in rows]

    def set_video_tag(
        self, video_id: str, tag_key: str, present: bool, tagged_by: str | None = None
    ) -> bool:
        """Set video tag membership to a desired state without changing existing attribution."""
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        with self.engine.begin() as conn:
            tag_row = conn.execute(
                text("SELECT id, video_eligible FROM tags WHERE key = :k"), {"k": tag_key}
            ).fetchone()
            if tag_row is None:
                raise ValueError(f"Unknown tag key: {tag_key!r}")
            tag_id = tag_row[0]
            existing = conn.execute(
                text("SELECT 1 FROM video_tags WHERE video_id = :vid AND tag_id = :tid"),
                {"vid": video_id, "tid": tag_id},
            ).fetchone()
            if present and not tag_row[1]:
                raise ValueError(f"Tag is not available for videos: {tag_key!r}")
            if present and existing is None:
                conn.execute(
                    text(
                        "INSERT INTO video_tags (video_id, tag_id, tagged_by, tagged_at) "
                        "VALUES (:vid, :tid, :by, :at)"
                    ),
                    {"vid": video_id, "tid": tag_id, "by": tagged_by, "at": now},
                )
                logger.debug("Added tag %s to video %s", tag_key, video_id)
            elif not present and existing is not None:
                conn.execute(
                    text("DELETE FROM video_tags WHERE video_id = :vid AND tag_id = :tid"),
                    {"vid": video_id, "tid": tag_id},
                )
                logger.debug("Removed tag %s from video %s", tag_key, video_id)
            return present

    def toggle_video_tag(self, video_id: str, tag_key: str, tagged_by: str | None = None) -> bool:
        """Toggle a tag for legacy desktop callers."""
        return self.set_video_tag(
            video_id, tag_key, tag_key not in self.get_video_tags(video_id), tagged_by
        )

    def create_custom_tag(
        self,
        name_en: str = "",
        color: str | None = None,
        name_fr: str | None = None,
        *,
        icon: str | None = None,
        video_eligible: bool = True,
        species_individual_eligible: bool = False,
        distance_individual_eligible: bool = False,
    ) -> str:
        """Create a custom tag if it doesn't exist yet. Returns the tag key."""
        key = custom_tag_key(name_en, name_fr)
        if not (video_eligible or species_individual_eligible or distance_individual_eligible):
            raise ValueError("A custom tag must be available in at least one scope")
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tags (id, key, name_en, name_fr, color, icon, is_custom, "
                    "individual_eligible, video_eligible, species_individual_eligible, "
                    "distance_individual_eligible) "
                    "VALUES (:id, :key, :name_en, :name_fr, :color, :icon, 1, :individual, "
                    ":video, :species, :distance) ON CONFLICT(key) DO NOTHING"
                ),
                {
                    "id": str(uuid.uuid4()),
                    "key": key,
                    "name_en": name_en.strip() or None,
                    "name_fr": (name_fr or "").strip() or None,
                    "color": color,
                    "icon": (icon or "").strip() or None,
                    "individual": bool(
                        species_individual_eligible or distance_individual_eligible
                    ),
                    "video": bool(video_eligible),
                    "species": bool(species_individual_eligible),
                    "distance": bool(distance_individual_eligible),
                },
            )
        return key

    @staticmethod
    def _insert_custom_tag(
        conn: Connection,
        key: str,
        name_en: str,
        color: str | None = None,
        name_fr: str | None = None,
    ) -> None:
        result = conn.execute(
            text(
                "INSERT INTO tags (id, key, name_en, name_fr, color, is_custom, individual_eligible, "
                "video_eligible, species_individual_eligible, distance_individual_eligible) "
                "VALUES (:id, :key, :name_en, :name_fr, :color, 1, 0, 1, 0, 0) "
                "ON CONFLICT(key) DO NOTHING"
            ),
            {
                "id": str(uuid.uuid4()),
                "key": key,
                "name_en": name_en.strip() or None,
                "name_fr": (name_fr or "").strip() or None,
                "color": color,
            },
        )
        if result.rowcount:
            logger.info("Created custom tag: key=%s name=%s color=%s", key, name_en.strip(), color)

    def update_tag_names(self, key: str, name_en: str, name_fr: str | None = None) -> None:
        name_fr_val = name_fr.strip() if name_fr and name_fr.strip() else None
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE tags SET name_en = :name_en, name_fr = :name_fr "
                    "WHERE key = :key AND is_custom = 1"
                ),
                {"name_en": name_en.strip(), "name_fr": name_fr_val, "key": key},
            )

    def update_tag_color(self, key: str, color: str | None) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE tags SET color = :color WHERE key = :key AND is_custom = 1"),
                {"color": color, "key": key},
            )

    def set_tag_individual_eligibility(self, key: str, eligible: bool) -> None:
        """Set both individual scopes for older callers and package formats."""
        with self.engine.begin() as conn:
            result = conn.execute(
                text(
                    "UPDATE tags SET individual_eligible = :eligible, "
                    "species_individual_eligible = :eligible, "
                    "distance_individual_eligible = :eligible "
                    "WHERE key = :key AND is_custom = 1"
                ),
                {"eligible": bool(eligible), "key": key},
            )
            if not result.rowcount:
                raise ValueError("Custom tag not found")

    def set_tag_scopes(
        self,
        key: str,
        *,
        video_eligible: bool,
        species_individual_eligible: bool,
        distance_individual_eligible: bool,
    ) -> None:
        """Set the independent review scopes available for a custom tag."""
        with self.engine.begin() as conn:
            result = conn.execute(
                text(
                    "UPDATE tags SET video_eligible = :video, "
                    "species_individual_eligible = :species, "
                    "distance_individual_eligible = :distance, "
                    "individual_eligible = (:species OR :distance) "
                    "WHERE key = :key AND is_custom = 1"
                ),
                {
                    "key": key,
                    "video": bool(video_eligible),
                    "species": bool(species_individual_eligible),
                    "distance": bool(distance_individual_eligible),
                },
            )
            if not result.rowcount:
                raise ValueError("Custom tag not found")

    def set_video_tags(self, video_id: str, tag_keys: list[str], append: bool = False) -> None:
        """Apply tag_keys to video_id.

        override mode (append=False): clears all existing tags for the video first.
        append mode: adds only tags not already present; never removes existing tags.
        Unknown keys (not in DB) are skipped with a warning.
        """
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        with self.engine.begin() as conn:
            known = {r[0]: r[1] for r in conn.execute(text("SELECT key, id FROM tags")).fetchall()}
            valid_ids = []
            for key in tag_keys:
                if key in known:
                    valid_ids.append(known[key])
                else:
                    logger.warning("set_video_tags: unknown tag key %r — skipped", key)

            if not append:
                conn.execute(
                    text("DELETE FROM video_tags WHERE video_id = :vid"), {"vid": video_id}
                )
                for tag_id in valid_ids:
                    conn.execute(
                        text(
                            "INSERT INTO video_tags (video_id, tag_id, tagged_by, tagged_at) "
                            "VALUES (:vid, :tid, NULL, :at)"
                        ),
                        {"vid": video_id, "tid": tag_id, "at": now},
                    )
            else:
                existing = {
                    r[0]
                    for r in conn.execute(
                        text("SELECT tag_id FROM video_tags WHERE video_id = :vid"),
                        {"vid": video_id},
                    ).fetchall()
                }
                for tag_id in valid_ids:
                    if tag_id not in existing:
                        conn.execute(
                            text(
                                "INSERT INTO video_tags (video_id, tag_id, tagged_by, tagged_at) "
                                "VALUES (:vid, :tid, NULL, :at)"
                            ),
                            {"vid": video_id, "tid": tag_id, "at": now},
                        )

    def set_video_tags_bulk(
        self, conn, tags_by_video: dict[str, list[str]], append: bool = False
    ) -> None:
        """Batch set_video_tags inside the caller's transaction — same per-video semantics.

        override mode (append=False): clears each listed video's tags first.
        append mode: adds only tags not already present; never removes existing tags.
        Unknown keys (not in DB) are skipped with a warning. Videos not listed in
        tags_by_video are never touched.
        """
        if not tags_by_video:
            return
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        known = {r[0]: r[1] for r in conn.execute(text("SELECT key, id FROM tags")).fetchall()}
        valid_by_video: dict[str, list[str]] = {}
        for video_id, keys in tags_by_video.items():
            valid_ids = []
            for key in keys:
                if key in known:
                    valid_ids.append(known[key])
                else:
                    logger.warning("set_video_tags: unknown tag key %r — skipped", key)
            valid_by_video[video_id] = valid_ids

        params: dict = {}
        id_list = bind_id_list(params, "vids", list(valid_by_video))
        if not append:
            conn.execute(text(f"DELETE FROM video_tags WHERE video_id IN {id_list}"), params)
            rows = [
                {"vid": vid, "tid": tid, "at": now}
                for vid, tag_ids in valid_by_video.items()
                for tid in tag_ids
            ]
        else:
            existing = {
                (vid, tid)
                for vid, tid in conn.execute(
                    text(f"SELECT video_id, tag_id FROM video_tags WHERE video_id IN {id_list}"),
                    params,
                )
            }
            rows = [
                {"vid": vid, "tid": tid, "at": now}
                for vid, tag_ids in valid_by_video.items()
                for tid in tag_ids
                if (vid, tid) not in existing
            ]
        if rows:
            conn.execute(
                text(
                    "INSERT INTO video_tags (video_id, tag_id, tagged_by, tagged_at) "
                    "VALUES (:vid, :tid, NULL, :at)"
                ),
                rows,
            )

    def export_tags_csv(self) -> str:
        """Export custom tags, including individual-vocabulary eligibility."""
        import csv
        import io

        tags = [t for t in self.get_all_tags() if t["is_custom"]]
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "key",
                "name_en",
                "name_fr",
                "color",
                "icon",
                "video_eligible",
                "species_individual_eligible",
                "distance_individual_eligible",
            ]
        )
        for tag in tags:
            writer.writerow(
                [
                    tag.get("key") or "",
                    tag.get("name_en") or "",
                    tag.get("name_fr") or "",
                    tag.get("color") or "",
                    tag.get("icon") or "",
                    "true" if tag["video_eligible"] else "false",
                    "true" if tag["species_individual_eligible"] else "false",
                    "true" if tag["distance_individual_eligible"] else "false",
                ]
            )
        return buf.getvalue()

    def import_tags_from_csv(self, content: str) -> int:
        """Import custom tags from a CSV string. Idempotent upsert by key.
        Returns the number of tags imported."""
        import csv
        import io

        reader = csv.DictReader(io.StringIO(content))
        fields = set(reader.fieldnames or [])
        scoped_columns = {
            "video_eligible",
            "species_individual_eligible",
            "distance_individual_eligible",
        }
        has_legacy_column = "individual_eligible" in fields
        has_scope_data = bool(fields & scoped_columns) or has_legacy_column
        count = 0
        for row in reader:
            key = (row.get("key") or "").strip()
            name_en = (row.get("name_en") or "").strip()
            name_fr = (row.get("name_fr") or "").strip() or None
            color = (row.get("color") or "").strip() or None
            icon = (row.get("icon") or "").strip() or None

            def read_flag(column: str, default: bool) -> bool:
                raw = (row.get(column) or "").strip().lower()
                if not raw:
                    return default
                if raw not in {"true", "false", "1", "0"}:
                    raise ValueError(
                        f"Invalid {column} value on CSV row {reader.line_num}: "
                        f"{raw!r} (expected true/false or 1/0)"
                    )
                return raw in {"true", "1"}

            legacy_eligible = (
                read_flag("individual_eligible", False) if has_legacy_column else False
            )
            video_eligible = read_flag("video_eligible", True)
            species_eligible = read_flag("species_individual_eligible", legacy_eligible)
            distance_eligible = read_flag("distance_individual_eligible", legacy_eligible)
            legacy_eligible = species_eligible or distance_eligible
            if not key or not name_en:
                continue
            with self.engine.begin() as conn:
                existing = conn.execute(
                    text("SELECT id, is_custom FROM tags WHERE key = :k"), {"k": key}
                ).fetchone()
                if existing is None:
                    conn.execute(
                        text(
                            "INSERT INTO tags (id, key, name_en, name_fr, color, icon, is_custom, "
                            "individual_eligible, video_eligible, species_individual_eligible, "
                            "distance_individual_eligible) VALUES (:id, :key, :name_en, :name_fr, "
                            ":color, :icon, 1, :legacy, :video, :species, :distance)"
                        ),
                        {
                            "id": str(uuid.uuid4()),
                            "key": key,
                            "name_en": name_en,
                            "name_fr": name_fr,
                            "color": color,
                            "icon": icon,
                            "legacy": legacy_eligible,
                            "video": video_eligible,
                            "species": species_eligible,
                            "distance": distance_eligible,
                        },
                    )
                else:
                    scope_sql = (
                        ", individual_eligible = :legacy, video_eligible = :video, "
                        "species_individual_eligible = :species, "
                        "distance_individual_eligible = :distance"
                        if has_scope_data
                        else ""
                    )
                    conn.execute(
                        text(
                            "UPDATE tags SET name_en = :name_en, name_fr = :name_fr, "
                            "color = :color, icon = :icon"
                            f"{scope_sql} WHERE key = :key AND is_custom = 1"
                        ),
                        {
                            "key": key,
                            "name_en": name_en,
                            "name_fr": name_fr,
                            "color": color,
                            "icon": icon,
                            "legacy": legacy_eligible,
                            "video": video_eligible,
                            "species": species_eligible,
                            "distance": distance_eligible,
                        },
                    )
            count += 1
        return count

    def delete_custom_tag(self, key: str) -> None:
        with self.engine.begin() as conn:
            tag_row = conn.execute(
                text("SELECT id FROM tags WHERE key = :k AND is_custom = 1"), {"k": key}
            ).fetchone()
            if tag_row is None:
                return
            # Removing an individual attribute is a Distance review edit. Reopen
            # explicit video completion in the same transaction as the deletion.
            conn.execute(
                text(
                    "UPDATE distance_review_tasks SET completed_by = NULL, completed_at = NULL, "
                    "completion_outcome = NULL WHERE id IN ("
                    "SELECT di.task_id FROM distance_individual_tags dit "
                    "JOIN distance_individuals di ON di.id = dit.individual_id "
                    "WHERE dit.tag_id = :tid)"
                ),
                {"tid": tag_row[0]},
            )
            conn.execute(text("DELETE FROM video_tags WHERE tag_id = :tid"), {"tid": tag_row[0]})
            conn.execute(text("DELETE FROM tags WHERE id = :tid"), {"tid": tag_row[0]})
        logger.info("Deleted custom tag: key=%s", key)
