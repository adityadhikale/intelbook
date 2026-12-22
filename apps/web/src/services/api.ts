// The one HTTP client (PLAN.md §19.3). Every call goes to the FastAPI backend under
// /api/v1/intelbook, same origin (Next.js rewrites /api to the API in development; the host
// does the same in deployment), so the refresh cookie stays first-party.
import axios, { AxiosError, type AxiosRequestConfig, type InternalAxiosRequestConfig } from "axios";

import { refreshSession, sessionExpired } from "@/lib/session";
import { useAuthStore } from "@/stores/authStore";

export const API_ORIGIN = process.env.NEXT_PUBLIC_API_BASE ?? "";
export const API_PREFIX = "/api/v1/intelbook";

/** Refresh this long before the access token expires (PLAN.md M1: 30 s). */
export const REFRESH_LEAD_MS = 30_000;

export interface FieldError {
  code?: string | null;
  field?: string | null;
  detail?: string | null;
}

/** A refused or failed request, with the envelope's message and error list. */
export class ApiError extends Error {
  readonly status: number;
  readonly errors: FieldError[];
  readonly requestId: string | null;

  constructor(message: string, status: number, errors: FieldError[] = [], requestId: string | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.errors = errors;
    this.requestId = requestId;
  }

  /** The first error code, e.g. "MFA_REQUIRED". */
  get code(): string | undefined {
    return this.errors[0]?.code ?? undefined;
  }
}

interface ErrorEnvelope {
  isSuccess?: boolean;
  message?: string;
  errors?: FieldError[];
}

type TrackedConfig = InternalAxiosRequestConfig & { _bearer?: boolean; _retried?: boolean };

export function newRequestId(): string {
  return globalThis.crypto.randomUUID();
}

export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  if (error instanceof AxiosError) {
    const requestId = (error.response?.headers?.["x-request-id"] as string | undefined) ?? null;
    if (!error.response) {
      return new ApiError("Cannot reach IntelBook. Check your connection and try again.", 0);
    }
    const body = error.response.data as ErrorEnvelope | undefined;
    const message =
      body && typeof body.message === "string" && body.message
        ? body.message
        : "Something went wrong. Please try again.";
    return new ApiError(message, error.response.status, body?.errors ?? [], requestId);
  }
  return new ApiError("Something went wrong. Please try again.", 0);
}

export const api = axios.create({ baseURL: API_ORIGIN, withCredentials: true, timeout: 30_000 });

api.interceptors.request.use(async (config: TrackedConfig) => {
  config.headers.set("X-Request-ID", newRequestId());
  if (config.headers.has("Authorization")) return config; // the caller chose (e.g. none)
  const { expiresAt } = useAuthStore.getState();
  let { accessToken } = useAuthStore.getState();
  if (accessToken && expiresAt !== null && expiresAt - Date.now() < REFRESH_LEAD_MS) {
    // If the API cannot be reached, the request goes with the current token and the response
    // handling below decides what happens.
    if ((await refreshSession()) === "refused") {
      sessionExpired();
      throw new ApiError("Your session expired. Please sign in again.", 401, [{ code: "SESSION_EXPIRED" }]);
    }
    ({ accessToken } = useAuthStore.getState());
  }
  if (accessToken) {
    config.headers.set("Authorization", `Bearer ${accessToken}`);
    config._bearer = true;
  }
  return config;
});

// 401 codes that mean the access token or the session is the problem. Any other 401 (a wrong
// MFA code, for example) is an answer to the request itself and is passed to the caller.
const TOKEN_PROBLEM = "TOKEN_INVALID";
const SESSION_OVER = new Set(["SESSION_EXPIRED", "NO_SESSION"]);

/** A refused file download answers with the JSON envelope inside a Blob: read it back. */
async function readBlobError(error: unknown): Promise<void> {
  const response = error instanceof AxiosError ? error.response : undefined;
  const blob: unknown = response?.data;
  if (!response || !(blob instanceof Blob)) return;
  const text = await new Promise<string>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => resolve("");
    reader.readAsText(blob);
  });
  try {
    response.data = JSON.parse(text);
  } catch {
    // Not JSON: the general message is used.
  }
}

api.interceptors.response.use(undefined, async (error: unknown) => {
  await readBlobError(error);
  const apiError = toApiError(error);
  const config = error instanceof AxiosError ? (error.config as TrackedConfig | undefined) : undefined;
  // Only a request that carried our access token says anything about our session.
  if (apiError.status !== 401 || !config?._bearer) throw apiError;

  if (apiError.code === TOKEN_PROBLEM && !config._retried) {
    config._retried = true;
    const result = await refreshSession();
    if (result === "ok") {
      config.headers.delete("Authorization");
      return api.request(config);
    }
    if (result === "unavailable") {
      throw new ApiError("Cannot reach IntelBook. Check your connection and try again.", 0);
    }
    sessionExpired();
  } else if (apiError.code === TOKEN_PROBLEM || SESSION_OVER.has(apiError.code ?? "")) {
    sessionExpired();
  }
  throw apiError;
});

/** orval mutator: generated hooks call the API through `api` and get the envelope back. */
export function apiRequest<T>(config: AxiosRequestConfig, options?: AxiosRequestConfig): Promise<T> {
  return api.request<T>({ ...config, ...options }).then(({ data }) => data);
}

// orval passes the documented error body type; every failure is an ApiError here.
// eslint-disable-next-line @typescript-eslint/no-unused-vars
export type ErrorType<_E = unknown> = ApiError;
export type BodyType<B> = B;
