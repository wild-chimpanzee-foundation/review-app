import { showToast, showErrorToast } from "../../shared/toast";
import { assignmentSummaryTable } from "./assignment-summary";
import { setupSpeciesImport } from "./species-import";
import { setupDistanceAiImport } from "./distance-ai-import";
import { setupMetadataImport } from "./metadata-import";
import {
  distanceExportSpecies, downloadDistanceExport, downloadResultsExport, getAssignmentSummary,
  downloadAssignmentPackage, previewAssignmentReturn, acceptAssignmentReturn,
  previewDistanceExport, resultsExportUrl,
} from "./api";
import { field, showDialog, text } from "../../shared/dialog";
import { getLanguage, t, translateDom } from "../../shared/i18n";
import { openAssignmentPreparation } from "./assignment-preparation";
import { openSpeciesVideoExport } from "./species-video-export";

function translatedOption(label: string, value: string): HTMLOptionElement {
  const option = new Option(t(label), value);
  option.dataset.i18n = label;
  return option;
}

export function showResultsExport(projectId: string) {
  const format = document.createElement("select");
  format.append(translatedOption("Manual annotations", "manual"), translatedOption("AI annotations", "ai"));
  showDialog("Export results", [
    text("Download this project's annotations as a CSV file."),
    field("Results", format),
  ], "Download", async () => {
    const exportFormat = format.value === "ai" ? "ai" : "manual";
    downloadResultsExport(projectId, exportFormat);
    return true;
  });
}

export function setupDataTransfer(onAreaChange: (area: string) => void, openCollectionImport: () => void, openModelImport: () => void) {
  function control<T extends HTMLElement>(id: string): T {
    return document.querySelector<T>(`#transfer-${id}`)!;
  }

  const page = control("page");
  const metadata = setupMetadataImport(control("metadata-panel"));
  const distanceAi = setupDistanceAiImport(control("distance-ai-panel"));
  const speciesImport = setupSpeciesImport(control("species-import-panel"));
  function resetImports() {
    metadata.reset();
    distanceAi.reset();
    speciesImport.reset();
  }

  for (const [id, importer] of [
    ["metadata", metadata], ["distance-ai", distanceAi], ["species-import", speciesImport],
  ] as const) {
    control(id).onclick = () => {
      resetImports();
      importer.open(projectId);
    };
  }
  const area = control<HTMLSelectElement>("area");
  const dataset = control<HTMLSelectElement>("dataset");
  const species = control<HTMLSelectElement>("species");
  const start = control<HTMLInputElement>("start");
  const end = control<HTMLInputElement>("end");
  const preview = control<HTMLButtonElement>("preview");
  const download = control<HTMLButtonElement>("download");
  const csvDownload = control<HTMLAnchorElement>("download-csv");
  csvDownload.addEventListener("click", () => {
    console.info("[download] CSV link clicked", {
      href: csvDownload.href,
      projectId,
      format: dataset.value === "ai" ? "ai" : "manual",
      userActivation: navigator.userActivation?.isActive ?? "unavailable",
    });
  });
  const scope = control("scope");
  const status = control("status");
  const assignments = control("assignments");
  const returnFile = document.createElement("input");
  returnFile.type = "file";
  returnFile.accept = ".zip";
  const returnPanel = document.createElement("section");
  returnPanel.id = "transfer-return-panel";
  returnPanel.className = "overview-card";
  returnPanel.hidden = true;
  assignments.after(returnPanel);
  const returnStatus = document.createElement("p");
  returnStatus.setAttribute("role", "status");
  const returnPolicy = document.createElement("select");
  returnPolicy.append(translatedOption("Keep existing", "keep_existing"), translatedOption("Use imported", "use_imported"));
  const returnPreviewButton = document.createElement("button");
  returnPreviewButton.textContent = t("Preview return");
  const returnAcceptButton = document.createElement("button");
  returnAcceptButton.textContent = t("Accept return");
  returnAcceptButton.disabled = true;
  returnPanel.append(field("Return package", returnFile), field("Conflict policy", returnPolicy), returnPreviewButton, returnAcceptButton, returnStatus);
  let returnArchive: File | undefined;
  let returnToken = "";
  let returnRequest: AbortController | undefined;
  function clearReturn() {
    returnRequest?.abort();
    returnArchive = undefined;
    returnToken = "";
    returnAcceptButton.disabled = true;
    returnStatus.replaceChildren();
    returnFile.value = "";
  }
  const selection = new Set<string>();
  let projectId = "";
  let lifetime = new AbortController();
  let previewRequest: AbortController | undefined;
  let downloadRequest: AbortController | undefined;

  function clearPreview() {
    previewRequest?.abort();
    downloadRequest?.abort();
    selection.clear();
    scope.replaceChildren();
    download.disabled = dataset.value === "distance";
    preview.disabled = !species.value;
    status.replaceChildren();
  }

  async function loadSpecies() {
    const { signal } = lifetime;
    species.replaceChildren(translatedOption("Choose a species", ""));
    clearPreview();
    const dismiss = showToast("Loading…", { duration: 0, signal });
    try {
      const options = await distanceExportSpecies(projectId, getLanguage(), signal);
      if (signal.aborted) return;
      for (const [id, label] of Object.entries(options)) species.add(new Option(label, id));
      status.replaceChildren(...(species.options.length === 1
        ? [text("No confirmed species enabled for Distance Review.")] : []));
    } catch (error) {
      if (!signal.aborted) showErrorToast(error);
    } finally {
      dismiss();
    }
  }

  function renderDataset() {
    lifetime.abort();
    lifetime = new AbortController();
    clearPreview();
    const distance = dataset.value === "distance";
    control("distance").hidden = !distance;
    control("csv-help").hidden = distance;
    download.textContent = t(distance ? "Download TSV" : "Download CSV");
    download.dataset.i18n = distance ? "Download TSV" : "Download CSV";
    download.hidden = !distance;
    csvDownload.hidden = distance;
    csvDownload.href = resultsExportUrl(projectId, dataset.value === "ai" ? "ai" : "manual");
    if (distance && area.value === "results" && projectId) void loadSpecies();
  }

  function renderArea() {
    if (area.value !== "add") resetImports();
    control("results").hidden = area.value !== "results" || !projectId;
    control("add").hidden = area.value !== "add" || !projectId;
    assignments.hidden = area.value !== "assignments" || !projectId;
    renderDataset();
    if (area.value === "assignments" && projectId) void loadAssignments();
  }

  area.addEventListener("change", () => onAreaChange(area.value));

  async function loadAssignments() {
    lifetime.abort();
    lifetime = new AbortController();
    const { signal } = lifetime;
    assignments.replaceChildren(text("Loading…"));
    try {
      const { workload: rows, assignments: bindings } = await getAssignmentSummary(projectId, signal);
      if (signal.aborted || page.hidden || area.value !== "assignments") return;
      const actions = document.createElement("div"); actions.className = "overview-actions";
      const prepare = document.createElement("button"); prepare.textContent = t("Prepare assignments");
      prepare.onclick = () => openAssignmentPreparation(projectId, () => { if (!signal.aborted) void loadAssignments(); });
      const footage = document.createElement("button"); footage.className = "flat"; footage.textContent = t("Export Species footage");
      footage.onclick = () => openSpeciesVideoExport(projectId, getLanguage());
      actions.append(prepare, footage);
      if (!rows.length && !bindings.length) {
        assignments.replaceChildren(actions, text("No assignments have been made for this project."));
        return;
      }
      const handoffs = document.createElement("div");
      handoffs.className = "transfer-handoffs";
      for (const binding of bindings) {
        returnPanel.hidden = false;
        const card = document.createElement("article");
        card.className = "overview-card";
        const heading = document.createElement("h2");
        heading.textContent = `${binding.recipient} · ${binding.stage}${binding.target_species ? ` · ${binding.target_species}` : ""}`;
        const summary = document.createElement("p");
        summary.textContent = `${binding.assignment_reference} · ${binding.video_count} videos · ${binding.hours.toFixed(2)} hours · ${binding.media_count - binding.video_count} reference videos`;
        card.append(heading, summary);
        if (binding.role === "origin") {
          const deliver = document.createElement("button");
          deliver.dataset.i18n = "Download assignment package";
          deliver.textContent = t("Download assignment package");
          deliver.onclick = () => void downloadAssignmentPackage(projectId, binding.id, signal)
            .catch(error => { if (!signal.aborted) showErrorToast(error); });
          card.append(deliver);
        }
        handoffs.append(card);
      }
      assignments.replaceChildren(actions, ...(rows.length ? [assignmentSummaryTable(rows)] : []), ...handoffs.children);
    } catch (error) {
      if (!signal.aborted) {
        assignments.replaceChildren();
        showErrorToast(error);
      }
    }
  }

  returnFile.onchange = () => {
    const selectedFile = returnFile.files?.[0];
    clearReturn();
    returnArchive = selectedFile;
    if (returnArchive && returnArchive.size > 256 * 1024 * 1024) {
      returnArchive = undefined;
      showToast("Return package exceeds the 256 MiB upload limit.", { type: "warning" });
    }
  };
  returnPolicy.onchange = () => { clearReturn(); };
  returnPreviewButton.onclick = async () => {
    if (!returnArchive) return;
    returnRequest?.abort();
    returnRequest = new AbortController();
    const { signal } = returnRequest;
    returnAcceptButton.disabled = true;
    returnStatus.replaceChildren();
    const dismiss = showToast("Preparing return preview…", { duration: 0, signal });
    try {
      const preview = await previewAssignmentReturn(projectId, returnArchive, returnPolicy.value as "keep_existing" | "use_imported", signal);
      if (signal.aborted) return;
      returnToken = String(preview.token ?? "");
      const totals = preview.totals as Record<string, number> | undefined;
      returnStatus.replaceChildren(text("Assignment {reference} · {recipient}", {
        reference: String(preview.assignment_reference ?? ""), recipient: String(preview.recipient ?? ""),
      }));
      if (totals) for (const [key, count] of Object.entries(totals)) returnStatus.append(text("{name}: {count}", { name: key.replaceAll("_", " "), count }));
      returnAcceptButton.disabled = !returnToken;
    } catch (error) {
      if (!signal.aborted) showErrorToast(error);
    } finally {
      dismiss();
    }
  };
  returnAcceptButton.onclick = async () => {
    if (!returnArchive || !returnToken) return;
    const signal = returnRequest?.signal;
    if (!signal || signal.aborted) return;
    returnAcceptButton.disabled = true;
    try {
      await acceptAssignmentReturn(projectId, returnArchive, returnPolicy.value as "keep_existing" | "use_imported", returnToken, signal);
      if (signal.aborted) return;
      returnStatus.replaceChildren();
      showToast("Return accepted.", { type: "success" });
      returnToken = "";
      await loadAssignments();
    } catch (error) {
      if (signal.aborted) return;
      showErrorToast(error);
      returnAcceptButton.disabled = false;
    }
  };

  area.onchange = renderArea;
  dataset.onchange = renderDataset;
  species.onchange = clearPreview;
  for (const input of [start, end]) input.oninput = clearPreview;
  control("model").onclick = openModelImport;
  control("collection").onclick = openCollectionImport;

  function details(label: string) {
    const element = document.createElement("details");
    const summary = document.createElement("summary");
    summary.dataset.i18n = label;
    summary.textContent = t(label);
    element.append(summary);
    return element;
  }

  preview.onclick = async () => {
    clearPreview();
    previewRequest = new AbortController();
    const { signal } = previewRequest;
    preview.disabled = true;
    const dismiss = showToast("Loading…", { duration: 0, signal });
    try {
      const result = await previewDistanceExport(projectId, species.value, start.value, end.value, signal);
      if (signal.aborted) return;
      status.replaceChildren(text("Matching tasks: {count}", { count: result.tasks.length }));
      if (result.unknown_time.length) {
        const unknown = details("Videos excluded because camera time is unknown");
        for (const row of result.unknown_time) {
          const path = document.createElement("p");
          path.textContent = row.video_path;
          unknown.append(path);
        }
        scope.append(unknown);
      }
      const excluded = result.tasks.filter(task => task.error).length;
      if (excluded) scope.append(text("Tasks unavailable for manual export: {count}", { count: excluded }));
      if (result.tasks.length) {
        const tasks = details("Inspect and select tasks");
        const list = document.createElement("div");
        list.className = "transfer-task-list";
        for (const task of result.tasks) {
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.disabled = Boolean(task.error);
          checkbox.checked = !task.error;
          if (checkbox.checked) selection.add(task.task_id);
          checkbox.onchange = () => {
            if (checkbox.checked) selection.add(task.task_id);
            else selection.delete(task.task_id);
            download.disabled = !selection.size || Boolean(downloadRequest && !downloadRequest.signal.aborted);
          };
          const label = document.createElement("label");
          label.append(checkbox, [task.video_path, task.recorded_start, task.completion_outcome,
            task.is_missing ? t("Missing footage") : null, task.error].filter(Boolean).join(" · "));
          list.append(label);
        }
        tasks.append(list);
        scope.append(tasks);
      }
      download.disabled = !selection.size;
    } catch (error) {
      if (!signal.aborted) showErrorToast(error);
    } finally {
      dismiss();
      if (!signal.aborted) preview.disabled = !species.value;
    }
  };

  download.onclick = async () => {
    downloadRequest = new AbortController();
    const { signal } = downloadRequest;
    download.disabled = true;
    const dismiss = showToast("Preparing download…", { duration: 0, signal });
    try {
      await downloadDistanceExport(projectId, [...selection], signal);
    } catch (error) {
      if (!signal.aborted) showErrorToast(error);
    } finally {
      dismiss();
      if (!signal.aborted) {
        downloadRequest = undefined;
        download.disabled = !selection.size;
      }
    }
  };

  document.addEventListener("review-language-change", () => {
    if (!page.hidden) translateDom(page);
  });

  return {
    open(id: string, name: string, initialArea?: string) {
      resetImports();
      projectId = id;
      control("project").textContent = name;
      control("empty").hidden = Boolean(id);
      area.disabled = !id;
      area.value = [...area.options].some(option => option.value === initialArea) ? initialArea! : "results";
      page.hidden = false;
      species.value = start.value = end.value = "";
      renderArea();
    },
    close() {
      resetImports();
      lifetime.abort();
      clearPreview();
      page.hidden = true;
    },
  };
}
