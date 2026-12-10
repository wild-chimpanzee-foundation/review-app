import { setupAccountAdmin } from "../features/accounts/admin";
import { setupSettingsPage } from "../features/settings/page";
import { setupOverview } from "../features/overview/page";
import { setupDataTransfer } from "../features/data-transfer/page";
import { openModelImport } from "../features/data-transfer/model-import";
import { setupDeployments } from "../features/deployments/page";
import { setupProjectManager } from "../features/projects/setup";
import { setupSpeciesReview } from "../features/species-review/page";
import { setupDistanceReview } from "../features/distance-review/page";
import { control, element, options } from "../shared/dom";
import { request } from "../shared/http";
import { t } from "../shared/i18n";
import { showErrorToast, showToast } from "../shared/toast";
import type { Catalog } from "./catalog";
import { readRoute, setupRouter, type Route } from "./router";
import { setupSession, type Identity } from "./session";

const titles: Record<Route["page"], string> = {
  "/": "Overview · Video Annotation",
  "/overview": "Overview · Video Annotation",
  "/review": "Species Review · Video Annotation",
  "/distance-review": "Distance Review · Video Annotation",
  "/deployments": "Deployments · Video Annotation",
  "/settings": "Settings · Video Annotation",
  "/data-assignments": "Video Annotation Review",
  "/setup": "Video Annotation Review",
};

export function startWorkspace() {
  const projectPicker = element<HTMLSelectElement>("project");
  const header = element("app-header");
  const projectPickerControls = header.querySelector<HTMLElement>(".project-picker")!;
  let projectId = "";
  let catalog: Catalog | undefined;
  let identity: Identity | undefined;
  let route: Route | undefined;
  let catalogVersion = 0;
  let projectVersion = 0;
  let dismissProjectWarning: (() => void) | undefined;

  const canManage = () => identity?.role === "admin" || identity?.role === "local";
  const canLeave = () => route?.page !== "/distance-review" || distance.canLeave();

  const distance = setupDistanceReview({
    catalog: () => catalog!,
    activateLinkedProject(id) {
      if (!catalog?.projects.some(project => project.id === id)) return false;
      if (id !== projectId) activateProject(id);
      return true;
    },
    taskChanged(task) {
      if (route?.page !== "/distance-review") return;
      route = { page: "/distance-review", task };
      router.update(route);
    },
  });
  const settings = setupSettingsPage(() => projectId);
  const species = setupSpeciesReview((video, deployment) => {
    if (route?.page !== "/review") return;
    route = { page: "/review", review: { ...route.review, video, deployment } };
    router.update(route);
  });
  const deploymentLink = (deployment: string) => router.link({ page: "/deployments", deployment });
  const deployments = setupDeployments({
    deploymentLink,
    review: deployment => router.open({ page: "/review", review: { deployment } }),
    back: fromDetails => router.open({ page: fromDetails ? "/deployments" : "/overview" }),
  });
  const overview = setupOverview({
    deploymentLink,
    reviewSpecies: review => router.open({ page: "/review", review }),
    reviewDistance: targetSpecies => router.open({ page: "/distance-review", targetSpecies }),
    viewDeployments: deployment => router.open({ page: "/deployments", deployment }),
    editDeployment: (deployment, saved) => { void deployments.openEditor(projectId, deployment, saved); },
  });
  const transfer = setupDataTransfer(area => {
    if (route?.page !== "/data-assignments") return;
    route = { page: "/data-assignments", area };
    router.update(route);
  }, () => {
    router.open({ page: "/settings" });
    const file = element<HTMLInputElement>("collection-file");
    for (let ancestor = file.closest("details"); ancestor; ancestor = ancestor.parentElement?.closest("details") ?? null) {
      ancestor.open = true;
    }
    file.scrollIntoView({ block: "center" });
    file.focus({ preventScroll: true });
  }, () => openModelImport(projectId));
  const projects = setupProjectManager({
    projects: () => catalog?.projects ?? [],
    selectedProject: () => projectId,
    canManage,
    refreshProjects: async () => { await refreshCatalog(); },
    selectProject,
    createdProject: async (id, path = "/") => {
      await request(`/api/projects/${encodeURIComponent(id)}/activate`, { method: "POST" });
      await loadWorkspace(id, readRoute(new URL(path, location.href)));
    },
    openImport: () => openModelImport(projectId),
    noProjects: () => {
      assignProject("");
      router.replace({ page: "/setup" });
    },
    newProject: () => router.open({ page: "/setup" }),
    setupBack: () => {
      if (!catalog?.projects.length) return;
      router.open({ page: "/" });
      if (route?.page === "/") projects.openPicker();
    },
    databaseRestored: () => location.replace("/"),
  });
  const router = setupRouter(showPage, canLeave);
  const updateAdminVisibility = setupAccountAdmin(() => catalog?.projects ?? [], () => identity?.id);

  function closePage() {
    switch (route?.page) {
      case "/":
      case "/overview": overview.close(); break;
      case "/review": species.close(); break;
      case "/distance-review": distance.close(); break;
      case "/settings": settings.close(); break;
      case "/deployments": deployments.close(); break;
      case "/setup": projects.closeSetup(); break;
      case "/data-assignments": transfer.close(); break;
    }
    route = undefined;
    document.querySelectorAll<HTMLDialogElement>("dialog[open]").forEach(dialog => dialog.close());
  }

  function showPage(next: Route) {
    if (!identity || !catalog) return;
    if (!projectId && canManage() && next.page !== "/setup") {
      router.replace({ page: "/setup" });
      return;
    }
    if (!canManage() && (next.page === "/setup" || next.page === "/data-assignments")) {
      router.replace({ page: "/" });
      return;
    }
    if (!projectId && next.page !== "/setup") {
      closePage();
      return;
    }

    closePage();
    route = next;
    document.title = t(titles[next.page]);
    switch (next.page) {
      case "/":
      case "/overview": overview.open(projectId); break;
      case "/review": species.open(projectId, next.review); break;
      case "/distance-review": void distance.open(projectId, next); break;
      case "/settings": settings.open(projectId); break;
      case "/deployments": deployments.open(projectId, next.deployment, next.reviewReferences); break;
      case "/data-assignments":
        transfer.open(projectId, projectPicker.selectedOptions[0]?.textContent ?? "", next.area);
        break;
      case "/setup": void projects.openSetup({ firstRun: !catalog?.projects.length }); break;
    }
  }

  async function refreshCatalog() {
    const version = ++catalogVersion;
    const loaded = await request<Catalog>("/api/catalog");
    if (version !== catalogVersion || !identity) return false;
    catalog = loaded;
    options(projectPicker, loaded.projects);
    projectPicker.value = projectId;
    return true;
  }

  function assignProject(id: string) {
    projectVersion++;
    dismissProjectWarning?.();
    projectId = id;
    projectPicker.value = id;
    if (id) localStorage.setItem("distance-project", id);
  }

  async function loadWorkspace(preferred?: string, next?: Route) {
    if (!await refreshCatalog() || !catalog || !identity) return;
    const remembered = preferred ?? localStorage.getItem("distance-project");
    const selected = catalog.projects.find(project => project.id === remembered) ?? catalog.projects[0];
    assignProject(selected?.id ?? "");
    const blocked = !selected && !canManage();
    renderAccess(blocked);
    if (!blocked) router.replace(next ?? readRoute());
  }

  function warnForMissingProjectDirectories(id: string) {
    const version = projectVersion;
    void request<{ project?: { directories: { path: string; exists: boolean }[] } }>(
      `/api/settings?project_id=${encodeURIComponent(id)}`,
    ).then(data => {
      if (version !== projectVersion) return;
      const missing = (data.project?.directories ?? []).filter(row => !row.exists).map(row => row.path);
      if (missing.length) {
        dismissProjectWarning = showToast("Video folder(s) not found: {paths}", {
          type: "warning", values: { paths: missing.join(", ") },
        });
      }
    }).catch(() => { /* The directory check is optional. */ });
  }

  function activateProject(id: string) {
    assignProject(id);
    void request(`/api/projects/${encodeURIComponent(id)}/activate`, { method: "POST" }).catch(() => {});
    warnForMissingProjectDirectories(id);
  }

  async function selectProject(id: string) {
    if (id === projectId || !catalog?.projects.some(project => project.id === id) || !canLeave()) {
      projectPicker.value = projectId;
      return;
    }
    activateProject(id);
    switch (route?.page) {
      case "/review": router.replace({ page: "/review" }); break;
      case "/distance-review": router.replace({ page: "/distance-review" }); break;
      case "/deployments": router.replace({ page: "/deployments" }); break;
      case "/setup": router.replace({ page: "/" }); break;
      default: router.replace(route ?? { page: "/" }); break;
    }
  }

  function renderAccess(blocked = false) {
    const active = Boolean(identity);
    element("access-blocked").hidden = !blocked;
    projectPickerControls.hidden = blocked || !active;
    element("primary-nav").hidden = blocked || !active;
    header.classList.toggle("access-restricted", blocked);
    control("data-transfer-open").hidden = !canManage();
    control("settings-open").hidden = !active;
    control("project-manage").hidden = !canManage();
    control("sign-out").hidden = !identity?.id;
    updateAdminVisibility(identity?.role ?? "");
    if (identity) settings.setRole(identity.role);
    if (!active || blocked) closePage();
  }

  projectPicker.onchange = () => { void selectProject(projectPicker.value); };
  control("overview-open").onclick = () => router.open({ page: "/overview" });
  control("species-open").onclick = () => router.open({ page: "/review" });
  control("distance-open").onclick = () => router.open({ page: "/distance-review" });
  control("settings-open").onclick = () => router.open({ page: "/settings" });
  control("data-transfer-open").onclick = () => router.open({ page: "/data-assignments" });
  control("access-check-again").onclick = () => { void loadWorkspace().catch(showErrorToast); };
  document.addEventListener("review-language-change", () => {
    document.title = t(route ? titles[route.page] : "Video Annotation Review");
  });

  renderAccess();
  void setupSession({
    async authenticated(account) {
      identity = account;
      element("annotator").textContent = account.username;
      await loadWorkspace();
    },
    signedOut() {
      identity = undefined;
      catalogVersion++;
      assignProject("");
      renderAccess();
      catalog = undefined;
    },
  })();
}
