import { t } from "./i18n";
import { icon } from "./lucide";
import "./toast.css";

type ToastType = "info" | "success" | "warning" | "error";
type ToastOptions = {
  type?: ToastType;
  values?: Record<string, string | number>;
  duration?: number;
  signal?: AbortSignal;
};

const icons = { info: "info", success: "check", warning: "triangle-alert", error: "triangle-alert" };
const durations = { info: 6000, success: 6000, warning: 8000, error: 0 };
const stack = document.createElement("section");
stack.className = "toast-stack";
stack.popover = "manual";

const polite = document.createElement("div");
polite.className = "toast-announcement";
polite.setAttribute("role", "status");
const assertive = document.createElement("div");
assertive.className = "toast-announcement";
assertive.setAttribute("role", "alert");
stack.append(polite, assertive);

const visible = new Set<() => void>();

function placeStack() {
  if (!visible.size) return;
  const modal = document.activeElement?.closest("dialog:modal")
    ?? [...document.querySelectorAll("dialog:modal")].at(-1);
  const parent = modal ?? document.fullscreenElement ?? document.body;
  if (stack.parentElement !== parent) {
    // The active modal makes elements outside it inert, including popovers.
    if (stack.matches(":popover-open")) stack.hidePopover();
    parent.append(stack);
  }
  if (!stack.matches(":popover-open")) stack.showPopover();
}

document.addEventListener("focusin", placeStack);
document.addEventListener("fullscreenchange", placeStack);
new MutationObserver(records => {
  if (visible.size && (!stack.isConnected || records.some(record => record.target instanceof HTMLDialogElement))) {
    placeStack();
  }
}).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["open"] });

/** Show a translated notification and return a function that dismisses it. A duration of zero keeps it open. */
export function showToast(message: string, options: ToastOptions = {}): () => void {
  const { type = "info", values, duration = durations[type], signal } = options;
  if (!message || signal?.aborted) return () => {};

  const toast = document.createElement("div");
  toast.className = "toast";
  toast.dataset.type = type;
  const label = document.createElement("span");
  label.className = "toast-message";
  label.dataset.i18n = message;
  if (values) label.dataset.i18nValues = JSON.stringify(values);
  label.textContent = t(message, values);
  const close = document.createElement("button");
  close.type = "button";
  close.className = "toast-dismiss flat";
  close.dataset.i18nAriaLabel = "Dismiss";
  close.setAttribute("aria-label", t("Dismiss"));
  close.append(icon("x"));
  toast.append(icon(icons[type]), label, close);

  const announcement = document.createElement("span");
  let timer: number | undefined;
  function dismiss() {
    if (!visible.delete(dismiss)) return;
    window.clearTimeout(timer);
    toast.remove();
    announcement.remove();
    signal?.removeEventListener("abort", dismiss);
    if (!visible.size && stack.matches(":popover-open")) stack.hidePopover();
  }
  function startTimer() {
    window.clearTimeout(timer);
    if (duration && !toast.matches(":hover, :focus-within")) {
      timer = window.setTimeout(dismiss, duration);
    }
  }
  close.onclick = dismiss;
  toast.addEventListener("pointerenter", () => window.clearTimeout(timer));
  toast.addEventListener("focusin", () => window.clearTimeout(timer));
  toast.addEventListener("pointerleave", startTimer);
  toast.addEventListener("focusout", () => queueMicrotask(startTimer));
  signal?.addEventListener("abort", dismiss, { once: true });

  visible.add(dismiss);
  stack.append(toast);
  placeStack();
  if (visible.size > 4) visible.values().next().value?.();
  startTimer();
  requestAnimationFrame(() => {
    if (!visible.has(dismiss)) return;
    announcement.textContent = label.textContent;
    (type === "error" ? assertive : polite).append(announcement);
  });
  return dismiss;
}

export function showErrorToast(error: unknown): void {
  showToast(error instanceof Error ? error.message : String(error), { type: "error" });
}
