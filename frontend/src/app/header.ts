import { getLanguage, setLanguage } from "../shared/i18n";

const header = document.querySelector<HTMLElement>("#app-header")!;
const account = header.querySelector<HTMLDetailsElement>("#account-controls")!;
const languageSelect = header.querySelector<HTMLSelectElement>("#profile-language")!;
languageSelect.value = getLanguage();
languageSelect.onchange = () => setLanguage(languageSelect.value);
document.addEventListener("review-language-change", () => { languageSelect.value = getLanguage(); });

new ResizeObserver(() => {
  document.body.style.setProperty("--app-header-height", `${header.offsetHeight}px`);
}).observe(header);

document.addEventListener("click", event => {
  const target = event.target as Node;
  if (!account.contains(target) || (event.target as Element).closest("button")) {
    account.open = false;
  }
});
