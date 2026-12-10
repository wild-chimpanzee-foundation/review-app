import { showToast, showErrorToast } from "../../shared/toast";
import { request } from "../../shared/http";
import { field, text } from "../../shared/dialog";
import { icon } from "../../shared/lucide";
import { t } from "../../shared/i18n";

type PathComparison = { text: string; changed: boolean | null }[][][];
type Clip = { id: string; name: string; missing: boolean; path_comparison?: PathComparison };
type FolderReview = {
  clips: Clip[];
  deployments: { id: string; name: string; reasons: string[] }[];
  can_assign: boolean;
  folder: string;
  new_comparison_candidates: string[];
  needs_reference_review: boolean;
  ordinary_unavailable: boolean;
  review_note: string | null;
};
export type FolderReviewQueue = {
  position: number;
  total: number;
  previous: () => void;
  skip: () => void;
  resolved: () => void;
  exit: () => void;
  isCurrent: () => boolean;
};
type AssignmentPreview = {
  fingerprint: string;
  changed: number;
  blocked: number;
  unchanged: number;
  rows: ({
    before: string | null;
    after: string | null;
    blocked: string | null;
    preserved: boolean;
  } & ({ name: string } | { count: number }))[];
};

let activeReviewDialog: HTMLDialogElement | undefined;

export function closeFolderReviewDialog() {
  activeReviewDialog?.close();
}

function action(label: string): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  return button;
}

function clipPlayer(
  projectId: string,
  heading: string,
  onClip?: (clip?: Clip) => void,
) {
  const section = document.createElement("section");
  const title = document.createElement("h3");
  title.textContent = heading;
  const select = document.createElement("select");
  const root = document.createElement("div");
  root.className = "player";
  root.innerHTML = '<div class="video-surface"><video controls preload="auto" playsinline></video><span class="media-message" role="status" hidden></span></div>';
  const video = root.querySelector("video")!;
  const message = root.querySelector<HTMLElement>(".media-message")!;
  const clipField = field(onClip ? "Comparison video" : "Video", select);
  section.append(title, ...(onClip ? [root, clipField] : [clipField, root]));
  let clips: Clip[] = [];

  function clear() {
    video.pause();
    video.removeAttribute("src");
    video.load();
  }

  function showMessage(label: string) {
    message.textContent = label;
    message.hidden = false;
    video.hidden = true;
  }

  video.addEventListener("error", () => showMessage("Unable to load this video."));

  function showClip() {
    const clip = clips[select.selectedIndex];
    clear();
    onClip?.(clip);
    if (!clip || clip.missing) {
      showMessage(clip ? "This video is unavailable." : "No comparison footage.");
      return;
    }
    video.hidden = false;
    message.hidden = true;
    video.src = `/api/species-review/videos/${encodeURIComponent(clip.id)}/media?project_id=${encodeURIComponent(projectId)}`;
  }
  select.onchange = showClip;
  return {
    section,
    clear,
    show(next: Clip[]) {
      clips = next;
      select.replaceChildren(...clips.map(clip => new Option(
        `${clip.name}${clip.missing ? " (Unavailable)" : ""}`,
        clip.id,
      )));
      select.disabled = clips.length < 2;
      clipField.hidden = !clips.length;
      showClip();
    },
  };
}

function showPathComparison(card: HTMLElement, comparison?: PathComparison) {
  card.hidden = !comparison;
  card.replaceChildren();
  if (!comparison) return;
  const title = document.createElement("h3");
  title.textContent = "Folder path comparison";
  const grid = document.createElement("div");
  grid.append(text("Folder to match"), text("Comparison deployment"));
  for (const [source, target] of comparison) {
    for (const segments of [source, target]) {
      const path = document.createElement("code");
      for (const segment of segments) {
        const content = document.createElement("span");
        if (segment.changed !== null) content.className = segment.changed ? "changed" : "positive";
        content.textContent = segment.text;
        path.append(content);
      }
      grid.append(path);
    }
  }
  card.append(title, grid);
}

export async function reviewFolder(
  projectId: string,
  deploymentId: string,
  folderId: string,
  onAssigned: () => void,
  onClosed?: () => void,
  queue?: FolderReviewQueue,
) {
  const params = new URLSearchParams({ project_id: projectId, folder_id: folderId });
  const folder = await request<FolderReview>(
    `/api/deployments/${encodeURIComponent(deploymentId)}/folder-clips?${params}&whole_folder=true`,
  );
  if (queue && !queue.isCurrent()) return;
  const dialog = document.createElement("dialog");
  dialog.className = "deployment-clip-dialog";
  dialog.setAttribute("aria-label", `Review folder: ${folder.folder}`);
  const title = document.createElement("h2");
  title.textContent = "Folder review";
  const target = document.createElement("select");
  for (const { id, name, reasons } of folder.deployments) {
    target.add(new Option(reasons.length ? `${name} · suggested` : name, id));
  }
  target.add(new Option("Unresolved", ""));
  target.value = folder.deployments.find(row => folder.new_comparison_candidates.includes(row.id))?.id
    ?? folder.deployments.find(row => row.reasons.length)?.id ?? deploymentId;

  const comparison = document.createElement("div");
  comparison.className = "deployment-folder-comparison";
  const pathComparison = document.createElement("section");
  pathComparison.className = "deployment-path-comparison";
  const source = clipPlayer(projectId, "Folder to match");
  const sourcePath = document.createElement("code");
  sourcePath.textContent = folder.folder;
  const candidate = clipPlayer(projectId, "Comparison deployment", clip => {
    sourcePath.hidden = Boolean(clip?.path_comparison);
    showPathComparison(pathComparison, clip?.path_comparison);
  });
  const reasons = document.createElement("small");
  const availability = document.createElement("p");
  availability.className = "deployment-folder-availability";
  function renderAvailability() {
    availability.textContent = folder.ordinary_unavailable
      ? `${t("Ordinary footage unavailable")}${folder.review_note ? ` · ${folder.review_note}` : ""}`
      : "";
  }
  renderAvailability();
  comparison.append(source.section, candidate.section);
  source.show([...folder.clips].sort((a, b) => Number(a.missing) - Number(b.missing)));
  source.section.append(sourcePath);
  candidate.section.firstElementChild!.after(field("Target deployment", target));
  candidate.section.append(reasons);

  const scope = document.createElement("details");
  const scopeTitle = document.createElement("summary");
  scopeTitle.textContent = "Assign individual clips";
  scope.append(scopeTitle);
  const selection = document.createElement("div");
  selection.className = "deployment-assignment-selection";
  const choices = folder.clips.map(clip => {
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = clip.id;
    selection.append(field(clip.name, checkbox));
    return checkbox;
  });
  scope.append(selection);
  scope.hidden = !folder.can_assign;

  const lifetime = new AbortController();
  let dismissComparison: (() => void) | undefined;
  let dismissPreview: (() => void) | undefined;
  const results = document.createElement("div");
  results.className = "deployment-assignment-preview";
  const actions = document.createElement("div");
  actions.className = "dialog-actions";
  let transitioning = false;
  if (queue) {
    const position = document.createElement("span");
    position.className = "deployment-folder-review-position";
    position.textContent = t("Folder {current} of {total}", { current: queue.position, total: queue.total });
    const previous = action("Back");
    previous.disabled = queue.position <= 1;
    previous.onclick = () => {
      transitioning = true;
      dialog.close();
      queue.previous();
    };
    const skip = action("Skip");
    skip.onclick = () => {
      transitioning = true;
      dialog.close();
      queue.skip();
    };
    actions.append(position, previous, skip);
  }
  const unavailable = action(folder.ordinary_unavailable ? "Reopen review" : "Mark ordinary footage unavailable");
  unavailable.className = "flat";
  unavailable.hidden = !folder.can_assign || !(folder.needs_reference_review || folder.ordinary_unavailable);
  actions.append(unavailable);
  const applyButton = action("Apply folder link");
  applyButton.className = "deployment-primary";
  const close = action("Manage deployments");
  close.className = "flat";
  close.prepend(icon("chevron-left"));
  applyButton.hidden = !folder.can_assign;
  applyButton.disabled = true;
  actions.append(applyButton);
  const header = document.createElement("div");
  header.className = "deployment-review-heading";
  const heading = document.createElement("div");
  heading.append(close, title);
  header.append(heading, actions);
  dialog.append(header, comparison, pathComparison, availability, results, scope);

  async function saveAvailability(note: string | null) {
    unavailable.disabled = true;
    const dismiss = showToast("Saving folder review…", { duration: 0, signal: lifetime.signal });
    try {
      const saved = await request<Pick<FolderReview, "ordinary_unavailable" | "review_note" | "needs_reference_review">>(
        `/api/deployments/folder-review/availability?${params}`,
        { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note }) },
      );
      folder.ordinary_unavailable = saved.ordinary_unavailable;
      folder.review_note = saved.review_note;
      folder.needs_reference_review = saved.needs_reference_review;
      renderAvailability();
      unavailable.textContent = t(folder.ordinary_unavailable ? "Reopen review" : "Mark ordinary footage unavailable");
      if (note !== null) {
        transitioning = true;
        dialog.close();
        if (queue) queue.resolved();
        else onAssigned();
      }
      return true;
    } catch (reason) {
      if (dialog.open) showErrorToast(reason);
      return false;
    } finally {
      dismiss();
      unavailable.disabled = false;
    }
  }

  unavailable.onclick = () => {
    if (folder.ordinary_unavailable) {
      void saveAvailability(null);
      return;
    }
    const prompt = document.createElement("dialog");
    prompt.className = "deployment-availability-dialog";
    const promptTitle = document.createElement("h2");
    promptTitle.textContent = t("Mark ordinary footage unavailable");
    const note = document.createElement("textarea");
    note.value = folder.review_note ?? "";
    const buttons = document.createElement("div");
    buttons.className = "dialog-actions";
    const cancel = action("Cancel");
    const save = action("Save");
    cancel.onclick = () => prompt.close();
    save.onclick = () => {
      save.disabled = true;
      void saveAvailability(note.value).then(saved => {
        if (saved) prompt.close();
        save.disabled = false;
      });
    };
    buttons.append(cancel, save);
    prompt.append(promptTitle, field("Optional note", note), buttons);
    document.body.append(prompt);
    prompt.addEventListener("close", () => prompt.remove(), { once: true });
    prompt.showModal();
  };

  let comparisonRevision = 0;
  let previewRevision = 0;
  let preview: AssignmentPreview | undefined;
  let busy = false;

  function assignment() {
    return {
      target_id: target.value || null,
      video_ids: choices.filter(checkbox => checkbox.checked).map(checkbox => checkbox.value),
    };
  }

  async function loadComparison() {
    const revision = ++comparisonRevision;
    candidate.show([]);
    reasons.textContent = folder.deployments.find(row => row.id === target.value)?.reasons.join(" · ") ?? "";
    dismissComparison?.();
    if (!target.value) return;
    const dismiss = showToast("Loading comparison footage…", { duration: 0, signal: lifetime.signal });
    dismissComparison = dismiss;
    try {
      const query = new URLSearchParams({ project_id: projectId, source_folder: folder.folder });
      const { clips } = await request<{ clips: Clip[] }>(
        `/api/deployments/${encodeURIComponent(target.value)}/comparison-clips?${query}`,
      );
      if (!dialog.open || revision !== comparisonRevision) return;
      candidate.show(clips);
    } catch (reason) {
      if (dialog.open && revision === comparisonRevision) showErrorToast(reason);
    } finally {
      dismiss();
    }
  }

  target.onchange = () => {
    void updatePreview();
    void loadComparison();
  };
  choices.forEach(checkbox => { checkbox.onchange = () => void updatePreview(); });

  function showPreview(plan: AssignmentPreview, individualClips: boolean) {
    const table = document.createElement("table");
    const headings = table.createTHead().insertRow();
    for (const label of [individualClips ? "Video" : "Videos", "Current deployment", "Target deployment", "Status", "Blockers"]) {
      const heading = document.createElement("th");
      heading.scope = "col";
      heading.textContent = label;
      headings.append(heading);
    }
    const body = table.createTBody();
    for (const row of plan.rows) {
      const item = body.insertRow();
      const cells = [
        "name" in row ? row.name : String(row.count),
        row.before ?? "Unresolved",
        row.after ?? "Unresolved",
        row.preserved ? "Individual exception preserved" : "",
        row.blocked ?? "",
      ];
      for (const value of cells) item.insertCell().textContent = value;
    }
    const tableContainer = document.createElement("div");
    tableContainer.append(table);
    results.replaceChildren(
      text(`Changed: ${plan.changed} · Unchanged/preserved: ${plan.unchanged} · Blocked: ${plan.blocked}`),
      tableContainer,
    );
  }

  function post(mode: "preview" | "apply", data: object) {
    return request<AssignmentPreview>(`/api/deployments/folder-assignment/${mode}?${params}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
  }

  async function updatePreview() {
    if (!folder.can_assign) return;
    const revision = ++previewRevision;
    const data = assignment();
    preview = undefined;
    applyButton.disabled = true;
    applyButton.replaceChildren(icon("check"), data.video_ids.length ? "Apply clip assignments" : "Apply folder link");
    results.replaceChildren();
    dismissPreview?.();
    const dismiss = showToast("Checking assignment changes…", { duration: 0, signal: lifetime.signal });
    dismissPreview = dismiss;
    try {
      const plan = await post("preview", data);
      if (!dialog.open || revision !== previewRevision) return;
      preview = plan;
      showPreview(plan, Boolean(data.video_ids.length));
      applyButton.disabled = Boolean(plan.blocked);
    } catch (reason) {
      if (dialog.open && revision === previewRevision) showErrorToast(reason);
    } finally {
      dismiss();
    }
  }

  async function apply() {
    if (busy || !preview || preview.blocked) return;
    busy = true;
    target.disabled = applyButton.disabled = close.disabled = true;
    choices.forEach(checkbox => { checkbox.disabled = true; });
    try {
      await post("apply", { ...assignment(), fingerprint: preview.fingerprint });
      transitioning = true;
      dialog.close();
      if (queue) queue.resolved();
      else onAssigned();
    } catch (reason) {
      if (dialog.open) {
        showErrorToast(reason);
        await updatePreview();
      }
    } finally {
      busy = false;
      target.disabled = close.disabled = false;
      applyButton.disabled = !preview || Boolean(preview.blocked);
      choices.forEach(checkbox => { checkbox.disabled = false; });
    }
  }

  applyButton.onclick = () => void apply();
  close.onclick = () => {
    transitioning = true;
    dialog.close();
    if (queue) queue.exit();
  };
  dialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
  dialog.addEventListener("close", () => {
    lifetime.abort();
    source.clear();
    candidate.clear();
    dialog.remove();
    if (activeReviewDialog === dialog) activeReviewDialog = undefined;
    if (!transitioning) onClosed?.();
  }, { once: true });
  document.body.append(dialog);
  activeReviewDialog = dialog;
  dialog.showModal();
  void loadComparison();
  void updatePreview();
}
