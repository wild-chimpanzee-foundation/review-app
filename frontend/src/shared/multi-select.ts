import { t } from "./i18n";

type PickerOptions = { host?: HTMLElement };

/** Replaces modifier-key multi-select interaction with a searchable checkbox picker. */
export function enhanceMultiSelect(select: HTMLSelectElement, options: PickerOptions = {}) {
  const control = document.createElement("div");
  control.className = "multi-select-control";
  const lifecycle = new AbortController();
  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.className = "multi-select-trigger";
  trigger.setAttribute("aria-haspopup", "dialog");
  const accessibleName = select.getAttribute("aria-label")
    || select.closest("label")?.querySelector("span")?.textContent?.trim()
    || t("Choose options");
  const popup = document.createElement("div");
  popup.className = "multi-select-popup";
  popup.setAttribute("role", "dialog");
  popup.setAttribute("aria-label", t("Multi-select options"));
  popup.hidden = true;
  const search = document.createElement("input");
  search.type = "search";
  search.className = "multi-select-search";
  search.placeholder = t("Search options…");
  search.setAttribute("aria-label", t("Search options…"));
  const actions = document.createElement("div");
  actions.className = "multi-select-actions";
  const all = document.createElement("button");
  all.type = "button";
  all.className = "flat";
  const clear = document.createElement("button");
  clear.type = "button";
  clear.className = "flat";
  const list = document.createElement("div");
  list.className = "multi-select-options";
  list.setAttribute("role", "group");
  actions.append(all, clear);
  popup.append(search, actions, list);
  control.append(trigger, popup);

  if (options.host) {
    options.host.replaceChildren(control, select);
    options.host.classList.add("multi-select-host");
  } else {
    select.replaceWith(control);
    control.append(select);
  }
  select.hidden = true;

  function filteredOptions() {
    const needle = search.value.trim().toLocaleLowerCase();
    return [...select.options].filter(option => option.text.toLocaleLowerCase().includes(needle));
  }

  function refresh() {
    const choices = [...select.options];
    const selected = choices.filter(option => option.selected).length;
    search.placeholder = t("Search options…");
    search.setAttribute("aria-label", t("Search options…"));
    popup.setAttribute("aria-label", t("Multi-select options"));
    trigger.textContent = selected === choices.length && choices.length
      ? t("All {count} selected", { count: selected })
      : t("{count} selected", { count: selected });
    trigger.setAttribute("aria-label", `${accessibleName}: ${trigger.textContent}`);
    trigger.disabled = select.disabled;
    all.textContent = t("Select all shown");
    clear.textContent = t("Clear selection");
    const visible = filteredOptions();
    all.disabled = !visible.length || visible.every(option => option.selected);
    clear.disabled = selected === 0;
    const focusedValue = list.contains(document.activeElement)
      ? (document.activeElement as HTMLInputElement).dataset.value
      : undefined;
    list.replaceChildren(...visible.map(option => {
        const label = document.createElement("label");
        label.className = "multi-select-option";
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.dataset.value = option.value;
        checkbox.checked = option.selected;
        checkbox.disabled = select.disabled || option.disabled;
        checkbox.onchange = () => {
          option.selected = checkbox.checked;
          select.dispatchEvent(new Event("change", { bubbles: true }));
        };
        label.append(checkbox, document.createTextNode(option.label));
        return label;
    }));
    if (focusedValue !== undefined) {
      [...list.querySelectorAll<HTMLInputElement>("input")]
        .find(input => input.dataset.value === focusedValue)?.focus();
    }
  }

  function setOpen(open: boolean) {
    popup.hidden = !open;
    trigger.setAttribute("aria-expanded", String(open));
    control.classList.toggle("open", open);
    if (open) search.focus();
  }

  trigger.setAttribute("aria-expanded", "false");
  trigger.onclick = () => setOpen(popup.hidden);
  search.oninput = refresh;
  all.onclick = () => {
    for (const option of filteredOptions()) option.selected = true;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  };
  clear.onclick = () => {
    for (const option of select.options) option.selected = false;
    select.dispatchEvent(new Event("change", { bubbles: true }));
  };
  select.addEventListener("change", refresh);
  select.addEventListener("input", refresh);
  document.addEventListener("click", event => {
    if (!control.contains(event.target as Node)) setOpen(false);
  }, { signal: lifecycle.signal });
  control.addEventListener("keydown", event => {
    if (event.key === "Escape" && !popup.hidden) {
      setOpen(false);
      trigger.focus();
    }
  });
  document.addEventListener("review-language-change", refresh, { signal: lifecycle.signal });
  const observer = new MutationObserver(refresh);
  observer.observe(select, { childList: true, attributes: true, attributeFilter: ["disabled"] });
  refresh();
  return { refresh, close: () => { observer.disconnect(); lifecycle.abort(); setOpen(false); } };
}
