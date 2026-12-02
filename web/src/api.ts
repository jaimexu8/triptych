export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly response: Response,
    detail: string | null,
  ) {
    super(detail ?? `request failed with ${String(status)}`);
  }
}

async function readDetail(response: Response): Promise<string | null> {
  try {
    const body = (await response.clone().json()) as { detail?: unknown };
    return typeof body.detail === "string" ? body.detail : null;
  } catch {
    return null;
  }
}

class LockedError extends Error {}

let lockedHandler: () => void = () => undefined;

export function onLocked(handler: () => void): void {
  lockedHandler = handler;
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(path, { credentials: "same-origin", ...init });
  if (response.status === 423) {
    lockedHandler();
    throw new LockedError("locked");
  }
  if (!response.ok) throw new ApiError(response.status, response, await readDetail(response));
  return response;
}

export async function getJson<T>(path: string, params?: Record<string, string | number | boolean | null>): Promise<T> {
  const query = params ? toQuery(params) : "";
  const response = await request(query ? `${path}?${query}` : path);
  return (await response.json()) as T;
}

export async function send<T = undefined>(method: "POST" | "PUT" | "PATCH" | "DELETE", path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method };
  if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { "Content-Type": "application/json" };
  }
  const response = await request(path, init);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export function toQuery(params: Record<string, string | number | boolean | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null) search.set(key, String(value));
  }
  return search.toString();
}

export async function postBytes<T>(path: string, params: Record<string, string | number | null>, body: Blob): Promise<T> {
  const query = toQuery(params);
  const response = await request(query ? `${path}?${query}` : path, {
    method: "POST",
    body,
    headers: { "Content-Type": "application/octet-stream" },
  });
  return (await response.json()) as T;
}
