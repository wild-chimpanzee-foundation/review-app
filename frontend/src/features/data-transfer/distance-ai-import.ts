import { showToast, showErrorToast } from "../../shared/toast";
import { request } from "../../shared/http";
import { field, text } from "../../shared/dialog";
import { t } from "../../shared/i18n";

const predictionColumns = [
  "prediction_id", "individual_id", "time_s", "predicted_distance_m",
  "suggested_reference_id", "mask_path",
] as const;
type Prediction = Record<typeof predictionColumns[number], string | number | null>;
type Counts = { references: number; individuals: number; predictions: number };
type Preview = Counts & {
  matched_videos: number;
  new_reference_frames: number;
  reused_reference_frames: number;
  scheduled_samples: number;
  inferred_absences: number;
  errors: string[];
  species_errors: string[];
  disabled_species: string[];
  missing_species_labels: unknown[];
  already_imported: boolean;
  replace_video_ids: string[];
  reference_overwrite_token: string | null;
  reference_conflicts: {
    video_path: string; distance_m: number; existing_time_s: number; imported_time_s: number;
    affected_samples: number; completed_reviews: { video_path: string; species: string }[];
  }[];
  sampling: { video_path: string; species: string; cadence_s: number; samples: number }[];
  preview: Prediction[];
};
type Run = { id: string; manifest: { source_id: string; run_id: string } };

function button(label: string) {
  const button = document.createElement("button");
  button.type = "button";
  button.dataset.i18n = label;
  button.textContent = t(label);
  return button;
}

function details(label: string) {
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  summary.dataset.i18n = label;
  summary.textContent = t(label);
  details.append(summary);
  return details;
}

function predictions(rows: Prediction[]) {
  const scroll = document.createElement("div");
  scroll.className = "distance-ai-table";
  const table = document.createElement("table");
  const header = table.createTHead().insertRow();
  for (const column of predictionColumns) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = column;
    header.append(cell);
  }
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const column of predictionColumns) tr.insertCell().textContent = String(row[column] ?? "");
  }
  scroll.append(table);
  return scroll;
}

export function setupDistanceAiImport(panel: HTMLElement) {
  const format = details("Package format and review behavior");
  format.append(
    text("Upload a distance-ai v1 ZIP with a manifest, reference frames, individuals, predictions, and optional COCO RLE masks."),
    text("The package keeps exact prediction times and fills review stops using the inferred cadence. Missing predictions suggest Absent until a reviewer confirms."),
  );
  const upload = document.createElement("input");
  upload.type = "file";
  upload.accept = ".zip";
  const controls = document.createElement("fieldset");
  const previewArea = document.createElement("div");
  previewArea.className = "distance-ai-preview";
  const saved = document.createElement("select");
  const view = button("View imported predictions");
  view.disabled = true;
  const savedContent = document.createElement("div");
  controls.append(field("Choose AI Distance ZIP", upload), previewArea,
    field("Imported AI Distance packages", saved), view, savedContent);
  panel.append(format, controls);

  let projectId = "";
  let file: File | undefined;
  let operation = new AbortController();
  const url = () => `/api/distance-ai-import/${encodeURIComponent(projectId)}`;

  function reset() {
    operation.abort();
    projectId = "";
    file = undefined;
    upload.value = "";
    controls.disabled = false;
    previewArea.replaceChildren();
    savedContent.replaceChildren();
    saved.replaceChildren();
    view.disabled = true;
    format.open = false;
    panel.hidden = true;
  }

  async function run(work: (signal: AbortSignal) => Promise<string | void>) {
    operation.abort();
    operation = new AbortController();
    const { signal } = operation;
    controls.disabled = true;
    const dismiss = showToast("Processing AI Distance package…", { duration: 0, signal });
    try {
      const message = await work(signal);
      if (!signal.aborted && message) showToast(message, { type: "success" });
    } catch (error) {
      if (!signal.aborted) showErrorToast(error);
    } finally {
      dismiss();
      if (!signal.aborted) controls.disabled = false;
    }
  }

  async function loadRuns(signal: AbortSignal, selected = saved.value) {
    const runs = await request<Run[]>(`${url()}/runs`, { signal });
    if (signal.aborted) return;
    saved.replaceChildren(new Option(t("Choose an imported package"), ""), ...runs.map(run =>
      new Option(`${run.manifest.source_id} · ${run.manifest.run_id}`, run.id)));
    if (runs.some(run => run.id === selected)) saved.value = selected;
    view.disabled = !saved.value;
  }

  function send<T>(action: string, signal: AbortSignal, form = new FormData()) {
    if (!file) throw new Error(t("Choose AI Distance ZIP"));
    form.set("file", file);
    return request<T>(`${url()}/${action}`, { method: "POST", body: form, signal });
  }

  async function refreshPreview(signal: AbortSignal, action = "preview") {
    const preview = await send<Preview>(action, signal);
    if (!signal.aborted) renderPreview(preview);
  }

  function renderPreview(preview: Preview) {
    const content = document.createElement("div");
    content.className = "distance-ai-preview";
    content.append(text("{references} references · {individuals} proposed individuals · {predictions} predictions", { references: preview.references, individuals: preview.individuals, predictions: preview.predictions }));
    if (preview.already_imported) {
      content.append(text("This package is already imported."));
    } else {
      content.append(
        text("Prepared frames: {new_reference_frames} new · {reused_reference_frames} reused · {matched_videos} matched videos", { new_reference_frames: preview.new_reference_frames, reused_reference_frames: preview.reused_reference_frames, matched_videos: preview.matched_videos }),
        text("Complete draft: {scheduled_samples} samples · {inferred_absences} Absent suggestions", { scheduled_samples: preview.scheduled_samples, inferred_absences: preview.inferred_absences }),
      );
    }
    function confirm(message: string) {
      const input = document.createElement("input");
      input.type = "checkbox";
      input.onchange = updateImportButton;
      const label = field(message, input);
      label.className = "distance-ai-confirm";
      label.prepend(input);
      content.append(label);
      return input;
    }

    const speciesErrors = new Set(preview.species_errors);
    const blockers = preview.errors.filter(error => !speciesErrors.has(error));
    if (blockers.length) {
      const issues = details("Import blockers");
      issues.open = true;
      for (const error of blockers.slice(0, 20)) {
        const row = document.createElement("p");
        row.textContent = error;
        issues.append(row);
      }
      if (blockers.length > 20) issues.append(text("{count} additional issues.", { count: blockers.length - 20 }));
      content.append(issues);
    }

    if (preview.disabled_species.length) {
      content.append(text("Species to enable: {species}", { species: preview.disabled_species.join(", ") }));
    }
    if (preview.missing_species_labels.length) {
      content.append(text("{count} missing Species labels", { count: preview.missing_species_labels.length }));
    }
    const prepare = speciesErrors.size
      ? confirm("Enable package species for Distance Review and accept any missing Species labels on import")
      : undefined;
    if (preview.missing_species_labels.length && !preview.disabled_species.length) {
      const accept = button("Accept missing species annotations");
      accept.onclick = () => void run(async signal => {
        await refreshPreview(signal, "accept-species");
        return "Missing Species annotations accepted.";
      });
      content.append(accept);
    }
    let replace: HTMLInputElement | undefined;
    if (preview.replace_video_ids.length) {
      content.append(text("Replacing untouched AI drafts affects {count} videos. Started or completed reviews are protected.", {
        count: preview.replace_video_ids.length,
      }));
      replace = confirm("Replace the untouched AI drafts with this package.");
    }
    let overwrite: HTMLInputElement | undefined;
    if (preview.reference_conflicts.length) {
      content.append(text("Overwriting replaces saved frames and masks, clears affected measurements and their behaviors and carrying links, and reopens affected reviews."));
      for (const conflict of preview.reference_conflicts) {
        content.append(text("{video_path} · {distance_m} m: saved {existing_time_s} s → package {imported_time_s} s · {affected_samples} saved measurements affected", { video_path: conflict.video_path, distance_m: conflict.distance_m, existing_time_s: conflict.existing_time_s, imported_time_s: conflict.imported_time_s, affected_samples: conflict.affected_samples }));
        for (const review of conflict.completed_reviews) content.append(text("Reopens completed review: {video_path} · {species}", review));
      }
      overwrite = confirm("Overwrite conflicting reference frames and clear their affected measurements");
    }

    const apply = button("Import AI Distance package");
    function updateImportButton() {
      apply.disabled = Boolean(blockers.length || (prepare && !prepare.checked)
        || (replace && !replace.checked) || (overwrite && !overwrite.checked));
    }
    updateImportButton();
    apply.onclick = () => {
      const form = new FormData();
      if (prepare?.checked) form.set("prepare_species", "true");
      if (replace?.checked) for (const id of preview.replace_video_ids) form.append("replace_video_ids", id);
      if (overwrite?.checked && preview.reference_overwrite_token) {
        form.set("reference_overwrite_token", preview.reference_overwrite_token);
      }
      void run(async signal => {
        let result: { import_id: string };
        try {
          result = await send("apply", signal, form);
        } catch (error) {
          if (!signal.aborted) {
            previewArea.replaceChildren();
            try { await refreshPreview(signal); } catch { /* Keep the original import error. */ }
          }
          throw error;
        }
        if (signal.aborted) return;
        renderPreview({ ...preview, already_imported: true, errors: [], species_errors: [],
          disabled_species: [], missing_species_labels: [], reference_conflicts: [], replace_video_ids: [] });
        await loadRuns(signal, result.import_id);
        return "AI Distance package imported as pending samples.";
      });
    };
    if (!preview.already_imported) content.append(apply);
    if (preview.sampling.length || preview.preview.length) {
      const schedules = details("Sampling and prediction details");
      if (preview.sampling.length > 20) schedules.append(text("Showing 20 of {count} video and species schedules.", {
        count: preview.sampling.length,
      }));
      for (const row of preview.sampling.slice(0, 20)) {
        schedules.append(text("{video_path} · {species} · inferred interval {cadence_s} s · {samples} stops", row));
      }
      if (preview.preview.length) schedules.append(predictions(preview.preview));
      content.append(schedules);
    }
    previewArea.replaceChildren(content);
  }

  upload.onchange = () => {
    file = upload.files?.[0];
    upload.value = "";
    previewArea.replaceChildren();
    if (!file) return;
    if (file.size > 32 * 1024 * 1024) {
      showToast("Choose a ZIP no larger than 32 MiB.", { type: "warning" });
      return;
    }
    void run(signal => refreshPreview(signal));
  };
  saved.onchange = () => {
    view.disabled = !saved.value;
    savedContent.replaceChildren();
  };
  view.onclick = () => void run(async signal => {
    savedContent.replaceChildren();
    const data = await request<Counts & { rows: Prediction[] }>(
      `${url()}/runs/${encodeURIComponent(saved.value)}`, { signal },
    );
    if (!signal.aborted) savedContent.append(
      text("{references} references · {individuals} proposed individuals · {predictions} predictions", { references: data.references, individuals: data.individuals, predictions: data.predictions }),
      text("Showing up to 100 original predictions."), predictions(data.rows),
    );
  });

  return { open(id: string) {
    reset();
    projectId = id;
    panel.hidden = false;
    void run(loadRuns);
  }, reset };
}
