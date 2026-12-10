import { showToast, showErrorToast } from "../../shared/toast";
import { request } from "../../shared/http";
import type { Named } from "../../shared/dom";
import { canRestoreBackup, listBackups, restoreBackup, restoreBackupFile } from "../settings/backup-api";
import { icon } from "../../shared/lucide";
import {
  getPackageJob,
  inspectProjectPackage,
  openAssignmentPackage,
  openLegacyPackage,
  previewAssignmentPackage,
  type PackageInfo,
  type PackageJob,
  type PackageRoots,
} from "./package-api";
import { getLanguage, registerTranslations, setLanguage, t } from "../../shared/i18n";
import { renderProjectSyncSummary, syncProject } from "./sync";

type SetupInfo = {
  projects: Named[];
  collections: Named[];
  video_tools: { available: boolean; missing: string[] };
};
type Preview = {
  root: string;
  deployments: string[];
  folders: { folder: string; deployment: string; ordinary: number; references: number; unmatched_reference: boolean }[];
  footage_signature: string;
};
function byId<T extends HTMLElement = HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

const setupFrench: Record<string, string> = {
  "Projects": "Projets", "Set up a project": "Configurer un projet",
  "New project": "Nouveau projet",
  "FFmpeg and FFprobe are required for video processing.": "FFmpeg et FFprobe sont nécessaires au traitement vidéo.",
  "Open package": "Ouvrir un paquet", "Welcome to your review project": "Bienvenue dans votre projet de revue",
  "Choose your language and check that video tools are installed before continuing.": "Choisissez votre langue et vérifiez que les outils vidéo sont installés avant de continuer.",
  "Language": "Langue", "Continue": "Continuer", "Start a project": "Démarrer un projet",
  "Create a new project": "Créer un projet", "Restore a backup": "Restaurer une sauvegarde",
  "Restore an existing review database from a local backup or upload a backup file.": "Restaurez une base de revue depuis une sauvegarde locale ou importez un fichier de sauvegarde.",
  "Upload a database backup (.db or .db.gz)": "Importer une sauvegarde de base de données (.db ou .db.gz)",
  "Back": "Retour", "Project name": "Nom du projet", "Species collection": "Collection d'espèces",
  "No collection": "— Aucune collection —", "Video folder path": "Chemin du dossier vidéo",
  "Choose a folder on the computer running this review app. Its subfolders are used to identify deployments.": "Choisissez un dossier sur l'ordinateur qui exécute l'application. Les sous-dossiers servent à identifier les déploiements.",
  "Scan video folder": "Analyser le dossier vidéo", "Create project and sync videos": "Créer le projet et synchroniser les vidéos",
  "Create and review reference clips": "Créer et examiner les clips de référence",
  "Open project package": "Ouvrir un paquet de projet", "Assignment or project bundle (.zip)": "Paquet de mission ou de projet (.zip)",
  "Assign this work to": "Attribuer ce travail à", "Open with missing footage": "Ouvrir malgré les vidéos manquantes",
  "Project set up": "Projet configuré", "Import model results or continue to the project overview.": "Importez les résultats du modèle ou consultez l'aperçu du projet.",
  "Import results": "Importer les résultats", "Go to overview": "Aller à l'aperçu",
  "There are no projects in this database yet.": "Cette base ne contient pas encore de projets.",
  "No local backups are available.": "Aucune sauvegarde locale n'est disponible.", "The project was created. Retry sync or return to the project list.": "Le projet a été créé. Réessayez la synchronisation ou revenez à la liste des projets.",
  "FFmpeg and FFprobe are ready.": "FFmpeg et FFprobe sont prêts.", "Folder scan failed.": "L'analyse du dossier a échoué.",
  "Deployment details": "Détails des déploiements",
  "{deployments} deployments · {videos} videos · {references} reference clips": "{deployments} déploiements · {videos} vidéos · {references} clips de référence",
  "Reference footage without matching regular video: {count} deployments.": "Vidéos de référence sans vidéo ordinaire correspondante : {count} déploiements.",
  "Scanning folders and checking deployment matches…": "Analyse des dossiers et vérification des correspondances de déploiement…",
  "Install the missing video tools to continue:": "Installez les outils vidéo manquants pour continuer :",
  "Delete": "Supprimer",
  "Delete {name}": "Supprimer {name}",
  "Delete project": "Supprimer le projet", "This will permanently remove": "Cela supprimera définitivement",
  "Delete project '{name}'?": "Supprimer le projet « {name} » ?",
  "This will permanently remove {count} video(s) and all their annotations from the database. Your video files on disk are not affected.": "Cela supprimera définitivement {count} vidéo(s) et toutes leurs annotations de la base de données. Les fichiers vidéo sur le disque ne seront pas modifiés.",
  "A database backup will be created before deletion.": "Une sauvegarde de la base de données sera créée avant la suppression.",
  "The project was deleted, but creating a database backup failed.": "Le projet a été supprimé, mais la sauvegarde de la base de données a échoué.",
  "video(s) and all their annotations from the database. Your video files on disk are not affected.": "vidéo(s) et toutes leurs annotations de la base de données. Les fichiers vidéo sur le disque ne seront pas modifiés.",
  "This project has no videos. Your video files on disk are not affected.": "Ce projet ne contient aucune vidéo. Les fichiers vidéo sur le disque ne seront pas modifiés.",
  "Keep package recipient": "Conserver le destinataire du paquet", "Keep as": "Conserver sous le nom de",
  "Checking footage files…": "Vérification des fichiers vidéo…", "Opening package and syncing videos…": "Ouverture du paquet et synchronisation des vidéos…",
  "{count} footage item(s) are missing. Correct the folder paths or choose “Open with missing footage” to continue.": "{count} élément(s) vidéo sont introuvables. Corrigez les chemins ou choisissez « Ouvrir malgré les vidéos manquantes » pour continuer.",
  "Package sync failed.": "Échec de la synchronisation du paquet.", "{count} packaged video(s) were not found in the selected folders.": "{count} vidéo(s) du paquet sont introuvables dans les dossiers choisis.",
  "Package imported: {summary}": "Paquet importé : {summary}", "{count} deployments found.": "{count} déploiements trouvés.",
  "reference footage needs review": "Références à vérifier",
  "My Project": "Mon projet", "Retry video sync": "Réessayer la synchronisation", "Scanning and registering videos…": "Analyse et enregistrement des vidéos…",
  "{current} / {total} videos": "{current} / {total} vidéos", "Video sync failed.": "Échec de la synchronisation vidéo.",
  "{current} / {total} videos · {filename}": "{current} / {total} vidéos · {filename}",
  "Newer schema": "Schéma plus récent", "Restore {name}? The current database will be backed up first.": "Restaurer {name} ? La base de données actuelle sera d’abord sauvegardée.",
  "Restoring database…": "Restauration de la base de données…", "Database restored. Loading…": "Base restaurée. Chargement…",
  "{project} · {stage} for {recipient} · {videos} assigned videos and {references} references.": "{project} · {stage} pour {recipient} · {videos} vidéos attribuées et {references} références.",
  "assignment": "affectation", "annotator": "annotateur",
  "Legacy bundle · {species} species, {tags} tags, {predictions} model annotations, {metadata} metadata rows.": "Ancien paquet · {species} espèces, {tags} étiquettes, {predictions} annotations de modèle, {metadata} lignes de métadonnées.",
  "Assign a project name": "Attribuer un nom au projet",
};

registerTranslations(setupFrench);

function setupText(value: string): string {
  return t(value);
}

export function setupProjectManager(actions: {
  projects: () => (Named & { video_count?: number })[];
  selectedProject: () => string;
  canManage: () => boolean;
  refreshProjects: () => Promise<void>;
  selectProject: (id: string) => Promise<void>;
  createdProject: (id: string, route?: string) => Promise<void>;
  openImport: () => void;
  noProjects: () => void;
  setupBack: () => void;
  newProject: () => void;
  databaseRestored: () => void;
}) {
  const picker = byId<HTMLDialogElement>("project-picker-dialog");
  const setupLanguage = byId<HTMLSelectElement>("setup-language");
  setupLanguage.value = getLanguage();
  document.addEventListener("review-language-change", () => {
    setupLanguage.value = getLanguage();
    renderProjects();
  });
  const list = byId("project-list");
  const page = byId("project-setup-page");
  const name = byId<HTMLInputElement>("project-name");
  const path = byId<HTMLInputElement>("project-path");
  const collection = byId<HTMLSelectElement>("project-collection");
  const previewButton = byId<HTMLButtonElement>("project-preview");
  const createButton = byId<HTMLButtonElement>("project-create");
  const previewStatus = byId("project-preview-status");
  const previewResults = byId("project-preview-results");
  const error = byId("project-setup-error");
  let preview: Preview | undefined;
  let canCreate = false;
  let createdId: string | undefined;
  let setupVersion = 0;
  let previewVersion = 0;
  let reviewAfterSync = false;
  let uploadedPackage: PackageInfo | undefined;
  const packageDialog = byId<HTMLDialogElement>("package-dialog");
  const packageFile = byId<HTMLInputElement>("package-file");
  const packageForm = byId("package-form");
  const packageRoots = byId("package-roots");
  const packageError = byId("package-error");
  const packageOpenMissing = byId<HTMLButtonElement>("package-open-missing");
  let packageRootInputs: HTMLInputElement[] = [];
  let packageIdentitySelects: { source: { id: string; label: string }; select: HTMLSelectElement }[] = [];
  let currentAnnotator = "";

  function renderProjects() {
    const projects = actions.projects();
    list.replaceChildren();
    if (!projects.length) {
      const empty = document.createElement("p");
      empty.className = "hint";
      empty.textContent = setupText("There are no projects in this database yet.");
      list.append(empty);
    }
    for (const project of projects) {
      const row = document.createElement("div");
      row.className = "project-row";
      const select = document.createElement("button");
      select.type = "button";
      select.className = "flat";
      const active = project.id === actions.selectedProject();
      select.replaceChildren(document.createTextNode(project.name), ...(active ? [icon("check")] : []));
      select.setAttribute("aria-current", String(active));
      if (active) select.classList.add("project-active");
      select.onclick = () => {
        picker.close();
        void actions.selectProject(project.id);
      };
      row.append(select);
      if (actions.canManage()) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "flat";
        remove.textContent = t("Delete");
        remove.setAttribute("aria-label", t("Delete {name}", { name: project.name }));
        remove.onclick = () => void deleteProject(project);
        row.append(remove);
      }
      list.append(row);
    }
    byId<HTMLButtonElement>("project-new").hidden = !actions.canManage();
  }

  async function deleteProject(project: Named & { video_count?: number }) {
    const current = project.id === actions.selectedProject();
    const title = t("Delete project '{name}'?", { name: project.name });
    const details = project.video_count
      ? t("This will permanently remove {count} video(s) and all their annotations from the database. Your video files on disk are not affected.", { count: project.video_count })
      : setupText("This project has no videos. Your video files on disk are not affected.");
    const message = `${title}\n\n${details}\n\n${t("A database backup will be created before deletion.")}`;
    if (!window.confirm(message)) return;
    try {
      const result = await request<{ backup_warning?: string }>(`/api/projects/${encodeURIComponent(project.id)}`, { method: "DELETE" });
      await actions.refreshProjects();
      if (result.backup_warning) {
        showToast("The project was deleted, but creating a database backup failed.", { type: "error" });
      }
      if (current) {
        const remaining = actions.projects().filter(row => row.id !== project.id);
        if (remaining[0]) await actions.selectProject(remaining[0].id);
        else actions.noProjects();
      }
      renderProjects();
    } catch (reason) {
      showErrorToast(reason);
    }
  }

  function openPicker() {
    if (packageDialog.open) packageDialog.close();
    if (!picker.open) picker.showModal();
    renderProjects();
  }

  function showPackageError(message = "") {
    packageError.textContent = message;
    packageError.hidden = !message;
  }

  function packageSummary(info: PackageInfo) {
    if (info.kind === "assignment") {
      const data = info.info;
      return t("{project} · {stage} for {recipient} · {videos} assigned videos and {references} references.", {
        project: data.project_name || t("Project"),
        stage: data.stage, recipient: data.recipient,
        videos: data.video_count, references: data.reference_video_count,
      });
    }
    const data = info.info;
    return t("Legacy bundle · {species} species, {tags} tags, {predictions} model annotations, {metadata} metadata rows.", {
      species: data.species_count, tags: data.tag_count,
      predictions: data.prediction_count, metadata: data.metadata_count,
    });
  }

  function renderPackageForm(info: PackageInfo) {
    packageRoots.replaceChildren();
    packageRootInputs = [];
    packageIdentitySelects = [];
    const identityContainer = byId("package-identities");
    identityContainer.replaceChildren();
    const recipientField = byId("package-recipient-field");
    const recipientSelect = byId<HTMLSelectElement>("package-recipient");
    recipientField.hidden = info.kind !== "assignment";
    const packageRecipient = info.kind === "assignment" ? info.info.recipient : "unknown";
    recipientSelect.replaceChildren(new Option(`${setupText("Keep package recipient")} (${packageRecipient})`, ""), ...info.local_annotators.map(row => new Option(row.username, row.id)));
    if (currentAnnotator && info.local_annotators.some(row => row.username === currentAnnotator)) recipientSelect.value = info.local_annotators.find(row => row.username === currentAnnotator)?.id ?? "";
    if (info.kind === "legacy") {
      for (const source of info.annotators) {
        const label = document.createElement("label");
        label.append(document.createTextNode(source.label));
        const select = document.createElement("select");
        select.append(new Option(`${setupText("Keep as")} ${source.label}`, ""), ...info.local_annotators.map(row => new Option(row.username, row.id)));
        if (info.local_annotators.some(row => row.id === source.id)) select.value = source.id;
        else if (currentAnnotator && info.local_annotators.some(row => row.username === currentAnnotator)) select.value = info.local_annotators.find(row => row.username === currentAnnotator)?.id ?? "";
        label.append(select);
        identityContainer.append(label);
        packageIdentitySelects.push({ source, select });
      }
    }
    const roots = info.kind === "assignment" ? Object.entries(info.info.roots ?? {}) : [["Video folder", [] as string[]]];
    for (const [rootName, files] of roots) {
      const label = document.createElement("label");
      label.textContent = info.kind === "legacy" ? setupText("Video folder path") : `${rootName} · ${files.length} ${t("files")}`;
      const input = document.createElement("input");
      input.required = true;
      input.placeholder = info.kind === "legacy" ? "/path/to/videos" : "/path/to/media/root";
      input.autocomplete = "off";
      input.addEventListener("input", () => {
        packageOpenMissing.hidden = true;
        showPackageError();
        updatePackageEnabled();
      });
      label.append(input);
      packageRoots.append(label);
      packageRootInputs.push(input);
    }
    byId("package-summary").textContent = packageSummary(info);
    byId<HTMLInputElement>("package-project-name").value = info.kind === "assignment"
      ? `${info.info.project_name ?? "Project"} — ${info.info.recipient ?? "Assignment"}`
      : String(info.info.project_name ?? "");
    byId<HTMLInputElement>("package-project-name").oninput = () => updatePackageEnabled();
    recipientSelect.onchange = () => updatePackageEnabled();
    packageIdentitySelects.forEach(({ select }) => { select.onchange = () => updatePackageEnabled(); });
    packageForm.hidden = false;
    updatePackageEnabled();
  }

  function updatePackageEnabled(busy = false) {
    const nameReady = uploadedPackage?.kind === "legacy"
      || Boolean(byId<HTMLInputElement>("package-project-name").value.trim());
    const rootsReady = packageRootInputs.length > 0 && packageRootInputs.every(input => input.value.trim());
    const enabled = !busy && Boolean(uploadedPackage) && nameReady && rootsReady;
    byId<HTMLButtonElement>("package-submit").disabled = !enabled;
    packageOpenMissing.disabled = !enabled;
    packageRootInputs.forEach(input => { input.disabled = busy; });
    packageIdentitySelects.forEach(({ select }) => { select.disabled = busy; });
    byId<HTMLInputElement>("package-project-name").disabled = busy;
    byId<HTMLSelectElement>("package-recipient").disabled = busy;
  }

  async function inspectPackage(file?: File) {
    uploadedPackage = undefined;
    packageForm.hidden = true;
    packageOpenMissing.hidden = true;
    showPackageError();
    byId("package-status").hidden = true;
    byId("package-status").textContent = "";
    byId<HTMLProgressElement>("package-progress").hidden = true;
    byId<HTMLProgressElement>("package-progress").value = 0;
    if (!file) return;
    try {
      uploadedPackage = await inspectProjectPackage(file);
      const identity = await request<{ username?: string; display_name?: string }>("/api/auth/me");
      currentAnnotator = identity.username ?? "";
      renderPackageForm(uploadedPackage);
    } catch (reason) {
      showPackageError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  async function openPackage(allowMissing = false) {
    if (!uploadedPackage || byId<HTMLButtonElement>("package-submit").disabled) return;
    const roots = Object.fromEntries(packageRootInputs.map((input, index) => {
      const key = uploadedPackage!.kind === "legacy" ? "video" : Object.keys(uploadedPackage!.info.roots ?? {})[index];
      return [key, input.value.trim()];
    }));
    const payload: PackageRoots = {
      package_id: uploadedPackage.package_id,
      media_roots: roots,
      project_name: byId<HTMLInputElement>("package-project-name").value.trim(),
      local_recipient: byId<HTMLSelectElement>("package-recipient").value || null,
      annotator_map: Object.fromEntries(packageIdentitySelects.map(({ source, select }) => [source.id, select.value || source.id])),
    };
    updatePackageEnabled(true);
    const packageStatus = byId("package-status");
    const progress = byId<HTMLProgressElement>("package-progress");
    packageStatus.hidden = false;
    progress.hidden = true;
    packageStatus.textContent = t("Checking footage files…");
    try {
      let started: { job_id: string };
      if (uploadedPackage.kind === "legacy") {
        started = await openLegacyPackage(payload);
      } else {
        if (!allowMissing) {
          const result = await previewAssignmentPackage(payload);
          if (result.missing_roots.length) {
            packageOpenMissing.hidden = false;
            showPackageError(t("{count} footage item(s) are missing. Correct the folder paths or choose “Open with missing footage” to continue.", { count: result.missing_roots.length }));
            return;
          }
        }
        packageStatus.textContent = t("Opening package and syncing videos…");
        started = await openAssignmentPackage(payload, allowMissing);
      }
      progress.hidden = false;
      let job: PackageJob;
      while (true) {
        job = await getPackageJob(started.job_id);
        progress.value = job.total ? Math.min(1, job.current / job.total) : 0;
        if (job.total) {
          const current = job.current.toLocaleString();
          const total = job.total.toLocaleString();
          packageStatus.textContent = job.filename
            ? t("{current} / {total} videos · {filename}", { current, total, filename: job.filename })
            : t("{current} / {total} videos", { current, total });
        }
        if (job.status === "error") throw new Error(job.error || t("Package sync failed."));
        if (job.status === "complete" && job.result) break;
        await new Promise(resolve => window.setTimeout(resolve, 350));
      }
      const opened = job.result!;
      packageDialog.close();
      picker.close();
      await actions.createdProject(opened.id);
      if (opened.missing_video_ids?.length) {
        showToast("{count} packaged video(s) were not found in the selected folders.", {
          type: "warning", values: { count: opened.missing_video_ids.length },
        });
      } else if (uploadedPackage?.kind === "legacy" && opened.imported) {
        const labels: Record<string, string> = {
          species: "Species", tags: "Tags", model_annotations: "Model annotations", metadata: "Metadata",
        };
        const summary = Object.entries(opened.imported).map(([key, row]) => {
          const count = row.imported ?? row.updated ?? 0;
          return `${labels[key] ?? key}: ${count}${row.errors ? ` (${row.errors} unmatched)` : ""}`;
        }).join(" · ");
        showToast("Package imported: {summary}", { type: "success", values: { summary } });
      }
    } catch (reason) {
      showPackageError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      progress.hidden = true;
      updatePackageEnabled();
    }
  }

  function clearPreview() {
    preview = undefined;
    previewResults.hidden = true;
    previewResults.replaceChildren();
    createButton.disabled = true;
    byId<HTMLButtonElement>("project-create-review").hidden = true;
  }

  function setError(message = "") {
    error.textContent = message;
    error.hidden = !message;
  }

  async function loadSetupInfo(isCurrent: () => boolean) {
    const info = await request<SetupInfo>("/api/projects/setup");
    if (!isCurrent()) return;
    collection.replaceChildren(new Option(setupText("No collection"), ""), ...info.collections.map(row => new Option(row.name, row.id)));
    canCreate = info.video_tools.available;
    byId("setup-tools-status").classList.toggle("tools-missing", !canCreate);
    byId("setup-tools-status").textContent = info.video_tools.available
      ? setupText("FFmpeg and FFprobe are ready.")
      : `${setupText("Install the missing video tools to continue:")} ${info.video_tools.missing.join(", ")}.`;
    if (!canCreate) clearPreview();
    byId<HTMLButtonElement>("setup-continue").disabled = !info.video_tools.available;
  }

  async function scanFolder() {
    setError();
    clearPreview();
    const folder = path.value.trim();
    const version = setupVersion;
    const scan = ++previewVersion;
    const ownsScan = () => version === setupVersion && scan === previewVersion && !page.hidden;
    if (!folder) {
      setError("Enter a video folder path first.");
      return;
    }
    previewButton.disabled = true;
    previewStatus.textContent = setupText("Scanning folders and checking deployment matches…");
    try {
      const result = await request<Preview>("/api/projects/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: folder }),
      });
      if (!ownsScan() || path.value.trim() !== folder) return;
      preview = result;
      previewStatus.textContent = t("{count} deployments found.", { count: preview.deployments.length });
      const byDeployment = new Map<string, { ordinary: number; references: number; needsReview: boolean }>();
      for (const row of preview.folders) {
        const summary = byDeployment.get(row.deployment) ?? { ordinary: 0, references: 0, needsReview: false };
        summary.ordinary += row.ordinary;
        summary.references += row.references;
        summary.needsReview ||= row.unmatched_reference;
        byDeployment.set(row.deployment, summary);
      }
      const deployments = [...byDeployment.entries()].sort(([a], [b]) => a.localeCompare(b));
      const totalVideos = deployments.reduce((total, [, row]) => total + row.ordinary, 0);
      const totalReferences = deployments.reduce((total, [, row]) => total + row.references, 0);
      const needsReview = deployments.filter(([, row]) => row.needsReview).length;
      previewResults.replaceChildren();
      const summary = document.createElement("strong");
      summary.textContent = t("{deployments} deployments · {videos} videos · {references} reference clips", {
        deployments: deployments.length, videos: totalVideos, references: totalReferences,
      });
      const folders = document.createElement("details");
      const folderSummary = document.createElement("summary");
      folderSummary.textContent = `${setupText("Deployment details")} (${deployments.length})`;
      const folderList = document.createElement("ul");
      folderList.className = "project-preview-folders";
      folderList.append(...deployments.map(([deployment, counts]) => {
        const item = document.createElement("li");
        const path = document.createElement("span");
        path.textContent = deployment;
        path.title = deployment;
        const count = document.createElement("span");
        count.textContent = `${counts.ordinary} ${t("videos")} · ${counts.references} ${t("references")}`;
        item.append(path, count);
        if (counts.needsReview) {
          const warning = document.createElement("small");
          warning.textContent = t("reference footage needs review");
          item.append(warning);
        }
        return item;
      }));
      folders.append(folderSummary, folderList);
      previewResults.append(summary);
      if (needsReview) {
        const warning = document.createElement("p");
        warning.className = "project-preview-warning";
        warning.textContent = t("Reference footage without matching regular video: {count} deployments.", { count: needsReview });
        previewResults.append(warning);
      }
      previewResults.append(folders);
      previewResults.hidden = false;
      byId<HTMLButtonElement>("project-create-review").hidden = !needsReview;
      if (!name.value.trim()) name.value = preview.root.split(/[\\/]/).filter(Boolean).at(-1) ?? t("My Project");
      createButton.disabled = !canCreate || !name.value.trim();
    } catch (reason) {
      if (!ownsScan() || path.value.trim() !== folder) return;
      setError(reason instanceof Error ? reason.message : String(reason));
      previewStatus.textContent = setupText("Folder scan failed.");
    } finally {
      if (ownsScan()) previewButton.disabled = false;
    }
  }

  async function createAndSync(event?: SubmitEvent, reviewReferences = false) {
    event?.preventDefault();
    if (!preview || !canCreate || createButton.disabled) return;
    const version = setupVersion;
    const isCurrent = () => version === setupVersion && !page.hidden;
    createButton.disabled = true;
    previewButton.disabled = true;
    setError();
    try {
      if (!createdId) {
        const created = await request<Named>("/api/projects", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: name.value.trim(), path: path.value.trim(), collection_id: collection.value || null, preview }),
        });
        if (!isCurrent()) return;
        createdId = created.id;
        reviewAfterSync = reviewReferences;
        createButton.dataset.i18n = "Retry video sync";
        createButton.textContent = t("Retry video sync");
      }
      byId("setup-tools-status").textContent = t("Scanning and registering videos…");
      const stats = await syncProject(createdId, { showSummary: reviewAfterSync });
      if (!isCurrent()) return;
      byId("setup-tools-status").textContent = t("Video sync complete");
      const shouldReviewReferences = reviewAfterSync;
      const completedId = createdId;
      createdId = undefined;
      reviewAfterSync = false;
      await actions.createdProject(completedId, shouldReviewReferences ? "/deployments?review=references" : "/");
      if (page.hidden && !shouldReviewReferences) {
        renderProjectSyncSummary(byId("setup-sync-summary"), stats);
        byId<HTMLDialogElement>("setup-sync-complete").showModal();
      }
    } catch (reason) {
      if (!isCurrent()) return;
      setError(reason instanceof Error ? reason.message : String(reason));
      if (createdId) byId("setup-tools-status").textContent = setupText("The project was created. Retry sync or return to the project list.");
      if (createdId) {
        createButton.disabled = false;
        createButton.dataset.i18n = "Retry video sync";
        createButton.textContent = t("Retry video sync");
      } else createButton.disabled = false;
    } finally {
      if (isCurrent()) previewButton.disabled = false;
    }
  }

  byId<HTMLButtonElement>("project-manage").onclick = openPicker;
  byId<HTMLButtonElement>("project-picker-close").onclick = () => picker.close();
  byId<HTMLButtonElement>("project-new").onclick = () => {
    picker.close();
    actions.newProject();
  };
  byId<HTMLButtonElement>("project-open-package").disabled = false;
  byId<HTMLButtonElement>("project-open-package").onclick = () => {
    picker.close();
    packageDialog.showModal();
  };
  byId<HTMLButtonElement>("project-open-package").hidden = !actions.canManage();
  byId<HTMLButtonElement>("setup-open-package").onclick = () => packageDialog.showModal();
  byId<HTMLButtonElement>("setup-continue").onclick = () => {
    setLanguage(byId<HTMLSelectElement>("setup-language").value);
    byId("setup-welcome").hidden = true;
    byId("setup-choice").hidden = false;
  };
  byId<HTMLSelectElement>("setup-language").onchange = event => {
    setLanguage((event.currentTarget as HTMLSelectElement).value);
  };
  byId<HTMLButtonElement>("setup-fresh").onclick = () => {
    byId("setup-choice").hidden = true;
    byId<HTMLFormElement>("project-create-form").hidden = false;
  };
  byId<HTMLButtonElement>("setup-restore").onclick = () => void showRestoreOptions();
  byId<HTMLButtonElement>("setup-restore-back").onclick = () => {
    byId("setup-restore-panel").hidden = true;
    byId("setup-choice").hidden = false;
  };
  byId<HTMLInputElement>("setup-backup-file").onchange = () => void restoreUploadedBackup();
  byId<HTMLButtonElement>("package-close").onclick = () => packageDialog.close();
  packageFile.onchange = () => void inspectPackage(packageFile.files?.[0]);
  byId<HTMLButtonElement>("package-submit").onclick = () => void openPackage();
  packageOpenMissing.onclick = () => void openPackage(true);
  byId<HTMLButtonElement>("setup-back").onclick = () => {
    actions.setupBack();
  };
  previewButton.onclick = () => void scanFolder();
  path.addEventListener("change", () => {
    clearPreview();
    if (!name.value.trim()) name.value = path.value.trim().split(/[\\/]/).filter(Boolean).at(-1) ?? "";
  });
  name.addEventListener("input", () => { createButton.disabled = !preview || !canCreate || !name.value.trim(); });
  byId<HTMLFormElement>("project-create-form").onsubmit = event => void createAndSync(event);
  byId<HTMLButtonElement>("project-create-review").onclick = () => void createAndSync(undefined, true);
  byId<HTMLButtonElement>("setup-sync-overview").onclick = () => byId<HTMLDialogElement>("setup-sync-complete").close();
  byId<HTMLButtonElement>("setup-import-results").onclick = () => {
    byId<HTMLDialogElement>("setup-sync-complete").close();
    actions.openImport();
  };

  async function showRestoreOptions() {
    byId("setup-choice").hidden = true;
    byId("setup-restore-panel").hidden = false;
    const container = byId("setup-backups");
    container.replaceChildren();
    try {
      const backups = await listBackups();
      if (!backups.length) {
        const empty = document.createElement("p");
        empty.className = "hint";
        empty.textContent = setupText("No local backups are available.");
        container.append(empty);
      }
      for (const backup of backups) {
        const row = document.createElement("div");
        row.className = "project-row";
        const restore = document.createElement("button");
        restore.type = "button";
        restore.textContent = canRestoreBackup(backup)
          ? `${new Date(backup.timestamp).toLocaleString()} · ${backup.size_mb.toFixed(1)} MB`
          : `${new Date(backup.timestamp).toLocaleString()} · ${backup.size_mb.toFixed(1)} MB · ${t("Newer schema")} v${backup.schema_version}`;
        restore.title = backup.name;
        restore.disabled = !canRestoreBackup(backup);
        restore.onclick = async () => {
          if (!canRestoreBackup(backup)) return;
          if (!window.confirm(t("Restore {name}? The current database will be backed up first.", { name: backup.name }))) return;
          await restoreDatabase(() => restoreBackup(backup.name));
        };
        row.append(restore);
        container.append(row);
      }
    } catch (reason) {
      byId("setup-restore-status").textContent = reason instanceof Error ? reason.message : String(reason);
    }
  }

  async function restoreDatabase(run: () => Promise<unknown>) {
    const status = byId("setup-restore-status");
    status.textContent = t("Restoring database…");
    try {
      await run();
      status.textContent = t("Database restored. Loading…");
      actions.databaseRestored();
    } catch (reason) {
      status.textContent = reason instanceof Error ? reason.message : String(reason);
    }
  }

  async function restoreUploadedBackup() {
    const file = byId<HTMLInputElement>("setup-backup-file").files?.[0];
    if (!file) return;
    if (!window.confirm(`Restore ${file.name}? The current database will be backed up first.`)) return;
    await restoreDatabase(() => restoreBackupFile(file));
  }

  async function openSetup(options: { firstRun?: boolean } = {}) {
    if (!actions.canManage()) return;
    if (picker.open) picker.close();
    if (packageDialog.open) packageDialog.close();
    const version = ++setupVersion;
    const isCurrent = () => version === setupVersion && !page.hidden;
    page.hidden = false;
    clearPreview();
    previewButton.disabled = false;
    canCreate = false;
    byId<HTMLButtonElement>("setup-continue").disabled = true;
    createdId = undefined;
    reviewAfterSync = false;
    name.value = "";
    path.value = "";
    collection.value = "";
    createButton.dataset.i18n = "Create project and sync videos";
    createButton.textContent = t("Create project and sync videos");
    setError();
    const firstRun = options.firstRun ?? false;
    byId("setup-welcome").hidden = !firstRun;
    byId("setup-choice").hidden = true;
    byId("setup-restore-panel").hidden = true;
    byId<HTMLFormElement>("project-create-form").hidden = firstRun;
    byId<HTMLSelectElement>("setup-language").value = localStorage.getItem("review-language") || "en";
    try {
      await loadSetupInfo(isCurrent);
    } catch (reason) {
      if (isCurrent()) setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  return {
    openPicker,
    openSetup,
    renderProjects,
    closeSetup: () => {
      setupVersion++;
      page.hidden = true;
    },
  };
}
