export type Named = { id: string; name: string };

export function element<T extends HTMLElement = HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

export function control(id: string): HTMLButtonElement {
  return element<HTMLButtonElement>(id);
}

export function options(select: HTMLSelectElement, rows: Named[], fallback?: Named) {
  const previous = select.value;
  select.replaceChildren(...(fallback ? [fallback, ...rows] : rows).map(
    row => new Option(row.name, row.id),
  ));
  if (rows.some(row => row.id === previous)) select.value = previous;
}
