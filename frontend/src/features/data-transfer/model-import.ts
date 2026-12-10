import { showToast } from "../../shared/toast";
import { downloadModelImportTemplate, importModelAnnotations, previewModelImport, type ModelImportOptions, type ModelImportPreview } from "./model-import-api";
import { registerTranslations, t, translateDom } from "../../shared/i18n";
import "./model-import.css";

const dialog = document.querySelector<HTMLDialogElement>("#model-import-dialog")!;
const fileInput = document.querySelector<HTMLInputElement>("#model-import-file")!;
const wideOptions = document.querySelector<HTMLElement>("#model-import-wide-options")!;
const pathColumn = document.querySelector<HTMLSelectElement>("#model-import-path-column")!;
const matchFilename = document.querySelector<HTMLInputElement>("#model-import-filename-match")!;
const mappingsRoot = document.querySelector<HTMLElement>("#model-import-mappings")!;
const results = document.querySelector<HTMLElement>("#model-import-results")!;
const summary = document.querySelector<HTMLElement>("#model-import-summary")!;
const unmappedRoot = document.querySelector<HTMLElement>("#model-import-unmapped")!;
const errorsRoot = document.querySelector<HTMLUListElement>("#model-import-error-list")!;
const previewButton = document.querySelector<HTMLButtonElement>("#model-import-preview")!;
const importButton = document.querySelector<HTMLButtonElement>("#model-import-submit")!;
const MAX_MODEL_CSV_BYTES = 100 * 1024 * 1024;
const modelImportErrorMessages: Record<string, string> = {
  error_missing_path: "Missing path",
  error_ambiguous_video_path: "Path matches multiple videos",
  error_unknown_path: "Unknown path — no matching video found",
  error_missing_model_name: "Missing model name",
  error_invalid_probability: "Probability must be between 0 and 1",
  error_invalid_annotation_type: "Invalid annotation type — use species, blank_non_blank, behavior, or object_detection",
  error_species_needs_mapping: "Species name needs mapping",
};

registerTranslations({
  "Import model annotations": "Importer les annotations du modèle",
  "Missing path": "Chemin manquant",
  "Path matches multiple videos": "Le chemin correspond à plusieurs vidéos",
  "Unknown path — no matching video found": "Chemin inconnu — aucune vidéo correspondante trouvée",
  "Missing model name": "Nom de modèle manquant",
  "Probability must be between 0 and 1": "La probabilité doit être entre 0 et 1",
  "Invalid annotation type — use species, blank_non_blank, behavior, or object_detection": "Type d'annotation invalide — utiliser species, blank_non_blank, behavior ou object_detection",
  "Species name needs mapping": "Le nom d'espèce nécessite un mappage",
  "Upload a model annotation CSV to validate it and import matching predictions.": "Importez un CSV d'annotations du modèle pour valider et importer les prédictions correspondantes.",
  "Download model CSV template": "Télécharger le modèle CSV du modèle",
  "Model annotations CSV": "CSV des annotations du modèle",
  "Video path column": "Colonne du chemin vidéo",
  "Match by filename when paths differ": "Faire correspondre par nom de fichier si les chemins diffèrent",
  "Add annotation mapping": "Ajouter une correspondance d'annotation",
  "Validate CSV": "Valider le CSV",
  "Invalid rows": "Lignes invalides",
  "Additional invalid rows not shown: {count}.": "Lignes invalides supplémentaires non affichées : {count}.",
  "Import valid rows": "Importer les lignes valides",
  "Model name": "Nom du modèle",
  "Annotation type": "Type d'annotation",
  "Value column": "Colonne de valeur",
  "Probability column": "Colonne de probabilité",
  "Count column": "Colonne de comptage",
  "Species": "Espèce",
  "Blank / non-blank": "Vide / non vide",
  "Behavior": "Comportement",
  "Object detection": "Détection d'objet",
  "No column": "Aucune colonne",
  "Map unknown species": "Associer les espèces inconnues",
  "Ignore species": "Ignorer l'espèce",
  "Map as blank": "Associer à vide",
  "Preview: {valid} valid, {invalid} invalid rows.": "Aperçu : {valid} lignes valides, {invalid} invalides.",
  "Matched {matched} of {total} source rows.": "{matched} lignes source correspondantes sur {total}.",
  "Matched {count} paths by camera and filename stem.": "{count} chemins associés par caméra et nom de fichier.",
  "Matched {count} paths by filename. Check that the filenames are unique.": "{count} chemins associés par nom de fichier. Vérifiez que les noms sont uniques.",
  "{count} paths could not be matched.": "{count} chemins sans correspondance.",
  "No matching rows were found for this CSV.": "Aucune ligne correspondante trouvée dans ce CSV.",
  "Imported {count} model annotations.": "{count} annotations du modèle importées.",
  "Choose a CSV file first.": "Choisissez d'abord un fichier CSV.",
  "Model CSV exceeds the 100 MiB upload limit.": "Le CSV du modèle dépasse la limite de téléversement de 100 Mio.",
  "Validating model CSV…": "Validation du CSV du modèle…",
  "Importing model annotations…": "Import des annotations du modèle…",
  "No valid rows to import.": "Aucune ligne valide à importer.",
});

type MappingRow = {
  model: HTMLInputElement;
  type: HTMLSelectElement;
  value: HTMLSelectElement;
  probability: HTMLSelectElement;
  count: HTMLSelectElement;
};

let projectId = "";
let preview: ModelImportPreview | undefined;
let busy = false;
let speciesMappings: Record<string, string> = {};

function parseHeader(line: string, delimiter: string): string[] {
  const columns: string[] = [];
  let value = "";
  let quoted = false;
  for (let index = 0; index < line.length; index += 1) {
    const character = line[index];
    if (character === '"' && line[index + 1] === '"' && quoted) {
      value += '"';
      index += 1;
    } else if (character === '"') {
      quoted = !quoted;
    } else if (character === delimiter && !quoted) {
      columns.push(value.trim());
      value = "";
    } else {
      value += character;
    }
  }
  columns.push(value.trim());
  return columns;
}

function csvColumns(file: File): Promise<string[]> {
  return file.slice(0, 64 * 1024).text().then(content => {
    const line = content.split(/\r?\n/).find(row => row.trim()) ?? "";
    const delimiter = [",", ";", "\t"].sort((a, b) =>
      parseHeader(line, b).length - parseHeader(line, a).length,
    )[0];
    return parseHeader(line, delimiter);
  });
}

function select(columns: string[], selected = ""): HTMLSelectElement {
  const control = document.createElement("select");
  control.append(new Option(t("No column"), ""));
  for (const column of columns) control.add(new Option(column, column));
  control.value = selected;
  return control;
}

function mappingRow(columns: string[], initial: Partial<{ model: string; type: string; value: string; probability: string; count: string }> = {}): MappingRow {
  const row = document.createElement("div");
  row.className = "model-import-mapping-row";
  const model = document.createElement("input");
  model.placeholder = t("Model name");
  model.value = initial.model ?? "";
  const type = document.createElement("select");
  for (const [value, label] of [
    ["species", "Species"], ["blank_non_blank", "Blank / non-blank"],
    ["behavior", "Behavior"], ["object_detection", "Object detection"],
  ]) type.add(new Option(t(label), value));
  type.value = initial.type ?? "species";
  const value = select(columns, initial.value);
  const probability = select(columns, initial.probability);
  const count = select(columns, initial.count);
  for (const [control, label] of [
    [model, "Model name"], [type, "Annotation type"], [value, "Value column"],
    [probability, "Probability column"], [count, "Count column"],
  ] as const) {
    const field = document.createElement("label");
    field.append(Object.assign(document.createElement("span"), { textContent: t(label) }), control);
    row.append(field);
  }
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "flat";
  remove.textContent = t("Delete");
  remove.onclick = () => row.remove();
  row.append(remove);
  mappingsRoot.append(row);
  return { model, type, value, probability, count };
}

function readOptions(): ModelImportOptions {
  if (wideOptions.hidden) return {};
  const annotation_mappings = [...mappingsRoot.querySelectorAll<HTMLElement>(".model-import-mapping-row")]
    .map(row => {
      const controls = row.querySelectorAll<HTMLInputElement | HTMLSelectElement>("input, select");
      return {
        model_name: controls[0].value.trim(),
        annotation_type: (controls[1] as HTMLSelectElement).value,
        value_col: (controls[2] as HTMLSelectElement).value,
        prob_col: (controls[3] as HTMLSelectElement).value,
        count_col: (controls[4] as HTMLSelectElement).value,
      };
    }).filter(row => row.model_name);
  return { path_column: pathColumn.value, annotation_mappings, filename_match: matchFilename.checked };
}

function renderPreview(data: ModelImportPreview) {
  preview = data;
  results.hidden = false;
  summary.textContent = t("Preview: {valid} valid, {invalid} invalid rows.", {
    valid: data.valid_rows, invalid: data.invalid_rows,
  });
  if (data.match_stats) {
    const match = document.createElement("p");
    match.textContent = t("Matched {matched} of {total} source rows.", {
      matched: data.match_stats.matched, total: data.match_stats.total_rows,
    });
    summary.append(document.createElement("br"), match);
    if (data.match_stats.matched_by_cam_stem) {
      const fallback = document.createElement("small");
      fallback.textContent = t("Matched {count} paths by camera and filename stem.", {
        count: data.match_stats.matched_by_cam_stem,
      });
      summary.append(document.createElement("br"), fallback);
    }
    if (data.match_stats.matched_by_filename) {
      const fallback = document.createElement("small");
      fallback.className = "text-warning";
      fallback.textContent = t("Matched {count} paths by filename. Check that the filenames are unique.", {
        count: data.match_stats.matched_by_filename,
      });
      summary.append(document.createElement("br"), fallback);
    }
    if (data.match_stats.unmatched) {
      const unmatched = document.createElement("small");
      unmatched.textContent = t("{count} paths could not be matched.", { count: data.match_stats.unmatched });
      summary.append(document.createElement("br"), unmatched);
    }
    if (!data.match_stats.matched) summary.append(document.createTextNode(t("No matching rows were found for this CSV.")));
  }
  const errorItems = data.error_rows.map(error => {
    const item = document.createElement("li");
    item.textContent = `#${error.row_number} · ${error.video_path ?? ""} · ${t(modelImportErrorMessages[error.error] ?? error.error)}`;
    return item;
  });
  if (data.errors_truncated > 0) {
    const item = document.createElement("li");
    item.textContent = t("Additional invalid rows not shown: {count}.", {
      count: data.errors_truncated,
    });
    errorItems.push(item);
  }
  errorsRoot.replaceChildren(...errorItems);
  const unmapped = data.unmapped_species;
  unmappedRoot.replaceChildren();
  if (unmapped.length) {
    const heading = document.createElement("p");
    heading.textContent = t("Map unknown species");
    unmappedRoot.append(heading);
  }
  for (const species of unmapped) {
    const label = document.createElement("label");
    label.className = "model-import-species-row";
    const name = document.createElement("span");
    name.textContent = species;
    const target = document.createElement("select");
    target.dataset.originalSpecies = species;
    target.add(new Option(t("Choose a species"), ""));
    target.add(new Option(t("Ignore species"), "__ignore__"));
    target.add(new Option(t("Map as blank"), "__blank__"));
    for (const [id, display] of Object.entries(data.species)) target.add(new Option(display, id));
    target.onchange = () => void validate();
    label.append(name, target);
    unmappedRoot.append(label);
  }
  importButton.disabled = data.valid_rows === 0 || unmapped.length > 0 || busy;
}

let dismissFeedback: (() => void) | undefined;

function feedback(message: string, type: "info" | "success" | "warning" | "error") {
  dismissFeedback?.();
  dismissFeedback = showToast(message, { type, duration: type === "info" ? 0 : undefined });
}

function feedbackError(error: unknown) {
  feedback(error instanceof Error ? error.message : String(error), "error");
}

dialog.addEventListener("close", () => dismissFeedback?.());

function clearPreview() {
  preview = undefined;
  results.hidden = true;
  importButton.disabled = true;
  dismissFeedback?.();
}

async function validate() {
  if (busy) return;
  const file = fileInput.files?.[0];
  if (!file) {
    feedback("Choose a CSV file first.", "warning");
    return;
  }
  busy = fileInput.disabled = true;
  previewButton.disabled = importButton.disabled = true;
  feedback("Validating model CSV…", "info");
  try {
    const changedMappings = Object.fromEntries([...unmappedRoot.querySelectorAll<HTMLSelectElement>("select[data-original-species]")]
      .filter(control => control.value)
      .map(control => [control.dataset.originalSpecies!, control.value]));
    speciesMappings = { ...speciesMappings, ...changedMappings };
    const result = await previewModelImport(projectId, file, speciesMappings, readOptions());
    if (!dialog.open || fileInput.files?.[0] !== file) return;
    renderPreview(result);
    dismissFeedback?.();
  } catch (reason) {
    if (dialog.open && fileInput.files?.[0] === file) feedbackError(reason);
  } finally {
    busy = fileInput.disabled = false;
    previewButton.disabled = false;
    importButton.disabled = !preview || preview.valid_rows === 0 || preview.unmapped_species.length > 0;
  }
}

async function importValidRows() {
  const file = fileInput.files?.[0];
  if (busy || !file || !preview || preview.valid_rows === 0) return;
  const changedMappings = Object.fromEntries([...unmappedRoot.querySelectorAll<HTMLSelectElement>("select[data-original-species]")]
    .filter(control => control.value)
    .map(control => [control.dataset.originalSpecies!, control.value]));
  speciesMappings = { ...speciesMappings, ...changedMappings };
  busy = fileInput.disabled = true;
  importButton.disabled = previewButton.disabled = true;
  feedback("Importing model annotations…", "info");
  try {
    const result = await importModelAnnotations(projectId, file, speciesMappings, readOptions());
    if (!dialog.open || fileInput.files?.[0] !== file) return;
    const summary = t("Imported {count} model annotations.", { count: result.imported });
    const details = result.invalid_rows ? ` ${result.invalid_rows} ${t("Invalid rows").toLowerCase()}.` : "";
    feedback(summary + details, result.invalid_rows ? "warning" : "success");
  } catch (reason) {
    if (dialog.open && fileInput.files?.[0] === file) feedbackError(reason);
  } finally {
    busy = fileInput.disabled = false;
    importButton.disabled = !preview || preview.valid_rows === 0 || preview.unmapped_species.length > 0;
    previewButton.disabled = false;
  }
}

fileInput.onchange = async () => {
  clearPreview();
  previewButton.disabled = true;
  speciesMappings = {};
  mappingsRoot.replaceChildren();
  const file = fileInput.files?.[0];
  if (!file) return;
  if (file.size > MAX_MODEL_CSV_BYTES) {
    feedback("Model CSV exceeds the 100 MiB upload limit.", "warning");
    return;
  }
  try {
    const columns = await csvColumns(file);
    if (!dialog.open || fileInput.files?.[0] !== file) return;
    const normalized = columns.includes("annotation_type") && columns.includes("model_name")
      && columns.some(column => ["video_path", "filepath", "path", "review_filename"].includes(column));
    wideOptions.hidden = normalized;
    if (!normalized) {
      pathColumn.replaceChildren(...columns.map(column => new Option(column, column)));
      const preferred = columns.find(column => ["review_filename", "filepath", "original_filepath", "video_path", "path", "file"].includes(column));
      if (preferred) pathColumn.value = preferred;
      const suggested = columns.filter(column => column.startsWith("top_1_"));
      for (const column of suggested) {
        const modelName = column.slice("top_1_".length);
        mappingRow(columns, {
          model: modelName,
          type: "species",
          value: column,
          probability: columns.includes(`prob_${modelName}`) ? `prob_${modelName}` : "",
        });
      }
      if (!suggested.length) mappingRow(columns);
    }
    previewButton.disabled = false;
  } catch (reason) {
    if (dialog.open && fileInput.files?.[0] === file) feedbackError(reason);
  }
};

document.querySelector<HTMLButtonElement>("#model-import-add-mapping")!.onclick = async () => {
  const file = fileInput.files?.[0];
  if (!file) return;
  const columns = await csvColumns(file);
  mappingRow(columns);
};
document.querySelector<HTMLButtonElement>("#model-import-preview")!.onclick = () => void validate();
document.querySelector<HTMLButtonElement>("#model-import-submit")!.onclick = () => void importValidRows();
document.querySelector<HTMLButtonElement>("#model-import-close")!.onclick = () => dialog.close();
document.querySelector<HTMLButtonElement>("#model-import-template")!.onclick = () => {
  if (projectId) void downloadModelImportTemplate(projectId).catch(error => {
    if (dialog.open) feedbackError(error);
  });
};
document.addEventListener("review-language-change", () => translateDom(dialog));

export function openModelImport(project: string) {
  if (busy) return;
  projectId = project;
  speciesMappings = {};
  fileInput.value = "";
  wideOptions.hidden = true;
  clearPreview();
  mappingsRoot.replaceChildren();
  dialog.showModal();
}
