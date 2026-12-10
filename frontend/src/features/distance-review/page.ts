import { showToast, showErrorToast } from "../../shared/toast";
import { icon } from "../../shared/lucide";
import { request } from "../../shared/http";
import { mediaUrl, taskUrl } from "./api";
import type { Catalog } from "../../app/catalog";
import type { Anchor, Frame, Individual, Reference, Task, TaskSummary, Visibility } from "./api";
import { field, showDialog, text } from "../../shared/dialog";
import { element, control, options, type Named } from "../../shared/dom";
import { ReviewPlayer } from "../../shared/media/review-player";
import { DistanceTracks } from "./tracks";
import { openReferenceEditor } from "./reference-editor";
import { getLanguage, localizedName, t } from "../../shared/i18n";
import "./i18n";
import "./page.css";

import {
  referenceChoice, referenceFrameId, sameChoice, sampleChoice, suggestedChoice, visibilityChoice, zero,
  type SampleChoice,
} from "./sample-choice";

export function setupDistanceReview({ catalog, activateLinkedProject, taskChanged }: {
  catalog: () => Catalog;
  activateLinkedProject: (id: string) => boolean;
  taskChanged: (id?: string) => void;
}) {
  document.addEventListener("pointerdown", event => {
    if (page.hidden) return;
    if (!(event.target as Element | null)?.closest("#behavior-picker")) closeBehaviorMenu();
    if ((event.target as Element | null)?.closest(".attribute-dropdown")) return;
    document.querySelectorAll<HTMLElement>(".attribute-dropdown-menu").forEach(menu => {
      menu.hidden = true;
      const trigger = menu.parentElement?.querySelector<HTMLButtonElement>("[role=combobox]");
      if (trigger) {
        trigger.setAttribute("aria-expanded", "false");
        trigger.replaceChildren(
          document.createTextNode(t(trigger.dataset.value || trigger.dataset.placeholder || "")),
          icon("chevron-down"),
        );
      }
    });
  });

  function button(label: string, action: () => void, className = "flat"): HTMLButtonElement {
    const result = document.createElement("button");
    result.type = "button";
    result.className = className;
    result.textContent = label;
    result.onclick = action;
    return result;
  }

  function timestamp(ms: number, precision = 3): string {
    const scale = 10 ** precision;
    const units = Math.round(ms * scale / 1000);
    const minutes = Math.floor(units / (60 * scale));
    const seconds = (units % (60 * scale) / scale).toFixed(precision);
    return `${String(minutes).padStart(2, "0")}:${seconds.padStart(precision ? precision + 3 : 2, "0")}`;
  }

  const page = element("layout");
  const species = element<HTMLSelectElement>("species");
  const camera = element<HTMLSelectElement>("camera");
  const statusFilter = element<HTMLSelectElement>("review-status");
  const tasks = element<HTMLSelectElement>("task");
  const position = element<HTMLInputElement>("task-position");
  const carries = element<HTMLInputElement>("carries");
  const infant = element<HTMLSelectElement>("infant");
  const overlay = element("overlay");
  const box = element("box");
  const player = new ReviewPlayer(element("animal-player"));
  const referencePlayer = new ReviewPlayer(element("reference-player"));
  const tracks = new DistanceTracks(element<HTMLCanvasElement>("tracks"), element("track-legend"),
    (individualId, offset) => {
      if (busy || !leaveAnchor()) return;
      activeIndividual = individualId;
      openSample(offset, true);
    });

  const absent: Visibility = "individual absent";
  const hidden: Visibility = "midpoint not visible";
  const visibilityLabels: Record<Visibility, string> = {
    [absent]: "Absent", [hidden]: "Not visible",
  };
  const visibilityLabel = (value: Visibility) => t(visibilityLabels[value]);
  type WorkPosition = { task: string; species: string; camera: string; status: string; individual?: string; offset?: number };
  type AnchorDraft = { kind: "new" | "existing"; individual?: string; offset: number; box?: Anchor };
  let projectId = "";
  let requests = new AbortController();
  let languageVersion = 0;
  let projectTasks: TaskSummary[] = [];
  let projectLoadGeneration = 0;
  let queue: TaskSummary[] = [];
  let task: Task | undefined;
  let activeIndividual: string | null = null;
  let offset: number | null = null;
  let referenceId: string | null = null;
  let choice: SampleChoice | null = null;
  let behaviorIds: string[] = [];
  let originalChoice: SampleChoice | null = null;
  let anchor: AnchorDraft | undefined;
  let startPoint: { x: number; y: number } | undefined;
  let busy = false;

  function readPosition(project = projectId): WorkPosition | undefined {
    try {
      return JSON.parse(localStorage.getItem(`distance-position:${project}`) ?? "null") ?? undefined;
    } catch {
      return undefined;
    }
  }

  function rememberPosition() {
    if (!task) return;
    const selection = {
      task: task?.id ?? "", species: species.value, camera: camera.value, status: statusFilter.value,
      individual: activeIndividual ?? undefined, offset: offset ?? undefined,
    };
    localStorage.setItem(`distance-position:${projectId}`, JSON.stringify(selection));
  }

  function currentIndividual() {
    return task?.individuals.find(row => row.id === activeIndividual);
  }

  function currentSample() {
    return task?.samples.find(row => row.individual_id === activeIndividual && row.offset_ms === offset);
  }

  function currentReference() {
    return task?.references.find(row => row.id === referenceId);
  }

  function lookupFrame(id: string | null) {
    if (!id) return undefined;
    for (const reference of task?.references ?? []) {
      const frame = reference.frames.find(row => row.id === id);
      if (frame) return { reference, frame };
    }
    return undefined;
  }

  function frameChoices(reference: Reference | undefined): Frame[] {
    if (!reference) return [];
    const byDistance = new Map<number, Frame>();
    for (const frame of reference.frames) {
      if (!byDistance.has(frame.distance_m) || frame.id === referenceFrameId(choice)) byDistance.set(frame.distance_m, frame);
    }
    return [...byDistance.values()].sort((a, b) => a.distance_m - b.distance_m);
  }

  function leaveAnchor() {
    if (!anchor) return true;
    if (anchor.box && !window.confirm(t("Discard the unsaved anchor?"))) return false;
    anchor = undefined;
    startPoint = undefined;
    renderAnchor();
    return true;
  }

  function reviewPosition(value: number) {
    return (task?.playback_offsets[String(value)] ?? value) / 1000;
  }

  function selectSampleDraft() {
    const sample = currentSample();
    const previous = offset === null ? [] : task?.samples.filter(row =>
      row.individual_id === activeIndividual && row.offset_ms < offset! && row.status !== "pending",
    ) ?? [];
    const prior = previous.at(-1);
    const source = sample ?? prior;
    const priorEvidence = previous.filter(row => sampleChoice(row) !== null).at(-1);
    choice = sampleChoice(sample) ?? suggestedChoice(sample) ?? sampleChoice(priorEvidence);
    originalChoice = choice;
    const located = lookupFrame(referenceFrameId(choice));
    if (located) referenceId = located.reference.id;
    behaviorIds = source?.skip_reason ? [] : source?.behavior_ids.slice() ?? [];
    const child = task?.samples.find(row =>
      row.carried_by_individual_id === activeIndividual && row.offset_ms === source?.offset_ms,
    );
    const initialInfant = task?.individuals.find(row =>
      row.initial_carrier_individual_id === activeIndividual && row.age === "Infant" &&
      offset !== null && row.first_seen_offset_ms <= offset &&
      (!source || source.offset_ms < row.first_seen_offset_ms),
    );
    const infantId = child?.individual_id ?? initialInfant?.id;
    carries.checked = !!infantId && currentIndividual()?.age !== "Infant";
    renderInfants(infantId);
  }

  function openSample(value: number | null, seek: boolean) {
    offset = value;
    selectSampleDraft();
    if (seek && offset !== null) player.seek(reviewPosition(offset));
    showReference(true);
    renderWorkspace();
    rememberPosition();
  }

  function nextUnreviewed(previous: number | undefined) {
    if (!task?.offsets.length) return null;
    if (previous !== undefined && task.offsets.includes(previous)) return previous;
    const reviewed = new Set(task.samples
      .filter(row => row.individual_id === activeIndividual && row.status !== "pending")
      .map(row => row.offset_ms));
    return task.offsets.find(value => !reviewed.has(value)) ?? task.offsets[0];
  }

  function setTask(next: Task, remembered?: WorkPosition) {
    task = next;
    activeIndividual = next.individuals.find(row => row.id === remembered?.individual)?.id
      ?? next.active_individual_id ?? next.individuals[0]?.id ?? null;
    if (!next.individuals.some(row => row.id === activeIndividual)) {
      activeIndividual = next.individuals[0]?.id ?? null;
    }
    referenceId = next.references[0]?.id ?? null;
    player.fps = next.fps;
    player.setSource(mediaUrl(next.id, next.task.video_id));
    openSample(nextUnreviewed(remembered?.offset), true);
    taskChanged(next.id);
  }

  function setEmpty(message: string) {
    task = undefined;
    player.setSource(null);
    referencePlayer.setSource(null);
    element("empty").dataset.i18n = message;
    element("empty").textContent = t(message);
    renderWorkspace();
  }

  function filterQueue() {
    queue = projectTasks.filter(row =>
      species.value !== "" && row.species_id === species.value
      && (!camera.value || row.camera === camera.value)
      && (!statusFilter.value || row.status === statusFilter.value),
    );
    options(tasks, queue.map(row => ({ id: row.id, name: row.name })));
    const count = [species.value, camera.value, statusFilter.value].filter(Boolean).length;
    element("filter-count").textContent = String(count);
    element("filter-count").hidden = !count;
  }

  async function changeTask(id: string, remembered?: WorkPosition) {
    if (!id) {
      setEmpty(species.value
        ? "No Distance tasks match these filters."
        : "Select a target species in Filters to start Distance review.");
      taskChanged();
      return;
    }
    if (id === task?.id && remembered === undefined) {
      renderWorkspace();
      rememberPosition();
      return;
    }
    setTask(await read<Task>(taskUrl(id)), remembered);
  }

  async function perform(action: () => Promise<void>) {
    if (busy) return;
    const generation = projectLoadGeneration;
    busy = true;
    renderGuards();
    try {
      await action();
    } catch (error) {
      if (generation === projectLoadGeneration) showErrorToast(error);
    } finally {
      if (generation === projectLoadGeneration) {
        busy = false;
        renderGuards();
      }
    }
  }

  async function open(id: string, selection: { task?: string; targetSpecies?: string } = {}) {
    close();
    projectId = id;
    page.hidden = false;
    const generation = projectLoadGeneration;
    const language = getLanguage();
    projectTasks = [];
    queue = [];
    task = undefined;
    anchor = undefined;
    startPoint = undefined;
    activeIndividual = null;
    offset = null;
    referenceId = null;
    choice = null;
    originalChoice = null;
    behaviorIds = [];
    setEmpty(projectId ? "Loading Distance tasks…" : "No projects are available in this database copy.");
    options(tasks, []);
    options(species, [], { id: "", name: t("Target species") });
    options(camera, [], { id: "", name: t("Camera") });
    element("tracks-panel").hidden = true;
    if (!id) {
      renderGuards();
      return;
    }
    busy = true;
    renderGuards();
    try {
      const linked = selection.task ? await read<Task>(taskUrl(selection.task)) : undefined;
      projectId = linked?.project_id ?? id;
      const remembered = readPosition();
      const [next, eligibleSpecies] = await Promise.all([
        read<TaskSummary[]>(`/api/tasks?project=${encodeURIComponent(projectId)}`),
        read<Named[]>(`/api/distance-target-species?project=${encodeURIComponent(projectId)}&lang=${encodeURIComponent(language)}`),
      ]);
      assertCurrent(generation);
      const speciesOptions = eligibleSpecies.sort((a, b) => a.name.localeCompare(b.name));
      const cameraOptions = [...new Set(next.flatMap(row => row.camera ? [row.camera] : []))]
        .sort((a, b) => a.localeCompare(b));
      const target = linked?.species_id ?? selection.targetSpecies ?? remembered?.species ?? "";
      const eligible = speciesOptions.some(row => row.id === target);
      if (linked && (!eligible || !next.some(row => row.id === linked.id) || !activateLinkedProject(projectId))) {
        setEmpty("This Distance task is unavailable in the current workspace.");
        return;
      }
      projectTasks = next;
      options(species, speciesOptions, { id: "", name: t("Target species") });
      options(camera, cameraOptions.map(value => ({ id: value, name: value })), { id: "", name: t("Camera") });
      species.value = eligible ? target : "";
      const restoreFilters = remembered && (linked ? remembered.task === linked.id : !selection.targetSpecies);
      camera.value = restoreFilters && cameraOptions.includes(remembered.camera) ? remembered.camera : "";
      statusFilter.value = restoreFilters ? remembered.status : "";
      filterQueue();

      if (linked) {
        if (!queue.some(row => row.id === linked.id)) {
          camera.value = statusFilter.value = "";
          filterQueue();
        }
        setTask(linked, remembered?.task === linked.id ? remembered : undefined);
      } else {
        const restore = queue.find(row => row.id === remembered?.task);
        await changeTask(restore?.id ?? queue[0]?.id ?? "", restore ? remembered : undefined);
      }
      if (language !== getLanguage()) void refreshTargetSpeciesOptions();
    } catch (error) {
      if (generation === projectLoadGeneration) {
        showErrorToast(error);
        setEmpty("No Distance tasks could be loaded.");
      }
    } finally {
      if (generation === projectLoadGeneration) {
        busy = false;
        renderGuards();
      }
    }
  }

  function speciesLabel(row: TaskSummary) {
    const name = localizedName(row.species, row.species_fr, row.scientific_name);
    return name === row.scientific_name ? name : `${name} (${row.scientific_name})`;
  }

  async function refreshTargetSpeciesOptions() {
    const language = getLanguage();
    const version = ++languageVersion;
    try {
      const values = await read<Named[]>(
        `/api/distance-target-species?project=${encodeURIComponent(projectId)}&lang=${encodeURIComponent(language)}`,
      );
      if (version !== languageVersion) return;
      const selected = species.value;
      options(species, values, { id: "", name: t("Target species") });
      species.value = values.some(row => row.id === selected) ? selected : "";
    } catch {
      // Keep the loaded selector usable if a language refresh fails.
    }
  }

  function queueIndex() {
    return queue.findIndex(row => row.id === task?.id);
  }

  function navigateTask(id: string) {
    if (busy || !id || id === task?.id || !leaveAnchor()) {
      renderNavigation();
      return;
    }
    void perform(async () => {
      const generation = projectLoadGeneration;
      try {
        await changeTask(id);
      } finally {
        if (generation === projectLoadGeneration) renderNavigation();
      }
    });
  }

  function moveTask(delta: number) {
    navigateTask(queue[queueIndex() + delta]?.id ?? "");
  }

  function moveSample(delta: number) {
    if (!task || busy || !leaveAnchor()) return;
    const index = task.offsets.indexOf(offset ?? -1);
    const next = task.offsets[index + delta];
    if (next !== undefined) openSample(next, true);
  }

  function selectIndividual(id: string) {
    if (!task || busy || id === activeIndividual || !leaveAnchor()) return;
    activeIndividual = id;
    openSample(nextUnreviewed(offset ?? undefined), true);
  }

  function showReference(seek: boolean) {
    const selected = currentReference();
    if (!task || !selected) {
      referencePlayer.setSource(null, t("No reference footage for this deployment"));
      return;
    }
    const url = mediaUrl(task.id, selected.id);
    if (referencePlayer.video.getAttribute("src")?.split("?", 1)[0] !== url) {
      referencePlayer.fps = null;
      referencePlayer.setSource(url);
      void read<{ fps: number | null }>(`${url}/info`).then(info => {
        if (referencePlayer.video.getAttribute("src") === url) referencePlayer.fps = info.fps;
      }).catch(() => undefined);
    }
    referencePlayer.setDimmed(choice?.kind === "visibility");
    const located = lookupFrame(referenceFrameId(choice));
    if (seek && located?.reference.id === selected.id) {
      referencePlayer.seek((located.frame.playback_offset_ms ?? located.frame.offset_ms) / 1000);
    }
  }

  function choose(selection: SampleChoice) {
    if (busy) return;
    choice = selection;
    const located = lookupFrame(referenceFrameId(choice));
    if (located) referenceId = located.reference.id;
    showReference(true);
    renderSampleControls();
    renderTracks();
  }

  function chooseReference(id: string) {
    if (!task || busy || id === referenceId) return;
    const meters = lookupFrame(referenceFrameId(choice))?.frame.distance_m;
    referenceId = id;
    if (meters !== undefined && !currentSample()?.carried_by_individual_id) {
      const nearby = frameChoices(currentReference()).reduce<Frame | undefined>((best, row) =>
        !best || Math.abs(row.distance_m - meters) < Math.abs(best.distance_m - meters) ? row : best, undefined);
      choice = nearby ? referenceChoice(nearby.id) : null;
    }
    showReference(true);
    renderSampleControls();
    renderTracks();
  }

  function cycleReference(delta: number) {
    const refs = task?.references ?? [];
    if (!refs.length) return;
    const index = refs.findIndex(row => row.id === referenceId);
    chooseReference(refs[(index + delta + refs.length) % refs.length].id);
  }

  function distanceSteps() {
    return [zero, ...frameChoices(currentReference()).map(frame => referenceChoice(frame.id)),
      visibilityChoice(hidden), visibilityChoice(absent)];
  }

  function moveDistance(delta: number) {
    const values = distanceSteps();
    const index = values.findIndex(value => sameChoice(value, choice));
    choose(values[(index + delta + values.length) % values.length]);
  }

  function renderNavigation() {
    const index = queueIndex();
    if (index >= 0) tasks.value = queue[index].id;
    position.max = String(Math.max(queue.length - 1, 0));
    position.value = String(Math.max(index, 0));
    element("task-camera").textContent = task?.camera ?? "";
    element("queue-count").textContent = index >= 0 ? `${index + 1} / ${queue.length}` : "";
    control("previous-task").disabled = busy || index <= 0;
    control("next-task").disabled = busy || index < 0 || index + 1 >= queue.length;
    position.disabled = busy || queue.length < 2;
    tasks.disabled = busy || !queue.length;
  }

  function renderInfants(saved?: string) {
    const eligible = task?.individuals.filter(row => row.age === "Infant" && row.id !== activeIndividual) ?? [];
    options(infant, [
      ...eligible.map(row => ({ id: row.id, name: `#${row.individual_number} · Infant` })),
      { id: "new", name: t("New infant") },
    ]);
    if (saved && [...infant.options].some(row => row.value === saved)) infant.value = saved;
    element("infant-field").hidden = !carries.checked;
  }

  function renderClipBrowser() {
    const strip = element("reference-clips");
    const refs = task?.references ?? [];
    if (strip.dataset.task !== task?.id || strip.dataset.refs !== refs.map(ref => ref.id).join(",")) {
      strip.dataset.task = task?.id ?? "";
      strip.dataset.refs = refs.map(ref => ref.id).join(",");
      strip.replaceChildren(...refs.map(clip => {
        const tile = button("", () => chooseReference(clip.id));
        tile.dataset.reference = clip.id;
        tile.title = clip.name;
        const image = new Image(94, 53);
        image.loading = "lazy";
        image.alt = "";
        image.src = `${mediaUrl(task!.id, clip.id)}/thumbnail`;
        image.onerror = () => image.removeAttribute("src");
        const name = document.createElement("span");
        name.className = "clip-name";
        name.textContent = clip.name;
        tile.append(image, name);
        return tile;
      }));
    }
    for (const tile of strip.querySelectorAll<HTMLButtonElement>("button")) {
      const active = tile.dataset.reference === referenceId;
      tile.setAttribute("aria-pressed", String(active));
      tile.disabled = busy;
      if (active) scrollStripTo(strip, tile);
    }
  }

  function scrollStripTo(strip: HTMLElement, item: HTMLElement) {
    const visible = strip.getBoundingClientRect();
    const target = item.getBoundingClientRect();
    if (target.left < visible.left) strip.scrollLeft -= visible.left - target.left;
    if (target.right > visible.right) strip.scrollLeft += target.right - visible.right;
  }

  function renderDistanceChoices() {
    const strip = element("distance-choices");
    const selected = currentReference();
    const frames = frameChoices(selected);
    const current = currentSample();
    const index = strip.scrollLeft;
    const buttons = [distanceButton("0 m", zero, () => choose(zero), "check")];
    if (selected) {
      const preset = Array.from({ length: 15 }, (_, i) => i + 1);
      const distances = [...new Set([...preset, ...frames.map(frame => frame.distance_m)])].sort((a, b) => a - b);
      for (const distance of distances) {
        const frame = frames.find(row => row.distance_m === distance);
        const option = frame
          ? distanceButton(`${distance} m`, referenceChoice(frame.id), () => choose(referenceChoice(frame.id)), "check")
          : distanceButton(`${distance} m`, null, () => configureDistance(distance), "plus");
        if (!frame) option.classList.add("unconfigured");
        if (frame && current?.suggestion?.reference_frame_id === frame.id) option.classList.add("suggested");
        buttons.push(option);
      }
    }
    strip.replaceChildren(...buttons);
    strip.scrollLeft = index;
    const active = strip.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (active) scrollStripTo(strip, active);
  }

  function renderReferenceTimestamps() {
    const panel = element("reference-timestamps");
    const frame = lookupFrame(referenceFrameId(choice))?.frame;
    const alternatives = currentReference()?.frames.filter(row => row.distance_m === frame?.distance_m) ?? [];
    panel.hidden = alternatives.length < 2;
    panel.replaceChildren();
    if (panel.hidden) return;
    const label = document.createElement("span");
    label.className = "hint";
    label.textContent = t("Reference timestamps");
    panel.append(label, ...alternatives.map(row =>
      distanceButton(timestamp(row.playback_offset_ms ?? row.offset_ms), referenceChoice(row.id), () => choose(referenceChoice(row.id))),
    ));
  }

  function distanceButton(label: string, value: SampleChoice | null, action: () => void, symbol?: string) {
    const option = button(label, action, "");
    if (symbol) option.prepend(icon(symbol), " ");
    option.dataset.choice = value?.kind === "zero" ? "zero" : referenceFrameId(value) ?? "";
    option.setAttribute("aria-pressed", String(!!value && sameChoice(value, choice)));
    return option;
  }

  function renderSampleControls() {
    const sample = currentSample();
    const carrier = task?.individuals.find(row => row.id === sample?.carried_by_individual_id);
    const suggestion = sample?.suggestion;
    const verified = !!task?.review;
    const frame = lookupFrame(referenceFrameId(choice))?.frame;
    const outcome = choice?.kind === "visibility" ? visibilityLabel(choice.reason) : null;
    element("sample-controls").hidden = !verified;
    element("suggestion").hidden = !suggestion;
    element("suggestion").textContent = suggestion?.predicted_distance_m != null
      ? t("Original AI estimate: {distance} m", { distance: suggestion.predicted_distance_m }) : t("Original AI suggestion: no measurement");
    element("saved").textContent = sample?.status === "skipped"
      ? t("Saved: {value}", { value: visibilityLabel(sample.skip_reason!) })
      : sample?.distance_m != null ? t("Saved: {value}", { value: `${sample.distance_m} m` }) : "";
    element("selected").textContent = carrier
      ? t("Distance inherited from #{number}", { number: carrier.individual_number })
      : outcome ? t("Selected: {value}", { value: outcome })
      : choice?.kind === "zero" ? t("Selected: 0 m")
      : frame ? t("Selected reference: {distance} m", { distance: frame.distance_m })
      : choice && sample?.distance_m != null ? t("Selected saved reference: {distance} m", { distance: sample.distance_m })
      : t("Select a reference distance or visibility");
    renderBehaviorPicker();
    control("not-visible").setAttribute("aria-pressed", String(choice?.kind === "visibility" && choice.reason === hidden));
    control("absent").setAttribute("aria-pressed", String(choice?.kind === "visibility" && choice.reason === absent));
    renderDistanceChoices();
    renderReferenceTimestamps();
    renderClipBrowser();
    renderGuards();
  }

  function closeBehaviorMenu() {
    const menu = document.getElementById("behavior-menu");
    const trigger = document.getElementById("behaviors");
    if (!menu || !trigger) return;
    menu.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
    updateBehaviorTrigger();
  }

  function updateBehaviorTrigger() {
    const menu = element("behavior-menu");
    const trigger = control("behaviors");
    const names = catalog().behaviors.filter(row => behaviorIds.includes(row.id))
      .map(row => localizedName(row.name_en ?? row.name, row.name_fr, row.name));
    trigger.replaceChildren(
      document.createTextNode(names.length ? names.join(", ") : t("Sample behaviors")),
      icon(menu.hidden ? "chevron-down" : "chevron-up"),
    );
    trigger.title = names.join(", ");
    trigger.setAttribute("aria-expanded", String(!menu.hidden));
  }

  function renderBehaviorPicker() {
    const menu = element("behavior-menu");
    const wasOpen = !menu.hidden;
    const list = checkList(catalog().behaviors.map(row => ({ ...row, name: localizedName(row.name_en ?? row.name, row.name_fr, row.name) })), behaviorIds);
    list.list.classList.add("behavior-options");
    const search = document.createElement("input");
    search.type = "search";
    search.className = "behavior-search";
    search.placeholder = t("Filter behaviors");
    search.setAttribute("aria-label", t("Filter behaviors"));
    search.oninput = () => {
      const query = search.value.trim().toLocaleLowerCase();
      for (const option of list.list.querySelectorAll("label")) {
        option.hidden = !option.textContent?.toLocaleLowerCase().includes(query);
      }
    };
    list.list.addEventListener("change", () => {
      behaviorIds = list.selected();
      updateBehaviorTrigger();
    });
    menu.replaceChildren(search, list.list);
    menu.hidden = !wasOpen;
    updateBehaviorTrigger();
  }

  function toggleBehaviorMenu() {
    const menu = element("behavior-menu");
    if (control("behaviors").disabled) return;
    menu.hidden = !menu.hidden;
    updateBehaviorTrigger();
    if (!menu.hidden) menu.querySelector<HTMLInputElement>("input[type=search]")?.focus();
  }

  function renderIndividuals() {
    if (!task) return;
    const cards = element("individuals");
    cards.replaceChildren(...task.individuals.map(row => {
      const active = row.id === activeIndividual;
      const completed = row.review_status === "completed";
      const card = document.createElement("article");
      card.className = `individual-card${active ? " active" : ""}${completed ? " complete" : ""}`;
      const heading = document.createElement("div");
      heading.className = "individual-heading";
      const select = button("",
        () => selectIndividual(row.id), "flat individual-select");
      const number = document.createElement("span");
      number.className = "individual-number";
      number.textContent = String(row.individual_number);
      const status = icon(completed ? "check" : active ? "circle-dot" : "circle");
      status.classList.add("individual-status");
      select.append(status, number);
      select.setAttribute("aria-pressed", String(active));
      select.setAttribute("aria-label", t("Review individual {number}", { number: row.individual_number }));
      const label = document.createElement("span");
      label.className = "individual-species";
      label.textContent = speciesLabel(task!);
      const remove = button("", () => removeIndividual(row), "flat icon delete-individual");
      remove.append(icon("trash-2"));
      remove.title = t("Delete individual");
      remove.setAttribute("aria-label", t("Delete individual"));
      const redraw = button("", () => drawExisting(row), "flat icon");
      redraw.append(icon("maximize"));
      redraw.title = t("Redraw anchor");
      redraw.setAttribute("aria-label", t("Redraw anchor"));
      heading.append(select, label, remove, redraw);
      card.append(heading);
      if (!active) return card;
      const body = document.createElement("div");
      body.className = "individual-body";
      const progress = text(`${new Set(task!.samples.filter(sample =>
        sample.individual_id === row.id && sample.status !== "pending").map(sample => sample.offset_ms)).size}/${task!.offsets.length} samples reviewed`);
      progress.className = "individual-progress";
      const fields = document.createElement("div");
      fields.className = "individual-fields";
      fields.append(
        attributeField(t("Age"), row.age, ages.map(value => t(value)), value => saveAttributes(row, { age: value })),
        attributeField(t("Sex"), row.sex, sexes.map(value => t(value)), value => saveAttributes(row, { sex: value })),
      );
      const tags = individualTagPicker(row);
      fields.append(tags);
      const actions = document.createElement("div");
      actions.className = "individual-actions";
      const first = text("First seen at {time}", { time: timestamp(row.first_seen_playback_ms ?? row.first_seen_offset_ms) });
      first.className = "hint";
      const jump = button("", () => player.seek((row.first_seen_playback_ms ?? row.first_seen_offset_ms) / 1000));
      jump.append(icon("external-link"));
      jump.title = t("Go to first seen frame");
      jump.setAttribute("aria-label", t("Go to first seen frame"));
      actions.append(first, jump);
      body.append(progress, fields, actions);
      card.append(body);
      return card;
    }));
    if (!task.individuals.length) {
      const empty = text("No individuals yet.");
      empty.className = "hint";
      cards.append(empty);
    }
    if (anchor) {
      if (anchor.kind === "new") return;
      const actions = document.createElement("div");
      actions.className = "sample-actions";
      actions.append(button(t("Cancel anchor"), () => { anchor = undefined; renderWorkspace(); }));
      const apply = button(t("Save anchor"), confirmAnchor, "primary-action");
      apply.disabled = !anchor.box || busy;
      actions.append(apply);
      cards.append(actions);
    }
  }

  function renderTrackPreview(): Parameters<DistanceTracks["render"]>[0]["preview"] {
    const individual = currentIndividual();
    if (!individual || offset === null || sameChoice(choice, originalChoice) || !choice) return undefined;
    const frame = lookupFrame(referenceFrameId(choice))?.frame;
    if (!frame && choice.kind === "reference") return undefined;
    const skip = choice.kind === "visibility" ? choice.reason : null;
    return {
      individual_id: individual.id, offset_ms: offset,
      distance_m: choice?.kind === "zero" ? 0 : frame?.distance_m ?? null,
      status: skip ? "skipped" : "annotated", skip_reason: skip,
    };
  }

  function renderTracks() {
    if (!task) return;
    element("tracks-panel").hidden = !task.offsets.length;
    tracks.render({
      individuals: task.individuals, samples: task.samples, offsets: task.offsets,
      duration: task.duration ?? 0, activeId: activeIndividual, currentOffset: offset,
      preview: renderTrackPreview(),
    });
  }

  function renderGuards() {
    renderNavigation();
    for (const field of [species, camera, statusFilter]) field.disabled = busy;
    const index = task?.offsets.indexOf(offset ?? -1) ?? -1;
    control("previous-sample").disabled = busy || index <= 0;
    control("next-sample").disabled = busy || index < 0 || index >= (task?.offsets.length ?? 0) - 1;
    control("replay").disabled = busy || offset === null || reviewPosition(offset) <= 0;
    const sample = currentSample();
    const carrierLocked = !!sample?.carried_by_individual_id;
    const canAnnotate = !!task?.review && !!currentIndividual() && index >= 0;
    const hasSelection = !!choice;
    control("confirm-sample").disabled = busy || !!anchor || !canAnnotate || !hasSelection;
    control("apply-to-end").disabled = busy || !!anchor || !canAnnotate || !hasSelection || carrierLocked ||
      index === (task?.offsets.length ?? 0) - 1;
    control("behaviors").disabled = busy || (!canAnnotate && !carrierLocked) ||
      choice?.kind === "visibility";
    carries.disabled = busy || !canAnnotate || carrierLocked || currentIndividual()?.age === "Infant";
    infant.disabled = carries.disabled;
    control("not-visible").disabled = busy || carrierLocked;
    control("absent").disabled = busy || carrierLocked;
    for (const item of element("distance-choices").querySelectorAll<HTMLButtonElement>("button")) {
      item.disabled = busy || carrierLocked;
    }
    control("add-distance").disabled = busy || !currentReference();
    control("manage-reference-frames").disabled = busy || !currentReference()?.frames.length;
    control("distance-up").disabled = busy || carrierLocked;
    control("distance-down").disabled = busy || carrierLocked;
    control("previous-reference").disabled = control("next-reference").disabled =
      busy || (task?.references.length ?? 0) < 2;
    for (const button of element("reference-timestamps").querySelectorAll<HTMLButtonElement>("button")) {
      button.disabled = busy || carrierLocked;
    }
    for (const tile of element("reference-clips").querySelectorAll<HTMLButtonElement>("button")) tile.disabled = busy;
    control("clock").disabled = busy || !task || (!!task.review && task.task.alignment_mode === "imported");
    control("add-individual").disabled = busy || !task?.review || !!anchor;
    control("finish").disabled = busy || !task?.review || !task.individuals.length ||
      !!task.task.completion_outcome || task.individuals.some(row => row.review_status !== "completed");
    control("task-absence").disabled = busy || !task || !!task.task.completion_outcome ||
      task.individuals.some(row => row.labeled_at !== null || !row.import_id);
    control("reload").disabled = busy || !task;
    control("convert-animal").disabled = control("convert-reference").disabled = busy;
    for (const step of element("frame-steps").querySelectorAll<HTMLButtonElement>("button")) {
      step.disabled = busy || !currentReference();
    }
    for (const item of element("individuals").querySelectorAll<HTMLButtonElement | HTMLSelectElement>("button, select")) {
      item.disabled = busy || (item.classList.contains("primary-action") && !anchor?.box);
    }
  }

  function renderWorkspace() {
    element("workspace").hidden = !task;
    element("manual-review").hidden = !task;
    element("empty").hidden = !!task;
    if (!task) return;
    const clockStatus = element("clock-status");
    clockStatus.textContent = task.review
      ? task.task.alignment_mode === "imported" ? t("Imported sampling schedule")
      : task.review.recorded_start ? t("Camera time verified") : t("Sampling aligned · camera time unknown")
      : t("Verify the camera recording time before reviewing timed samples.");
    clockStatus.hidden = Boolean(task.review);
    element("verify-clock").hidden = Boolean(task.review);
    control("clock").hidden = !task.review;
    control("add-individual").hidden = !task.review;
    element("individuals").hidden = !task.review;
    control("clock").dataset.aligned = String(Boolean(task.review));
    control("clock").replaceChildren(icon(task.review ? "badge-check" : "clock"));
    control("clock").title = t("Camera clock alignment · {status}", { status: clockStatus.textContent ?? "" });
    control("clock").setAttribute("aria-label", control("clock").title);
    element("source-count").textContent = `${speciesLabel(task)}: ${task.task.source_count} recorded`;
    element("completion").hidden = !task.task.completion_outcome;
    element("completion").textContent = task.task.completion_outcome === "absent"
      ? t("Completed · No target species visible") : t("Task completed");
    const time = element("sample-time");
    time.textContent = offset === null ? "" : task.camera_times[String(offset)]
      ?? t("Playback {time} · camera time unknown", { time: timestamp(reviewPosition(offset) * 1000) });
    renderIndividuals();
    renderAnchor();
    renderSampleControls();
    renderTracks();
  }

  document.addEventListener("review-language-change", () => {
    if (page.hidden) return;
    if (task) renderWorkspace();
    if (projectId && !busy) void refreshTargetSpeciesOptions();
  });

  function updateTask(next: Task) {
    const previous = task!;
    task = next;
    const entry = projectTasks.findIndex(row => row.id === next.id);
    if (entry >= 0) projectTasks[entry] = next;
    if (!next.individuals.some(row => row.id === activeIndividual)) {
      activeIndividual = next.individuals[0]?.id ?? null;
    }
    if (offset === null || !next.offsets.includes(offset) || previous.review?.recorded_start !== next.review?.recorded_start) {
      offset = nextUnreviewed(undefined);
    }
  }

  async function postEdit(payload: Record<string, unknown>) {
    if (!task) throw new Error("Open a task first.");
    const generation = projectLoadGeneration;
    const next = await request<Task>(taskUrl(task.id), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, revision: task.revision }),
    });
    assertCurrent(generation);
    return next;
  }

  async function editAndRefresh(payload: Record<string, unknown>, message: string, resetDraft = false) {
    const next = await postEdit(payload);
    updateTask(next);
    if (resetDraft) openSample(offset, true);
    else renderWorkspace();
    showToast(message, { type: "success" });
  }

  function samplePayload(kind: "sample" | "apply-to-end") {
    const frameId = referenceFrameId(choice);
    const sample = currentSample();
    return {
      kind, individual_id: activeIndividual, offset_ms: offset,
      reference_frame_id: frameId && sameChoice(choice, originalChoice) && sample?.display_reference_frame_id === frameId
        ? sample.reference_frame_id : frameId,
      skip_reason: choice?.kind === "visibility" ? choice.reason : null,
      zero_distance: choice?.kind === "zero",
      behavior_ids: behaviorIds,
      infant_id: carries.checked && infant.value !== "new" ? infant.value : null,
      create_infant: carries.checked && infant.value === "new",
    };
  }

  function confirmSample() {
    if (control("confirm-sample").disabled || !task || offset === null) return;
    const target = reviewPosition(offset);
    const tolerance = 1 / (task.fps ?? 25) + .002;
    if (player.video.seeking || player.video.readyState < 2 ||
        Math.abs(player.video.currentTime - target) > tolerance) {
      player.seek(target);
      showToast("Returned to the scheduled review frame. Confirm again when the frame is ready.", { type: "warning" });
      return;
    }
    if (choice?.kind === "visibility") commitSample();
    else selectBehaviors(commitSample);
  }

  function commitSample() {
    if (!task || offset === null) return;
    const current = offset;
    const nextOffset = task.offsets[task.offsets.indexOf(current) + 1];
    const target = reviewPosition(current);
    void perform(async () => {
      const generation = projectLoadGeneration;
      const next = await postEdit(samplePayload("sample"));
      updateTask(next);
      showToast("Sample saved.", { type: "success" });
      if (nextOffset !== undefined) {
        const played = await player.playInterval(target, reviewPosition(nextOffset));
        assertCurrent(generation);
        openSample(nextOffset, !played);
      } else openSample(current, false);
    });
  }

  function applyToEnd() {
    if (control("apply-to-end").disabled || !task || offset === null) return;
    const slots = task.offsets.length - task.offsets.indexOf(offset);
    showDialog("Apply to end", [
      text("Apply this selection to {count} review frames, including this one? Existing measurements in that range will be replaced.", { count: slots }),
    ], "Apply to end", async () => {
      await editAndRefresh(samplePayload("apply-to-end"), "Selection applied to the end of the video.", true);
      return true;
    });
  }

  function replay() {
    if (control("replay").disabled || !task || offset === null) return;
    const index = task.offsets.indexOf(offset);
    const start = index > 0 ? reviewPosition(task.offsets[index - 1]) : 0;
    const end = reviewPosition(offset);
    void perform(async () => {
      const generation = projectLoadGeneration;
      const played = await player.playInterval(start, end);
      assertCurrent(generation);
      if (!played) player.seek(end);
    });
  }

  const ages = ["Adult", "Adolescent", "Juvenile", "Infant", "Unknown"];
  const sexes = ["Male", "Female", "Unknown"];
  let attributeMenuSequence = 0;
  function attributeSelect(caption: string, entries: string[], current: string | null = null, emptyLabel = "Select…") {
    let selected = current;
    let changed = () => {};
    const root = document.createElement("div");
    root.className = "attribute-dropdown";
    const trigger = button(t(caption), () => {}, "attribute-dropdown-trigger");
    trigger.dataset.placeholder = t(emptyLabel);
    trigger.setAttribute("role", "combobox");
    trigger.setAttribute("aria-label", t(caption));
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");
    const menu = document.createElement("div");
    menu.className = "attribute-dropdown-menu";
    menu.id = `attribute-options-${++attributeMenuSequence}`;
    menu.setAttribute("role", "listbox");
    menu.hidden = true;
    trigger.setAttribute("aria-controls", menu.id);
    const update = () => {
      trigger.replaceChildren(document.createTextNode(selected ? t(selected) : t(emptyLabel)), icon(menu.hidden ? "chevron-down" : "chevron-up"));
      trigger.dataset.value = selected ?? "";
      trigger.setAttribute("aria-expanded", String(!menu.hidden));
      clear.hidden = !selected;
      root.classList.toggle("has-value", Boolean(selected));
      for (const option of menu.querySelectorAll<HTMLButtonElement>("[role=option]")) {
        option.setAttribute("aria-selected", String(option.dataset.value === selected));
      }
    };
    for (const entry of entries) {
      const option = button(t(entry), () => {
        selected = entry;
        menu.hidden = true;
        update();
        changed();
      }, "attribute-dropdown-option");
      option.dataset.value = entry;
      option.setAttribute("role", "option");
      menu.append(option);
    }
    const clear = button("", () => {
      selected = null;
      menu.hidden = true;
      update();
      changed();
    }, "attribute-dropdown-clear");
    clear.append(icon("x"));
    clear.setAttribute("aria-label", t("Clear {label}", { label: caption }));
    trigger.onclick = () => {
      const open = menu.hidden;
      document.querySelectorAll<HTMLElement>(".attribute-dropdown-menu").forEach(other => {
        other.hidden = true;
        const previous = other.parentElement?.querySelector<HTMLButtonElement>("[role=combobox]");
        if (previous) {
          previous.setAttribute("aria-expanded", "false");
          previous.replaceChildren(
            document.createTextNode(previous.dataset.value || previous.dataset.placeholder || ""),
            icon("chevron-down"),
          );
        }
      });
      menu.hidden = !open;
      update();
    };
    trigger.onkeydown = event => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        menu.hidden = false;
        update();
        menu.querySelector<HTMLButtonElement>("[role=option]")?.focus();
      } else if (event.key === "Escape") {
        menu.hidden = true;
        update();
      }
    };
    root.append(trigger, clear, menu);
    update();
    const label = document.createElement("div");
    label.className = "dialog-field";
    label.append(caption, root);
    return {
      label,
      root,
      value: () => selected,
      onChange: (callback: () => void) => { changed = callback; },
    };
  }

  function attributeField(caption: string, current: string | null, entries: string[], action: (value: string | null) => void) {
    const control = attributeSelect(caption, entries, current, caption);
    control.root.classList.add("individual-attribute-dropdown");
    control.onChange(() => action(control.value() ?? null));
    return control.root;
  }

  function saveAttributes(row: Individual, changes: Partial<Pick<Individual, "age" | "sex" | "tag_ids">>) {
    void perform(async () => {
      const generation = projectLoadGeneration;
      try {
        await editAndRefresh({
          kind: "attributes", individual_id: row.id, age: row.age, sex: row.sex, tag_ids: row.tag_ids, ...changes,
        }, "Individual updated.");
      } finally {
        if (generation === projectLoadGeneration) renderIndividuals();
      }
    });
  }

  function checkList(rows: Named[], chosen: string[]) {
    const list = document.createElement("div");
    list.className = "check-list multi-select-list";
    for (const row of rows) {
      const label = document.createElement("label");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = row.id;
      checkbox.checked = chosen.includes(row.id);
      label.append(checkbox, " ", row.name);
      list.append(label);
    }
    return {
      list,
      selected: () => [...list.querySelectorAll<HTMLInputElement>("input:checked")].map(input => input.value),
    };
  }

  function individualTagPicker(row: Individual) {
    const available = catalog().tags.filter(tag => tag.eligible || row.tag_ids.includes(tag.id))
      .map(tag => ({ ...tag, name: localizedName(tag.name_en ?? tag.name, tag.name_fr, tag.name) }));
    const choices = checkList(available, row.tag_ids);
    const picker = document.createElement("details");
    picker.className = "individual-tag-picker tags";
    const summary = document.createElement("summary");
    summary.textContent = row.tag_ids.length ? t("Individual tags ({count})", { count: row.tag_ids.length }) : t("Individual tags");
    summary.append(icon("chevron-down"));
    choices.list.addEventListener("change", () => {
      void saveAttributes(row, { tag_ids: choices.selected() });
    });
    picker.append(summary, choices.list);
    return picker;
  }

  function selectBehaviors(then?: () => void) {
    const behaviors = checkList(catalog().behaviors.map(row => ({ ...row, name: localizedName(row.name_en ?? row.name, row.name_fr, row.name) })), behaviorIds);
    behaviors.list.onkeydown = event => {
      if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
      const available = [...behaviors.list.querySelectorAll<HTMLInputElement>("input")];
      const current = available.indexOf(document.activeElement as HTMLInputElement);
      const step = event.key === "ArrowDown" ? 1 : -1;
      if (available.length) available[(current + step + available.length) % available.length].focus();
      event.preventDefault();
    };
    showDialog("Select sample behaviors", [behaviors.list], then ? "Confirm behavior and advance" : "Use selected behaviors", () => {
      behaviorIds = behaviors.selected();
      if (then) then();
      else renderSampleControls();
      return true;
    });
  }

  function removeIndividual(row: Individual) {
    showDialog("Delete individual", [text("Delete individual #{number} and its Distance samples?", { number: row.individual_number })],
      "Delete individual", async () => {
        await editAndRefresh({ kind: "delete-individual", individual_id: row.id }, "Individual deleted.", true);
        return true;
      });
  }

  function drawNew() {
    if (control("add-individual").disabled || !task || !player.video.videoWidth) return;
    player.video.pause();
    anchor = { kind: "new", offset: Math.floor(player.video.currentTime * 1000) };
    renderWorkspace();
    openAddIndividualDialog();
  }

  function drawExisting(row: Individual) {
    if (busy || !player.video.videoWidth || !leaveAnchor()) return;
    activeIndividual = row.id;
    const firstSeen = row.first_seen_playback_ms ?? row.first_seen_offset_ms;
    player.seek(firstSeen / 1000);
    anchor = { kind: "existing", individual: row.id, offset: row.first_seen_offset_ms };
    dismissAnchorHint?.();
    dismissAnchorHint = showToast("Drag a new box around the individual in the animal video.", { duration: 0 });
    renderWorkspace();
  }

  function confirmAnchor() {
    const draft = anchor;
    if (!draft?.box) return;
    if (draft.kind === "existing") {
      void perform(async () => {
        const next = await postEdit({
          kind: "anchor", individual_id: draft.individual, offset_ms: draft.offset, anchor: draft.box,
        });
        anchor = undefined;
        updateTask(next);
        renderWorkspace();
        showToast("Anchor saved.", { type: "success" });
      });
      return;
    }
    const age = element("add-individual-dialog").querySelector<HTMLElement>("#add-individual-age")!;
    const sex = element("add-individual-dialog").querySelector<HTMLElement>("#add-individual-sex")!;
    const carriesInfant = element<HTMLInputElement>("add-individual-carries");
    const tagIds = [...document.querySelectorAll<HTMLInputElement>(
      "#add-individual-tags input:checked",
    )].map(input => input.value);
    void perform(async () => {
      const previous = new Set(task?.individuals.map(row => row.id));
      const next = await postEdit({
        kind: "add-individual", offset_ms: draft.offset, anchor: draft.box,
        age: age.dataset.value || null,
        sex: sex.dataset.value || null,
        create_infant: carriesInfant.checked, tag_ids: tagIds,
      });
      const createInfant = carriesInfant.checked;
      closeAddIndividualDialog();
      updateTask(next);
      activeIndividual = next.individuals.find(row => !previous.has(row.id))?.id ?? activeIndividual;
      openSample(nextUnreviewed(undefined), true);
      if (createInfant) {
        const infantId = next.individuals.find(row => row.initial_carrier_individual_id === activeIndividual)?.id;
        if (infantId) {
          carries.checked = true;
          renderInfants(infantId);
        }
      }
      showToast("Individual added.", { type: "success" });
    });
  }

  let addIndividualPlaceholder: HTMLElement | undefined;

  function closeAddIndividualDialog() {
    const dialog = document.getElementById("add-individual-dialog");
    const root = element("animal-player");
    if (addIndividualPlaceholder?.parentNode) {
      addIndividualPlaceholder.parentNode.insertBefore(root, addIndividualPlaceholder);
      addIndividualPlaceholder.remove();
    }
    addIndividualPlaceholder = undefined;
    dialog?.remove();
    anchor = undefined;
    startPoint = undefined;
    renderWorkspace();
  }

  function openAddIndividualDialog() {
    if (!task || !anchor || anchor.kind !== "new") return;
    const age = attributeSelect("Age", ages);
    const sex = attributeSelect("Sex", sexes);
    age.root.querySelector("[role=combobox]")?.setAttribute("id", "add-individual-age");
    sex.root.querySelector("[role=combobox]")?.setAttribute("id", "add-individual-sex");
    const tags = checkList(catalog().tags.filter(row => row.eligible)
      .map(tag => ({ ...tag, name: localizedName(tag.name_en ?? tag.name, tag.name_fr, tag.name) })), []);
    tags.list.id = "add-individual-tags";
    const speciesSelect = document.createElement("select");
    speciesSelect.add(new Option(speciesLabel(task), task.species_id));
    speciesSelect.disabled = true;
    const speciesField = field("Species", speciesSelect);
    const carriesInfant = document.createElement("input");
    carriesInfant.type = "checkbox";
    carriesInfant.id = "add-individual-carries";
    carriesInfant.setAttribute("aria-label", t("Carries an infant"));
    const carriesInfantField = field("Carries an infant", carriesInfant);
    const updateInfantAvailability = () => {
      carriesInfant.disabled = age.value() === "Infant";
      if (carriesInfant.disabled) carriesInfant.checked = false;
    };
    age.onChange(updateInfantAvailability);
    const attributes = document.createElement("div");
    attributes.className = "dialog-row";
    attributes.append(age.label, sex.label);
    const content = document.createElement("div");
    content.className = "add-individual-content";
    content.append(speciesField, attributes);
    if (tags.list.childElementCount) {
      const tagPicker = document.createElement("details");
      tagPicker.className = "dialog-tag-picker";
      const summary = document.createElement("summary");
      summary.textContent = t("Individual tags");
      tagPicker.append(summary, tags.list);
      content.append(tagPicker);
    }
    content.append(carriesInfantField, text("First seen at {time}", { time: timestamp(anchor.offset) }));
    const help = text("Draw a bounding box around the individual on this first-seen frame. Drag again to redraw it.");
    help.className = "hint";
    content.append(help);
    const preview = document.createElement("div");
    preview.className = "add-individual-preview";
    preview.setAttribute("aria-label", t("First-seen frame. Drag a box around the individual."));
    const root = element("animal-player");
    // Keep the animal video visible in the comparison layout while its live player
    // is shown in the modal. Moving the only player out of this grid collapses its
    // column and shifts the tracks panel upward.
    const placeholder = root.cloneNode(true) as HTMLElement;
    placeholder.removeAttribute("id");
    placeholder.setAttribute("aria-hidden", "true");
    placeholder.inert = true;
    placeholder.querySelectorAll<HTMLElement>("[id]").forEach(node => node.removeAttribute("id"));
    placeholder.querySelectorAll<HTMLButtonElement>("button").forEach(button => button.tabIndex = -1);
    const placeholderVideo = placeholder.querySelector("video");
    if (placeholderVideo) {
      const source = player.video.currentSrc || player.video.src;
      const currentTime = player.video.currentTime;
      placeholderVideo.pause();
      if (source) {
        placeholderVideo.src = source;
        placeholderVideo.addEventListener("loadedmetadata", () => {
          if (Number.isFinite(currentTime)) placeholderVideo.currentTime = currentTime;
        }, { once: true });
        placeholderVideo.load();
      }
    }
    addIndividualPlaceholder = placeholder;
    root.parentNode!.insertBefore(addIndividualPlaceholder, root);
    preview.append(root);
    const dialog = document.createElement("dialog");
    dialog.id = "add-individual-dialog";
    dialog.className = "distance-add-dialog";
    const heading = document.createElement("h2");
    heading.textContent = t("Add individual");
    const actions = document.createElement("div");
    actions.className = "dialog-actions";
    const cancel = button(t("Cancel"), closeAddIndividualDialog);
    const create = button(t("Create individual"), confirmAnchor, "primary-action");
    create.id = "add-individual-save";
    create.disabled = true;
    actions.append(cancel, create);
    dialog.append(heading, content, preview, actions);
    document.body.append(dialog);
    dialog.addEventListener("cancel", event => {
      if (busy) event.preventDefault();
      else closeAddIndividualDialog();
    });
    dialog.showModal();
    renderAnchor();
  }

  function videoRect() {
    const rect = overlay.getBoundingClientRect();
    const video = player.video;
    const display = video.getBoundingClientRect();
    const scale = Math.min(display.width / video.videoWidth, display.height / video.videoHeight);
    const width = video.videoWidth * scale;
    const height = video.videoHeight * scale;
    return { width, height, left: display.left - rect.left + (display.width - width) / 2,
      top: display.top - rect.top + (display.height - height) / 2, rect };
  }

  function anchorPoint(event: PointerEvent) {
    const { width, height, left, top, rect } = videoRect();
    const clamp = (value: number) => Math.min(1, Math.max(0, value));
    return { x: clamp((event.clientX - rect.left - left) / width), y: clamp((event.clientY - rect.top - top) / height) };
  }

  function rectangle(start: { x: number; y: number }, end: { x: number; y: number }): Anchor {
    return {
      x: Math.min(start.x, end.x), y: Math.min(start.y, end.y),
      width: Math.abs(start.x - end.x), height: Math.abs(start.y - end.y),
    };
  }

  function paintAnchor(bounds: Anchor) {
    const { width, height, left, top } = videoRect();
    box.hidden = false;
    Object.assign(box.style, {
      left: `${left + bounds.x * width}px`, top: `${top + bounds.y * height}px`,
      width: `${bounds.width * width}px`, height: `${bounds.height * height}px`,
    });
  }

  let dismissAnchorHint: (() => void) | undefined;

  function renderAnchor() {
    if (anchor?.kind !== "existing") {
      dismissAnchorHint?.();
      dismissAnchorHint = undefined;
    }
    const row = currentIndividual();
    const videoUsable = !!player.video.videoWidth;
    overlay.classList.toggle("drawing", !!anchor);
    const atAnchor = row && (row.first_seen_playback_ms ?? row.first_seen_offset_ms) / 1000;
    const visible = row && row.anchor_x !== null && row.anchor_y !== null &&
      row.anchor_width !== null && row.anchor_height !== null &&
      player.video.paused && Math.abs(player.video.currentTime - (atAnchor ?? 0)) <= 1 / (task?.fps ?? 25);
    overlay.hidden = !videoUsable || (!anchor && !visible);
    const save = document.getElementById("add-individual-save") as HTMLButtonElement | null;
    if (save) save.disabled = !anchor?.box || busy;
    if (anchor?.box) paintAnchor(anchor.box);
    else if (!anchor && visible) paintAnchor({
      x: row.anchor_x!, y: row.anchor_y!, width: row.anchor_width!, height: row.anchor_height!,
    });
    else box.hidden = true;
  }

  overlay.onpointerdown = event => {
    if (!anchor || busy || event.button !== 0) return;
    player.video.pause();
    startPoint = anchorPoint(event);
    overlay.setPointerCapture(event.pointerId);
  };
  overlay.onpointermove = event => {
    if (startPoint) paintAnchor(rectangle(startPoint, anchorPoint(event)));
  };
  overlay.onpointerup = event => {
    if (!anchor || !startPoint) return;
    const bounds = rectangle(startPoint, anchorPoint(event));
    startPoint = undefined;
    if (bounds.width > .002 && bounds.height > .002) {
      anchor.box = bounds;
      if (anchor.kind === "new") anchor.offset = Math.floor(player.video.currentTime * 1000);
      renderIndividuals();
    }
    renderAnchor();
  };
  overlay.onpointercancel = () => { startPoint = undefined; renderAnchor(); };
  new ResizeObserver(renderAnchor).observe(player.video);
  for (const name of ["seeked", "pause", "play", "loadedmetadata"]) {
    player.video.addEventListener(name, renderAnchor);
  }

  function configureDistance(distance?: number) {
    if (busy || !currentReference() || !referencePlayer.video.readyState) {
      showToast("Open a playable reference clip before adding a frame.", { type: "warning" });
      return;
    }
    const currentRef = currentReference()!;
    referencePlayer.video.pause();
    const playbackMs = referencePlayer.video.currentTime * 1000;
    const suggested = Math.floor(Math.max(
      15, ...currentRef.frames.map(frame => frame.distance_m), distance ?? 0,
    )) + 1;
    const meters = document.createElement("input");
    meters.type = "number";
    meters.min = "1";
    meters.step = "1";
    meters.required = true;
    meters.value = String(distance ?? suggested);
    showDialog("Add reference frame", [
      text("Enter a whole-meter distance, then press Enter to save the current reference frame."),
      field("Known distance (m)", meters),
    ], "Save current frame", async () => {
      if (!Number.isInteger(meters.valueAsNumber) || meters.valueAsNumber < 1) {
        throw new Error("Enter a positive whole-number distance.");
      }
      const next = await postEdit({
        kind: "reference", reference_id: currentRef.id, playback_ms: playbackMs, distance_m: meters.valueAsNumber,
      });
      updateTask(next);
      const frame = next.references.find(row => row.id === currentRef.id)?.frames.find(row =>
        row.offset_ms === Math.round(playbackMs) && row.distance_m === meters.valueAsNumber);
      if (frame) choice = referenceChoice(frame.id);
      showReference(true);
      renderWorkspace();
      showToast("Reference frame saved.", { type: "success" });
      return true;
    });
  }

  function clockDialog() {
    if (control("clock").disabled || !task) return;
    const playerRoot = document.createElement("div");
    playerRoot.className = "player clock-player";
    const surface = document.createElement("div");
    surface.className = "video-surface";
    const playback = document.createElement("video");
    playback.muted = true;
    playback.playsInline = true;
    const message = document.createElement("div");
    message.className = "media-message";
    message.hidden = true;
    surface.append(playback, message);
    playerRoot.append(surface);
    const clockPlayer = new ReviewPlayer(playerRoot, { externalImageControls: true });
    clockPlayer.fps = task.fps;
    clockPlayer.setSource(mediaUrl(task.id, task.task.video_id));

    const position = () => playback.currentTime * 1000;
    const duration = () => Number.isFinite(playback.duration)
      ? playback.duration : (task?.duration ?? 0);
    const clamp = (seconds: number) => Math.max(0, Math.min(Math.max(0, duration() - 0.001), seconds));
    const step = (frames: number) => clockPlayer.seek(clamp(
      playback.currentTime + frames / (task?.fps ?? 25),
    ));
    const initialPosition = () => clamp(duration() / 2);
    const formatCameraTime = (value: Date) => {
      const pad = (part: number) => String(part).padStart(2, "0");
      return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())} ${pad(value.getHours())}:${pad(value.getMinutes())}:${pad(value.getSeconds())}`;
    };
    const parseCameraTime = (value: string) => {
      const parsed = new Date(value.replace(" ", "T"));
      return Number.isNaN(parsed.valueOf()) ? null : parsed;
    };
    const cameraTime = document.createElement("input");
    cameraTime.type = "text";
    cameraTime.placeholder = "YYYY-MM-DD HH:mm:ss";
    cameraTime.autocomplete = "off";
    const expected = text("");
    expected.className = "clock-expected";
    const startedAt = task.review?.recorded_start ?? task.video_created_at ?? null;
    const savedAnchor = task.task.clock_anchor_playback_ms;
    const savedAnchorOffset = task.review?.clock_anchor_offset_ms;
    let lastPosition = position();
    const estimate = () => {
      if (!startedAt) return null;
      const date = parseCameraTime(startedAt);
      const elapsed = savedAnchor !== null && savedAnchorOffset != null
        ? savedAnchorOffset + position() - savedAnchor
        : position();
      return date ? new Date(date.valueOf() + elapsed) : null;
    };
    let correctionExplicit = false;
    const refreshExpected = () => {
      if (Math.abs(position() - lastPosition) > 0.0001) correctionExplicit = false;
      lastPosition = position();
      const expectedTime = estimate();
      expected.textContent = expectedTime
        ? t("Expected camera timestamp (estimate): {time}", { time: formatCameraTime(expectedTime) })
        : t("Expected camera timestamp unavailable; frame alignment is still possible.");
      if (!correctionExplicit && expectedTime) cameraTime.value = formatCameraTime(expectedTime);
    };
    cameraTime.addEventListener("input", () => { correctionExplicit = true; });
    playback.addEventListener("timeupdate", refreshExpected);
    playback.addEventListener("seeked", refreshExpected);
    playback.addEventListener("loadedmetadata", () => {
      clockPlayer.seek(initialPosition());
      refreshExpected();
    }, { once: true });

    const chooser = text("Choose even frame");
    chooser.className = "clock-chooser";
    const frameControls = document.createElement("div");
    frameControls.className = "clock-frame-controls";
    const goTo = (seconds: number) => clockPlayer.seek(clamp(seconds));
    frameControls.append(
      button(t("Opening still"), () => goTo(0)),
      button(t("Video midpoint"), () => goTo(duration() / 2)),
      ...[-20, -5, -1, 1, 5, 20].map(frames => button(
        frames > 0 ? `+${frames}` : String(frames), () => step(frames), "outline",
      )),
    );
    playback.addEventListener("keydown", event => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      step(event.key === "ArrowLeft" ? -1 : 1);
    });
    const shortcuts = text("← / → step one frame · Enter confirm using the displayed frame");
    shortcuts.className = "clock-shortcuts";
    const timestampLabel = field("Camera timestamp correction (optional)", cameraTime);
    const adjustTime = (seconds: number) => {
      const value = parseCameraTime(cameraTime.value);
      if (!value) return;
      value.setSeconds(value.getSeconds() + seconds);
      cameraTime.value = formatCameraTime(value);
      correctionExplicit = true;
    };
    const secondControls = document.createElement("div");
    secondControls.className = "clock-second-controls";
    secondControls.append(
      button("−1s", () => adjustTime(-1), "outline"),
      button("+1s", () => adjustTime(1), "outline"),
    );
    const reset = document.createElement("input");
    reset.type = "checkbox";
    const resetLabel = document.createElement("label");
    const resetCopy = document.createElement("span");
    resetCopy.textContent = t("Reset existing Distance tracks if the sampling grid changes");
    resetLabel.append(reset, " ", resetCopy);
    const timestampControls = document.createElement("div");
    timestampControls.className = "clock-timestamp-controls";
    timestampControls.append(timestampLabel, secondControls);
    const confirmedFrame = text("Frame shows an even camera second.");
    confirmedFrame.className = "clock-confirm-hint";
    const dialog = element<HTMLDialogElement>("dialog");
    dialog.classList.add("clock-dialog");
    showDialog("Align camera timestamp", [
      playerRoot, chooser, frameControls, shortcuts, timestampControls, expected,
      ...(task.review ? [resetLabel] : []), confirmedFrame,
    ], "Frame shows an even camera second.", async () => {
      await editAndRefresh({
        kind: "clock", playback_ms: position(), opening_even: false,
        camera_time: correctionExplicit ? cameraTime.value.trim() || null : null,
        reset_tracks: reset.checked,
      }, "Camera clock aligned.", true);
      return true;
    });
    element<HTMLButtonElement>("dialog-confirm").prepend(icon("clock"), " ");
    dialog.addEventListener("close", () => {
      playback.pause();
      clockPlayer.setSource(null);
      dialog.classList.remove("clock-dialog");
    }, { once: true });
  }

  function finish(absence: boolean) {
    if (!task || (absence ? control("task-absence") : control("finish")).disabled) return;
    const approved = async () => {
      const nextId = queue[queueIndex() + 1]?.id;
      const next = await postEdit({ kind: absence ? "absence" : "finish", reject_ai: absence });
      updateTask(next);
      filterQueue();
      if (nextId && queue.some(row => row.id === nextId)) await changeTask(nextId);
      else if (!queue.some(row => row.id === next.id)) await changeTask(queue[0]?.id ?? "");
      else renderWorkspace();
      rememberPosition();
      showToast(absence ? "Task completed: no target species visible." : "Task completed.", { type: "success" });
      return true;
    };
    if (absence) {
      const evidence = task.individuals.length
        ? t("Pending AI suggestions will be rejected.") : t("The task will be marked complete.");
      showDialog("No target species visible", [
        text("Record that there are no visible individuals of the target species? {evidence}", { evidence }),
      ], "Record absence", approved);
    } else void perform(async () => { await approved(); });
  }

  function bindConversion(controlId: string, mediaPlayer: ReviewPlayer, getId: () => string | undefined) {
    const convert = control(controlId);
    mediaPlayer.video.addEventListener("loadstart", () => { convert.hidden = true; });
    mediaPlayer.video.addEventListener("loadedmetadata", () => { convert.hidden = true; });
    mediaPlayer.video.addEventListener("error", () => { convert.hidden = !mediaPlayer.video.getAttribute("src"); });
    convert.onclick = () => {
      const id = getId();
      if (!id || !task) return;
      const url = mediaUrl(task.id, id);
      const previousPosition = mediaPlayer.video.currentTime;
      void perform(async () => {
        const generation = projectLoadGeneration;
        const dismiss = showToast("Converting video for browser playback…", { duration: 0 });
        try {
          const info = await request<{ fps: number | null }>(`${url}/convert`, {
            method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
          });
          assertCurrent(generation);
          if (mediaPlayer === player) {
            const updated = await read<Task>(taskUrl(task!.id));
            if (updated.revision === task?.revision) updateTask(updated);
          }
          mediaPlayer.fps = info.fps;
          mediaPlayer.setSource(`${url}?converted=${Date.now()}`);
          mediaPlayer.seek(mediaPlayer === player && offset !== null ? reviewPosition(offset) : previousPosition);
        } finally {
          dismiss();
        }
        showToast("Video converted.", { type: "success" });
      });
    };
  }

  bindConversion("convert-animal", player, () => task?.task.video_id);
  bindConversion("convert-reference", referencePlayer, () => referenceId ?? undefined);

  function toggle(id: string, target: string, className?: string) {
    const button = control(id);
    const expanded = button.getAttribute("aria-expanded") === "true";
    button.setAttribute("aria-expanded", String(!expanded));
    if (className) element("layout").classList.toggle(className, expanded);
    else element(target).hidden = expanded;
  }

  control("toggle-filters").onclick = () => toggle("toggle-filters", "filters", "filters-hidden");
  control("toggle-details").onclick = () => toggle("toggle-details", "details", "details-compact");
  control("toggle-queue").onclick = () => toggle("toggle-queue", "queue");
  control("focus").onclick = () => {
    const header = element("app-header");
    header.hidden = !header.hidden;
    control("focus").setAttribute("aria-pressed", String(header.hidden));
  };
  control("previous-task").onclick = () => moveTask(-1);
  control("next-task").onclick = () => moveTask(1);
  control("previous-sample").onclick = () => moveSample(-1);
  control("next-sample").onclick = () => moveSample(1);
  control("replay").onclick = replay;
  control("previous-reference").onclick = () => cycleReference(-1);
  control("next-reference").onclick = () => cycleReference(1);
  control("distance-up").onclick = () => moveDistance(1);
  control("distance-down").onclick = () => moveDistance(-1);
  control("not-visible").onclick = () => choose(visibilityChoice(hidden));
  control("absent").onclick = () => choose(visibilityChoice(absent));
  control("confirm-sample").onclick = confirmSample;
  control("apply-to-end").onclick = applyToEnd;
  control("behaviors").onclick = toggleBehaviorMenu;
  control("add-individual").onclick = drawNew;
  control("clock").onclick = clockDialog;
  element<HTMLButtonElement>("verify-clock").onclick = clockDialog;
  control("finish").onclick = () => finish(false);
  control("task-absence").onclick = () => finish(true);
  control("add-distance").onclick = () => configureDistance();
  control("manage-reference-frames").onclick = () => {
    const reference = currentReference();
    const activeTask = task;
    const source = referencePlayer.video.src;
    if (!reference?.frames.length || !activeTask || !source || busy) return;
    referencePlayer.video.pause();
    openReferenceEditor(reference, source, referencePlayer.fps, lookupFrame(referenceFrameId(choice))?.frame, async edit => {
      if (task !== activeTask || page.hidden) {
        throw new Error(t("Open the task again before editing its reference frames."));
      }
      const updated = await postEdit(edit);
      if (task !== activeTask || page.hidden) return;
      updateTask(updated);
      if (edit.kind === "retire-reference" && referenceFrameId(choice) === edit.frame_id) {
        const replacement = currentSample()?.display_reference_frame_id;
        choice = replacement ? referenceChoice(replacement) : null;
      }
      showReference(true);
      renderWorkspace();
      showToast(edit.kind === "retire-reference" ? "Reference frame removed." : "Reference frame position updated.", { type: "success" });
    });
  };
  control("reload").onclick = () => {
    if (!task || !leaveAnchor()) return;
    const selection = readPosition();
    void perform(async () => {
      setTask(await read<Task>(taskUrl(task!.id)), selection);
      showToast("Task and references refreshed.", { type: "success" });
    });
  };
  const stepFrames = [-50, -20, -5, -1, 1, 5, 20, 50];
  element("frame-steps").append(...stepFrames.map(step => button(step > 0 ? `+${step}` : String(step),
    () => referencePlayer.step(step))));
  for (const filter of [species, camera, statusFilter]) {
    filter.onchange = () => {
      if (!leaveAnchor()) {
        const previous = readPosition();
        if (previous) {
          species.value = previous.species;
          camera.value = previous.camera;
          statusFilter.value = previous.status;
        }
        return;
      }
      filterQueue();
      void perform(async () => {
        await changeTask(queue.find(row => row.id === task?.id)?.id ?? queue[0]?.id ?? "");
      });
    };
  }
  tasks.onchange = () => navigateTask(tasks.value);
  position.onchange = () => navigateTask(queue[Number(position.value)]?.id ?? "");
  carries.onchange = () => renderInfants();
  document.addEventListener("keydown", event => {
    if (event.defaultPrevented || page.hidden || document.querySelector("dialog[open]")) return;
    const target = event.target;
    if (!(target instanceof HTMLElement) || event.repeat || event.isComposing || event.altKey || event.metaKey ||
        target.closest("input, textarea, select, [contenteditable], dialog")) return;
    const focusedPlayer = target.closest("#animal-player") ? player :
      target.closest("#reference-player") ? referencePlayer : null;
    if (focusedPlayer && focusedPlayer.handleKey(event)) return;
    if (event.key === "Escape" && anchor && !busy) {
      anchor = undefined;
      renderWorkspace();
      return;
    }
    if (event.key === "Escape" && focusedPlayer) {
      focusedPlayer.video.closest(".player")?.querySelector<HTMLButtonElement>("button")?.focus();
      return;
    }
    if (event.key === "Tab" && focusedPlayer && target.classList.contains("player") &&
        !event.ctrlKey && (task?.references.length ?? 0) > 1) {
      cycleReference(event.shiftKey ? -1 : 1);
      event.preventDefault();
      return;
    }
    if (target.closest("button") && (event.key === "Enter" || event.key === " ")) return;
    if (event.ctrlKey) {
      if (event.key === "Enter") {
        event.preventDefault();
        control("apply-to-end").click();
      }
      return;
    }
    if (event.shiftKey || !task || busy) return;
    const actions: Record<string, () => void> = {
      arrowleft: () => moveSample(-1), arrowright: () => moveSample(1),
      arrowup: () => control("distance-up").click(), arrowdown: () => control("distance-down").click(),
      enter: () => control(task?.review ? "confirm-sample" : "clock").click(),
      a: () => control("add-individual").click(), n: () => moveTask(1), p: () => moveTask(-1), r: replay,
      j: () => cycleIndividual(1), k: () => cycleIndividual(-1),
    };
    const action = actions[event.key.toLowerCase()];
    if (action) {
      event.preventDefault();
      action();
    }
  });

  function cycleIndividual(delta: number) {
    const list = task?.individuals ?? [];
    if (!list.length) return;
    const current = list.findIndex(row => row.id === activeIndividual);
    selectIndividual(list[(current + delta + list.length) % list.length].id);
  }

  function assertCurrent(generation: number) {
    if (generation !== projectLoadGeneration || page.hidden) {
      throw new DOMException("Distance Review was closed.", "AbortError");
    }
  }

  async function read<T>(url: string): Promise<T> {
    const generation = projectLoadGeneration;
    const result = await request<T>(url, { signal: requests.signal });
    assertCurrent(generation);
    return result;
  }

  function close() {
    if (page.hidden) return;
    ++projectLoadGeneration;
    requests.abort();
    requests = new AbortController();
    page.hidden = true;
    busy = false;
    if (addIndividualPlaceholder) closeAddIndividualDialog();
    closeBehaviorMenu();
    dismissAnchorHint?.();
    player.setSource(null);
    referencePlayer.setSource(null);
    element("app-header").hidden = false;
    control("focus").setAttribute("aria-pressed", "false");
  }

  return { open, close, canLeave: leaveAnchor };
}
