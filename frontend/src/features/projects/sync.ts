import { request } from "../../shared/http";
import { t } from "../../shared/i18n";

export type ProjectSyncStats = { scanned: number; added: number; updated: number; removed: number };

type ProjectSyncJob = {
  job_id: string;
  status: "running" | "complete" | "error";
  current: number;
  total: number;
  filename: string;
  stats?: ProjectSyncStats;
  error?: string;
};

const activeProjects = new Set<string>();

type SyncPopout = {
  root: HTMLElement;
  title: HTMLElement;
  titleKey: string;
  status: HTMLElement;
  progress: HTMLProgressElement;
  summary: HTMLElement;
  close: HTMLButtonElement;
};

let popout: SyncPopout | undefined;

function syncPopout(): SyncPopout {
  if (popout?.root.isConnected) return popout;
  const root = document.createElement("section");
  root.className = "project-sync-popout";
  root.setAttribute("role", "status");
  root.setAttribute("aria-live", "polite");
  const heading = document.createElement("div");
  heading.className = "project-sync-popout-heading";
  const title = document.createElement("strong");
  title.textContent = t("Syncing videos");
  const close = document.createElement("button");
  close.type = "button";
  close.className = "flat";
  close.textContent = t("Close");
  close.hidden = true;
  close.onclick = () => { root.hidden = true; };
  heading.append(title, close);
  const status = document.createElement("p");
  status.className = "project-sync-popout-status";
  const progress = document.createElement("progress");
  progress.max = 1;
  progress.setAttribute("aria-label", t("Video sync progress"));
  const summary = document.createElement("div");
  summary.className = "project-sync-popout-summary";
  root.append(heading, status, progress, summary);
  document.body.append(root);
  popout = { root, title, titleKey: "Syncing videos", status, progress, summary, close };
  return popout;
}

function setSyncTitle(view: SyncPopout, key: string): void {
  view.titleKey = key;
  view.title.textContent = t(key);
}

export function renderProjectSyncSummary(container: HTMLElement, stats: ProjectSyncStats): void {
  container.replaceChildren();
  for (const [label, value] of [
    ["Videos scanned", stats.scanned],
    ["Videos added", stats.added],
    ["Videos updated", stats.updated],
    ["Videos removed", stats.removed],
  ] as const) {
    const row = document.createElement("p");
    const name = document.createElement("span");
    name.textContent = t(label);
    const count = document.createElement("strong");
    count.textContent = value.toLocaleString();
    row.append(name, count);
    container.append(row);
  }
  container.classList.add("project-sync-popout-summary");
}

function showSyncSummary(stats: ProjectSyncStats): void {
  const view = syncPopout();
  view.root.hidden = false;
  setSyncTitle(view, "Video sync complete");
  view.status.textContent = t("Video sync complete");
  view.progress.value = 1;
  renderProjectSyncSummary(view.summary, stats);
  view.close.hidden = false;
}

document.addEventListener("review-language-change", () => {
  if (!popout?.root.isConnected) return;
  setSyncTitle(popout, popout.titleKey);
  popout.close.textContent = t("Close");
  popout.progress.setAttribute("aria-label", t("Video sync progress"));
});

export function isProjectSyncActive(projectId: string): boolean {
  return activeProjects.has(projectId);
}

export async function syncProject(
  projectId: string,
  options: { showSummary?: boolean } = {},
): Promise<ProjectSyncStats> {
  if (activeProjects.has(projectId)) throw new Error("A video sync is already running for this project.");
  activeProjects.add(projectId);
  const view = syncPopout();
  view.root.hidden = false;
  setSyncTitle(view, "Syncing videos");
  view.status.textContent = t("Preparing video scan…");
  view.summary.replaceChildren();
  view.progress.hidden = false;
  view.progress.value = 0;
  view.close.hidden = true;
  try {
    const started = await request<{ job_id: string }>(
      `/api/projects/${encodeURIComponent(projectId)}/sync`, { method: "POST" },
    );
    while (true) {
      const job = await request<ProjectSyncJob>(
        `/api/projects/${encodeURIComponent(projectId)}/sync/${encodeURIComponent(started.job_id)}`,
      );
      view.progress.value = job.total ? Math.min(1, job.current / job.total) : 0;
      view.status.textContent = job.total
        ? job.filename
          ? t("{current} / {total} videos · {filename}", {
            current: job.current.toLocaleString(), total: job.total.toLocaleString(), filename: job.filename,
          })
          : t("{current} / {total} videos", {
            current: job.current.toLocaleString(), total: job.total.toLocaleString(),
          })
        : t("Preparing video scan…");
      if (job.status === "error") {
        throw new Error(job.error || t("Video sync failed."));
      }
      if (job.status === "complete" && job.stats) {
        if (options.showSummary === false) view.root.hidden = true;
        else showSyncSummary(job.stats);
        return job.stats;
      }
      await new Promise(resolve => window.setTimeout(resolve, 350));
    }
  } catch (error) {
    setSyncTitle(view, "Video sync failed.");
    view.status.textContent = error instanceof Error ? error.message : String(error);
    view.progress.hidden = true;
    view.close.hidden = false;
    throw error;
  } finally {
    activeProjects.delete(projectId);
  }
}
