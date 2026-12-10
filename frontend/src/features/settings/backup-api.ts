import { downloadFile, request } from "../../shared/http";

/** A backup entry returned by /api/settings/backups. */
export type BackupInfo = {
  name: string;
  timestamp: string;
  size_mb: number;
  schema_version: number | null;
  compatible: boolean;
};

/** Use the server's schema compatibility decision anywhere a restore is offered. */
export function canRestoreBackup(backup: BackupInfo): boolean {
  return backup.compatible;
}

export function listBackups(): Promise<BackupInfo[]> {
  return request("/api/settings/backups");
}

export function downloadBackup(): Promise<void> {
  return downloadFile("/api/settings/backup", { method: "POST" });
}

export function restoreBackup(name: string, headers?: Record<string, string>): Promise<{ ok: boolean }> {
  return request("/api/settings/restore", {
    method: "POST",
    headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
}

export function restoreBackupFile(file: File, headers?: Record<string, string>): Promise<{ ok: boolean }> {
  const data = new FormData();
  data.append("file", file);
  return request("/api/settings/restore-upload", { method: "POST", headers, body: data });
}
