async function fetchResponse(url: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(url, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    if (response.status === 401) window.dispatchEvent(new Event("auth-required"));
    throw new Error(typeof body?.detail === "string" ? body.detail : "The request was rejected.");
  }
  return response;
}

export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  return (await fetchResponse(url, init)).json();
}

export type UploadFields = Record<string, string | readonly string[]>;

type UploadOptions = {
  fields?: UploadFields;
  headers?: HeadersInit;
  signal?: AbortSignal;
  textField?: string;
};

export async function uploadFile<T>(
  url: string, file: File, { fields = {}, headers, signal, textField }: UploadOptions = {},
): Promise<T> {
  if (textField) {
    const requestHeaders = new Headers(headers);
    requestHeaders.set("Content-Type", "application/json");
    const contents = await file.text();
    signal?.throwIfAborted();
    return request(url, {
      method: "POST", headers: requestHeaders, signal,
      body: JSON.stringify({ ...fields, [textField]: contents }),
    });
  }

  const body = new FormData();
  body.set("file", file);
  for (const [name, value] of Object.entries(fields)) {
    for (const item of typeof value === "string" ? [value] : value) body.append(name, item);
  }
  return request(url, { method: "POST", headers, body, signal });
}

export async function downloadFile(url: string, init?: RequestInit): Promise<void> {
  const response = await fetchResponse(url, init);
  const disposition = response.headers.get("content-disposition") ?? "";
  const filename = disposition.match(/filename\*=UTF-8''([^;]+)|filename="?([^";]+)"?/i);
  const blob = await response.blob();
  init?.signal?.throwIfAborted();
  downloadBlob(blob, filename?.[1] ? decodeURIComponent(filename[1]) : filename?.[2] ?? "download");
}

export function downloadBlob(blob: Blob, filename: string): void {
  const anchor = document.createElement("a");
  anchor.download = filename;
  const objectUrl = URL.createObjectURL(blob);
  anchor.href = objectUrl;
  clickDownloadLink(anchor);
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}

function clickDownloadLink(anchor: HTMLAnchorElement): void {
  // Attach the link before clicking it for browser compatibility.
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
}
