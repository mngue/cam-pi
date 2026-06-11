export class ApiError extends Error {
  status: number;
  payload: unknown;

  constructor(status: number, payload: unknown, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
  }
}

type JsonBody =
  | Record<string, unknown>
  | unknown[]
  | string
  | number
  | boolean
  | null;

interface RequestJsonOptions extends Omit<RequestInit, "body"> {
  body?: JsonBody;
}

function messageFromPayload(payload: unknown, fallback: string): string {
  if (payload && typeof payload === "object") {
    const data = payload as {
      message?: unknown;
      error?: unknown;
      detail?: unknown;
    };
    if (typeof data.message === "string") return data.message;
    if (typeof data.error === "string") return data.error;
    if (typeof data.detail === "string") return data.detail;
  }
  if (typeof payload === "string" && payload) return payload;
  return fallback;
}

async function parseResponsePayload(response: Response): Promise<unknown> {
  const contentType = response.headers.get("content-type") ?? "";
  const text = await response.text().catch(() => "");

  if (!text) return "";
  if (!contentType.includes("application/json")) return text;

  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

export function buildUrl(baseUrl: string, path: string): string {
  const normalizedBase = baseUrl.replace(/\/+$/, "");
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  if (!normalizedBase) return normalizedPath;
  return `${normalizedBase}${normalizedPath}`;
}

export async function requestJson<T>(
  baseUrl: string,
  path: string,
  options: RequestJsonOptions = {},
): Promise<T> {
  const { body, headers, ...init } = options;
  const requestHeaders = new Headers(headers);
  const requestInit: RequestInit = { ...init, headers: requestHeaders };

  if (body !== undefined) {
    if (!requestHeaders.has("Content-Type")) {
      requestHeaders.set("Content-Type", "application/json");
    }
    requestInit.body = typeof body === "string" ? body : JSON.stringify(body);
  }

  const response = await fetch(buildUrl(baseUrl, path), requestInit);
  const payload = await parseResponsePayload(response);

  if (!response.ok) {
    throw new ApiError(
      response.status,
      payload,
      messageFromPayload(
        payload,
        response.statusText || `Request failed with ${response.status}`,
      ),
    );
  }

  return payload as T;
}
