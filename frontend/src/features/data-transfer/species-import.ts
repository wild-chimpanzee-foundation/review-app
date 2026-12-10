import { showToast, showErrorToast } from "../../shared/toast";
import { request } from "../../shared/http";
import { field, text } from "../../shared/dialog";
import { getLanguage, t } from "../../shared/i18n";
import { enhanceMultiSelect } from "../../shared/multi-select";

const columnFields = [
  ["path_col", "Video path column", ["filepath", "file_path", "video_path", "path"]],
  ["folder_col", "Folder column", ["folder_name_standard", "folder_name", "folder"]],
  ["video_col", "Filename column", ["video_name", "filename", "file_name"]],
  ["species_col", "Species column", ["species"]],
  ["behavior_col", "Behavior column", ["behaviour", "behavior"]],
  ["count_col", "Count column", ["number"]],
  ["observer_col", "Observer column", ["observer"]],
  ["timestamp_col", "Annotation timestamp column", ["timestamp"]],
  ["is_blank_col", "Blank video column", ["is_blank"]],
  ["data_type_col", "Data type column", []],
] as const;

const appChanges = [
  ["obs_to_insert", "Observations to add: {count}"],
  ["obs_to_change", "Observations to update: {count}"],
  ["obs_to_delete", "Observations to remove: {count}"],
  ["obs_unchanged", "Unchanged observations: {count}"],
  ["obs_behavior_changes", "Behavior changes: {count}"],
  ["blanks_to_set", "Videos to mark blank: {count}"],
  ["blanks_already_set", "Already blank: {count}"],
  ["blanks_to_clear", "Blank labels to clear: {count}"],
  ["blanks_blocked_by_observations", "Blank labels blocked by existing observations: {count}"],
  ["clips_without_species_review", "Clips without Species Review: {count}"],
] as const;

type Inspection = {
  standard: boolean;
  columns: string[];
  species: Record<string, string>;
  blank: string;
  ignore: string;
};
type Preview = Partial<Record<typeof appChanges[number][0], number>> & {
  matched: number;
  skipped_count?: number;
  skipped?: string[];
  unmatched?: number;
  unmatched_paths?: string[];
  ambiguous_paths_count: number;
  ambiguous_paths: string[];
  skipped_installation?: number;
  unknown_species: string[];
  species_to_add: string[];
  data_type_values?: string[];
};
type Outcome = {
  imported: number;
  skipped_count: number;
  skipped_observations: number;
  custom_tags?: number;
  by_annotator?: Record<string, number>;
};

function button(caption: string) {
  const button = document.createElement("button");
  button.type = "button";
  button.dataset.i18n = caption;
  button.textContent = t(caption);
  return button;
}

function option(caption: string, value: string) {
  const option = new Option(t(caption), value);
  option.dataset.i18n = caption;
  return option;
}

export function setupSpeciesImport(panel: HTMLElement) {
  const upload = document.createElement("input");
  upload.type = "file";
  upload.accept = ".csv,.tsv,.txt";
  const mode = document.createElement("select");
  mode.append(option("Replace existing review", "override"), option("Append observations", "append"));
  const pathMode = document.createElement("select");
  pathMode.append(option("Folder and filename", "split"), option("Single path column", "single"));
  const configuration = document.createElement("div");
  configuration.className = "metadata-mapping";
  configuration.append(field("Video path mapping", pathMode));
  const columns = columnFields.map(([key, caption, candidates]) => {
    const input = document.createElement("select");
    input.name = key;
    const label = field(caption, input);
    configuration.append(label);
    return { key, input, label, candidates };
  });
  const value = document.createElement("input");
  value.setAttribute("list", "species-import-data-types");
  const dataTypes = document.createElement("datalist");
  dataTypes.id = "species-import-data-types";
  const tags = document.createElement("select");
  tags.multiple = true;
  configuration.append(field("Data type to import", value), dataTypes, field("Video tag columns", tags));
  enhanceMultiSelect(tags);
  const mappings = document.createElement("div");
  mappings.className = "metadata-mapping";
  const results = document.createElement("div");
  const actions = document.createElement("div");
  actions.className = "overview-actions";
  const previewButton = button("Preview Species import");
  const apply = button("Import Species annotations");
  actions.append(previewButton, apply);
  const controls = document.createElement("fieldset");
  controls.append(field("Choose annotations CSV", upload), field("Import mode", mode),
    configuration, mappings, results, actions);
  panel.append(controls);
  panel.classList.add("species-import-panel");

  let projectId = "";
  let file: File | undefined;
  let inspection: Inspection | undefined;
  let operation = new AbortController();
  const speciesMappings = new Map<string, string>();

  function invalidatePreview() {
    operation.abort();
    controls.disabled = false;
    apply.disabled = true;
    results.replaceChildren();
  }

  function reset() {
    invalidatePreview();
    panel.hidden = configuration.hidden = true;
    projectId = "";
    file = undefined;
    inspection = undefined;
    speciesMappings.clear();
    mode.value = "override";
    upload.value = value.value = "";
    mappings.replaceChildren();
    dataTypes.replaceChildren();
    actions.hidden = true;
  }

  function renderPathMode() {
    const single = pathMode.value === "single";
    for (const { key, label } of columns) {
      if (key === "path_col") label.hidden = !single;
      if (key === "folder_col" || key === "video_col") label.hidden = single;
    }
  }

  function populate(config: Inspection) {
    inspection = config;
    configuration.hidden = config.standard;
    actions.hidden = false;
    if (config.standard) return;
    const names = new Map(config.columns.map(column => [column.toLowerCase(), column]));
    for (const { key, input, candidates } of columns) {
      const required = ["path_col", "folder_col", "video_col", "species_col"].includes(key);
      input.replaceChildren(...(required ? [] : [option("None", "")]),
        ...config.columns.map(column => new Option(column, column)));
      const suggested = candidates.find(name => names.has(name));
      if (suggested) input.value = names.get(suggested)!;
    }
    const path = columns[0];
    pathMode.value = path.candidates.some(name => names.has(name)) ? "single" : "split";
    tags.replaceChildren(...config.columns.map(column => new Option(column, column)));
    renderPathMode();
  }

  function options() {
    const selected = Object.fromEntries(columns.map(({ key, input }) => [key, input.value]));
    if (pathMode.value === "split") selected.path_col = "";
    return {
      ...selected, mode: mode.value, data_type_val: value.value,
      tag_cols: [...tags.selectedOptions].map(option => option.value),
      species_mappings: Object.fromEntries(speciesMappings),
    };
  }

  async function send<T>(action: string, signal: AbortSignal): Promise<T> {
    if (!file) throw new Error(t("Choose annotations CSV"));
    const body = new FormData();
    body.set("file", file);
    body.set("options", JSON.stringify(options()));
    body.set("lang", getLanguage());
    return request(`/api/species-import/${encodeURIComponent(projectId)}/${action}`, {
      method: "POST", body, signal,
    });
  }

  async function run(work: (signal: AbortSignal) => Promise<void>) {
    invalidatePreview();
    operation = new AbortController();
    const { signal } = operation;
    controls.disabled = true;
    const dismiss = showToast("Processing Species annotations…", { duration: 0, signal });
    try {
      await work(signal);
    } catch (error) {
      if (!signal.aborted) showErrorToast(error);
    } finally {
      dismiss();
      if (!signal.aborted) controls.disabled = false;
    }
  }

  function pathList(caption: string, paths: string[]) {
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.dataset.i18n = caption;
    summary.textContent = t(caption);
    const list = document.createElement("ul");
    for (const path of paths) {
      const item = document.createElement("li");
      item.textContent = path;
      list.append(item);
    }
    details.append(summary, list);
    return details;
  }

  function renderMappings(unknown: string[], config: Inspection) {
    const originals = [...new Set([...unknown, ...speciesMappings.keys()])].sort();
    mappings.replaceChildren();
    for (const name of originals) {
      const input = document.createElement("select");
      input.append(option("Choose a species mapping", ""), option("Ignore rows", config.ignore),
        option("Mark video blank", config.blank), new Option(t("Add as new species: {name}", { name }), name),
        ...Object.entries(config.species).filter(([species]) => species !== name).map(
          ([species, label]) => new Option(label, species),
        ));
      input.value = speciesMappings.get(name) ?? "";
      input.onchange = () => {
        if (input.value) speciesMappings.set(name, input.value);
        else speciesMappings.delete(name);
        invalidatePreview();
      };
      const label = field("", input);
      label.firstElementChild!.removeAttribute("data-i18n");
      label.firstElementChild!.textContent = name;
      mappings.append(label);
    }
    if (unknown.length) {
      const ignore = button("Ignore unmapped species");
      ignore.onclick = () => {
        for (const name of unknown) speciesMappings.set(name, config.ignore);
        void run(preview);
      };
      mappings.append(ignore);
    }
  }

  async function preview(signal: AbortSignal) {
    const result = await send<Preview>("preview", signal);
    if (signal.aborted || !inspection) return;
    results.replaceChildren(text("Matched videos: {count}", { count: result.matched }));
    const unmatched = result.unmatched ?? result.skipped_count ?? 0;
    if (unmatched) {
      results.append(text("Unmatched videos: {count}", { count: unmatched }),
        pathList("Show unmatched paths", result.unmatched_paths ?? result.skipped ?? []));
    }
    if (result.ambiguous_paths_count) {
      results.append(text("Ambiguous paths: {count}", { count: result.ambiguous_paths_count }),
        pathList("Show ambiguous paths", result.ambiguous_paths));
    }
    if (result.skipped_installation) {
      results.append(text("Rows excluded by the data type filter: {count}", { count: result.skipped_installation }));
    }
    for (const [key, caption] of appChanges) {
      const count = result[key];
      if (count) results.append(text(caption, { count }));
    }
    if (result.species_to_add.length) {
      results.append(text("Species to add: {names}", { names: result.species_to_add.join(", ") }));
    }
    if (result.unknown_species.length) {
      results.append(text("Rows with unmapped species will be skipped unless you choose a mapping."));
    }
    dataTypes.replaceChildren(...(result.data_type_values ?? []).map(name => new Option(name, name)));
    renderMappings(result.unknown_species, inspection);
    if (mode.value === "override" && result.matched) {
      results.append(text("Replace mode can remove existing observations on matched videos."));
    }
    apply.disabled = false;
  }

  mode.onchange = invalidatePreview;
  pathMode.onchange = () => { renderPathMode(); invalidatePreview(); };
  for (const { key, input } of columns) input.onchange = () => {
    if (key === "data_type_col") {
      value.value = "";
      dataTypes.replaceChildren();
      void run(preview);
    } else invalidatePreview();
  };
  tags.onchange = value.oninput = invalidatePreview;
  previewButton.onclick = () => void run(preview);
  apply.onclick = () => void run(async signal => {
    const result = await send<Outcome>("apply", signal);
    if (signal.aborted) return;
    results.replaceChildren(
      text("Imported videos: {count}", { count: result.imported }),
      text("Skipped videos: {count}", { count: result.skipped_count }),
    );
    if (result.skipped_observations) {
      results.append(text("Skipped observations: {count}", { count: result.skipped_observations }));
    }
    if (result.custom_tags) results.append(text("Created tags: {count}", { count: result.custom_tags }));
    for (const [name, count] of Object.entries(result.by_annotator ?? {})) {
      if (name) results.append(text("{name} · {count}", { name, count }));
    }
  });
  upload.onchange = () => {
    file = upload.files?.[0];
    upload.value = value.value = "";
    invalidatePreview();
    speciesMappings.clear();
    inspection = undefined;
    configuration.hidden = actions.hidden = true;
    mappings.replaceChildren();
    dataTypes.replaceChildren();
    if (!file) return;
    if (file.size > 100 * 1024 * 1024) {
      showToast("Species annotation CSV exceeds the 100 MiB upload limit.", { type: "warning" });
      return;
    }
    void run(async signal => {
      const config = await send<Inspection>("inspect", signal);
      if (signal.aborted) return;
      populate(config);
      await preview(signal);
    });
  };

  reset();
  return { open(id: string) { reset(); projectId = id; panel.hidden = false; upload.focus(); }, reset };
}
