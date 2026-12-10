import { t, translateDom } from "./i18n";
import { showToast } from "./toast";

const dialog = document.querySelector<HTMLDialogElement>("#dialog")!;
const form = document.querySelector<HTMLFormElement>("#dialog-form")!;
const title = document.querySelector<HTMLElement>("#dialog-title")!;
const fields = document.querySelector<HTMLElement>("#dialog-fields")!;
const cancel = document.querySelector<HTMLButtonElement>("#dialog-cancel")!;
const confirm = document.querySelector<HTMLButtonElement>("#dialog-confirm")!;

let submit: (() => boolean | Promise<boolean>) | undefined;
let dismissError: (() => void) | undefined;

export function text(content: string, values: Record<string, string | number> = {}): HTMLParagraphElement {
  const paragraph = document.createElement("p");
  paragraph.dataset.i18n = content;
  if (Object.keys(values).length) paragraph.dataset.i18nValues = JSON.stringify(values);
  paragraph.textContent = t(content, values);
  return paragraph;
}

export function field(caption: string, input: HTMLElement): HTMLLabelElement {
  const label = document.createElement("label");
  label.className = "dialog-field";
  const captionNode = document.createElement("span");
  captionNode.dataset.i18n = caption;
  captionNode.textContent = t(caption);
  label.append(captionNode, input);
  return label;
}

export function showDialog(
  heading: string,
  contents: HTMLElement[],
  action: string,
  onConfirm: () => boolean | Promise<boolean>,
) {
  title.dataset.i18n = heading;
  title.textContent = t(heading);
  fields.replaceChildren(...contents);
  dismissError?.();
  confirm.dataset.i18n = action;
  confirm.textContent = t(action);
  submit = onConfirm;
  confirm.disabled = cancel.disabled = false;
  dialog.showModal();
}

document.addEventListener("review-language-change", () => translateDom(dialog));

cancel.onclick = () => dialog.close();
dialog.addEventListener("close", () => {
  if (dialog.open) return;
  submit = undefined;
  dismissError?.();
});
dialog.addEventListener("cancel", event => {
  if (confirm.disabled) event.preventDefault();
});
form.onsubmit = async event => {
  event.preventDefault();
  if (!submit || confirm.disabled) return;
  const action = submit;
  confirm.disabled = cancel.disabled = true;
  dismissError?.();
  try {
    if (await action() && submit === action) dialog.close();
  } catch (reason) {
    if (dialog.open && submit === action) {
      dismissError = showToast(reason instanceof Error ? reason.message : String(reason), { type: "error" });
    }
  } finally {
    if (submit === action) confirm.disabled = cancel.disabled = false;
  }
};
