import { showToast, showErrorToast } from "../../shared/toast";
import { request } from "../../shared/http";
import { field, showDialog } from "../../shared/dialog";
import { closeFolderReviewDialog, reviewFolder, type FolderReviewQueue } from "./folder-review";
import { icon } from "../../shared/lucide";
import "./i18n";
import { t } from "../../shared/i18n";
import "./page.css";

type Assignment = { deployment: string | null; count: number };
type Folder = {
  id: string;
  folder: string;
  root_id: string | null;
  assignments: Assignment[];
  ordinary_unavailable: boolean;
  new_comparison_candidates: string[];
  unmatched_references?: boolean;
};
type Deployment = {
  id: string;
  deployment_id: string;
  name?: string | null;
  camera_id?: string | null;
  installation_date?: string | null;
  retrieval_date?: string | null;
  transect_id?: string | null;
  habitat?: string | null;
  notes?: string | null;
  total_videos?: number;
  reference_videos?: number;
  labeled?: number;
  hours?: number;
  thumbnail_url?: string | null;
};
type Inventory = {
  deployments: Deployment[];
  can_manage: boolean;
  folders: Folder[];
  roots: { id: string; path: string }[];
  links: { deployment_id: string; root_id: string | null; folder: string }[];
};
type Group = "no_reference" | "no_ordinary" | "matched";
const GROUPS: Group[] = ["no_reference", "no_ordinary", "matched"];
const GROUP_LABELS: Record<Group, string> = {
  no_reference: "No reference video", no_ordinary: "No ordinary video", matched: "Matched",
};
const FIELDS = ["deployment_id", "name", "camera_id", "installation_date", "retrieval_date", "transect_id", "habitat", "notes"] as const;
const LABELS: Record<(typeof FIELDS)[number], string> = {
  deployment_id: "Deployment ID", name: "Display name", camera_id: "Camera ID",
  installation_date: "Installation date", retrieval_date: "Retrieval date",
  transect_id: "Transect ID", habitat: "Habitat", notes: "Notes",
};
function byId<T extends HTMLElement>(id: string): T { return document.getElementById(id) as T; }
function n(value: unknown): number { return Number.isFinite(value) ? Number(value) : 0; }
function projectUrl(projectId: string) { return `project_id=${encodeURIComponent(projectId)}`; }

export function deploymentThumbnail(url?: string | null): HTMLImageElement {
  const image = document.createElement("img");
  image.className = "deployment-thumbnail";
  image.alt = "";
  image.loading = "lazy";
  if (url) {
    image.src = url;
    image.onerror = () => { image.hidden = true; };
  } else image.hidden = true;
  return image;
}

function groupOf(row: Deployment): Group {
  const total = n(row.total_videos);
  const references = n(row.reference_videos);
  if (!references) return "no_reference";
  if (references >= total) return "no_ordinary";
  return "matched";
}

export function setupDeployments(actions: {
  deploymentLink: (id: string) => HTMLAnchorElement;
  review: (deploymentId: string) => void;
  back: (fromDetails: boolean) => void;
}) {
  const page = byId("deployments-page");
  const host = byId("deployments-content");
  const status = byId("deployments-status");
  let projectId = "";
  let selectedId: string | undefined;
  let inventory: Deployment[] = [];
  let manage = false;
  let inventoryFolders: Folder[] = [];
  let inventoryRoots: Inventory["roots"] = [];
  let inventoryLinks: Inventory["links"] = [];
  let loadVersion = 0;
  let reviewQueueVersion = 0;

  function close() {
    loadVersion++;
    reviewQueueVersion++;
    closeFolderReviewDialog();
    page.hidden = true;
  }
  async function openEditor(project: string, deploymentId: string, onSaved: () => void) {
    const version = loadVersion;
    const current = () => version === loadVersion && byId<HTMLSelectElement>("project").value === project;
    try {
      const data = await request<Inventory>(`/api/deployments?${projectUrl(project)}`);
      if (!current()) return;
      if (!data.can_manage) throw new Error(t("Admin access required"));
      const existing = data.deployments.find(row => row.id === deploymentId);
      if (!existing) throw new Error(t("Deployment was not found."));
      editor(project, existing, onSaved);
    } catch (error) {
      if (current()) showErrorToast(error);
    }
  }
  function editor(project: string, existing: Deployment | undefined, onSaved: () => void) {
    const inputs = {} as Record<(typeof FIELDS)[number], HTMLInputElement | HTMLTextAreaElement>;
    for (const key of FIELDS) {
      const input = key === "notes" ? document.createElement("textarea") : document.createElement("input");
      input.value = String(existing?.[key] ?? "");
      input.name = key;
      if (key === "deployment_id" && existing) input.readOnly = true;
      if (key === "deployment_id") input.required = true;
      inputs[key] = input;
    }
    showDialog(existing ? "Edit deployment" : "Add deployment", FIELDS.map(key => {
      inputs[key].className = "deployment-field-input";
      if (key === "installation_date" || key === "retrieval_date") (inputs[key] as HTMLInputElement).type = "date";
      return field(`${t(LABELS[key])} ${t(key === "deployment_id" ? "(required)" : "(optional)")}`, inputs[key]);
    }), "Save", async () => {
      const body = Object.fromEntries(FIELDS.map(key => [key, inputs[key].value.trim() || null]));
      const url = `/api/deployments${existing ? `/${encodeURIComponent(existing.id)}` : ""}?${projectUrl(project)}`;
      const result = await request<{ id: string }>(url, {
        method: existing ? "PATCH" : "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
      });
      await onSaved();
      return Boolean(result.id);
    });
  }
  function render() {
    host.replaceChildren();
    const back = byId<HTMLButtonElement>("deployments-back");
    const pageTitle = page.querySelector("h1")!;
    pageTitle.textContent = t("Deployments");
    const detail = selectedId ? inventory.find(row => row.id === selectedId) : undefined;
    if (detail) {
      back.replaceChildren(icon("chevron-left"), document.createTextNode(` ${t("Deployments")}`));
      pageTitle.hidden = true;
      const heading = document.createElement("div"); heading.className = "deployment-detail-heading";
      const identity = document.createElement("div"); identity.className = "deployment-detail-identity";
      const title = document.createElement("h2"); title.textContent = detail.name || detail.deployment_id;
      identity.append(title);
      if (detail.name && detail.name !== detail.deployment_id) {
        const id = document.createElement("span"); id.textContent = detail.deployment_id; identity.append(id);
      }
      heading.append(identity, deploymentCounts(detail.total_videos, detail.reference_videos));
      const controls = document.createElement("div"); controls.className = "deployment-detail-actions";
      if (manage) {
        const edit = document.createElement("button");
        edit.append(icon("pencil"), t("Edit deployment"));
        edit.onclick = () => void openEditor(projectId, detail.id, () => load(projectId, selectedId)); controls.append(edit);
      }
      const review = document.createElement("button");
      review.append(icon("message-square-check"), t("Open review"));
      review.className = "deployment-primary";
      review.disabled = !n(detail.total_videos);
      review.onclick = () => actions.review(detail.id); controls.append(review);
      heading.append(controls); host.append(heading);
      const metadata = document.createElement("dl");
      metadata.className = "deployment-metadata";
      for (const key of FIELDS.slice(2)) {
        const value = detail[key];
        if (!value) continue;
        const entry = document.createElement("div");
        const label = document.createElement("dt");
        label.textContent = t(LABELS[key]);
        const data = document.createElement("dd");
        data.textContent = value;
        entry.append(label, data);
        metadata.append(entry);
      }
      if (metadata.children.length) host.append(metadata);
      const h = document.createElement("h3"); h.textContent = t("Folders"); host.append(h);
      const folders = new Map<string, { rootId: string | null; path: string; clips: number; folder?: Folder }>();
      const keyFor = (root: string | null, folder: string) => JSON.stringify([root, folder]);
      for (const link of inventoryLinks) {
        if (link.deployment_id !== detail.id) continue;
        folders.set(keyFor(link.root_id, link.folder), { rootId: link.root_id, path: link.folder, clips: 0 });
      }
      for (const folder of inventoryFolders) {
        const assignment = folder.assignments.find(item => item.deployment === detail.deployment_id);
        const key = keyFor(folder.root_id, folder.folder);
        if (assignment || folders.has(key)) {
          folders.set(key, { rootId: folder.root_id, path: folder.folder, clips: assignment?.count ?? 0, folder });
        }
      }
      if (!folders.size) {
        const empty = document.createElement("p"); empty.className = "hint"; empty.textContent = t("No folders are linked to this deployment."); host.append(empty);
      } else {
        const list = document.createElement("div"); list.className = "deployment-folders";
        for (const entry of [...folders.values()].sort((a, b) => a.path.localeCompare(b.path))) {
          const folder = entry.folder;
          const row = document.createElement("article"); row.className = "deployment-folder-card";
          const path = document.createElement("strong"); path.textContent = entry.path;
          const count = document.createElement("span"); count.textContent = t("Videos in this deployment ({count})", { count: entry.clips });
          const description = document.createElement("div");
          description.append(path);
          const root = inventoryRoots.find(root => root.id === entry.rootId);
          if (root && inventoryRoots.length > 1) {
            const rootPath = document.createElement("small");
            rootPath.textContent = root.path;
            description.append(rootPath);
          }
          description.append(count);
          if (folder?.ordinary_unavailable || folder?.new_comparison_candidates.length) {
            const state = document.createElement("small");
            state.textContent = t(folder.ordinary_unavailable ? "No ordinary video is available" : "Comparison deployment found");
            description.append(state);
          }
          const inspect = document.createElement("button");
          inspect.className = "flat";
          inspect.textContent = t("Review folder");
          inspect.onclick = async () => {
            if (!folder) return;
            inspect.disabled = true;
            const reviewedProject = projectId;
            const current = () => !page.hidden && projectId === reviewedProject && selectedId === detail.id;
            try {
              await reviewFolder(reviewedProject, detail.id, folder.id, () => {
                if (current()) {
                  void load(reviewedProject, detail.id);
                }
              });
            } catch (error) {
              if (current()) showErrorToast(error);
            } finally {
              inspect.disabled = false;
            }
          };
          row.append(description);
          if (folder && entry.clips) row.append(inspect);
          list.append(row);
        }
        host.append(list);
      }
      return;
    }

    back.replaceChildren(icon("chevron-left"), document.createTextNode(` ${t("Overview")}`));
    pageTitle.hidden = false;
    const toolbar = document.createElement("div"); toolbar.className = "deployments-toolbar";
    const search = document.createElement("input"); search.type = "search"; search.placeholder = t("Search deployments"); search.setAttribute("aria-label", t("Search deployments"));
    const add = document.createElement("button");
    add.append(icon("plus"), t("Add deployment"));
    add.hidden = !manage;
    add.className = "deployment-primary";
    add.onclick = () => editor(projectId, undefined, () => load(projectId));
    toolbar.append(search, add); host.append(toolbar);
    const tabs = document.createElement("div"); tabs.className = "deployment-tabs"; tabs.setAttribute("role", "tablist"); host.append(tabs);
    const panel = document.createElement("div"); panel.className = "deployment-tab-panel"; host.append(panel);
    let selectedGroup: Group = (["matched", "no_reference", "no_ordinary"] as const)
      .find(group => inventory.some(row => groupOf(row) === group)) ?? "matched";
    const tabButtons = new Map<Group, HTMLButtonElement>();
    for (const group of GROUPS) {
      const tab = document.createElement("button"); tab.type = "button"; tab.className = "flat deployment-tab";
      tab.setAttribute("role", "tab"); tab.onclick = () => { selectedGroup = group; paint(); };
      tabButtons.set(group, tab); tabs.append(tab);
    }
    function paint() {
      const term = search.value.trim().toLocaleLowerCase();
      const rows = inventory.filter(row => `${row.name ?? ""} ${row.deployment_id} ${row.camera_id ?? ""} ${row.transect_id ?? ""}`.toLocaleLowerCase().includes(term));
      for (const group of GROUPS) {
        const tab = tabButtons.get(group)!;
        tab.textContent = `${t(GROUP_LABELS[group])} (${rows.filter(row => groupOf(row) === group).length})`;
        tab.setAttribute("aria-selected", String(group === selectedGroup));
        tab.classList.toggle("active", group === selectedGroup);
      }
      const matches = rows.filter(row => groupOf(row) === selectedGroup);
      const grid = document.createElement("div"); grid.className = "deployments-grid";
      for (const row of matches) grid.append(card(row));
      panel.replaceChildren(grid);
      if (!matches.length) {
        const empty = document.createElement("p"); empty.className = "hint";
        empty.textContent = t(inventory.length ? (term ? "No deployments match your search." : "No deployments in this group.") : "No deployments are available.");
        panel.append(empty);
      }
    }
    search.oninput = paint;
    paint();
  }
  function card(row: Deployment): HTMLElement {
    const card = actions.deploymentLink(row.id);
    card.className = "deployment-inventory-card";
    const image = deploymentThumbnail(row.thumbnail_url);
    const title = document.createElement("span");
    title.className = "deployment-card-title";
    title.textContent = row.name || row.deployment_id;
    title.title = row.name || row.deployment_id;
    const publicId = document.createElement("small"); publicId.textContent = row.name && row.name !== row.deployment_id ? row.deployment_id : "";
    card.append(image, title, publicId, deploymentCounts(row.total_videos, row.reference_videos));
    return card;
  }
  async function load(project: string, detailId?: string) {
    const version = ++loadVersion;
    projectId = project;
    selectedId = detailId;
    status.hidden = Boolean(project);
    if (!project) {
      return;
    }
    let data: Inventory;
    try {
      data = await request<Inventory>(`/api/deployments?${projectUrl(project)}`);
    } catch (error) {
      if (version === loadVersion && !page.hidden) showErrorToast(error);
      return false;
    }
    if (version !== loadVersion || page.hidden) return false;
    inventory = data.deployments;
    inventoryFolders = data.folders;
    inventoryLinks = data.links;
    inventoryRoots = data.roots;
    manage = data.can_manage;
    if (selectedId && !inventory.some(row => row.id === selectedId)) {
      showToast("This deployment is unavailable for the selected project.", { type: "warning" });
      selectedId = undefined;
    }
    render();
    return true;
  }
  function open(project: string, deploymentId?: string, reviewReferences = false) {
    host.replaceChildren();
    page.hidden = false;
    void load(project, deploymentId).then(loaded => {
      if (!loaded || !reviewReferences || page.hidden) return;
      const queue = inventoryFolders.filter(folder => folder.unmatched_references);
      if (!queue.length) {
        showToast("There are no reference folders waiting for review.");
        return;
      }
      let index = 0;
      let applied = 0;
      let skipped = 0;
      const queueVersion = ++reviewQueueVersion;
      const current = () => queueVersion === reviewQueueVersion && !page.hidden;
      const reviewNext = () => {
        if (!current()) return;
        if (index >= queue.length) {
          void load(projectId, selectedId).then(loaded => {
            if (!loaded || !current()) return;
            showToast("Folder review complete. Applied: {applied}; skipped: {skipped}.", {
              type: "success", values: { applied, skipped },
            });
          });
          return;
        }
        const folder = queue[index];
        const advance: FolderReviewQueue["resolved"] = () => {
          if (!current()) return;
          applied++;
          index++;
          reviewNext();
        };
        void reviewFolder(projectId, "_review", folder.id, advance, () => {
          if (current()) void load(projectId, selectedId);
        }, {
          position: index + 1,
          total: queue.length,
          previous: () => {
            if (!current()) return;
            index = Math.max(0, index - 1);
            reviewNext();
          },
          skip: () => {
            if (!current()) return;
            skipped++;
            index++;
            reviewNext();
          },
          resolved: advance,
          exit: () => {
            if (current()) void load(projectId, selectedId);
          },
          isCurrent: current,
        }).catch(error => { if (current()) showErrorToast(error); });
      };
      reviewNext();
    });
  }
  byId<HTMLButtonElement>("deployments-back").onclick = () => {
    actions.back(Boolean(selectedId));
  };
  document.addEventListener("review-language-change", () => {
    if (!page.hidden) render();
  });
  return { open, openEditor, close };
}
export function deploymentCounts(total = 0, references = 0): HTMLElement {
  const wrap = document.createElement("div"); wrap.className = "deployment-count-badges";
  const ordinary = document.createElement("span");
  ordinary.textContent = t("Ordinary videos ({count})", { count: Math.max(0, total - references) });
  const referenceCount = document.createElement("span");
  referenceCount.textContent = t("Reference videos ({count})", { count: references });
  wrap.append(ordinary, referenceCount);
  return wrap;
}
