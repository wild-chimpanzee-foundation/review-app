import { showToast, showErrorToast } from "../../shared/toast";
import { request } from "../../shared/http";
import { icon } from "../../shared/lucide";
import { setupSpeciesPlayer } from "./player";
import { localizedName, registerTranslations, t, translateDom } from "../../shared/i18n";
import "./page.css";

type Choice = { key: string; label: string };
type Species = { scientific_name: string; display_name: string; display_name_fr?: string | null; group: string; group_fr?: string | null; inat_url: string | null };
type VideoTag = {
  key: string;
  name_en: string | null;
  name_fr: string | null;
  color?: string | null;
  icon?: string | null;
  video_eligible: boolean;
};
type Annotation = {
  id?: number;
  observation_uuid?: string | null;
  species: string | null;
  count: number | null;
  start_sec: number | null;
  end_sec: number | null;
  labeled_by?: string | null;
  labeled_at?: string | null;
  source?: string;
  probability?: number;
};
type ModelPrediction = {
  annotation_type: string;
  model_name: string;
  value_text: string | null;
  value_num: number | null;
  probability: number | null;
};
type VideoDetail = {
  video_id: string;
  video_name: string;
  camera_id: string | null;
  assigned_to: string | null;
  duration_sec: number | null;
  created_at: string | null;
  latitude: number | null;
  longitude: number | null;
  is_blank: boolean | null;
  review_revision: string;
  needs_conversion: boolean;
  review_later: boolean;
  manual_selections: Annotation[];
  video_tags: string[];
  model_suggestions: { species: string; probability: number; count: number }[];
  predicted_blank: boolean;
  blank_labeled_by: string | null;
  blank_labeled_at: string | null;
  blank_model_probability: number | null;
  max_species_confidence: number | null;
  blank_threshold: number;
  model_annotations: ModelPrediction[];
};
type Catalog = {
  annotator: string | null;
  auto_transcode: boolean;
  species: Species[];
  species_labels: Record<string, string>;
  species_labels_fr?: Record<string, string>;
  behaviors: { key: string; name: string; name_en?: string; name_fr?: string | null }[];
  tags: VideoTag[];
  filters: {
    camera_values: string[];
    species_values: string[];
    behavior_values: string[];
    possible_species_values: string[];
    model_behavior_values: string[];
    annotator_values: Choice[];
    tag_values: string[];
  };
  deployments: { id: string; name: string }[];
};
export type SpeciesReviewOpenOptions = {
  video?: string;
  annotator?: string;
  species?: string;
  deployment?: string;
  preset?: "unannotated" | "review-later";
};

const genericSpecies = new Set(["animal", "person", "vehicle"]);
const speciesFrench: Record<string, string> = {
  "All": "Tout", "All groups": "Tous les groupes", "Unresolved": "Non attribué",
  "Needs Review": "À vérifier", "No Review Needed": "Aucune vérification nécessaire",
  "Annotated": "Annoté", "Not Annotated": "Non annoté", "Species (AI)": "Espèces (IA)",
  "Species (manual)": "Espèces (manuel)", "Filter by tag": "Filtrer par étiquette", "Annotated by": "Annoté par",
  "Clear group": "Effacer le groupe", "View on iNaturalist": "Voir sur iNaturalist",
  "Decrease count": "Diminuer le nombre", "Increase count": "Augmenter le nombre",
  "Remove blank annotation": "Supprimer l’annotation vide", "Manually marked blank": "Marqué vide manuellement",
  "AI prediction": "Prédiction IA", "Search {label}": "Rechercher : {label}",
  "Add tag to video...": "Ajouter une étiquette à la vidéo…", "Remove tag {name}": "Retirer l’étiquette {name}",
  "About AI Predictions": "À propos des prédictions IA",
  "These predictions were made automatically by an AI model before you started reviewing. Each row shows the species or blank/non-blank prediction from one or more models.\n\nThe percentage is the model's confidence:\n• Green = the model is fairly confident\n• Red = the model is less certain\n\nAlways verify these predictions. Use the annotation panel on the right to confirm or correct them.": "Ces prédictions ont été générées automatiquement par un modèle IA avant que vous ne commenciez la révision. Chaque ligne montre la prédiction d'espèce ou vide/non-vide d'un ou plusieurs modèles.\n\nLe pourcentage indique le niveau de confiance du modèle :\n• Vert = le modèle est assez confiant\n• Rouge = le modèle est moins certain\n\nVérifiez toujours ces prédictions. Utilisez le panneau d'annotation à droite pour les confirmer ou les corriger.",
  "By: {name}": "Par : {name}", "Species Review · Video Annotation": "Revue des espèces · Annotation vidéo",
  "Distance Review · Video Annotation": "Revue des distances · Annotation vidéo",
};
registerTranslations(speciesFrench);

const toggleChoices = {
  selected_model_blank: [["All", "All"], ["Blank", "Blank"], ["Non-Blank", "Non-Blank"]],
  selected_needs_review: [["All", "All"], ["Needs Review", "Needs Review"], ["No Review", "No Review Needed"]],
  selected_manual_blank: [["All", "All"], ["Blank", "Blank"], ["Non-Blank", "Non-Blank"]],
  selected_annotation_status: [["All", "All"], ["Annotated", "Annotated"], ["Not Annotated", "Not Annotated"]],
};

function byId<T extends HTMLElement = HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

function el<K extends keyof HTMLElementTagNameMap>(tag: K, className = "", text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function copyAnnotation(row: Annotation): Annotation {
  return {
    id: row.id,
    observation_uuid: row.observation_uuid,
    species: row.species,
    count: row.count,
    start_sec: row.start_sec,
    end_sec: row.end_sec,
    labeled_by: row.labeled_by,
    labeled_at: row.labeled_at,
    source: row.source,
    probability: row.probability,
  };
}

function button(label: string, action: () => void, className = "flat") {
  const node = el("button", className, label);
  node.type = "button";
  node.onclick = action;
  return node;
}

function field(label: string, input: HTMLElement) {
  const node = el("label", "species-field");
  node.append(el("span", "", t(label)), input);
  if (input instanceof HTMLSelectElement) node.append(icon("chevron-down"));
  return node;
}

function addGroupClear(select: HTMLSelectElement, label: HTMLElement) {
  const wrap = el("div", "species-group-field");
  label.before(wrap);
  const clear = button("", () => {
    if (!select.value) return;
    select.value = "";
    select.dispatchEvent(new Event("change"));
  }, "species-group-clear");
  clear.append(icon("x"));
  clear.setAttribute("aria-label", t("Clear group"));
  wrap.append(label, clear);
  return wrap;
}

function options(select: HTMLSelectElement, choices: Choice[], initial: string) {
  select.replaceChildren(...choices.map(({ key, label }) => new Option(label, key)));
  select.value = choices.some(choice => choice.key === initial) ? initial : choices[0]?.key ?? "";
}

function picker(
  label: string,
  choices: Choice[],
  selected: string[],
  change: (key: string) => void,
  single = false,
) {
  const root = el("div", "species-picker");
  root.classList.toggle("species-single-picker", single);
  const trigger = button("", () => {
    if (menu.matches(":popover-open")) {
      menu.hidePopover();
      return;
    }
    const rect = trigger.getBoundingClientRect();
    const availableBelow = innerHeight - rect.bottom;
    const dropDown = availableBelow >= Math.min(230, rect.top);
    const width = Math.min(innerWidth - 8, Math.max(160, rect.width));
    menu.style.left = `${Math.max(4, Math.min(rect.left, innerWidth - width - 4))}px`;
    menu.style.width = `${width}px`;
    menu.style.top = dropDown ? `${rect.bottom + 3}px` : "auto";
    menu.style.bottom = dropDown ? "auto" : `${innerHeight - rect.top + 3}px`;
    menu.style.maxHeight = `${Math.min(300, (dropDown ? availableBelow : rect.top) - 6)}px`;
    menu.showPopover();
    search.focus();
  }, "species-picker-trigger");
  trigger.setAttribute("aria-label", t(label));
  trigger.setAttribute("aria-expanded", "false");
  const menu = el("div", "card species-picker-menu");
  menu.popover = "auto";
  menu.addEventListener("toggle", () => trigger.setAttribute("aria-expanded", String(menu.matches(":popover-open"))));
  const search = el("input");
  search.type = "search";
  search.placeholder = t("Search");
  search.setAttribute("aria-label", t("Search {label}", { label: t(label).toLowerCase() }));
  const list = el("div");
  function paint() {
    trigger.replaceChildren(el("span", "species-picker-label", t(label)), ...selected.map(key => {
      const choice = choices.find(row => row.key === key);
      return el("span", single ? "species-selected-option" : "species-chip", choice?.label ?? key);
    }), icon("chevron-down"));
    const normalize = (value: string) => value.toLowerCase().normalize("NFD").replace(/\p{Diacritic}/gu, "");
    const terms = normalize(search.value).trim().split(/\s+/);
    const matches = choices.filter(choice => terms.every(term => normalize(choice.label).includes(term)));
    list.replaceChildren(...matches.map(choice => {
      if (single) {
        return button(choice.label, () => {
          selected.splice(0, selected.length, choice.key);
          menu.hidePopover();
          paint();
          trigger.focus();
          change(choice.key);
        });
      }
      const row = el("label");
      const check = el("input");
      check.type = "checkbox";
      check.checked = selected.includes(choice.key);
      check.onchange = () => {
        if (check.checked) selected.push(choice.key);
        else selected.splice(selected.indexOf(choice.key), 1);
        paint();
        list.querySelectorAll("input")[matches.indexOf(choice)]?.focus();
        change(choice.key);
      };
      row.append(check, choice.label);
      return row;
    }));
  }
  search.oninput = paint;
  search.onkeydown = event => {
    if (event.key === "ArrowDown" || (event.key === "Enter" && single)) {
      event.preventDefault();
      const option = list.querySelector<HTMLElement>("input, button");
      if (event.key === "Enter") option?.click();
      else option?.focus();
    }
  };
  menu.append(search, list);
  root.append(trigger, menu);
  paint();
  return root;
}

function timestamp(value: string) {
  return value.slice(0, 16).replace("T", " ");
}

function probabilityColor(probability: number) {
  const clamped = Math.max(0, Math.min(1, probability));
  const from = clamped < 0.5 ? [193, 0, 21] : [242, 192, 55];
  const to = clamped < 0.5 ? [242, 192, 55] : [33, 186, 69];
  const progress = clamped < 0.5 ? clamped / 0.5 : (clamped - 0.5) / 0.5;
  return `#${from.map((value, index) => Math.floor(value + (to[index] - value) * progress)
    .toString(16).padStart(2, "0")).join("")}`;
}

export function setupSpeciesReview(onAddressChange: (video?: string, deployment?: string) => void) {
  const page = byId("species-review-page");
  const { player, play, handleKey } = setupSpeciesPlayer(byId("species-player"));
  const { video } = player;
  const select = (name: string) => byId<HTMLSelectElement>(`species-${name}`);
  const check = (name: string) => byId<HTMLInputElement>(`species-${name}`);
  const control = (name: string) => byId<HTMLButtonElement>(`species-${name}`);
  const form = byId<HTMLFormElement>("species-filter-form");
  const bookmark = control("review-later");
  const sortDirection = control("sort-direction");
  const indexInput = check("queue-position");
  const queueSlider = check("queue-slider");
  const sidebar = byId("species-manual-review");
  const infoDialog = byId<HTMLDialogElement>("species-info");
  const toggles = { ...Object.fromEntries(Object.keys(toggleChoices).map(key => [key, "All"])) };
  const filterValues: Record<string, string[]> = {};
  let projectId = "";
  let catalog: Catalog | undefined;
  let queue: { id: string }[] = [];
  let currentIndex = -1;
  let detail: VideoDetail | undefined;
  let annotations: Annotation[] = [];
  let blank = false;
  let selectedCard = -1;
  let sort = "desc";
  let revision = 0;
  let saving = false;
  let dismissLoading: (() => void) | undefined;
  let dismissConversion: (() => void) | undefined;
  let conversionUrl: string | undefined;
  let mediaVersion = 0;
  const attemptedConversions = new Set<string>();
  let focusLayout: { filters: boolean; navigation: boolean } | undefined;

  function startLoading() {
    dismissLoading?.();
    const dismiss = showToast("Loading videos…", { duration: 0 });
    dismissLoading = dismiss;
    return dismiss;
  }

  function showEmpty(message: string) {
    const empty = byId("species-empty");
    empty.dataset.i18n = message;
    empty.textContent = t(message);
    empty.hidden = false;
  }

  function post<T>(url: string, payload: object, method = "POST") {
    return request<T>(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  }

  function videoUrl(value: VideoDetail, action = "") {
    return `/api/species-review/videos/${encodeURIComponent(value.video_id)}${action}?project_id=${encodeURIComponent(projectId)}`;
  }

  function updateAddress(videoId?: string) {
    const deployment = select("deployment").value;
    onAddressChange(videoId, deployment && deployment !== "All" ? deployment : undefined);
  }

  function speciesOptions(values: string[]) {
    return values.map(key => {
      const species = catalog?.species.find(row => row.scientific_name === key);
      const name = species
        ? localizedName(species.display_name, species.display_name_fr, key)
        : localizedName(catalog?.species_labels[key], catalog?.species_labels_fr?.[key], key);
      return { key, label: species && name !== key ? `${name} (${key})` : name };
    }).sort((a, b) => a.label.localeCompare(b.label));
  }

  function tagOptions(tags: VideoTag[]) {
    return tags.map(tag => ({ key: tag.key, label: localizedName(tag.name_en, tag.name_fr, tag.key) }))
      .sort((a, b) => a.label.localeCompare(b.label));
  }

const tagColorValues: Record<string, string> = {
  red: "#e53935", pink: "#d81b60", purple: "#8e24aa", "deep-purple": "#5e35b1",
  indigo: "#3949ab", blue: "#1e88e5", cyan: "#00acc1", teal: "#00897b",
  green: "#43a047", lime: "#c0ca33", yellow: "#fdd835", amber: "#ffb300",
  orange: "#fb8c00", "deep-orange": "#f4511e", brown: "#6d4c41", grey: "#757575",
  "light-blue": "#039be5",
};

function videoTagColor(tag: VideoTag) {
  const color = tag.color?.trim();
  if (!color) return "#607d8b";
  return tagColorValues[color] ?? (CSS.supports("color", color) ? color : "#607d8b");
}

function videoTagTextColor(background: string) {
  const match = background.match(/^#([\da-f]{3}|[\da-f]{6})$/i);
  if (!match) return "#fff";
  const hex = match[1].length === 3 ? [...match[1]].map(char => char + char).join("") : match[1];
  const [red, green, blue] = hex.match(/../g)!.map(value => parseInt(value, 16) / 255);
  const luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue;
  return luminance > 0.58 ? "#222" : "#fff";
}

function tagName(tag: VideoTag) {
  return localizedName(tag.name_en, tag.name_fr, tag.key);
}

function videoTagPicker(
  tags: VideoTag[],
  selectedKeys: string[],
  onToggle: (key: string) => void | Promise<void>,
) {
  const orderedTags = [...tags].sort((a, b) => tagName(a).localeCompare(tagName(b)));
  const selected = new Set(selectedKeys);
  const root = el("div", "species-video-tag-picker");
  const field = el("div", "species-video-tag-field");
  const input = el("input", "species-video-tag-search");
  const chips = el("div", "species-video-tag-chips");
  input.type = "text";
  input.placeholder = t("Add tag to video...");
  input.setAttribute("aria-label", t("Add tag to video..."));
  input.setAttribute("data-shortcut", "focus-tags");
  const menu = el("div", "card species-picker-menu species-video-tag-menu");
  const options = el("div", "species-video-tag-options");
  menu.popover = "auto";
  input.setAttribute("aria-expanded", "false");
  menu.addEventListener("toggle", () => {
    const isOpen = menu.matches(":popover-open");
    input.setAttribute("aria-expanded", String(isOpen));
    if (!isOpen && input.value) {
      input.value = "";
      render();
    }
  });

  function fuzzyMatch(query: string, label: string) {
    let position = 0;
    for (const character of query.toLocaleLowerCase()) {
      position = label.toLocaleLowerCase().indexOf(character, position);
      if (position < 0) return false;
      position += 1;
    }
    return true;
  }

  function openMenu() {
    if (menu.matches(":popover-open")) return;
    const rect = input.getBoundingClientRect();
    const availableBelow = innerHeight - rect.bottom;
    const dropDown = availableBelow >= Math.min(230, rect.top);
    const width = Math.min(innerWidth - 8, Math.max(160, rect.width));
    menu.style.left = `${Math.max(4, Math.min(rect.left, innerWidth - width - 4))}px`;
    menu.style.width = `${width}px`;
    menu.style.top = dropDown ? `${rect.bottom + 3}px` : "auto";
    menu.style.bottom = dropDown ? "auto" : `${innerHeight - rect.top + 3}px`;
    menu.style.maxHeight = `${Math.max(80, Math.min(300, (dropDown ? availableBelow : rect.top) - 6))}px`;
    menu.showPopover();
  }

  function render() {
    chips.replaceChildren();
    for (const tag of orderedTags) {
      if (!selected.has(tag.key)) continue;
      const chip = button("", () => void toggle(tag.key), "species-video-tag-chip");
      chip.title = t("Remove tag {name}", { name: tagName(tag) });
      chip.setAttribute("aria-label", chip.title);
      const color = videoTagColor(tag);
      chip.style.setProperty("--video-tag-color", color);
      chip.style.setProperty("--video-tag-text", videoTagTextColor(color));
      if (tag.icon) chip.append(icon(tag.icon));
      chip.append(document.createTextNode(tagName(tag)));
      chips.append(chip);
    }
    field.hidden = selected.size === 0;

    const query = input.value.trim();
    const matches = orderedTags.filter(tag => !selected.has(tag.key) && fuzzyMatch(query, tagName(tag)));
    options.replaceChildren(...matches.map(tag => {
      const option = button("", () => void toggle(tag.key), "species-video-tag-option");
      option.style.setProperty("--video-tag-color", videoTagColor(tag));
      if (tag.icon) option.append(icon(tag.icon));
      option.append(document.createTextNode(tagName(tag)));
      return option;
    }));
    menu.replaceChildren(options);
  }

  async function toggle(key: string) {
    if (selected.has(key)) selected.delete(key);
    else selected.add(key);
    input.value = "";
    render();
    input.focus();
    openMenu();
    await onToggle(key);
  }

  input.onfocus = openMenu;
  input.onclick = openMenu;
  input.oninput = render;
  input.onkeydown = event => {
    if (event.key === "Enter") {
      event.preventDefault();
      event.stopPropagation();
      const query = input.value.trim();
      const matches = orderedTags.filter(tag => !selected.has(tag.key) && fuzzyMatch(query, tagName(tag)));
      if (matches.length === 1) void toggle(matches[0].key);
    } else if (event.key === "Backspace" && !input.value) {
      const active = orderedTags.filter(tag => selected.has(tag.key));
      const last = active.at(-1);
      if (last) {
        event.preventDefault();
        event.stopPropagation();
        void toggle(last.key);
      }
    }
  };
  field.append(chips);
  root.append(field, input, menu);
  render();
  return root;
}

  document.addEventListener("review-language-change", () => {
    renderToggles();
    renderCatalog();
    if (detail) {
      renderQueue();
      renderAI();
      renderAnnotations();
      renderVideoTags(detail);
    }
    translateDom(infoDialog);
  });

  function renderToggles() {
    for (const node of form.querySelectorAll<HTMLElement>("[data-filter]")) {
      const key = node.dataset.filter as keyof typeof toggleChoices;
      const label = t(node.dataset.label!);
      node.replaceChildren(el("span", "", label));
      node.setAttribute("role", "group");
      node.setAttribute("aria-label", label);
      for (const [value, label] of toggleChoices[key]) {
        const toggle = button(t(label), () => {
          toggles[key] = value;
          for (const child of node.querySelectorAll("button")) child.setAttribute("aria-pressed", String(child === toggle));
          if (key === "selected_annotation_status") updateAnnotatorFilter();
          void applyFilters();
        });
        toggle.setAttribute("aria-pressed", String(toggles[key] === value));
        node.append(toggle);
      }
    }
  }

  function setFilterPicker(id: string, key: string, label: string, choices: Choice[]) {
    const values = (filterValues[key] ?? []).filter(value => choices.some(choice => choice.key === value));
    filterValues[key] = values;
    byId(id).replaceChildren(picker(label, choices, values, () => void applyFilters()));
  }

  function updateAnnotatorFilter() {
    const disabled = toggles.selected_annotation_status === "Not Annotated";
    const multiple = check("multiple-annotators");
    if (disabled) {
      multiple.checked = false;
      filterValues.selected_annotator = [];
    }
    multiple.disabled = disabled;
    setFilterPicker("species-annotators", "selected_annotator", "Annotated by",
      (catalog?.filters.annotator_values ?? []).map(option => ({ key: option.key, label: option.label })));
    byId("species-annotators").querySelector("button")!.disabled = disabled;
  }

  function renderCatalog() {
    if (!catalog) return;
    const groups = new Map(catalog.species.filter(row => row.group).map(row => [row.group, row.group_fr]));
    const behaviors = catalog.behaviors;
    const groupOptions = [{ key: "", label: t("All groups") }, ...[...groups]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([english, french]) => ({ key: english, label: localizedName(english, french, english) }))];
    options(select("camera"), [{ key: "All", label: t("All") }, ...catalog.filters.camera_values.map(key => ({ key, label: key }))], select("camera").value);
    options(select("deployment"), [
      { key: "All", label: t("All") }, { key: "unresolved", label: t("Unresolved") },
      ...catalog.deployments.map(row => ({ key: row.id, label: row.name })),
    ], select("deployment").value);
    for (const id of ["ai-group", "manual-group"]) options(select(id), groupOptions, select(id).value);
    setFilterPicker("species-ai-species", "selected_possible_species", "Species (AI)", speciesOptions(catalog.filters.possible_species_values));
    setFilterPicker("species-manual-species", "selected_species", "Species (manual)", speciesOptions(catalog.filters.species_values));
    setFilterPicker("species-manual-behavior", "selected_behavior", "Behavior (manual)",
      catalog.filters.behavior_values.map(key => {
        const behavior = behaviors.find(row => row.key === key);
        return { key, label: localizedName(behavior?.name_en ?? behavior?.name, behavior?.name_fr, key) };
      }));
    setFilterPicker("species-filter-tags", "selected_tags", "Filter by tag",
      tagOptions(catalog.tags.filter(tag => catalog?.filters.tag_values.includes(tag.key))));
    updateAnnotatorFilter();
    check("assigned").disabled = !catalog.annotator;
    check("auto-convert").checked = localStorage.getItem("species-auto-convert") === null
      ? catalog.auto_transcode
      : localStorage.getItem("species-auto-convert") === "true";
  }

  function queueFilters() {
    return {
      ...toggles,
      ...filterValues,
      search_query: check("search").value,
      selected_camera: select("camera").value,
      selected_deployment: select("deployment").value,
      selected_possible_species_group: select("ai-group").value,
      selected_species_group: select("manual-group").value,
      selected_is_review_later: check("review-later-filter").checked,
      selected_multiple_annotators: check("multiple-annotators").checked,
      assigned_to_me: check("assigned").checked,
      web_safe_only: check("web-safe").checked,
      selected_sort: select("sort").value,
      selected_sort_direction: sort,
    };
  }

  function renderQueue() {
    const length = queue.length;
    byId("species-queue").hidden = !length;
    indexInput.max = String(length);
    indexInput.value = currentIndex < 0 ? "" : String(currentIndex + 1);
    indexInput.disabled = !length || saving;
    queueSlider.max = String(Math.max(length - 1, 1));
    queueSlider.value = String(Math.max(currentIndex, 0));
    queueSlider.disabled = length < 2 || saving;
    byId("species-queue-total").textContent = `/ ${length.toLocaleString()}`;
    control("previous").disabled = currentIndex <= 0 || saving;
    control("next").disabled = currentIndex < 0 || currentIndex >= length - 1 || saving;
  }

  function addAnnotation(species: string | null = null, count = 1, source?: string) {
    if (!detail || saving) return;
    blank = false;
    annotations.unshift({ species, count, start_sec: 0, end_sec: detail.duration_sec, source });
    selectedCard = -1;
    renderAnnotations();
    const card = byId("species-annotations").firstElementChild;
    card?.scrollIntoView({ block: "nearest" });
    if (species === null) card?.querySelector<HTMLButtonElement>('[aria-label="Species"]')?.click();
  }

  function attribution(person: string | null | undefined, date: string | null | undefined, fallback = "") {
    const node = el("span", "species-attribution");
    if (!person) {
      node.textContent = fallback ? t(fallback) : "";
      return node;
    }
    let text = t("By: {name}", { name: person });
    if (date) {
      const iso = date.replace(" ", "T");
      const local = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : iso + "Z");
      const formatted = Number.isNaN(local.valueOf()) ? timestamp(date)
        : new Intl.DateTimeFormat("sv-SE", {dateStyle: "short", timeStyle: "short"}).format(local);
      text += ` · ${formatted}`;
    }
    node.append(icon("user-round"), text);
    return node;
  }

  function deleteButton(label: string, action: () => void) {
    const remove = button("", action, "danger flat species-delete");
    remove.append(icon("trash-2"));
    remove.setAttribute("aria-label", t(label));
    remove.title = t(label);
    return remove;
  }

  function renderAnnotations() {
    const container = byId("species-annotations");
    container.replaceChildren();
    control("add-annotation").hidden = blank;
    if (blank && detail) {
      const card = el("article", "card species-annotation-card");
      card.setAttribute("data-blank", "");
      const footer = el("div", "species-annotation-footer");
      const probabilities = detail.blank_model_probability === null ? ""
        : ` · Blank ${Math.round(detail.blank_model_probability * 100)}% · Species ${Math.round((detail.max_species_confidence ?? 0) * 100)}%`;
      footer.append(detail.is_blank
        ? attribution(detail.blank_labeled_by, detail.blank_labeled_at, "Manually marked blank")
        : el("span", "", `${t("AI prediction")}${probabilities}`),
      deleteButton("Remove blank annotation", () => {
        if (detail?.manual_selections.length) {
          annotations = detail.manual_selections.map(copyAnnotation);
          blank = false;
          renderAnnotations();
        } else addAnnotation();
      }));
      card.append(el("span", "species-blank-badge", t("Blank")), footer);
      container.append(card);
      return;
    }

    const species = (catalog?.species ?? []).filter(row => !genericSpecies.has(row.scientific_name));
    const groups = new Map(species.filter(row => row.group).map(row => [row.group, row.group_fr]));
    const groupOptions = [{ key: "", label: t("All groups") }, ...[...groups]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([english, french]) => ({ key: english, label: localizedName(english, french, english) }))];
    for (const [index, annotation] of annotations.entries()) {
      const card = el("article", "card species-annotation-card");
      card.toggleAttribute("data-selected", selectedCard === index);
      const fields = el("div", "species-annotation-fields");
      const group = el("select");
      group.setAttribute("aria-label", t("Group"));
      options(group, groupOptions,
        species.find(row => row.scientific_name === annotation.species)?.group ?? "");
      const speciesField = el("div");
      const inat = el("a", "species-inat");
      inat.target = "_blank";
      inat.rel = "noopener noreferrer";
      inat.setAttribute("aria-label", t("View on iNaturalist"));
      inat.title = t("View on iNaturalist");
      const logo = el("img");
      logo.src = "/api/species-review/inat-logo.svg";
      logo.alt = "";
      inat.append(logo);
      function updateSpeciesOptions() {
        const choices = species.filter(row => !group.value || group.value === row.group).map(row => row.scientific_name);
        const selected = annotation.species && choices.includes(annotation.species) ? [annotation.species] : [];
        speciesField.replaceChildren(picker("Species", speciesOptions(choices), selected, key => {
          annotation.species = key;
          group.value = species.find(row => row.scientific_name === key)?.group ?? "";
          updateInat();
        }, true));
      }
      function updateInat() {
        const href = species.find(row => row.scientific_name === annotation.species)?.inat_url;
        inat.hidden = !href;
        if (href && /^https?:\/\//i.test(href)) inat.href = href;
        else inat.removeAttribute("href");
      }
      updateSpeciesOptions();
      updateInat();
      group.onchange = () => {
        if (group.value && species.find(row => row.scientific_name === annotation.species)?.group !== group.value) {
          annotation.species = null;
        }
        updateSpeciesOptions();
        updateInat();
      };
      fields.append(addGroupClear(group, field("Group", group)), speciesField, inat);

      const countControls = el("div", "species-annotation-counts");
      const count = el("select");
      count.setAttribute("aria-label", t("Count"));
      options(count, Array.from({ length: 11 }, (_, i) => ({ key: String(i + 1), label: i === 10 ? ">10" : String(i + 1) })),
        String(Math.min(annotation.count || 1, 11)));
      count.onchange = () => { annotation.count = Number(count.value); };
      function countButton(delta: number) {
        const node = button(delta < 0 ? "−" : "+", () => {
          annotation.count = Math.max(1, Math.min(11, Number(count.value) + delta));
          count.value = String(annotation.count);
        });
        node.setAttribute("aria-label", t(delta < 0 ? "Decrease count" : "Increase count"));
        return node;
      }
      countControls.append(field("Count", count), countButton(-1), countButton(1));

      const footer = el("div", "species-annotation-footer");
      const prediction = annotation.source === "model"
        ? `${t("AI suggestion")}${annotation.probability == null ? "" : ` · ${Math.round(annotation.probability * 100)}%`}` : "";
      footer.append(attribution(annotation.labeled_by, annotation.labeled_at, prediction),
        deleteButton("Delete annotation", () => {
          annotations.splice(index, 1);
          selectedCard = selectedCard === -1 ? -1 : Math.min(selectedCard, annotations.length - 1);
          renderAnnotations();
        }));
      card.append(fields, countControls, footer);
      container.append(card);
    }
  }

  function renderAI() {
    const container = byId("species-ai");
    const groups = new Map<string, Map<string, ModelPrediction[]>>();
    for (const row of detail?.model_annotations ?? []) {
      const type = row.annotation_type;
      const label = type === "blank_non_blank"
        ? t((row.probability ?? 0) < detail!.blank_threshold ? "Non-Blank" : "Blank")
        : localizedName(catalog?.species_labels[row.value_text ?? ""],
          catalog?.species_labels_fr?.[row.value_text ?? ""], row.value_text ?? "");
      const group = groups.get(type) ?? new Map<string, ModelPrediction[]>();
      const entries = group.get(label) ?? [];
      entries.push(row);
      group.set(label, entries);
      groups.set(type, group);
    }
    const labels: Record<string, string> = { species: t("Species annotations"), object_detection: t("Object detection annotations"), blank_non_blank: t("Blank annotations") };
    const types = [...groups.keys()].sort((a, b) => {
      const order = Object.keys(labels);
      return (order.includes(a) ? order.indexOf(a) : order.length) - (order.includes(b) ? order.indexOf(b) : order.length);
    });
    container.replaceChildren();
    container.hidden = !types.length;
    let shortcut = 0;
    let firstType = true;
    for (const type of types) {
      const heading = el("div", "species-ai-heading");
      heading.append(el("h3", "", labels[type] ?? type.replaceAll("_", " ")));
      if (firstType) {
        const info = button("", () => {
          infoDialog.querySelector("h2")!.textContent = t("About AI Predictions");
          infoDialog.querySelector("p")!.textContent = t("These predictions were made automatically by an AI model before you started reviewing. Each row shows the species or blank/non-blank prediction from one or more models.\n\nThe percentage is the model's confidence:\n• Green = the model is fairly confident\n• Red = the model is less certain\n\nAlways verify these predictions. Use the annotation panel on the right to confirm or correct them.");
          infoDialog.showModal();
        }, "flat species-info");
        info.setAttribute("aria-label", t("About AI Predictions"));
        info.append(icon("info"));
        heading.append(info);
        firstType = false;
      }
      container.append(heading);
      const average = (rows: ModelPrediction[]) => {
        const probabilities = rows.flatMap(row => row.probability === null ? [] : [row.probability]);
        return probabilities.reduce((total, value) => total + value, 0) / (probabilities.length || 1);
      };
      const entries = [...groups.get(type)!.entries()].sort((a, b) =>
        average(b[1]) - average(a[1]) || b[1].length - a[1].length);
      for (const [label, rows] of entries) {
        rows.sort((a, b) => (b.probability ?? -1) - (a.probability ?? -1));
        const first = rows[0];
        const key = first.value_text;
        const count = first.value_num ?? 1;
        const addable = key && (type === "species" || type === "object_detection")
          && !genericSpecies.has(key) && catalog?.species.some(row => row.scientific_name === key);
        const row = addable
          ? button("", () => addAnnotation(key, Math.max(1, Math.min(Math.round(count), 11)), "model"), "species-ai-row")
          : el("div", "species-ai-row");
        const title = el("span");
        if (addable && ++shortcut <= 9) {
          row.dataset.shortcut = String(shortcut);
          title.append(el("kbd", "", String(shortcut)));
        }
        title.append(el("strong", "", count > 1 ? `${label} (x${Number(count.toFixed(1))})` : label));
        const models = el("span");
        for (const prediction of rows) {
          const badge = el("span", "species-ai-model");
          badge.append(el("span", "", prediction.model_name));
          if (prediction.probability !== null) {
            const confidence = el("strong", "", `${Math.round(prediction.probability * 100)}%`);
            if (type !== "blank_non_blank") confidence.style.color = probabilityColor(prediction.probability);
            badge.append(confidence);
          }
          models.append(badge);
        }
        if (addable) {
          const add = icon("circle-plus");
          add.classList.add("species-ai-add");
          models.append(add);
        }
        row.append(title, models);
        container.append(row);
      }
    }
  }

  function renderVideoTags(value: VideoDetail) {
    const container = byId("species-video-tags");
    let pending = false;
    const videoTags = (catalog?.tags ?? []).filter(tag => tag.video_eligible || value.video_tags.includes(tag.key));
    container.replaceChildren(videoTagPicker(videoTags, [...value.video_tags], async key => {
      if (pending) return;
      pending = true;
      const menu = container.querySelector<HTMLElement>(".species-picker-menu")!;
      const trigger = container.querySelector<HTMLInputElement>(".species-video-tag-search")!;
      menu.inert = true;
      container.querySelectorAll<HTMLButtonElement>("button").forEach(control => { control.disabled = true; });
      trigger.disabled = true;
      try {
        const result = await post<{ tags: string[] }>(videoUrl(value, "/tags"), { key });
        value.video_tags = result.tags;
      } catch (error) {
        if (detail === value && !page.hidden) showErrorToast(error);
      } finally {
        if (detail === value) {
          const reopen = menu.matches(":popover-open");
          renderVideoTags(value);
          if (reopen) container.querySelector<HTMLInputElement>(".species-video-tag-search")?.focus();
        }
      }
    }));
  }

  async function convertVideo(value: VideoDetail) {
    const url = videoUrl(value, "/convert");
    if (conversionUrl === url) return;
    conversionUrl = url;
    dismissConversion?.();
    const dismiss = showToast("Converting video…", { duration: 0 });
    dismissConversion = dismiss;
    try {
      await post(url, {});
      if (detail !== value || page.hidden) return;
      player.setSource(`${videoUrl(value, "/media")}&version=${++mediaVersion}`);
      if (check("autoplay").checked) play(true);
      showToast("Video converted.", { type: "success" });
    } catch (error) {
      if (detail === value && !page.hidden) showErrorToast(error);
    } finally {
      dismiss();
      if (conversionUrl === url) conversionUrl = undefined;
    }
  }

  function offerConversion(value: VideoDetail) {
    const message = byId("species-player").querySelector<HTMLElement>(".media-message")!;
    message.replaceChildren(t("This video needs conversion for browser playback. "),
      button(t("Convert for playback"), () => void convertVideo(value)));
    message.hidden = false;
    const url = videoUrl(value, "/convert");
    if (check("auto-convert").checked && !attemptedConversions.has(url)) {
      attemptedConversions.add(url);
      void convertVideo(value);
    }
  }

  video.addEventListener("error", () => {
    if (!detail || !video.hasAttribute("src")) return;
    offerConversion(detail);
  });

  async function loadVideo(index: number, version = ++revision) {
    if (index < 0 || index >= queue.length) return;
    try {
      const url = `/api/species-review/videos/${encodeURIComponent(queue[index].id)}?project_id=${encodeURIComponent(projectId)}`;
      const value = await request<VideoDetail>(url);
      if (revision !== version || page.hidden) return;
      dismissConversion?.();
      detail = value;
      currentIndex = index;
      annotations = (value.manual_selections ?? []).map(copyAnnotation);
      blank = value.is_blank === true || (value.is_blank === null && !annotations.length && value.predicted_blank);
      if (value.is_blank === null && !blank && !annotations.length) {
        annotations = (value.model_suggestions ?? []).filter(row => !genericSpecies.has(row.species)).map(row => ({
          species: row.species, count: row.count, start_sec: 0, end_sec: value.duration_sec,
          source: "model", probability: row.probability,
        }));
      }
      selectedCard = -1;
      bookmark.disabled = false;
      bookmark.setAttribute("aria-pressed", String(Boolean(value.review_later)));
      byId("species-video-title").textContent = value.video_name;
      byId("species-queue-camera").textContent = value.camera_id ?? "";
      const assigned = byId("species-queue-assigned");
      assigned.hidden = !value.assigned_to;
      assigned.textContent = value.assigned_to ? t("Assigned to: {name}", { name: value.assigned_to }) : "";
      byId("species-recorded").textContent = t("Recorded: {date}", { date: value.created_at ? timestamp(value.created_at) : "—" });
      const location = byId("species-location");
      const hasLocation = value.latitude !== null && value.longitude !== null;
      location.toggleAttribute("data-missing", !hasLocation);
      location.textContent = hasLocation
        ? t("Location: {location}", { location: `${value.latitude!.toFixed(5)}, ${value.longitude!.toFixed(5)}` })
        : t("Location: —");
      byId("species-empty").hidden = true;
      byId("species-video-section").hidden = sidebar.hidden = false;
      renderQueue();
      renderAI();
      renderVideoTags(value);
      renderAnnotations();
      updateAddress(value.video_id);
      if (value.needs_conversion) {
        player.setSource(null);
        offerConversion(value);
      } else {
        player.setSource(videoUrl(value, "/media"));
        if (check("autoplay").checked) play(true);
      }
    } catch (error) {
      if (revision === version) showErrorToast(error);
    }
  }

  async function applyFilters(preferredId?: string, version?: number) {
    if (!projectId || !catalog || saving) return;
    version ??= ++revision;
    const dismiss = startLoading();
    try {
      const response = await post<{ items: { id: string }[] }>("/api/species-review/queue", { project_id: projectId, filters: queueFilters() });
      if (revision !== version || page.hidden) return;
      queue = response.items;
      const position = preferredId ? queue.findIndex(row => row.id === preferredId) : -1;
      if (queue.length) {
        await loadVideo(Math.max(0, position), version);
        if (preferredId && position < 0 && revision === version) {
          showToast("The requested video is outside the current queue.", { type: "warning" });
        }
      }
      else {
        dismissConversion?.();
        detail = undefined;
        currentIndex = -1;
        for (const id of ["species-queue-camera", "species-video-title", "species-queue-assigned"]) byId(id).textContent = "";
        renderQueue();
        player.setSource(null);
        showEmpty("No videos match these filters.");
        byId("species-ai").hidden = byId("species-video-section").hidden = sidebar.hidden = true;
        updateAddress();
      }
    } catch (error) {
      if (revision === version) showErrorToast(error);
    } finally {
      dismiss();
    }
  }

  async function loadProject(id: string, preferredId?: string, deployment?: string) {
    const version = ++revision;
    projectId = id;
    catalog = undefined;
    dismissLoading?.();
    dismissConversion?.();
    detail = undefined;
    currentIndex = -1;
    queue = [];
    player.setSource(null);
    renderQueue();
    sidebar.hidden = byId("species-ai").hidden = byId("species-video-section").hidden = true;
    byId("species-empty").hidden = true;
    if (!id) {
      showEmpty("No projects are available.");
      return;
    }
    const dismiss = startLoading();
    try {
      const loaded = await request<Catalog>(`/api/species-review/catalog?project_id=${encodeURIComponent(id)}`);
      if (revision !== version || page.hidden) return;
      catalog = loaded;
      renderCatalog();
      if (deployment) {
        const filter = select("deployment");
        if (![...filter.options].some(option => option.value === deployment)) {
          updateAddress();
          showToast("This deployment is unavailable for the selected project.", { type: "warning" });
          return;
        }
        filter.value = deployment;
      }
      await applyFilters(preferredId, version);
    } catch (error) {
      if (revision === version) showErrorToast(error);
    } finally {
      dismiss();
    }
  }

  async function save() {
    if (!detail || saving) return;
    if (annotations.some(row => !row.species)) {
      showToast("Choose a species for each annotation before submitting.", { type: "warning" });
      return;
    }
    const value = detail;
    const activeProject = projectId;
    const version = ++revision;
    saving = true;
    sidebar.inert = byId("species-filters").inert = true;
    renderQueue();
    try {
      const selections = annotations.map(({ id, observation_uuid, species, count, start_sec, end_sec, labeled_by, labeled_at }) => ({
        id, observation_uuid, species, count, start_sec, end_sec, labeled_by, labeled_at,
      }));
      await post(videoUrl(value), { project_id: activeProject, selections, is_blank: blank || !annotations.length, revision: value.review_revision });
      if (detail !== value || page.hidden || revision !== version) return;
      const last = currentIndex === queue.length - 1;
      await loadVideo(last ? currentIndex : currentIndex + 1, version);
      if (revision !== version || page.hidden) return;
      const fresh = await request<Catalog>(`/api/species-review/catalog?project_id=${encodeURIComponent(activeProject)}`);
      if (revision !== version || page.hidden) return;
      catalog = fresh;
      renderCatalog();
      showToast(last ? "Review saved. You’ve reached the end of the queue." : "Review saved.", { type: "success" });
    } catch (error) {
      if (revision === version) showErrorToast(error);
    } finally {
      saving = false;
      sidebar.inert = byId("species-filters").inert = false;
      renderQueue();
    }
  }

  function navigate(index: number) {
    if (saving) return;
    if (index === currentIndex) renderQueue();
    else void loadVideo(index);
  }

  renderToggles();
  for (const id of ["ai-group", "manual-group"]) {
    const group = select(id);
    addGroupClear(group, group.closest("label")!);
  }
  form.onsubmit = event => { event.preventDefault(); void applyFilters(); };
  for (const id of ["camera", "deployment", "ai-group", "manual-group", "sort"]) {
    select(id).onchange = () => void applyFilters();
  }
  for (const id of ["review-later-filter", "multiple-annotators", "assigned", "web-safe"]) {
    check(id).onchange = () => void applyFilters();
  }
  check("search").onkeydown = event => {
    if (event.key === "Enter") { event.preventDefault(); void applyFilters(); }
  };
  check("autoplay").onchange = () => {
    if (check("autoplay").checked) play(true);
    else video.pause();
  };
  check("auto-convert").onchange = () => localStorage.setItem("species-auto-convert", String(check("auto-convert").checked));
  function setSort(direction: string) {
    sort = direction;
    sortDirection.replaceChildren(icon(sort === "desc" ? "arrow-down" : "arrow-up"));
      sortDirection.setAttribute("aria-label", t(sort === "desc" ? "Sort descending" : "Sort ascending"));
  }
  sortDirection.onclick = () => { setSort(sort === "desc" ? "asc" : "desc"); void applyFilters(); };
  control("reset-filters").onclick = () => {
    form.reset();
    for (const key of Object.keys(toggles)) toggles[key] = "All";
    for (const key of Object.keys(filterValues)) delete filterValues[key];
    for (const id of ["camera", "deployment", "ai-group", "manual-group", "sort"]) select(id).selectedIndex = 0;
    check("web-safe").checked = false;
    setSort("desc");
    renderCatalog();
    renderToggles();
    void applyFilters();
  };

  function setLayout(filters: boolean, navigation: boolean) {
    byId("species-filters").hidden = !filters;
    page.classList.toggle("filters-hidden", !filters);
    page.classList.toggle("navigation-hidden", !navigation);
    control("toggle-filters").setAttribute("aria-pressed", String(filters));
    control("toggle-navigation").setAttribute("aria-pressed", String(navigation));
  }
  control("toggle-filters").onclick = () => setLayout(byId("species-filters").hidden, !page.classList.contains("navigation-hidden"));
  control("toggle-navigation").onclick = () => setLayout(!byId("species-filters").hidden, page.classList.contains("navigation-hidden"));
  control("focus").onclick = () => {
    if (focusLayout) {
      if (document.fullscreenElement === document.documentElement) void document.exitFullscreen().catch(() => undefined);
      setLayout(focusLayout.filters, focusLayout.navigation);
      focusLayout = undefined;
    } else {
      if (!document.fullscreenElement) void document.documentElement.requestFullscreen?.().catch(() => undefined);
      focusLayout = { filters: !byId("species-filters").hidden, navigation: !page.classList.contains("navigation-hidden") };
      setLayout(false, false);
    }
    control("focus").setAttribute("aria-pressed", String(Boolean(focusLayout)));
    byId("species-focus-label").textContent = t(focusLayout ? "Exit Focus" : "Focus");
  };
  for (const info of page.querySelectorAll<HTMLButtonElement>("[data-species-info]")) {
    info.onclick = () => {
      const queueInfo = info.dataset.speciesInfo === "queue";
      const heading = queueInfo ? "What is the Species Queue?" : "Flag for review later";
      const description = queueInfo
        ? "The queue is the list of videos that match your current filters. Use the slider or enter a video number to jump to a clip."
        : "Flag a clip to find it again using the review later filter.";
      infoDialog.querySelector("h2")!.dataset.i18n = heading;
      infoDialog.querySelector("h2")!.textContent = t(heading);
      infoDialog.querySelector("p")!.dataset.i18n = description;
      infoDialog.querySelector("p")!.textContent = t(description);
      infoDialog.showModal();
    };
  }

  control("previous").onclick = () => navigate(currentIndex - 1);
  control("next").onclick = () => navigate(currentIndex + 1);
  indexInput.onchange = () => {
    const index = Math.max(0, Math.min(queue.length - 1, indexInput.valueAsNumber - 1));
    if (Number.isInteger(index)) navigate(index);
    else renderQueue();
  };
  indexInput.onkeydown = event => { if (event.key === "Enter") indexInput.blur(); };
  queueSlider.onchange = () => navigate(queueSlider.valueAsNumber);
  control("add-annotation").onclick = () => addAnnotation();
  control("mark-blank").onclick = () => {
    annotations = [];
    blank = false;
    selectedCard = -1;
    renderAnnotations();
  };
  control("save-next").onclick = () => void save();

  bookmark.onclick = async () => {
    if (!detail) return;
    const value = detail;
    bookmark.disabled = true;
    try {
      const result = await post<{ value: boolean }>(videoUrl(value, "/review-later"), { value: !value.review_later }, "PATCH");
      value.review_later = result.value;
      if (detail === value) bookmark.setAttribute("aria-pressed", String(result.value));
    } catch (error) {
      if (detail === value && !page.hidden) showErrorToast(error);
    } finally {
      if (detail === value) bookmark.disabled = false;
    }
  };

  function applyOpenOptions(options: SpeciesReviewOpenOptions) {
    form.reset();
    for (const key of Object.keys(toggles)) toggles[key] = "All";
    for (const key of Object.keys(filterValues)) delete filterValues[key];
    for (const id of ["camera", "deployment", "ai-group", "manual-group", "sort"]) {
      select(id).selectedIndex = 0;
    }
    check("review-later-filter").checked = options.preset === "review-later";
    check("multiple-annotators").checked = false;
    check("assigned").checked = false;
    check("web-safe").checked = false;
    if (options.preset === "unannotated") {
      toggles.selected_annotation_status = "Not Annotated";
      toggles.selected_needs_review = "Needs Review";
    }
    if (options.species) filterValues.selected_species = [options.species];
    if (options.annotator) filterValues.selected_annotator = [options.annotator];
    setSort("desc");
    renderToggles();
  }

  function open(id: string, options?: SpeciesReviewOpenOptions) {
    if (options) applyOpenOptions(options);
    page.hidden = false;
    void loadProject(id, options?.video, options?.deployment);
  }

  function close() {
    if (page.hidden) return;
    ++revision;
    dismissLoading?.();
    dismissConversion?.();
    page.hidden = true;
    player.setSource(null);
    if (document.fullscreenElement === document.documentElement) void document.exitFullscreen().catch(() => undefined);
  }

  document.addEventListener("keydown", event => {
    if (event.defaultPrevented || page.hidden || sidebar.hidden || saving || event.isComposing || event.ctrlKey
      || event.metaKey || event.altKey || document.querySelector("dialog[open]") || page.querySelector(":popover-open")) return;
    const target = event.target as HTMLElement;
    const key = event.key.toLowerCase();
    const cards = [...byId("species-annotations").querySelectorAll<HTMLElement>(".species-annotation-card:not([data-blank])")];
    if (key === "escape") {
      target.blur();
      selectedCard = -1;
      cards.forEach(card => card.removeAttribute("data-selected"));
      return;
    }
    if (target.closest("input, select, textarea, [contenteditable]")) return;
    if (target.closest("button, summary, a") && (key === "enter" || key === " ")) return;
    const shortcuts: Record<string, string> = { enter: "save-next", n: "next", p: "previous", a: "add-annotation", c: "mark-blank", m: "review-later" };
    if (shortcuts[key]) {
      event.preventDefault();
      if (!event.repeat && !control(shortcuts[key]).hidden) control(shortcuts[key]).click();
    } else if (key === "t") {
      event.preventDefault();
      byId("species-video-tags").querySelector<HTMLInputElement>(".species-video-tag-search")?.focus();
    } else if (/^[1-9]$/.test(key)) {
      byId("species-ai").querySelector<HTMLButtonElement>(`[data-shortcut="${key}"]`)?.click();
    } else if ((key === "j" || key === "k") && cards.length) {
      event.preventDefault();
      selectedCard = selectedCard < 0 ? (key === "j" ? 0 : cards.length - 1)
        : (selectedCard + (key === "j" ? 1 : -1) + cards.length) % cards.length;
      cards.forEach((card, index) => card.toggleAttribute("data-selected", index === selectedCard));
      cards[selectedCard].scrollIntoView({ block: "nearest" });
    } else if (key === "x" && selectedCard >= 0) {
      event.preventDefault();
      cards[selectedCard]?.querySelector<HTMLButtonElement>(".species-delete")?.click();
    } else if (key === "tab" && selectedCard >= 0) {
      event.preventDefault();
      cards[selectedCard]?.querySelector("select")?.focus();
      cards[selectedCard]?.removeAttribute("data-selected");
      selectedCard = -1;
    } else handleKey(event);
  });

  return { open, close };
}
