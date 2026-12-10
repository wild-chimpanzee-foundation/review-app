import { showToast, showErrorToast } from "../../shared/toast";
import { request } from "../../shared/http";
import { downloadAssignmentReturn, type AssignmentSummary } from "../data-transfer/api";
import { assignmentSummaryTable } from "../data-transfer/assignment-summary";
import { setupLocationMap, type VideoLocation } from "./location-map";
import { showResultsExport } from "../data-transfer/page";
import { localizedName, t } from "../../shared/i18n";
import { deploymentCounts, deploymentThumbnail } from "../deployments/page";
import "./page.css";
import type { SpeciesReviewOpenOptions } from "../species-review/page";

type OverviewData = {
  project: { id: string; name: string };
  working_assignment: {
    assignment_reference: string;
    stage: "species" | "distance";
    target_species: string | null;
    recipient: string;
    video_count: number;
  } | null;
  can_export?: boolean;
  assignment_workload: AssignmentSummary[] | null;
  locations: VideoLocation[];
  videos: { total?: number; cameras?: number; total_hours?: number; invalid?: number; unprobed?: number };
  labeling: {
    total_videos?: number;
    labeled?: number;
    blank?: number;
    non_blank?: number;
    reference?: number;
    review_later?: number;
  };
  missing_videos: { video_path: string; camera_id: string | null }[];
  species_counts: { species: string; display_name: string; display_name_fr?: string | null; observations: number }[];
  distance_progress: {
    species_id: string;
    scientific_name: string;
    display_name: string;
    display_name_fr?: string | null;
    total: number;
    completed: number;
    in_progress: number;
    unavailable: number;
  }[];
  deployments: {
    id: string | null;
    name: string;
    thumbnail_url?: string;
    total_videos: number;
    reference_videos: number;
    labeled: number;
    hours: number;
  }[];
  deployment_summary: {
    deployments: number;
    references: number;
    unresolved: number;
    unmatched_references: number;
    has_pending_deployment_issues: boolean;
  };
};

type OverviewActions = {
  deploymentLink: (id: string) => HTMLAnchorElement;
  reviewSpecies: (options?: SpeciesReviewOpenOptions) => void;
  reviewDistance: (speciesId: string) => void;
  viewDeployments: (deploymentId?: string) => void;
  editDeployment: (deploymentId: string, onSaved: () => void) => void;
};

type ProgressSegment = { key: string; label: string; count: number };

function byId<T extends HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

function count(value: number | undefined): number {
  return Number.isFinite(value) ? Number(value) : 0;
}

function progressBar(done: number, total: number): HTMLElement {
  const track = document.createElement("div");
  track.className = "overview-progress";
  const fill = document.createElement("span");
  fill.style.width = `${Math.min(100, total ? done / total * 100 : 0)}%`;
  track.append(fill);
  return track;
}

function addStat(container: HTMLElement, label: string, value: string | number) {
  const card = document.createElement("article");
  card.className = `overview-stat${label === "Invalid" ? " is-invalid" : label === "Unprobed" ? " is-unprobed" : ""}`;
  const number = document.createElement("strong");
  const text = String(value);
  if (label === "Labeled" && text.includes(" (")) {
    const [amount, percentage] = text.split(" (");
    number.append(amount, document.createElement("br"), `(${percentage}`);
  } else {
    number.textContent = text;
  }
  const name = document.createElement("span");
  name.textContent = t(label);
  card.append(number, name);
  container.append(card);
}

function renderAnnotationProgress(segments: ProgressSegment[], total: number) {
  const bar = byId("overview-annotation-bar");
  bar.replaceChildren();
  bar.setAttribute(
    "aria-label",
    `Annotation progress: ${segments.map(({ label, count: value }) => `${label} ${value}`).join(", ")}`,
  );
  for (const segment of segments) {
    const fill = document.createElement("span");
    fill.className = segment.key;
    fill.style.width = `${total ? segment.count / total * 100 : 0}%`;
    fill.title = `${segment.label}: ${segment.count}`;
    bar.append(fill);
  }

  const legend = byId("overview-annotation-legend");
  legend.replaceChildren(...segments.map(segment => {
    const item = document.createElement("span");
    item.className = segment.key;
    const dot = document.createElement("i");
    dot.setAttribute("aria-hidden", "true");
    item.append(dot, `${segment.label}: ${segment.count}`);
    return item;
  }));
}

export function setupOverview(actions: OverviewActions) {
  const page = byId("overview-page");
  const locations = setupLocationMap(
    byId("overview-map-card"),
    byId("overview-map"),
    byId<HTMLInputElement>("overview-basemap"),
  );
  const status = byId("overview-status");
  let allSpecies: string[] = [];
  let currentProjectId = "";
  let speciesData: OverviewData | undefined;
  let expanded = false;
  let dismissLoading: (() => void) | undefined;
  let loadVersion = 0;

  function renderSpecies() {
    if (!speciesData) return;
    const observations = new Map(
      speciesData.species_counts.map(row => [row.species, count(row.observations)]),
    );
    const displayNames = new Map(speciesData.species_counts.map(row => [row.species,
      localizedName(row.display_name, row.display_name_fr, row.species),
    ]));
    const distance = new Map(speciesData.distance_progress.map(row => [row.scientific_name, row]));
    const visible = expanded ? allSpecies : allSpecies.slice(0, 6);
    const body = byId("overview-species");
    body.replaceChildren(...visible.map(name => {
      const row = document.createElement("tr");
      const species = document.createElement("th");
      species.scope = "row";
      const task = distance.get(name);
      const common = displayNames.get(name)
        ?? localizedName(task?.display_name, task?.display_name_fr, name);
      const review = document.createElement("button");
      review.className = "flat overview-species-name";
      review.textContent = common;
      review.onclick = () => actions.reviewSpecies({ species: name });
      species.append(review);
      if (common !== name) {
        const scientific = document.createElement("small");
        scientific.className = "overview-scientific-name";
        scientific.textContent = name;
        species.append(scientific);
      }

      const observationsCell = document.createElement("td");
      observationsCell.textContent = String(observations.get(name) ?? 0);

      const progressCell = document.createElement("td");
      if (task) {
        const completed = count(task.completed);
        const totalTasks = count(task.total);
        const detail = document.createElement("div");
        detail.className = "overview-progress-detail";
        const open = document.createElement("button");
        open.className = "flat overview-distance-open";
        open.textContent = `${completed} / ${totalTasks} completed`;
        open.title = t("Open Distance review");
        open.onclick = () => actions.reviewDistance(task.species_id);
        detail.append(open, progressBar(completed, totalTasks));
        if (task.in_progress) {
          const working = document.createElement("small");
          working.textContent = `${task.in_progress} ${t("in progress")}`;
          detail.append(working);
        }
        if (task.unavailable) {
          const unavailable = document.createElement("small");
          unavailable.textContent = `${task.unavailable} ${t("unavailable")}`;
          detail.append(unavailable);
        }
        progressCell.append(detail);
      } else {
        progressCell.textContent = "—";
      }
      row.append(species, observationsCell, progressCell);
      return row;
    }));

    const toggle = byId<HTMLButtonElement>("overview-species-toggle");
    toggle.hidden = allSpecies.length <= 6;
    toggle.textContent = t(expanded ? "Show less" : "Show all");
  }

  function render(data: OverviewData, resetExpansion = true) {
    speciesData = data;
    byId<HTMLButtonElement>("overview-export").hidden = !data.can_export;
    byId("overview-title").textContent = t("Overview");
    const workload = data.assignment_workload;
    byId("overview-workload-card").hidden = !workload;
    if (workload) {
      const contents = workload.length
        ? assignmentSummaryTable(workload, annotator => actions.reviewSpecies({ annotator }))
        : t("No assignments have been made for this project.");
      byId("overview-workload").replaceChildren(contents);
    }
    locations.render(data.locations);
    const assignment = data.working_assignment;
    const assignmentCard = byId("overview-working-assignment");
    assignmentCard.hidden = !assignment;
    if (assignment) {
      const stage = assignment.stage === "distance"
        ? t("Distance")
        : t("Species");
      const stageLabel = assignment.target_species
        ? `${stage} — ${assignment.target_species}`
        : stage;
      byId("overview-working-assignment-identity").textContent = t("Assignment #{reference} · {stage} · {recipient} · {count} assigned videos", {
        reference: assignment.assignment_reference, stage: stageLabel, recipient: assignment.recipient, count: assignment.video_count,
      });
      byId("overview-working-assignment-help").textContent = t("Return progress includes every assigned video's saved state for the assignment stage and target species, even untouched or unfinished work. Both review stages remain editable locally, but other work is not included. Continue annotating and return again later.");
      byId("overview-assignment-continue-label").textContent = t("Continue review");
      byId("overview-assignment-return-label").textContent = t("Download return progress");
    }
    const summary = byId("overview-summary");
    summary.replaceChildren();
    const total = count(data.labeling.total_videos);
    const labeled = count(data.labeling.labeled);
    const labeledPercent = Math.round(100 * labeled / Math.max(total, 1));
    addStat(summary, "Total Videos", count(data.videos.total));
    addStat(summary, "Cameras", count(data.videos.cameras));
    addStat(summary, "Hours", `${count(data.videos.total_hours).toFixed(1)}h`);
    addStat(summary, "Labeled", `${labeled} (${labeledPercent}%)`);
    addStat(summary, "Blank", count(data.labeling.blank));
    addStat(summary, "Review Later", count(data.labeling.review_later));
    addStat(summary, "Invalid", count(data.videos.invalid));
    addStat(summary, "Unprobed", count(data.videos.unprobed));

    const segments = [
      { key: "blank", label: t("Blank"), count: count(data.labeling.blank) },
      { key: "non-blank", label: t("Non-blank"), count: count(data.labeling.non_blank) },
      { key: "reference", label: t("Reference videos"), count: count(data.labeling.reference) },
      { key: "unlabeled", label: t("Unlabeled"), count: Math.max(0, total - labeled) },
    ];
    renderAnnotationProgress(segments, total);
    byId<HTMLButtonElement>("overview-review-later").hidden = !count(data.labeling.review_later);

    const missing = data.missing_videos ?? [];
    byId("overview-missing-card").hidden = !missing.length;
    byId("overview-missing-count").textContent = t(
      missing.length === 1
        ? "{count} video record points to files that are missing on this machine."
        : "{count} video records point to files that are missing on this machine.",
      { count: missing.length },
    );
    const missingList = byId("overview-missing-list");
    missingList.replaceChildren(...missing.slice(0, 200).map(row => {
      const item = document.createElement("li");
      item.textContent = row.video_path;
      return item;
    }));
    if (missing.length > 200) {
      const rest = document.createElement("li");
      rest.textContent = t("{count} more paths", { count: missing.length - 200 });
      missingList.append(rest);
    }

    const observations = new Map(data.species_counts.map(row => [row.species, count(row.observations)]));
    const distance = new Map(data.distance_progress.map(row => [row.scientific_name, row]));
    allSpecies = [...new Set([...observations.keys(), ...distance.keys()])].sort((a, b) =>
      Number(distance.has(b)) - Number(distance.has(a)) ||
      (observations.get(b) ?? 0) - (observations.get(a) ?? 0) || a.localeCompare(b),
    );
    if (resetExpansion) expanded = false;
    renderSpecies();
    byId("overview-distance-empty").hidden = data.distance_progress.length > 0;

    const deployments = byId("overview-deployments");
    deployments.replaceChildren(...data.deployments.map(item => {
      const card = document.createElement("article");
      card.className = "overview-deployment";
      const id = item.id;
      const thumbnail = deploymentThumbnail(item.thumbnail_url);
      const title = document.createElement("strong");
      title.textContent = item.name;
      title.title = item.name;
      if (id) {
        const link = actions.deploymentLink(id);
        link.className = "overview-deployment-link";
        link.append(thumbnail, title);
        card.append(link);
      } else {
        card.append(thumbnail, title);
      }

      const total = count(item.total_videos);
      const labeled = count(item.labeled);
      const percent = total ? Math.round(labeled / total * 100) : 0;
      const progressLabel = document.createElement("div");
      progressLabel.className = "overview-deployment-progress";
      for (const value of [t("{percent}% labeled", { percent }), `${count(item.hours).toFixed(1)}h`]) {
        const label = document.createElement("small");
        label.textContent = value;
        progressLabel.append(label);
      }
      card.append(deploymentCounts(total, count(item.reference_videos)), progressBar(labeled, total), progressLabel);

      const cardActions = document.createElement("div");
      cardActions.className = "overview-deployment-actions";
      if (total) {
        const review = document.createElement("button");
        review.className = "flat";
        review.textContent = t("Open review");
        review.onclick = () => actions.reviewSpecies({ deployment: id ?? "unresolved" });
        cardActions.append(review);
      }
      if (id && data.can_export) {
        const edit = document.createElement("button");
        edit.className = "flat";
        edit.textContent = t("Edit deployment");
        edit.onclick = () => actions.editDeployment(id, () => {
          if (currentProjectId === data.project.id) void load(data.project.id);
        });
        cardActions.append(edit);
      }
      card.append(cardActions);
      return card;
    }));
    if (!data.deployments.length) {
      const empty = document.createElement("p");
      empty.className = "hint";
      empty.textContent = t("No deployment footage is available for this project.");
      deployments.append(empty);
    }
    const issues = data.deployment_summary;
    const deploymentNote = byId("overview-deployment-note");
    deploymentNote.hidden = !issues.has_pending_deployment_issues;
    deploymentNote.textContent = t("{count} unresolved videos · {references} unmatched references", {
      count: issues.unresolved, references: issues.unmatched_references,
    });
  }

  async function load(projectId: string) {
    const version = ++loadVersion;
    dismissLoading?.();
    if (currentProjectId !== projectId) {
      speciesData = undefined;
      locations.clear();
      byId("overview-workload-card").hidden = true;
    }
    currentProjectId = projectId;
    byId<HTMLButtonElement>("overview-export").hidden = true;
    status.hidden = Boolean(projectId);
    if (!projectId) return;
    const dismiss = showToast("Loading project overview…", { duration: 0 });
    dismissLoading = dismiss;
    try {
      const data = await request<OverviewData>(`/api/overview?project_id=${encodeURIComponent(projectId)}`);
      if (version !== loadVersion || page.hidden) return;
      render(data);
    } catch (error) {
      if (version === loadVersion && !page.hidden) showErrorToast(error);
    } finally {
      dismiss();
    }
  }

  function open(projectId: string) {
    page.hidden = false;
    void load(projectId);
  }

  function close() {
    loadVersion++;
    dismissLoading?.();
    locations.clear();
    page.hidden = true;
  }

  byId<HTMLButtonElement>("overview-view-deployments").onclick = () => actions.viewDeployments();
  byId<HTMLButtonElement>("overview-export").onclick = () => {
    const projectId = currentProjectId;
    if (!projectId || speciesData?.project.id !== projectId || !speciesData.can_export) return;
    showResultsExport(projectId);
  };
  byId<HTMLButtonElement>("overview-assignment-continue").onclick = () => {
    const assignment = speciesData?.working_assignment;
    if (!assignment) return;
    if (assignment.stage === "species") {
      actions.reviewSpecies();
      return;
    }
    const target = speciesData?.distance_progress.find(
      row => row.scientific_name === assignment.target_species,
    );
    if (target) actions.reviewDistance(target.species_id);
    else showToast("No Distance review tasks are available for this assignment.", { type: "warning" });
  };
  byId<HTMLButtonElement>("overview-assignment-return").onclick = () => {
    const projectId = currentProjectId;
    if (!projectId || speciesData?.working_assignment == null) return;
    const version = loadVersion;
    void downloadAssignmentReturn(projectId).catch(error => {
      if (version === loadVersion && !page.hidden) showErrorToast(error);
    });
  };
  byId<HTMLButtonElement>("overview-review-all").onclick = () => actions.reviewSpecies({ preset: "unannotated" });
  byId<HTMLButtonElement>("overview-review-later").onclick = () => actions.reviewSpecies({ preset: "review-later" });
  byId<HTMLButtonElement>("overview-species-toggle").onclick = () => {
    expanded = !expanded;
    renderSpecies();
  };

  document.addEventListener("review-language-change", () => {
    if (speciesData && !page.hidden) render(speciesData, false);
  });

  return { open, close };
}
