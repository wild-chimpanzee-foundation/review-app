import { downloadFile, uploadFile } from "../../shared/http";

export type ModelImportPreview = {
  total_rows: number;
  valid_rows: number;
  invalid_rows: number;
  error_rows: { row_number: number; video_path?: string; error: string }[];
  errors_truncated: number;
  species_mappings: { original: string; mapped_to: string }[];
  unmapped_species: string[];
  species: Record<string, string>;
  match_stats: {
    total_rows: number;
    matched: number;
    matched_by_suffix: number;
    matched_by_cam_stem: number;
    matched_by_filename: number;
    unmatched: number;
    unmatched_sample: string[];
    ambiguous_paths: string[];
  } | null;
};

export type ModelImportOptions = {
  path_column?: string;
  annotation_mappings?: {
    model_name: string;
    annotation_type: string;
    value_col: string;
    prob_col: string;
    count_col: string;
  }[];
  filename_match?: boolean;
};

function uploadFields(
  projectId: string,
  mappings: Record<string, string>,
  options: ModelImportOptions,
) {
  return {
    project_id: projectId,
    species_mappings: JSON.stringify(mappings),
    path_column: options.path_column ?? "",
    annotation_mappings: JSON.stringify(options.annotation_mappings ?? []),
    filename_match: String(options.filename_match ?? false),
  };
}

export function downloadModelImportTemplate(projectId: string): Promise<void> {
  return downloadFile(`/api/model-import/template?project_id=${encodeURIComponent(projectId)}`);
}

export function previewModelImport(
  projectId: string,
  file: File,
  mappings: Record<string, string> = {},
  options: ModelImportOptions = {},
): Promise<ModelImportPreview> {
  return uploadFile("/api/model-import/preview", file, {
    fields: uploadFields(projectId, mappings, options),
  });
}

export function importModelAnnotations(
  projectId: string,
  file: File,
  mappings: Record<string, string> = {},
  options: ModelImportOptions = {},
): Promise<{ imported: number; invalid_rows: number }> {
  return uploadFile("/api/model-import", file, {
    fields: uploadFields(projectId, mappings, options),
  });
}
