import { showToast, showErrorToast } from "../../shared/toast";
import { downloadFile, uploadFile } from "../../shared/http";
import { field, text } from "../../shared/dialog";
import { t } from "../../shared/i18n";

const fields = [
  ["folder_col", "Folder column"],
  ["file_col", "Filename column"],
  ["datetime_col", "Recording time column"],
  ["lat_col", "Latitude or northing column"],
  ["lon_col", "Longitude or easting column"],
] as const;

export function setupMetadataImport(container: HTMLElement) {
  const upload = document.createElement("input");
  upload.type = "file";
  upload.accept = ".csv,.tsv,.txt";
  const mapping = document.createElement("div");
  mapping.className = "metadata-mapping";
  const selects = fields.map(([name, label]) => {
    const select = document.createElement("select");
    select.name = name;
    mapping.append(field(label, select));
    return select;
  });
  const epsg = document.createElement("input");
  epsg.type = "number";
  epsg.min = "1";
  epsg.step = "1";
  const makeButton = (label: string) => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.i18n = label;
    button.textContent = t(label);
    return button;
  };
  const template = makeButton("Download template");
  const preview = makeButton("Preview video matches");
  const apply = makeButton("Import metadata");
  const results = document.createElement("div");
  const actions = document.createElement("div");
  actions.className = "overview-actions";
  actions.append(preview, apply);
  mapping.append(field("Source EPSG code (optional)", epsg),
    text("Leave blank for WGS84 coordinates."), actions);
  container.append(field("Video metadata CSV", upload), template, mapping, results);

  let projectId = "";
  let file: File | undefined;
  let operation = new AbortController();
  let validated = false;
  let templateRequest: AbortController | undefined;

  function resetResults() {
    operation.abort();
    validated = false;
    results.replaceChildren();
    apply.disabled = true;
    preview.disabled = false;
  }

  function reset(id = "") {
    resetResults();
    templateRequest?.abort();
    for (const select of selects) select.disabled = false;
    epsg.disabled = false;
    container.hidden = true;
    projectId = id;
    file = undefined;
    upload.disabled = false;
    upload.value = "";
    mapping.hidden = true;
    epsg.value = "";
  }

  async function run(action: "inspect" | "preview" | "apply") {
    const selectedFile = file;
    if (!selectedFile || !projectId) return;
    operation.abort();
    operation = new AbortController();
    const { signal } = operation;
    const url = `/api/metadata-import/${encodeURIComponent(projectId)}`;
    const uploadFields = Object.fromEntries(selects.map(select => [select.name, select.value]));
    if (epsg.value) uploadFields.source_epsg = epsg.value;
    const dismiss = showToast("Processing metadata…", { duration: 0, signal });
    upload.disabled = preview.disabled = apply.disabled = true;
    if (action === "apply") {
      for (const select of selects) select.disabled = true;
      epsg.disabled = true;
    }
    const send = <T>(step: string) => uploadFile<T>(`${url}/${step}`, selectedFile, {
      fields: uploadFields, signal,
    });
    try {
      if (action === "inspect") {
        const input = await send<{ columns: string[]; standard: boolean }>("inspect");
        if (signal.aborted) return;
        if (input.standard) {
          const outcome = await send<{ updated: number; skipped: number }>("apply");
          if (signal.aborted) return;
          showToast("Updated {updated} videos. Unmatched rows: {skipped}.", {
            type: outcome.skipped ? "warning" : "success", values: outcome,
          });
          return;
        }
        for (const [index, select] of selects.entries()) {
          select.replaceChildren(...(index < 2 ? [] : [new Option(t("None"), "")]),
            ...input.columns.map(column => new Option(column, column)));
        }
        mapping.hidden = false;
        await run("preview");
        return;
      }
      if (action === "preview") {
        const matches = await send<{ matched: number; unmatched: number; unmatched_paths: string[] }>(action);
        if (signal.aborted) return;
        results.replaceChildren(text("Matched rows: {matched}. Unmatched rows: {unmatched}.", { matched: matches.matched, unmatched: matches.unmatched }));
        validated = true;
      } else {
        const outcome = await send<{ updated: number; skipped: number }>(action);
        if (signal.aborted) return;
        showToast("Updated {updated} videos. Unmatched rows: {skipped}.", {
          type: outcome.skipped ? "warning" : "success", values: outcome,
        });
        return;
      }
    } catch (error) {
      if (signal.aborted) return;
      showErrorToast(error);
      if (action === "inspect") upload.value = "";
    } finally {
      dismiss();
      if (!signal.aborted) {
        upload.disabled = preview.disabled = false;
        apply.disabled = !validated;
        for (const select of selects) select.disabled = false;
        epsg.disabled = false;
      }
    }
  }

  upload.onchange = () => {
    resetResults();
    mapping.hidden = true;
    epsg.value = "";
    file = upload.files?.[0];
    if (!file) return;
    if (file.size > 100 * 1024 * 1024) {
      showToast("Metadata CSV exceeds the 100 MiB upload limit.", { type: "warning" });
      upload.value = "";
      return;
    }
    void run("inspect");
  };
  for (const select of selects) select.onchange = () => {
    resetResults();
    void run("preview");
  };
  epsg.oninput = () => {
    if (!operation.signal.aborted && upload.disabled) return;
    apply.disabled = !validated || !epsg.validity.valid;
  };
  preview.onclick = () => { resetResults(); void run("preview"); };
  apply.onclick = () => { if (validated && epsg.reportValidity()) void run("apply"); };
  template.onclick = () => {
    templateRequest?.abort();
    templateRequest = new AbortController();
    const { signal } = templateRequest;
    void downloadFile("/api/metadata-import/template", { signal }).catch(error => {
      if (!signal.aborted) showErrorToast(error);
    });
  };
  reset();
  return { open(id: string) { reset(id); container.hidden = false; upload.focus(); }, reset };
}
