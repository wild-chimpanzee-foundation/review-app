import { showToast, showErrorToast } from "../../shared/toast";
import {
  addAssignmentRecipient, distributeAssignments, downloadPreparedPackages, getPreparationOptions,
  prepareAssignments, previewAssignmentDistance, type PreparationOptions,
} from "./api";
import { t } from "../../shared/i18n";
import { enhanceMultiSelect } from "../../shared/multi-select";
import "./assignment-preparation.css";

/** Assignment preparation owns its draft in the dialog; only the prepare call persists it. */
export function openAssignmentPreparation(projectId: string, onPrepared: () => void) {
  const dialog = document.createElement("dialog");
  dialog.className = "assignment-preparation-dialog";
  const heading = document.createElement("h2"); heading.textContent = t("Prepare assignments");
  const status = document.createElement("p"); status.setAttribute("role", "status");
  const body = document.createElement("div");
  const actions = document.createElement("div"); actions.className = "project-picker-actions";
  const cancel = document.createElement("button"); cancel.textContent = t("Cancel");
    const reviewButton = document.createElement("button"); reviewButton.textContent = t("Review assignment plan");
    const prepare = document.createElement("button"); prepare.textContent = t("Prepare selected assignments"); prepare.disabled = true;
    const downloadPrepared = document.createElement("button"); downloadPrepared.textContent = t("Download prepared packages"); downloadPrepared.hidden = true;
    actions.append(cancel, reviewButton, prepare, downloadPrepared); dialog.append(heading, status, body, actions); document.body.append(dialog);
  const lifetime = new AbortController();
  let distancePicker: ReturnType<typeof enhanceMultiSelect> | undefined;
  const cleanup = () => { lifetime.abort(); distancePicker?.close(); dialog.remove(); };
  cancel.onclick = () => { dialog.close(); cleanup(); };
  dialog.addEventListener("close", cleanup, { once: true });
  void getPreparationOptions(projectId, lifetime.signal).then(data => {
    if (dialog.open) render(data);
  }).catch(error => {
    if (dialog.open) showErrorToast(error);
  });
  dialog.showModal();

  function render(data: PreparationOptions) {
    type PrepRequest = { stage: string; recipient: string; video_ids: string[]; target_species?: string | null; start_time?: string | null; end_time?: string | null };
    const tabs = document.createElement("select");
    tabs.add(new Option(t("Species"), "species")); tabs.add(new Option(t("Distance"), "distance"));
    const recipientByUsername = new Map(data.recipients.map(item => [item.username, item.id]));
    const usernameByRecipient = new Map(data.recipients.map(item => [item.id, item.username]));
    const recipients = document.createElement("input"); recipients.placeholder = t("Comma-separated recipients for auto-distribution"); recipients.value = data.recipients.map(item => item.username).join(", ");
    const distribute = document.createElement("button"); distribute.type = "button"; distribute.textContent = t("Auto-distribute");
    const newRecipient = document.createElement("input"); newRecipient.placeholder = t("New recipient name"); newRecipient.hidden = !data.can_add_recipient;
    const addRecipient = document.createElement("button"); addRecipient.type = "button"; addRecipient.textContent = t("Add recipient"); addRecipient.hidden = !data.can_add_recipient;
    addRecipient.onclick = async () => {
      const { name, username } = await addAssignmentRecipient(projectId, newRecipient.value, lifetime.signal);
      if (!recipientByUsername.has(username)) {
        data.recipients.push({ id: name, username });
        recipientByUsername.set(username, name);
        usernameByRecipient.set(name, username);
      }
      recipients.value = data.recipients.map(item => item.username).join(", "); newRecipient.value = "";
      renderGroups();
    };
    const list = document.createElement("div"); list.className = "assignment-preparation-list";
    const distanceRequests = new Map<string, PrepRequest>();
    let retryRequests: PrepRequest[] | undefined;
    let retryClearIds: string[] = [];
    let reviewedRequests: PrepRequest[] | undefined;
    const preparedIds: string[] = [];
    const reviewPanel = document.createElement("section"); reviewPanel.className = "assignment-preparation-review"; reviewPanel.hidden = true;
    dialog.insertBefore(reviewPanel, actions);
    const distanceRows = new Map<string, { recipient: HTMLSelectElement; override: HTMLInputElement; start: HTMLInputElement; end: HTMLInputElement; summary: HTMLElement }>();
    let sharedStart: HTMLInputElement | undefined;
    let sharedEnd: HTMLInputElement | undefined;
    function invalidatePlan() { reviewedRequests = undefined; prepare.disabled = true; reviewPanel.hidden = true; body.inert = false; }
    const groupRecipients = new Map(data.species_groups.map(group => [group.id, group.recipient_id]));
    const recipientSelect = (value: string | null = null) => {
      const select = document.createElement("select"); select.add(new Option(t("Choose recipient"), ""));
      data.recipients.forEach(item => select.add(new Option(item.username, item.id)));
      select.value = value ?? ""; return select;
    };
    function renderGroups() {
      invalidatePlan();
      list.replaceChildren();
      for (const group of data.species_groups) {
        const row = document.createElement("label"); row.className = "assignment-preparation-row";
        const choice = document.createElement("input"); choice.type = "checkbox"; choice.checked = Boolean(groupRecipients.get(group.id));
        const recipient = recipientSelect(groupRecipients.get(group.id) ?? null);
        const workload = group.workload;
        row.append(choice, document.createTextNode(`${group.label || t("Other videos")} · ${workload.video_count} ${t("videos")} · ${workload.hours.toFixed(2)} ${t("hours")} · ${workload.video_count - workload.duration_count} ${t("unknown durations")}`), recipient);
        list.append(row);
        choice.onchange = () => { groupRecipients.set(group.id, choice.checked ? recipient.value : null); recipient.disabled = !choice.checked; invalidatePlan(); };
        recipient.onchange = () => { groupRecipients.set(group.id, choice.checked ? recipient.value : null); invalidatePlan(); };
        recipient.disabled = !choice.checked;
      }
    }
    function renderDistance() {
      distancePicker?.close();
      invalidatePlan(); distanceRequests.clear(); distanceRows.clear();
      list.replaceChildren();
      const species = document.createElement("select"); species.multiple = true; species.setAttribute("aria-label", t("Distance target species"));
      data.distance_species.forEach(item => species.add(new Option(item.label, item.scientific_name)));
      const sharedWindow = document.createElement("fieldset");
      const legend = document.createElement("legend"); legend.textContent = t("Shared recording time window");
      sharedStart = document.createElement("input"); sharedStart.type = "time"; sharedStart.setAttribute("aria-label", t("Start time"));
      sharedEnd = document.createElement("input"); sharedEnd.type = "time"; sharedEnd.setAttribute("aria-label", t("End time"));
      sharedWindow.append(legend, sharedStart, sharedEnd);
      const rows = document.createElement("div"); rows.className = "assignment-distance-rows";
      const changed = () => { for (const [key, row] of distanceRows) if (!row.override.checked) { distanceRequests.delete(key); row.summary.textContent = t("Time changes require a refreshed preview."); } invalidatePlan(); };
      sharedStart.onchange = sharedEnd.onchange = changed;
      function renderTargets() {
        distanceRequests.clear(); distanceRows.clear(); rows.replaceChildren(); invalidatePlan();
        for (const option of [...species.selectedOptions]) {
          const target = option.value;
          const card = document.createElement("article"); card.className = "assignment-distance-row";
          const title = document.createElement("strong"); title.textContent = option.textContent ?? target;
          const recipient = recipientSelect();
          const override = document.createElement("input"); override.type = "checkbox";
          const overrideLabel = document.createElement("label"); overrideLabel.append(override, document.createTextNode(t("Override shared time window")));
          const start = document.createElement("input"); start.type = "time"; start.disabled = true;
          const end = document.createElement("input"); end.type = "time"; end.disabled = true;
          const preview = document.createElement("button"); preview.type = "button"; preview.textContent = t("Refresh preview");
          const summary = document.createElement("p"); summary.setAttribute("role", "status");
          const details = document.createElement("div"); details.className = "assignment-distance-details";
          const invalidate = () => { distanceRequests.delete(target); summary.textContent = t("Time changes require a refreshed preview."); invalidatePlan(); };
          override.onchange = () => { start.disabled = end.disabled = !override.checked; invalidate(); };
          start.onchange = end.onchange = invalidate;
          recipient.onchange = invalidatePlan;
          preview.onclick = async () => {
            distanceRequests.delete(target); summary.textContent = t("Loading…");
            try {
              const from = override.checked ? start.value : sharedStart?.value ?? "";
              const to = override.checked ? end.value : sharedEnd?.value ?? "";
              const result = await previewAssignmentDistance(projectId, target, from || null, to || null, lifetime.signal);
              summary.textContent = `${result.videos.length} ${t("videos")} · ${result.unknown_time_count} ${t("unknown times")} · ${result.unresolved_camera_count} ${t("unresolved cameras")}`;
              const table = document.createElement("table");
              const header = table.createTHead().insertRow();
              for (const label of ["Video", "Camera", "Recorded time", "Availability"]) {
                const cell = document.createElement("th"); cell.textContent = t(label); header.append(cell);
              }
              const body = table.createTBody();
              for (const video of result.videos) {
                const row = body.insertRow();
                for (const value of [video.video_path, video.camera_id ?? "", video.recorded_start ?? t("Unknown time"), t(video.is_missing ? "Missing" : "Available")]) row.insertCell().textContent = value;
              }
              details.replaceChildren(table);
              if (result.videos.length) distanceRequests.set(target, { stage: "distance", recipient: recipient.value,
                target_species: target, start_time: from || null, end_time: to || null, video_ids: result.videos.map(video => video.video_id) });
            } catch (error) { if (dialog.open) showErrorToast(error); }
          };
          card.append(title, recipient, overrideLabel, start, end, preview, summary, details); rows.append(card);
          distanceRows.set(target, { recipient, override, start, end, summary });
        }
      }
      species.onchange = renderTargets;
      list.append(species, sharedWindow, rows);
      distancePicker = enhanceMultiSelect(species);
    }
    tabs.onchange = () => tabs.value === "species" ? renderGroups() : renderDistance();
    distribute.onclick = async () => {
      const enteredNames = recipients.value.split(",").map(item => item.trim()).filter(Boolean);
      if (!enteredNames.length) { showToast("Enter recipients to distribute work.", { type: "warning" }); return; }
      const names = enteredNames.map(name => recipientByUsername.get(name)).filter((name): name is string => Boolean(name));
      if (names.length !== enteredNames.length) { showToast("Choose recipients from the available usernames.", { type: "warning" }); return; }
      const draft = await distributeAssignments(projectId, names, lifetime.signal);
      data.species_groups = draft.chunks.map(chunk => ({ id: chunk.chunk_id, label: chunk.label, video_ids: chunk.video_ids,
        recipient_id: Object.entries(draft.mapping).find(([, ids]) => ids.includes(chunk.chunk_id))?.[0] ?? null,
        recipient: usernameByRecipient.get(Object.entries(draft.mapping).find(([, ids]) => ids.includes(chunk.chunk_id))?.[0] ?? "") ?? null,
        workload: { video_count: chunk.video_count, camera_count: 0, hours: chunk.hours, duration_count: chunk.video_count } }));
      groupRecipients.clear(); data.species_groups.forEach(group => groupRecipients.set(group.id, group.recipient_id));
      renderGroups();
    };
    body.replaceChildren(tabs, recipients, distribute, newRecipient, addRecipient, list); renderGroups();
    reviewButton.onclick = () => {
      const selected: PrepRequest[] = [];
      if (tabs.value === "species") {
        const byRecipient = new Map<string, string[]>();
        for (const group of data.species_groups) {
          const recipient = groupRecipients.get(group.id);
          if (recipient) byRecipient.set(recipient, [...(byRecipient.get(recipient) ?? []), ...group.video_ids]);
        }
        for (const [recipient, ids] of byRecipient) selected.push({ stage: "species", recipient, video_ids: [...new Set(ids)] });
      } else {
        for (const [target, draft] of distanceRequests) {
          const recipient = distanceRows.get(target)?.recipient.value ?? "";
          if (recipient) selected.push({ ...draft, recipient });
        }
      }
      if (!selected.length) { showToast("Select work and a recipient first.", { type: "warning" }); return; }
      const unassigned = tabs.value === "species"
        ? data.species_groups.flatMap(group => groupRecipients.get(group.id) ? [] : group.video_ids) : [];
      reviewedRequests = selected; retryRequests = undefined; retryClearIds = unassigned;
      const byRecipient = new Map<string, PrepRequest[]>();
      for (const item of selected) byRecipient.set(item.recipient, [...(byRecipient.get(item.recipient) ?? []), item]);
      reviewPanel.replaceChildren();
      const title = document.createElement("h3"); title.textContent = t("Review and prepare"); reviewPanel.append(title);
      for (const [recipient, entries] of byRecipient) {
        const line = document.createElement("p");
        const videoCount = entries.reduce((sum, item) => sum + item.video_ids.length, 0);
        line.textContent = `${usernameByRecipient.get(recipient) ?? "Unknown annotator"} · ${entries.length} ${t("requests")} · ${videoCount} ${t("videos")}`;
        reviewPanel.append(line);
      }
      const back = document.createElement("button"); back.textContent = t("Back to editing");
      back.onclick = () => { reviewPanel.hidden = true; body.inert = false; reviewedRequests = undefined; prepare.disabled = true; reviewButton.hidden = false; };
      reviewPanel.append(back); reviewPanel.hidden = false; body.inert = true; prepare.disabled = false; reviewButton.hidden = true;
      status.textContent = "";
    };
    prepare.onclick = async () => {
      const requests = retryRequests ?? reviewedRequests;
      if (!requests?.length) { showToast("Review the assignment plan first.", { type: "warning" }); return; }
      const clearIds = retryRequests ? retryClearIds : retryClearIds;
      const result = await prepareAssignments(projectId, requests, clearIds, lifetime.signal);
      retryRequests = requests.filter((_, index) => !result.outcomes[index]?.ok);
      retryClearIds = retryRequests.length ? clearIds : [];
      const successful = result.outcomes.filter(item => item.ok && item.id);
      preparedIds.push(...successful.map(item => item.id!));
      status.textContent = result.outcomes.map(item => item.ok
        ? `${item.recipient}: ${item.video_count} ${t("videos")} prepared${item.missing_video_ids?.length ? ` · ${item.missing_video_ids.length} ${t("missing")}` : ""}`
        : item.error ?? t("Preparation failed")).join("\n");
      if (preparedIds.length) { downloadPrepared.hidden = false; onPrepared(); }
      prepare.disabled = retryRequests.length === 0;
      reviewButton.hidden = true;
      if (!retryRequests.length) retryRequests = undefined;
    };
    downloadPrepared.onclick = () => {
      const { signal } = lifetime;
      void downloadPreparedPackages(projectId, preparedIds, signal).catch(error => {
        if (!signal.aborted) showErrorToast(error);
      });
    };
  }
}
