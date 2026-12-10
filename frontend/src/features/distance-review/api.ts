import type { Named } from "../../shared/dom";

export type TaskSummary = Named & {
  camera: string | null;
  species_id: string;
  species: string;
  species_fr?: string | null;
  scientific_name: string;
  status: "completed" | "in_progress" | "not_started";
};
export type Anchor = { x: number; y: number; width: number; height: number };
export type Frame = {
  id: string;
  distance_m: number;
  offset_ms: number;
  playback_offset_ms: number | null;
};
export type Reference = Named & { frames: Frame[] };
export type Individual = {
  id: string;
  individual_number: number;
  age: string | null;
  sex: string | null;
  tag_ids: string[];
  first_seen_offset_ms: number;
  first_seen_playback_ms: number | null;
  initial_carrier_individual_id: string | null;
  anchor_x: number | null;
  anchor_y: number | null;
  anchor_width: number | null;
  anchor_height: number | null;
  review_status: string;
  labeled_at: string | null;
  import_id: string | null;
};
export type Visibility = "individual absent" | "midpoint not visible";
export type Sample = {
  individual_id: string;
  offset_ms: number;
  distance_m: number | null;
  status: string;
  skip_reason: Visibility | null;
  behavior_ids: string[];
  reference_frame_id: string | null;
  display_reference_frame_id?: string | null;
  carried_by_individual_id: string | null;
  suggestion: {
    predicted_distance_m: number | null;
    skip_reason: Visibility | null;
    reference_frame_id: string | null;
  } | null;
};
export type Task = TaskSummary & {
  project_id: string;
  task: {
    id: string;
    video_id: string;
    source_count: number;
    completion_outcome: "present" | "absent" | null;
    alignment_mode: "exact" | "simplified" | "imported";
    opening_even_second: boolean;
    clock_anchor_playback_ms: number | null;
  };
  review: {
    recorded_start: string | null;
    clock_anchor_offset_ms?: number | null;
    clock_anchor_playback_ms?: number | null;
  } | null;
  revision: string;
  individuals: Individual[];
  active_individual_id: string | null;
  offsets: number[];
  playback_offsets: Record<string, number>;
  camera_times: Record<string, string>;
  video_created_at: string | null;
  references: Reference[];
  samples: Sample[];
  fps: number | null;
  duration: number | null;
};

export function taskUrl(taskId: string): string {
  return `/api/tasks/${encodeURIComponent(taskId)}`;
}

export function mediaUrl(taskId: string, mediaId: string): string {
  return `${taskUrl(taskId)}/media/${encodeURIComponent(mediaId)}`;
}
