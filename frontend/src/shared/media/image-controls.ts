import { hydrateIcons } from "../lucide";

export function updateRangeFill(range: HTMLInputElement): void {
  const minimum = Number(range.min);
  const span = Number(range.max) - minimum;
  range.style.setProperty("--filled", `${span > 0 ? 100 * (range.valueAsNumber - minimum) / span : 0}%`);
}

export function createImageControls(video: HTMLVideoElement, resetZoom: () => void) {
  const element = document.createElement("div");
  element.className = "player-image-controls";
  element.innerHTML = `
    <label><span data-lucide="sun" aria-hidden="true"></span><input type="range" min=".5" max="2" step=".01" value="1" aria-label="Brightness"><output>1.00</output></label>
    <label><span data-lucide="contrast" aria-hidden="true"></span><input type="range" min=".5" max="2" step=".01" value="1" aria-label="Contrast"><output>1.00</output></label>
    <div><button type="button">Reset Filters</button> <button type="button">Reset Zoom</button></div>`;
  hydrateIcons(element);
  const [brightness, contrast] = element.querySelectorAll("input");
  const [brightnessLabel, contrastLabel] = element.querySelectorAll("output");
  const [resetFiltersButton, resetZoomButton] = element.querySelectorAll("button");

  function apply() {
    brightnessLabel.value = brightness.valueAsNumber.toFixed(2);
    contrastLabel.value = contrast.valueAsNumber.toFixed(2);
    video.style.filter = `brightness(${brightness.value}) contrast(${contrast.value})`;
    [brightness, contrast].forEach(updateRangeFill);
  }

  function reset() {
    brightness.value = contrast.value = "1";
    apply();
  }

  brightness.oninput = contrast.oninput = apply;
  resetFiltersButton.onclick = reset;
  resetZoomButton.onclick = resetZoom;
  apply();
  return {
    element,
    reset,
    adjust(key: string) {
      const input = key === "[" || key === "]" ? brightness : contrast;
      input.valueAsNumber += key === "[" || key === "{" ? -.05 : .05;
      apply();
    },
  };
}
