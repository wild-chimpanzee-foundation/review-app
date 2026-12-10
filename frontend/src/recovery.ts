import { showToast, showErrorToast } from "./shared/toast";
import "./shared/style.css";
import { request } from "./shared/http";
import { canRestoreBackup, listBackups, restoreBackup, restoreBackupFile } from "./features/settings/backup-api";

const backups = document.querySelector<HTMLElement>("#recovery-backups")!;
const upload = document.querySelector<HTMLInputElement>("#recovery-upload")!;
const reset = document.querySelector<HTMLButtonElement>("#recovery-reset")!;
const headers = { "X-Review-Recovery": "1" };
const disabledBackups = new Set<HTMLButtonElement>();
let busy = false;

function setBusy(value: boolean) {
  busy = value;
  for (const button of backups.querySelectorAll("button")) {
    button.disabled = value || disabledBackups.has(button);
  }
  upload.disabled = reset.disabled = value;
}

async function recover(message: string, operation: () => Promise<unknown>) {
  if (busy || !window.confirm(message)) return;
  setBusy(true);
  const dismiss = showToast("Recovering the database…", { duration: 0 });
  try {
    await operation();
    window.location.replace("/");
  } catch (reason) {
    showErrorToast(reason);
    setBusy(false);
  } finally {
    dismiss();
  }
}

async function showBackups() {
  try {
    const entries = await listBackups();
    if (!entries.length) backups.textContent = "No local backups are available.";
    for (const entry of entries) {
      const row = document.createElement("div");
      row.className = "project-row";
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = `${entry.name} · ${entry.size_mb.toFixed(1)} MB`;
      if (!canRestoreBackup(entry)) {
        button.textContent += ` · Newer schema (v${entry.schema_version})`;
        disabledBackups.add(button);
      }
      button.onclick = () => void recover(
        `Replace the current database with ${entry.name}?`,
        () => restoreBackup(entry.name, headers),
      );
      row.append(button);
      backups.append(row);
    }
    setBusy(busy);
  } catch (reason) {
    backups.textContent = reason instanceof Error ? reason.message : String(reason);
  }
}

upload.onchange = () => {
  const file = upload.files?.[0];
  upload.value = "";
  if (file) void recover(`Replace the current database with ${file.name}?`,
    () => restoreBackupFile(file, headers));
};

reset.onclick = () => void recover(
  "Replace the current database with an empty one?",
  () => request("/api/recovery/reset", { method: "POST", headers }),
);

void showBackups();
