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

export async function downloadFile(url: string, init?: RequestInit): Promise<void> {
  const response = await fetchResponse(url, init);
  const disposition = response.headers.get("content-disposition") ?? "";
  const filename = disposition.match(/filename\*=UTF-8''([^;]+)|filename="?([^";]+)"?/i);
  const anchor = document.createElement("a");
  anchor.download = filename?.[1] ? decodeURIComponent(filename[1]) : filename?.[2] ?? "download";
  const blob = await response.blob();
  init?.signal?.throwIfAborted();
  const objectUrl = URL.createObjectURL(blob);
  anchor.href = objectUrl;
  anchor.click();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}
