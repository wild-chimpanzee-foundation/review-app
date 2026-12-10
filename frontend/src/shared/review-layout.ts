import { t, translateDom } from "./i18n";
import { hydrateIcons, icon } from "./lucide";
import "./review-layout.css";

const panelClasses = {
  filters: "filters-hidden",
  navigation: "navigation-hidden",
  details: "details-compact",
} as const;

export function bindReviewLayout(page: HTMLElement) {
  const toolbar = page.querySelector<HTMLElement>(".review-toolbar")!;
  const template = document.querySelector<HTMLTemplateElement>("#review-layout-controls")!;
  toolbar.append(template.content.cloneNode(true));

  const panels = Object.entries(panelClasses).flatMap(([name, className]) => {
    const button = toolbar.querySelector<HTMLButtonElement>(`[data-review-panel="${name}"]`)!;
    const target = page.querySelector<HTMLElement>(`.review-${name === "navigation" ? "queue" : name}`);
    if (!target || (name === "details" && !target.matches("[data-compact-details]"))) {
      button.remove();
      return [];
    }

    button.setAttribute("aria-controls", target.id);
    const expanded = () => !page.classList.contains(className);
    const setExpanded = (visible: boolean) => {
      page.classList.toggle(className, !visible);
      button.setAttribute("aria-expanded", String(visible));
    };
    setExpanded(expanded());
    button.onclick = () => setExpanded(!expanded());
    return [{ expanded, setExpanded }];
  });

  hydrateIcons(toolbar);
  translateDom(toolbar);

  const focusButton = toolbar.querySelector<HTMLButtonElement>("[data-review-focus]")!;
  const focusLabel = focusButton.querySelector<HTMLElement>("[data-i18n]")!;
  const root = document.documentElement;
  let beforeFocus: boolean[] | undefined;
  let ownsFullscreen = false;

  function renderFocus() {
    const focused = beforeFocus !== undefined;
    page.classList.toggle("review-focused", focused);
    focusButton.setAttribute("aria-pressed", String(focused));
    focusLabel.dataset.i18n = focused ? "Exit Focus" : "Focus";
    focusLabel.textContent = t(focusLabel.dataset.i18n);
    focusButton.querySelector("[data-lucide]")!.replaceWith(icon(focused ? "minimize" : "maximize"));
  }

  function exitFocus() {
    if (!beforeFocus) return;
    const visibility = beforeFocus;
    beforeFocus = undefined;
    panels.forEach((panel, index) => panel.setExpanded(visibility[index]));
    renderFocus();
    if (ownsFullscreen && document.fullscreenElement === root) {
      void document.exitFullscreen().catch(() => undefined);
    }
    ownsFullscreen = false;
  }

  focusButton.onclick = () => {
    if (beforeFocus) {
      exitFocus();
      return;
    }
    const visibility = panels.map(panel => panel.expanded());
    beforeFocus = visibility;
    panels.forEach(panel => panel.setExpanded(false));
    renderFocus();

    if (!document.fullscreenElement && document.fullscreenEnabled) {
      void root.requestFullscreen().then(() => {
        if (beforeFocus === visibility) ownsFullscreen = true;
        else if (!beforeFocus && document.fullscreenElement === root) {
          void document.exitFullscreen().catch(() => undefined);
        }
      }).catch(() => undefined);
    }
  };

  document.addEventListener("fullscreenchange", () => {
    if (ownsFullscreen && !document.fullscreenElement) exitFocus();
  });

  const filterBadge = toolbar.querySelector<HTMLElement>(".review-filter-count")!;
  const filterCountLabel = toolbar.querySelector<HTMLElement>(".review-visually-hidden")!;
  function setFilterCount(count: number) {
    filterBadge.textContent = String(count);
    filterBadge.hidden = filterCountLabel.hidden = count === 0;
    filterCountLabel.dataset.i18n = count === 1 ? "{count} active filter" : "{count} active filters";
    filterCountLabel.dataset.i18nValues = JSON.stringify({ count });
    filterCountLabel.textContent = t(filterCountLabel.dataset.i18n, { count });
  }

  return { exitFocus, setFilterCount };
}
