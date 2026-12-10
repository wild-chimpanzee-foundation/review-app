import { request } from "../../shared/http";

type PackageInfoBase = {
  package_id: string;
  annotators: { id: string; label: string }[];
  local_annotators: { id: string; username: string }[];
};

export type PackageInfo = PackageInfoBase & (
  | {
    kind: "assignment";
    info: {
      roots: Record<string, string[]>;
      project_name: string;
      recipient: string;
      stage: string;
      video_count: number;
      reference_video_count: number;
    };
  }
  | {
    kind: "legacy";
    info: {
      species_count: number;
      tag_count: number;
      prediction_count: number;
      metadata_count: number;
      project_name?: string;
    };
  }
);

export type PackageRoots = {
  package_id: string;
  media_roots: Record<string, string>;
  project_name: string;
  local_recipient: string | null;
  annotator_map: Record<string, string>;
};

export type PackageOpenResult = {
  id: string;
  name: string;
  missing_video_ids?: string[];
  imported?: Record<string, { imported?: number; updated?: number; errors?: number }>;
};

export type PackageJob = {
  job_id: string;
  project_id: string;
  status: "running" | "complete" | "error";
  current: number;
  total: number;
  filename: string;
  result?: PackageOpenResult;
  error?: string;
};

type PackageJobStart = { job_id: string };
type PackageOpenPayload = PackageRoots & { allow_missing?: boolean };

function sendPackageRoots<T>(path: string, payload: PackageOpenPayload) {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function inspectProjectPackage(file: File): Promise<PackageInfo> {
  const data = new FormData();
  data.append("file", file);
  return request("/api/projects/package/inspect", { method: "POST", body: data });
}

export function previewAssignmentPackage(payload: PackageRoots): Promise<{ missing_roots: string[] }> {
  return sendPackageRoots<{ missing_roots: string[] }>("/api/projects/package/assignment/preview", payload);
}

export function openLegacyPackage(payload: PackageRoots): Promise<PackageJobStart> {
  return sendPackageRoots<PackageJobStart>("/api/projects/package/legacy/open", payload);
}

export function openAssignmentPackage(
  payload: PackageRoots,
  allow_missing: boolean,
): Promise<PackageJobStart> {
  return sendPackageRoots<PackageJobStart>("/api/projects/package/assignment/open", { ...payload, allow_missing });
}

export function getPackageJob(jobId: string): Promise<PackageJob> {
  return request(`/api/projects/package/jobs/${encodeURIComponent(jobId)}`);
}
