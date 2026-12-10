import { showToast, showErrorToast } from "../../shared/toast";
import { downloadFile, request } from "../../shared/http";
import { downloadSpeciesCollectionTemplate, importSpeciesCollection } from "../data-transfer/api";
import {
  canRestoreBackup,
  downloadBackup,
  listBackups,
  restoreBackup,
  restoreBackupFile,
  type BackupInfo,
} from "./backup-api";
import { icon } from "../../shared/lucide";
import { isProjectSyncActive, syncProject } from "../projects/sync";
import { updateRangeFill } from "../../shared/media/image-controls";
import { enhanceMultiSelect } from "../../shared/multi-select";
import { getLanguage, localizedName, registerTranslations, setLanguage, t, translateDom } from "../../shared/i18n";
import "./page.css";

type Project = { id: string; name: string };
type Directory = { id: string; path: string; exists: boolean };
type Tag = {
  key: string;
  name_en: string | null;
  name_fr: string | null;
  color: string | null;
  icon: string | null;
  is_custom: boolean;
  individual_eligible: boolean;
  video_eligible: boolean;
  species_individual_eligible: boolean;
  distance_individual_eligible: boolean;
};
type Annotator = { id: string; username: string; annotation_count: number; is_current: boolean };
type SettingsData = {
  version: string;
  projects: Project[];
  collections: { id: string; name: string }[];
  thresholds: { blank: number; species: number; object_detection: number };
  tags: Tag[];
  annotators: Annotator[];
  project: null | {
    id: string;
    name: string;
    collection_id: string | null;
    directories: Directory[];
    missing_count: number;
    species: { scientific_name: string; display_name: string; display_name_fr?: string | null }[];
    project_species: string[];
    distance_species: Record<string, {
      require_age: boolean;
      require_sex: boolean;
    }>;
  };
};

const tagColors: Record<string, string> = {
  red: "#e53935", pink: "#d81b60", purple: "#8e24aa", "deep-purple": "#5e35b1",
  indigo: "#3949ab", blue: "#1e88e5", cyan: "#00acc1", teal: "#00897b",
  green: "#43a047", lime: "#c0ca33", amber: "#ffb300", orange: "#fb8c00",
  yellow: "#fdd835", "light-blue": "#039be5", "deep-orange": "#f4511e", brown: "#6d4c41", grey: "#757575",
};

function byId<T extends HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

function selected(select: HTMLSelectElement): string[] {
  return [...select.selectedOptions].map(option => option.value);
}

const translations: Record<string, string> = {
  "Settings": "Paramètres", "Back to review": "Retour à la revue", "Preferences": "Préférences",
  "Remove missing video records": "Supprimer les enregistrements vidéo manquants",
  "Enable Species": "Espèces activées", "Select all": "Tout sélectionner", "Deselect all": "Tout désélectionner",
  "Configure which species and behaviors are available for this project.": "Configurez les espèces et comportements disponibles pour ce projet.",
  "Add custom:": "Ajouter une espèce personnalisée :", "Add Custom Species": "Ajouter une espèce personnalisée",
  "Import from CSV:": "Importer depuis un CSV :", "Import Collection": "Importer une collection", "Template": "Modèle",
  "Language": "Langue", "English": "Anglais", "French": "Français", "Dark mode": "Mode sombre",
  "Project name": "Nom du projet", "Save": "Enregistrer", "Species Collection": "Collection d'espèces",
  "Assign a collection to pre-populate your project's species list.": "Associez une collection pour préremplir la liste des espèces du projet.",
  "No collection": "— Aucune collection —", "Video Directory": "Répertoire Vidéo", "Path to folder containing your video files": "Chemin du dossier contenant vos fichiers vidéo",
  "Use this when the videos moved to a new location. Existing annotations are kept; run Sync afterwards to detect added or removed files.": "Utilisez cette option lorsque les vidéos ont été déplacées. Les annotations existantes sont conservées ; synchronisez ensuite pour détecter les fichiers ajoutés ou supprimés.",
  "Video directory path": "Chemin du répertoire vidéo", "missing on server": "absent du serveur", "Save path": "Enregistrer le chemin",
  "No missing video records.": "Aucun enregistrement vidéo manquant.", "Advanced Settings": "Paramètres Avancés", "Project Species & Behaviors": "Espèces et comportements du projet",
  "Blank Detection": "Détection Vide", "Thresholds used to auto-classify videos as blank during review.": "Seuils utilisés pour classer automatiquement les vidéos comme vides lors de la révision.",
  "Blank probability threshold": "Seuil probabilité vide", "Max species confidence threshold": "Seuil confiance espèces max", "Object detection confidence threshold": "Seuil de confiance détection d'objets",
  "Import / Export": "Importation / Exportation", "Download log": "Télécharger le journal",
  "Log file": "Fichier journal", "Check for updates": "Rechercher des mises à jour", "Check now": "Vérifier maintenant",
  "Choose a backup": "Choisir une sauvegarde", "video records point to files not found during the last scan.": "enregistrements vidéo pointent vers des fichiers introuvables lors du dernier scan.",
  "Newer schema; cannot restore": "Schéma plus récent ; restauration impossible",
  "1 video record points to a file not found during the last scan.": "1 enregistrement vidéo pointe vers un fichier introuvable lors du dernier scan.",
  "Species review": "Revue des espèces", "Import species collection": "Importer une collection d'espèces", "Collection CSV": "Fichier CSV de la collection",
  "New collection name": "Nom de la nouvelle collection", "Import collection": "Importer la collection", "Enabled species": "Espèces activées",
  "Save species": "Enregistrer les espèces", "Add custom species": "Ajouter une espèce personnalisée", "Scientific name": "Nom scientifique",
  "English name": "Nom anglais", "French name": "Nom français", "English group": "Groupe anglais", "French group": "Groupe français",
  "IUCN category": "Catégorie UICN", "Add species": "Ajouter une espèce", "Distance review": "Revue des distances",
  "Save Distance species": "Enregistrer les espèces Distance", "Require age": "Âge requis", "Require sex": "Sexe requis",
  "AI review thresholds": "Seuils de revue IA", "Blank threshold": "Seuil de probabilité d'absence", "Species threshold": "Seuil de confiance des espèces",
  "Object detection threshold": "Seuil de détection d'objet", "Save thresholds": "Enregistrer les seuils", "Tags": "Étiquettes",
  "Add custom tag": "Ajouter une étiquette personnalisée", "Color": "Couleur", "Choose a color": "Choisir une couleur", "Tag preview": "Aperçu de l’étiquette", "Cancel": "Annuler", "Add tag": "Ajouter l'étiquette",
  "Tag icon": "Icône de l’étiquette", "No icon": "Aucune icône", "Available in": "Disponible dans", "Choose at least one tag scope.": "Choisissez au moins une portée pour l’étiquette.",
  "Database and recovery": "Base de données et restauration", "Download backup": "Télécharger la sauvegarde", "Restore backup": "Restaurer une sauvegarde",
  "Database Management": "Gestion de la base de données",
  "Download Backup": "Télécharger la sauvegarde", "Backup Now": "Sauvegarder maintenant", "Restore from Backup": "Restaurer depuis une sauvegarde", "Restore Backup": "Restaurer la sauvegarde", "Delete Species AI Annotations": "Supprimer les annotations IA des espèces", "Delete Distance AI Annotations": "Supprimer les annotations IA Distance", "Reset Database": "Réinitialiser la base de données",
  "User Management": "Gestion des utilisateurs", "Manage annotators who have used this installation.": "Gérer les annotateurs qui ont utilisé cette installation.",
  "Remove local annotator profiles with no saved annotations in any project. Profiles with annotations can't be deleted.": "Supprimez les profils d’annotateur locaux sans annotation enregistrée dans aucun projet. Les profils avec des annotations ne peuvent pas être supprimés.",
  "Built-in tags": "Étiquettes intégrées", "Custom tags": "Étiquettes personnalisées", "Add tag to video…": "Ajouter une étiquette à la vidéo…", "Annotator profile deleted.": "Profil d’annotateur supprimé.",
  "No annotations": "Aucune annotation", "{count} annotations": "{count} annotations", "Delete annotator profile": "Supprimer le profil d’annotateur",
  "Restore selected backup": "Restaurer la sauvegarde sélectionnée", "Upload backup": "Importer une sauvegarde",
  "Restore uploaded backup": "Restaurer la sauvegarde importée", "Delete model annotations for this project": "Supprimer les annotations du modèle pour ce projet",
  "Delete imported Distance suggestions for this project": "Supprimer les suggestions Distance importées pour ce projet", "Reset database": "Réinitialiser la base de données",
  "Diagnostics": "Diagnostics", "Download server log": "Télécharger le journal", "Check for app updates": "Rechercher les mises à jour",
  "built in": "intégré", "Individual tag": "Étiquette individuelle", "Video tag": "Étiquette vidéo", "Edit": "Modifier", "Delete": "Supprimer",
  "Tag saved.": "Étiquette enregistrée.", "Tag deleted.": "Étiquette supprimée.", "Tag added.": "Étiquette ajoutée.",
  "No custom tags yet. Add one from the Species screen.": "Aucune étiquette personnalisée. Ajoutez-en une depuis l’écran Espèces.",
  "Project name saved.": "Nom du projet enregistré.", "Collection applied.": "Collection appliquée.", "Collection imported.": "Collection importée.",
  "Imported {count} species.": "{count} espèces importées.",
  "Missing video records removed.": "Enregistrements vidéo manquants supprimés.",
  "Species selection saved.": "Sélection des espèces enregistrée.", "Custom species added.": "Espèce personnalisée ajoutée.",
  "Distance species saved.": "Espèces Distance enregistrées.", "Distance requirements saved.": "Exigences Distance enregistrées.",
  "Thresholds saved.": "Seuils enregistrés.", "Backup downloaded.": "Sauvegarde téléchargée.", "Choose a CSV file first.": "Choisissez d'abord un fichier CSV.",
  "Remove {label}": "Retirer {label}", "You cannot delete your own profile": "Vous ne pouvez pas supprimer votre propre profil",
  "Package video sync progress": "Progression de la synchronisation du paquet",
  "Zoom": "Zoom", "Annotations": "Annotations",
  "Annotators with saved annotations cannot be deleted": "Les annotateurs ayant des annotations enregistrées ne peuvent pas être supprimés",
  "Delete annotator profile {name}?": "Supprimer le profil d’annotateur {name} ?", "Delete tag {name}? Existing annotations keep their saved state.": "Supprimer l’étiquette {name} ? Les annotations existantes seront conservées.",
  "Video": "Vidéo", "Species individual": "Individu Espèces", "Distance individual": "Individu Distance",
  "English tag name": "Nom anglais de l’étiquette", "French tag name": "Nom français de l’étiquette", "Tag color": "Couleur de l’étiquette",
  "Remove database records for missing videos?": "Supprimer les enregistrements des vidéos manquantes ?",
  "Restore this backup? Current database will be archived first.": "Restaurer cette sauvegarde ? La base de données actuelle sera d’abord archivée.",
  "Restore this uploaded backup? Current database will be archived first.": "Restaurer cette sauvegarde importée ? La base de données actuelle sera d’abord archivée.",
  "Delete imported model annotations for this project?": "Supprimer les annotations du modèle importées pour ce projet ?",
  "Delete imported Distance suggestions for this project?": "Supprimer les suggestions Distance importées pour ce projet ?",
  "Reset the database? A backup will be created first. Existing projects and review data will be removed.": "Réinitialiser la base de données ? Une sauvegarde sera créée. Les projets et données de revue existants seront supprimés.",
};
registerTranslations(translations);


function scopesForTag(tag: Tag) {
  return [
    ...(tag.video_eligible ? [{ label: "Video" }] : []),
    ...(tag.species_individual_eligible ? [{ label: "Species individual" }] : []),
    ...(tag.distance_individual_eligible ? [{ label: "Distance individual" }] : []),
  ];
}

export function setupSettingsPage(selectedProject: () => string) {
  const projectSpeciesSelect = byId<HTMLSelectElement>("project-species");
  const distanceSpeciesSelect = byId<HTMLSelectElement>("distance-species");
  const projectSpeciesPicker = enhanceMultiSelect(projectSpeciesSelect, { host: byId("project-species-picker") });
  const distanceSpeciesPicker = enhanceMultiSelect(distanceSpeciesSelect, { host: byId("distance-species-picker") });
  const page = byId("settings-page");
  let canManage = true;
  let standaloneMode = true;
  let settingsSyncInFlight = false;
  let loaded: SettingsData | undefined;
  let loadVersion = 0;
  let backups: BackupInfo[] = [];

  async function act<T>(run: () => Promise<T>, success: string | ((result: T) => string)) {
    const projectId = selectedProject();
    const version = loadVersion;
    try {
      const result = await run();
      if (!currentLoad(version, projectId)) return;
      showToast(typeof success === "function" ? success(result) : success, { type: "success" });
      await load(projectId);
    } catch (error) {
      if (currentLoad(version, projectId)) showErrorToast(error);
    }
  }

  function currentLoad(version: number, projectId: string) {
    return !page.hidden && version === loadVersion && selectedProject() === projectId;
  }

  function close() {
    loadVersion++;
    page.hidden = true;
    page.inert = false;
    loaded = undefined;
    byId<HTMLDialogElement>("restore-backup-dialog").close();
  }

  function setDisabled(id: string, disabled: boolean) {
    byId<HTMLButtonElement>(id).disabled = disabled;
  }

  async function loadBackups(version: number, projectId: string) {
    const received = await listBackups();
    if (!currentLoad(version, projectId)) return;
    backups = received;
    const select = byId<HTMLSelectElement>("backup-list");
    select.replaceChildren(new Option(t("Choose a backup"), ""), ...backups.map(row => {
      const date = new Date(row.timestamp).toLocaleString();
      const option = new Option(`${date} · ${row.size_mb} MB · v${row.schema_version ?? "?"}${canRestoreBackup(row) ? "" : ` · ${t("Newer schema; cannot restore")}`}`, row.name);
      option.disabled = !canRestoreBackup(row);
      return option;
    }));
    updateRestoreSelection();
  }

  function updateRestoreSelection() {
    const name = byId<HTMLSelectElement>("backup-list").value;
    const backup = backups.find(row => row.name === name);
    byId<HTMLButtonElement>("restore-selected-backup").disabled = !canManage || !backup || !canRestoreBackup(backup);
  }

  function setOptions(select: HTMLSelectElement, rows: { value: string; label: string }[], values: string[]) {
    select.replaceChildren(...rows.map(row => {
      const option = new Option(row.label, row.value);
      option.selected = values.includes(row.value);
      return option;
    }));
  }

  function renderTags(tags: Tag[]) {
    const container = byId("settings-tags");
    container.replaceChildren();
    const builtinContainer = byId("settings-builtin-tags");
    builtinContainer.replaceChildren();
    const builtinCloud = document.createElement("div");
    builtinCloud.className = "settings-tag-scopes";
    const tagLucideNames: Record<string, string> = {
      air: "wind", arrow_downward: "arrow-down", arrow_upward: "arrow-up", bookmark: "bookmark",
      blur_on: "aperture", eco: "leaf", event_busy: "calendar-x-2", grass: "sprout",
      healing: "heart-pulse", landscape: "mountain", local_fire_department: "flame", person: "user-round",
      pets: "paw-print", report_problem: "triangle-alert", schedule: "clock", sentiment_very_satisfied: "smile",
      sick: "heart-pulse", star: "star", thumb_up: "thumbs-up", water_drop: "droplets", wb_sunny: "sun",
      "360": "rotate-cw",
    };
    const builtins = tags.filter(item => !item.is_custom);
    const scopes: { key: "video_eligible" | "species_individual_eligible" | "distance_individual_eligible"; label: string }[] = [
      { key: "video_eligible", label: "Video" },
      { key: "species_individual_eligible", label: "Species individual" },
      { key: "distance_individual_eligible", label: "Distance individual" },
    ];
    for (const scope of scopes) {
      const section = document.createElement("section");
      section.className = "settings-tag-scope";
      const heading = document.createElement("p");
      heading.className = "hint";
      heading.textContent = t(scope.label);
      const cloud = document.createElement("div");
      cloud.className = "settings-tag-cloud";
      for (const tag of builtins.filter(item => item[scope.key])) {
        const chip = document.createElement("span");
        chip.className = "settings-tag-chip";
        const colorName = tag.color || "";
        chip.style.setProperty("--tag-color", tagColors[colorName] || tagColors[colorName.split("-")[0]] || "#607d8b");
        if (tag.icon) {
          const glyph = document.createElement("span");
          glyph.className = "settings-tag-icon";
          glyph.append(icon(tagLucideNames[tag.icon] ?? tag.icon));
          chip.append(glyph);
        }
        chip.append(document.createTextNode(localizedName(tag.name_en, tag.name_fr, tag.key)));
        cloud.append(chip);
      }
      section.append(heading, cloud);
      builtinCloud.append(section);
    }
    builtinContainer.append(builtinCloud);
    const customTags = tags.filter(item => item.is_custom);
    if (customTags.length === 0) {
      const empty = document.createElement("p");
      empty.className = "hint settings-tags-empty";
      empty.textContent = t("No custom tags yet. Add one from the Species screen.");
      byId("settings-tags").replaceChildren(empty);
    }
    for (const tag of customTags) {
      const row = document.createElement("div");
      row.className = "settings-tag";
      const label = document.createElement("span");
      label.className = "settings-tag-name";
      if (tag.icon) label.append(icon(tag.icon), " ");
      label.append(`${localizedName(tag.name_en, tag.name_fr, tag.key)} · ${tag.key}${tag.is_custom ? "" : ` · ${t("built in")}`}`);
      row.append(label);
      if (tag.is_custom) {
        const scopes: { key: "video_eligible" | "species_individual_eligible" | "distance_individual_eligible"; label: string }[] = [
          { key: "video_eligible", label: "Video" },
          { key: "species_individual_eligible", label: "Species individual" },
          { key: "distance_individual_eligible", label: "Distance individual" },
        ];
        const controls = document.createElement("div");
        controls.className = "settings-tag-scope-controls";
        for (const scope of scopes) {
          const eligibility = document.createElement("label");
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.checked = tag[scope.key];
          checkbox.disabled = !canManage;
          checkbox.onchange = () => void act(async () => {
            const values = Object.fromEntries(scopes.map(({ key }) => [key, key === scope.key ? checkbox.checked : tag[key]]));
            await request(`/api/settings/tags/${encodeURIComponent(tag.key)}`, {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                name_en: tag.name_en || "",
                name_fr: tag.name_fr,
                color: tag.color || "teal",
                ...values,
              }),
            });
            tag[scope.key] = checkbox.checked;
            tag.individual_eligible = tag.species_individual_eligible || tag.distance_individual_eligible;
          }, "Tag saved.");
          eligibility.append(checkbox, ` ${t(scope.label)}`);
          controls.append(eligibility);
        }
        row.append(controls);
        const edit = document.createElement("button");
        edit.textContent = t("Edit");
        edit.disabled = !canManage;
        edit.onclick = () => {
          const english = window.prompt(t("English tag name"), tag.name_en || "");
          if (english === null) return;
          const french = window.prompt(t("French tag name"), tag.name_fr || "");
          if (french === null) return;
          const color = window.prompt(t("Tag color"), tag.color || "teal");
          if (color === null) return;
          void act(() => request(`/api/settings/tags/${encodeURIComponent(tag.key)}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              name_en: english,
              name_fr: french || null,
              color,
              video_eligible: tag.video_eligible,
              species_individual_eligible: tag.species_individual_eligible,
              distance_individual_eligible: tag.distance_individual_eligible,
            }),
          }), "Tag saved.");
        };
        row.append(edit);
        const remove = document.createElement("button");
        remove.textContent = t("Delete");
        remove.className = "danger";
        remove.disabled = !canManage;
        remove.onclick = () => {
          if (!window.confirm(t("Delete tag {name}? Existing annotations keep their saved state.", { name: tag.name_en || tag.key }))) return;
          void act(() => request(`/api/settings/tags/${encodeURIComponent(tag.key)}`, { method: "DELETE" }), "Tag deleted.");
        };
        row.append(remove);
      } else {
        const note = document.createElement("span");
        note.textContent = scopesForTag(tag).map(scope => t(scope.label)).join(" · ");
        row.append(note);
      }
      container.append(row);
    }
  }

  function renderUsers(users: Annotator[]) {
    const container = byId("settings-users");
    container.replaceChildren();
    for (const user of users) {
      const row = document.createElement("div");
      row.className = "settings-user-row";
      const name = document.createElement("span");
      name.textContent = user.username;
      const count = document.createElement("span");
      count.className = "settings-user-count";
      count.textContent = user.annotation_count
        ? t("{count} annotations").replace("{count}", String(user.annotation_count))
        : t("No annotations");
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "flat";
      remove.setAttribute("aria-label", t("Delete annotator profile"));
      remove.title = t(user.is_current ? "You cannot delete your own profile" : "Annotators with saved annotations cannot be deleted");
      remove.disabled = !canManage || user.is_current || user.annotation_count > 0;
      remove.append(icon("trash-2"));
      remove.onclick = () => {
        if (user.is_current || user.annotation_count > 0) return;
        if (!window.confirm(t("Delete annotator profile {name}?", { name: user.username }))) return;
        void act(() => request(`/api/settings/annotators/${encodeURIComponent(user.id)}`, { method: "DELETE" }), "Annotator profile deleted.");
      };
      row.append(name, count, remove);
      container.append(row);
    }
  }

  async function saveProjectSpeciesSelection() {
    const projectId = loaded?.project?.id;
    const version = loadVersion;
    if (!projectId) return;
    try {
      await request(`/api/settings/project/${encodeURIComponent(projectId)}/species`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scientific_names: selected(byId<HTMLSelectElement>("project-species")) }),
      });
    } catch (error) {
      if (currentLoad(version, projectId)) showErrorToast(error);
    }
  }

  async function saveDistanceSpeciesSelection() {
    const projectId = loaded?.project?.id;
    const version = loadVersion;
    if (!projectId) return;
    try {
      await request(`/api/settings/project/${encodeURIComponent(projectId)}/distance-species`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scientific_names: selected(byId<HTMLSelectElement>("distance-species")) }),
      });
      if (currentLoad(version, projectId)) await load(projectId);
    } catch (error) {
      if (currentLoad(version, projectId)) showErrorToast(error);
    }
  }

  async function load(projectId: string) {
    const url = projectId ? `/api/settings?project_id=${encodeURIComponent(projectId)}` : "/api/settings";
    const version = ++loadVersion;
    if (loaded?.project?.id !== projectId) page.inert = true;
    let data: SettingsData;
    try {
      data = await request<SettingsData>(url);
    } catch (error) {
      if (currentLoad(version, projectId)) {
        page.inert = false;
        showErrorToast(error);
      }
      return;
    }
    if (!currentLoad(version, projectId)) return;
    page.inert = false;
    loaded = data;
    const project = loaded.project;
    for (const id of ["project-settings", "media-settings", "species-settings", "distance-settings"]) {
      byId(id).hidden = !project;
    }
    byId("database-settings").hidden = !canManage;
    byId("settings-data-transfer").hidden = !canManage;
    byId("user-settings").hidden = !canManage || !standaloneMode;
    for (const id of ["settings-save-project", "settings-save-collection", "settings-sync", "delete-missing-videos", "save-project-species", "add-custom-species", "save-distance-species", "save-thresholds", "collection-import", "download-backup", "restore-backup", "restore-upload", "delete-model-annotations", "delete-distance-ai", "reset-database", "download-log"]) {
      setDisabled(id, !canManage);
    }
    byId<HTMLButtonElement>("settings-sync").disabled =
      !canManage || settingsSyncInFlight || Boolean(project && isProjectSyncActive(project.id));
    for (const id of ["settings-project-name", "settings-collection", "collection-file", "collection-name", "project-species", "distance-species", "threshold-blank", "threshold-species", "threshold-object", "backup-list", "backup-file"]) {
      byId<HTMLInputElement | HTMLSelectElement>(id).disabled = !canManage;
    }
    const collections = [{ id: "", name: "No collection" }, ...loaded.collections];
    const collectionSelect = byId<HTMLSelectElement>("settings-collection");
    collectionSelect.replaceChildren(...collections.map(row => new Option(row.id ? row.name : t("No collection"), row.id)));
    if (project) {
      byId<HTMLInputElement>("settings-project-name").value = project.name;
      collectionSelect.value = project.collection_id || "";
      const dirs = byId("settings-directories");
      dirs.replaceChildren();
      for (const directory of project.directories) {
        const row = document.createElement("div");
        row.className = "settings-directory";
        const label = document.createElement("label");
        label.className = "settings-field";
        label.setAttribute("aria-label", t("Video directory path"));
        const input = document.createElement("input");
        input.setAttribute("aria-label", t("Video directory path"));
        input.value = directory.path;
        input.disabled = !canManage;
        label.append(input);
        const save = document.createElement("button");
        save.className = "settings-primary";
        save.append(icon("check"), " ", t("Save"));
        save.disabled = !canManage;
        save.onclick = () => void act(() => request(`/api/settings/directories/${encodeURIComponent(directory.id)}`, {
          method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: input.value }),
        }), "Folder path saved.");
        row.append(label, save);
        dirs.append(row);
      }
      byId("missing-videos-note").hidden = !project.missing_count;
      byId("missing-videos-note").textContent = project.missing_count
        ? project.missing_count === 1
          ? t("1 video record points to a file not found during the last scan.")
          : getLanguage() === "fr"
            ? `${project.missing_count} ${t("video records point to files not found during the last scan.")}`
            : `${project.missing_count} video records point to files not found during the last scan.`
        : t("No missing video records.");
      byId<HTMLButtonElement>("delete-missing-videos").hidden = !project.missing_count;
      setOptions(
        byId<HTMLSelectElement>("project-species"),
        project.species.map(row => ({ value: row.scientific_name, label: localizedName(row.display_name, row.display_name_fr, row.scientific_name) })),
        project.project_species,
      );
      projectSpeciesPicker.refresh();
      setOptions(
        byId<HTMLSelectElement>("distance-species"),
        project.species.map(row => ({ value: row.scientific_name, label: localizedName(row.display_name, row.display_name_fr, row.scientific_name) })),
        Object.keys(project.distance_species),
      );
      distanceSpeciesPicker.refresh();
      const requirementList = byId("distance-requirements");
      requirementList.replaceChildren();
      requirementList.className = "settings-requirements";
      for (const [name, rule] of Object.entries(project.distance_species)) {
        const row = document.createElement("div");
        row.className = "distance-requirement";
        const speciesRow = project.species.find(item => item.scientific_name === name);
        const speciesName = localizedName(speciesRow?.display_name, speciesRow?.display_name_fr, name);
        const title = document.createElement("strong");
        title.textContent = speciesName;
        row.append(title);
        for (const [property, text] of [["require_age", "Require age"], ["require_sex", "Require sex"]] as const) {
          const label = document.createElement("label");
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.checked = rule[property];
          checkbox.disabled = !canManage;
          checkbox.onchange = () => void act(() => request(`/api/settings/project/${encodeURIComponent(project.id)}/distance-requirements`, {
            method: "PUT", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ scientific_name: name, require_age: property === "require_age" ? checkbox.checked : rule.require_age, require_sex: property === "require_sex" ? checkbox.checked : rule.require_sex }),
          }), "Distance requirements saved.");
          label.append(checkbox, ` ${text}`);
          row.append(label);
        }
        requirementList.append(row);
      }
    }
    byId("settings-app-version").textContent = `v${loaded.version}`;
    byId<HTMLInputElement>("threshold-blank").value = String(loaded.thresholds.blank);
    byId<HTMLInputElement>("threshold-species").value = String(loaded.thresholds.species);
    byId<HTMLInputElement>("threshold-object").value = String(loaded.thresholds.object_detection);
    for (const [inputId, outputId] of [["threshold-blank", "threshold-blank-value"], ["threshold-species", "threshold-species-value"], ["threshold-object", "threshold-object-value"]]) {
      const input = byId<HTMLInputElement>(inputId);
      const output = byId<HTMLOutputElement>(outputId);
      function renderThreshold() {
        output.value = input.value;
        updateRangeFill(input);
        input.parentElement!.style.setProperty("--threshold-position", `${100 * input.valueAsNumber}%`);
      }
      input.oninput = renderThreshold;
      renderThreshold();
    }
    renderTags(loaded.tags);
    renderUsers(loaded.annotators);
    translateDom(page);
    if (canManage) {
      try {
        await loadBackups(version, projectId);
      } catch (error) {
        if (currentLoad(version, projectId)) showErrorToast(error);
      }
    }
  }

  function bindActions() {
    byId<HTMLButtonElement>("settings-save-project").onclick = () => {
      const projectId = loaded?.project?.id;
      if (!projectId) return;
      void act(() => request(`/api/settings/project/${encodeURIComponent(projectId)}/name`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: byId<HTMLInputElement>("settings-project-name").value }),
      }), "Project name saved.");
    };
    byId<HTMLButtonElement>("settings-save-collection").onclick = () => {
      const projectId = loaded?.project?.id;
      if (!projectId) return;
      void act(() => request(`/api/settings/project/${encodeURIComponent(projectId)}/collection`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ collection_id: byId<HTMLSelectElement>("settings-collection").value || null }),
      }), "Collection applied.");
    };
    byId<HTMLButtonElement>("collection-import").onclick = async () => {
      const file = byId<HTMLInputElement>("collection-file").files?.[0];
      if (!file) return showToast("Choose a CSV file first.", { type: "warning" });
      await act(async () => importSpeciesCollection(
        byId<HTMLInputElement>("collection-name").value,
        await file.text(),
      ), result => t("Imported {count} species.", { count: result.species_count }));
    };
    byId<HTMLButtonElement>("settings-sync").onclick = async () => {
      const projectId = loaded?.project?.id;
      if (!canManage || !projectId || selectedProject() !== projectId || settingsSyncInFlight) return;
      const button = byId<HTMLButtonElement>("settings-sync");
      const stillOnProject = () => loaded?.project?.id === projectId && selectedProject() === projectId;
      settingsSyncInFlight = true;
      button.disabled = true;
      try {
        await syncProject(projectId);
        if (stillOnProject()) {
          await load(selectedProject());
        }
      } catch (error) {
        if (stillOnProject()) showErrorToast(error);
      } finally {
        settingsSyncInFlight = false;
        button.disabled = !canManage;
      }
    };
    byId<HTMLButtonElement>("delete-missing-videos").onclick = () => {
      const projectId = loaded?.project?.id;
      if (!projectId || !window.confirm(t("Remove database records for missing videos?"))) return;
      void act(() => request(`/api/settings/project/${encodeURIComponent(projectId)}/missing-videos`, { method: "DELETE" }), "Missing video records removed.");
    };
    projectSpeciesSelect.onchange = () => {
      void saveProjectSpeciesSelection();
    };
    distanceSpeciesSelect.onchange = () => {
      void saveDistanceSpeciesSelection();
    };
    byId<HTMLButtonElement>("save-project-species").onclick = () => {
      const projectId = loaded?.project?.id;
      if (!projectId) return;
      void act(() => request(`/api/settings/project/${encodeURIComponent(projectId)}/species`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scientific_names: selected(byId<HTMLSelectElement>("project-species")) }),
      }), "Species selection saved.");
    };
    byId<HTMLButtonElement>("add-custom-species").onclick = () => void act(() => request("/api/settings/species", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scientific_name: byId<HTMLInputElement>("custom-species-sci").value,
        name_en: byId<HTMLInputElement>("custom-species-en").value,
        name_fr: byId<HTMLInputElement>("custom-species-fr").value,
        group_en: byId<HTMLInputElement>("custom-species-group-en").value,
        group_fr: byId<HTMLInputElement>("custom-species-group-fr").value,
        iucn: byId<HTMLInputElement>("custom-species-iucn").value || null,
      }),
    }), "Custom species added.");
    byId<HTMLButtonElement>("open-custom-species-form").onclick = () => {
      byId<HTMLDetailsElement>("custom-species-form").open = true;
      byId<HTMLDetailsElement>("custom-species-form").scrollIntoView({ block: "center", behavior: "smooth" });
    };
    byId<HTMLButtonElement>("open-collection-import").onclick = () => {
      byId<HTMLDetailsElement>("collection-import-form").open = true;
      byId<HTMLDetailsElement>("collection-import-form").scrollIntoView({ block: "center", behavior: "smooth" });
    };
    byId<HTMLButtonElement>("download-collection-template").onclick = downloadSpeciesCollectionTemplate;
    byId<HTMLButtonElement>("save-distance-species").onclick = () => {
      const projectId = loaded?.project?.id;
      if (!projectId) return;
      void act(() => request(`/api/settings/project/${encodeURIComponent(projectId)}/distance-species`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scientific_names: selected(byId<HTMLSelectElement>("distance-species")) }),
      }), "Distance species saved.");
    };
    byId<HTMLButtonElement>("save-thresholds").onclick = () => void act(() => request("/api/settings/thresholds", {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        blank: Number(byId<HTMLInputElement>("threshold-blank").value),
        species: Number(byId<HTMLInputElement>("threshold-species").value),
        object_detection: Number(byId<HTMLInputElement>("threshold-object").value),
      }),
    }), "Thresholds saved.");
    const tagDialog = byId<HTMLDialogElement>("custom-tag-dialog");
    const tagForm = byId<HTMLFormElement>("custom-tag-form");
    const tagColorOptions = byId("new-tag-colors");
    const previewSwatch = byId("new-tag-preview-swatch");
    const previewIcon = byId("new-tag-preview-icon");
    const tagIconSelect = byId<HTMLSelectElement>("new-tag-icon");
    const availableTagIcons = ["", "bookmark", "clock", "droplets", "flame", "heart-pulse", "leaf", "mountain", "paw-print", "smile", "sprout", "star", "sun", "triangle-alert", "wind"];
    for (const name of availableTagIcons) {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name ? name.replaceAll("-", " ") : t("No icon");
      tagIconSelect.append(option);
    }
    const selectedTagColor = () => tagForm.querySelector<HTMLInputElement>('input[name="new-tag-color"]:checked')?.value || "teal";
    const updateTagPreview = () => {
      const color = selectedTagColor();
      previewSwatch.style.backgroundColor = tagColors[color];
      previewSwatch.setAttribute("aria-label", color);
      const selectedIcon = tagIconSelect.value;
      previewIcon.replaceChildren(...(selectedIcon ? [icon(selectedIcon)] : []));
    };
    for (const [name, hex] of Object.entries(tagColors)) {
      const label = document.createElement("label");
      label.className = "settings-tag-color-option";
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "new-tag-color";
      radio.value = name;
      radio.checked = name === "teal";
      radio.setAttribute("aria-label", name.replaceAll("-", " "));
      const swatch = document.createElement("span");
      swatch.className = "settings-tag-color-swatch";
      swatch.style.backgroundColor = hex;
      swatch.title = name.replaceAll("-", " ");
      label.append(radio, swatch);
      tagColorOptions.append(label);
    }
    tagColorOptions.addEventListener("change", updateTagPreview);
    tagIconSelect.addEventListener("change", updateTagPreview);
    updateTagPreview();
    byId<HTMLButtonElement>("open-custom-tag-form").onclick = () => {
      tagForm.reset();
      tagForm.querySelector<HTMLInputElement>('input[name="new-tag-color"][value="teal"]')!.checked = true;
      tagIconSelect.value = "";
      updateTagPreview();
      tagDialog.showModal();
      byId<HTMLInputElement>("new-tag-en").focus();
    };
    byId<HTMLButtonElement>("cancel-custom-tag").onclick = () => tagDialog.close();
    tagForm.onsubmit = async event => {
      event.preventDefault();
      const scopes = {
        video_eligible: byId<HTMLInputElement>("new-tag-video").checked,
        species_individual_eligible: byId<HTMLInputElement>("new-tag-species").checked,
        distance_individual_eligible: byId<HTMLInputElement>("new-tag-distance").checked,
      };
      if (!Object.values(scopes).some(Boolean)) {
        showToast("Choose at least one tag scope.", { type: "warning" });
        return;
      }
      try {
        await request("/api/settings/tags", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name_en: byId<HTMLInputElement>("new-tag-en").value,
            name_fr: byId<HTMLInputElement>("new-tag-fr").value || null,
            color: selectedTagColor(),
            icon: tagIconSelect.value || null,
            ...scopes,
          }),
        });
        tagDialog.close();
        showToast("Tag added.", { type: "success" });
        await load(selectedProject());
      } catch (error) {
        showErrorToast(error);
      }
    };
    byId<HTMLButtonElement>("download-backup").onclick = () => {
      void downloadBackup().then(() => showToast("Backup downloaded.", { type: "success" }))
        .catch(showErrorToast);
    };
    byId<HTMLButtonElement>("restore-backup").onclick = () => {
      byId<HTMLDialogElement>("restore-backup-dialog").showModal();
    };
    byId<HTMLButtonElement>("restore-selected-backup").onclick = () => {
      const name = byId<HTMLSelectElement>("backup-list").value;
      const backup = backups.find(row => row.name === name);
      if (!backup || !canRestoreBackup(backup)) {
        updateRestoreSelection();
        return;
      }
      if (!name || !window.confirm(t("Restore this backup? Current database will be archived first."))) return;
      void restoreBackup(name).then(() => window.location.reload()).catch(showErrorToast);
    };
    byId<HTMLSelectElement>("backup-list").onchange = updateRestoreSelection;
    byId<HTMLButtonElement>("restore-upload").onclick = () => {
      const file = byId<HTMLInputElement>("backup-file").files?.[0];
      if (!file || !window.confirm(t("Restore this uploaded backup? Current database will be archived first."))) return;
      void restoreBackupFile(file).then(() => window.location.reload()).catch(showErrorToast);
    };
    byId<HTMLButtonElement>("delete-model-annotations").onclick = () => {
      const projectId = loaded?.project?.id;
      if (!projectId || !window.confirm(t("Delete imported model annotations for this project?"))) return;
      void act(() => request(`/api/settings/project/${encodeURIComponent(projectId)}/delete-model-annotations`, { method: "POST" }), "Model annotations deleted.");
    };
    byId<HTMLButtonElement>("delete-distance-ai").onclick = () => {
      const projectId = loaded?.project?.id;
      if (!projectId || !window.confirm(t("Delete imported Distance suggestions for this project?"))) return;
      void act(() => request(`/api/settings/project/${encodeURIComponent(projectId)}/delete-distance-ai`, { method: "POST" }), "Distance suggestions deleted.");
    };
    byId<HTMLButtonElement>("reset-database").onclick = () => {
      if (!window.confirm(t("Reset the database? A backup will be created first. Existing projects and review data will be removed."))) return;
      void request("/api/settings/reset", { method: "POST" })
        .then(() => window.location.reload()).catch(showErrorToast);
    };
    byId<HTMLButtonElement>("download-log").onclick = () => {
      void downloadFile("/api/settings/log").catch(showErrorToast);
    };
    byId<HTMLInputElement>("settings-theme").onchange = event => {
      const value = (event.target as HTMLInputElement).checked ? "dark" : "light";
      localStorage.setItem("review-theme", value);
      document.body.dataset.theme = value;
    };
  }

  bindActions();
  const languageSelect = byId<HTMLSelectElement>("settings-language");
  languageSelect.value = getLanguage();
  document.addEventListener("review-language-change", () => {
    languageSelect.value = getLanguage();
    if (!page.hidden) void load(selectedProject()).catch(showErrorToast);
  });
  languageSelect.onchange = () => setLanguage(languageSelect.value);
  const theme = localStorage.getItem("review-theme") || "light";
  byId<HTMLInputElement>("settings-theme").checked = theme === "dark";
  document.body.dataset.theme = theme;
  byId<HTMLButtonElement>("settings-data-transfer").onclick = () => {
    byId<HTMLButtonElement>("data-transfer-open").click();
  };

  return {
    open(projectId: string) {
      page.hidden = false;
      void load(projectId).catch(showErrorToast);
    },
    close,
    setRole(role: string) {
      canManage = role === "admin" || role === "local";
      standaloneMode = role === "local";
      byId("user-settings").hidden = !standaloneMode;
      if (!page.hidden) void load(selectedProject());
    },
  };
}
