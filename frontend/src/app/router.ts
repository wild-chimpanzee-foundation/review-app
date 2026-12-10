import type { SpeciesReviewOpenOptions } from "../features/species-review/page";

export type Route =
  | { page: "/" | "/overview" | "/settings" | "/setup" }
  | { page: "/review"; review?: SpeciesReviewOpenOptions }
  | { page: "/distance-review"; task?: string; targetSpecies?: string }
  | { page: "/deployments"; deployment?: string; reviewReferences?: boolean }
  | { page: "/data-assignments"; area?: string };

export function readRoute(url = new URL(location.href)): Route {
  const params = url.searchParams;
  const value = (key: string) => params.get(key) ?? undefined;
  switch (url.pathname) {
    case "/review": {
      const preset = value("preset");
      return {
        page: "/review",
        review: {
          video: value("v"),
          deployment: value("deployment"),
          species: value("species"),
          annotator: value("annotator"),
          preset: preset === "unannotated" || preset === "review-later" ? preset : undefined,
        },
      };
    }
    case "/distance-review":
      return { page: "/distance-review", task: value("task") };
    case "/deployments":
      return { page: "/deployments", deployment: value("deployment"), reviewReferences: value("review") === "references" };
    case "/distribution":
      return { page: "/data-assignments", area: "assignments" };
    case "/data-assignments":
      return { page: "/data-assignments", area: value("area") };
    case "/overview":
    case "/settings":
    case "/setup":
      return { page: url.pathname };
    default:
      return { page: "/" };
  }
}

function address(route: Route): string {
  const params = new URLSearchParams();
  const add = (name: string, value?: string) => { if (value) params.set(name, value); };
  switch (route.page) {
    case "/review":
      add("v", route.review?.video);
      add("deployment", route.review?.deployment);
      add("species", route.review?.species);
      add("annotator", route.review?.annotator);
      add("preset", route.review?.preset);
      break;
    case "/distance-review":
      add("task", route.task);
      break;
    case "/deployments":
      add("deployment", route.deployment);
      if (route.reviewReferences) add("review", "references");
      break;
    case "/data-assignments":
      add("area", route.area);
      break;
  }
  return params.size ? `${route.page}?${params}` : route.page;
}

export function setupRouter(showPage: (route: Route) => void, canLeave: () => boolean) {
  function write(route: Route, mode: "push" | "replace") {
    const next = address(route);
    if (location.pathname + location.search === next) return;
    if (mode === "push") history.pushState(null, "", next);
    else history.replaceState(null, "", next);
  }

  window.addEventListener("popstate", () => {
    const route = readRoute();
    if (location.pathname === "/distribution") write(route, "replace");
    showPage(route);
  });

  function open(route: Route) {
    if (!canLeave()) return;
    write(route, "push");
    showPage(route);
  }

  return {
    open,
    link(route: Route) {
      const anchor = document.createElement("a");
      anchor.href = address(route);
      anchor.onclick = event => {
        if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
        event.preventDefault();
        open(route);
      };
      return anchor;
    },
    replace(route: Route) {
      write(route, "replace");
      showPage(route);
    },
    update(route: Route) {
      write(route, "replace");
    },
  };
}
