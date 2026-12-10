import { downloadFile, request } from "../../shared/http";

export type ResultsExportFormat = "manual" | "ai";
export type CollectionImportResult = { name: string; species_count: number };

export type AssignmentSummary = {
  annotator_id: string;
  username: string;
  cameras: number;
  video_count: number;
  hours: number;
  labeled: number;
  blank: number;
  non_blank: number;
  distance_total: number;
  distance_completed: number;
};

export type AssignmentBinding = {
  id: string;
  role: string;
  stage: string;
  recipient: string;
  recipient_id: string | null;
  assignment_reference: string;
  target_species: string | null;
  video_count: number;
  media_count: number;
  reference_video_count: number;
  hours: number;
};

export function getAssignmentSummary(projectId: string, signal: AbortSignal) {
  return request<{ workload: AssignmentSummary[]; assignments: AssignmentBinding[] }>(`/api/overview/${encodeURIComponent(projectId)}/assignments?include_bindings=1`, { signal });
}

export type PreparationOptions = {
  recipients: { id: string; username: string }[];
  can_add_recipient: boolean;
  species_groups: { id: string; label: string; video_ids: string[]; recipient_id: string | null; recipient: string | null; workload: { video_count: number; camera_count: number; hours: number; duration_count: number } }[];
  clear_video_ids: string[];
  distance_species: { scientific_name: string; species_id: string; label: string }[];
};
const assignmentBase = (projectId: string) => `/api/overview/${encodeURIComponent(projectId)}/assignments`;
export function getPreparationOptions(projectId: string, signal: AbortSignal) {
  return request<PreparationOptions>(`${assignmentBase(projectId)}/preparation-options`, { signal });
}
export function distributeAssignments(projectId: string, recipients: string[], signal: AbortSignal) {
  return request<{ mapping: Record<string, string[]>; chunks: { chunk_id: string; label: string; video_ids: string[]; hours: number; video_count: number }[] }>(`${assignmentBase(projectId)}/auto-distribute`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ recipients }), signal });
}
export function addAssignmentRecipient(projectId: string, name: string, signal: AbortSignal) {
  return request<{ name: string; username: string }>(`${assignmentBase(projectId)}/recipients`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }), signal });
}
export function previewAssignmentDistance(projectId: string, target_species: string, start_time: string | null, end_time: string | null, signal: AbortSignal) {
  return request<{ videos: { video_id: string; video_path: string; camera_id: string | null; recorded_start: string | null; is_missing: boolean }[]; unknown_time_count: number; unresolved_camera_count: number }>(`${assignmentBase(projectId)}/distance-selection`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ target_species, start_time, end_time }), signal });
}
export function prepareAssignments(projectId: string, requests: { stage: string; recipient: string; video_ids: string[]; target_species?: string | null; start_time?: string | null; end_time?: string | null }[], clear_video_ids: string[], signal: AbortSignal) {
  return request<{ outcomes: { ok: boolean; status?: number; id?: string; assignment_id?: string; stage?: string; recipient?: string; video_count?: number; missing_video_ids?: string[]; error?: string }[] }>(`${assignmentBase(projectId)}/prepare`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ requests, clear_video_ids }), signal });
}
export function downloadPreparedPackages(projectId: string, assignment_ids: string[], signal?: AbortSignal) {
  return downloadFile(`${assignmentBase(projectId)}/packages`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ assignment_ids }), signal });
}

export function downloadAssignmentPackage(projectId: string, assignmentId: string, signal?: AbortSignal) {
  return downloadFile(`/api/overview/${encodeURIComponent(projectId)}/assignments/${encodeURIComponent(assignmentId)}/package`, { signal });
}

export function downloadResultsExport(projectId: string, format: ResultsExportFormat, signal?: AbortSignal): Promise<void> {
  const project = encodeURIComponent(projectId);
  return downloadFile(`/api/overview/${project}/export?format=${format}`, { signal });
}

export function downloadAssignmentReturn(projectId: string): Promise<void> {
  return downloadFile(`/api/overview/${encodeURIComponent(projectId)}/assignment-return`);
}

export function importSpeciesCollection(name: string, csv: string): Promise<CollectionImportResult> {
  return request("/api/settings/collections/import", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, csv }),
  });
}

export function downloadSpeciesCollectionTemplate(): void {
  const template = "scientific_name;english_name;french_name;group_en;group_fr;IUCN\n";
  const url = URL.createObjectURL(new Blob([template], { type: "text/csv" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = "collection_template.csv";
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

type DistanceExportTask = {
  task_id: string;
  video_path: string;
  recorded_start: string | null;
  completion_outcome: string | null;
  is_missing: boolean;
  error: string | null;
};

function distanceExportUrl(projectId: string): string {
  return `/api/overview/${encodeURIComponent(projectId)}/distance-export`;
}

export function distanceExportSpecies(projectId: string, lang: string, signal: AbortSignal) {
  return request<Record<string, string>>(`${distanceExportUrl(projectId)}/species?lang=${lang}`, { signal });
}

export function previewDistanceExport(
  projectId: string, speciesId: string, start: string, end: string, signal: AbortSignal,
) {
  const params = new URLSearchParams({ species_id: speciesId });
  if (start) params.set("start_time", start);
  if (end) params.set("end_time", end);
  return request<{ tasks: DistanceExportTask[]; unknown_time: DistanceExportTask[] }>(
    `${distanceExportUrl(projectId)}/preview?${params}`, { signal },
  );
}

export function downloadDistanceExport(projectId: string, taskIds: string[], signal: AbortSignal) {
  return downloadFile(distanceExportUrl(projectId), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ task_ids: taskIds }),
    signal,
  });
}

export function previewAssignmentReturn(projectId: string, file: File, policy: "keep_existing" | "use_imported", signal: AbortSignal) {
  const body = new FormData();
  body.set("file", file);
  body.set("policy", policy);
  return request<Record<string, unknown>>(`/api/overview/${encodeURIComponent(projectId)}/assignments/return/preview`, {
    method: "POST", body, signal,
  });
}

export function acceptAssignmentReturn(projectId: string, file: File, policy: "keep_existing" | "use_imported", previewToken: string, signal: AbortSignal) {
  const body = new FormData();
  body.set("file", file);
  body.set("policy", policy);
  body.set("preview_token", previewToken);
  return request<Record<string, unknown>>(`/api/overview/${encodeURIComponent(projectId)}/assignments/return/accept`, {
    method: "POST", body, signal,
  });
}
