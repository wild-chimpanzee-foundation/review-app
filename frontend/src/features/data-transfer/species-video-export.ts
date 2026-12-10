import { showToast, showErrorToast } from "../../shared/toast";
import { downloadFile, request } from "../../shared/http";
import { field, showDialog, text } from "../../shared/dialog";
import { getLanguage, t } from "../../shared/i18n";
import { enhanceMultiSelect } from "../../shared/multi-select";

type Option = { scientific_name: string; display_name: string };

export function openSpeciesVideoExport(projectId: string, lang = getLanguage()) {
  const controller = new AbortController();
  const { signal } = controller;
  const url = `/api/overview/${encodeURIComponent(projectId)}/species-video-export`;
  const locale = `lang=${encodeURIComponent(lang)}`;
  const select = document.createElement("select");
  select.multiple = true;
  select.size = 8;
  select.setAttribute("aria-label", t("Species"));
  const picker = enhanceMultiSelect(select);
  const status = text("This project has no manually annotated species.");
  status.hidden = true;
  status.setAttribute("role", "status");
  showDialog("Export Species footage", [
    text("Download manually annotated videos grouped into species folders."),
    field("Species", select),
    status,
  ], "Download", async () => {
    const species_names = [...select.selectedOptions].map(option => option.value);
    if (!species_names.length) throw new Error(t("Select at least one species to export."));
    const dismiss = showToast("Preparing download…", { duration: 0, signal });
    try {
      await downloadFile(`${url}?${locale}`, {
        method: "POST",
        signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ species_names }),
      });
      return true;
    } finally {
      dismiss();
    }
  });
  document.querySelector<HTMLDialogElement>("#dialog")!.addEventListener(
    "close", () => { controller.abort(); picker.close(); }, { once: true },
  );
  const dismiss = showToast("Loading…", { duration: 0, signal });
  void request<{ species: Option[] }>(`${url}/options?${locale}`, { signal }).then(data => {
    signal.throwIfAborted();
    select.replaceChildren(...data.species.map(item => new Option(item.display_name, item.scientific_name)));
    status.hidden = Boolean(data.species.length);
  }).catch(error => {
    if (!signal.aborted) showErrorToast(error);
  }).finally(dismiss);
}
