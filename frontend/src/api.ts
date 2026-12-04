/// <reference types="vite/client" />
export type Claim = {
  text: string;
  quote: string;
  page: number | null;
  cited_page: number | null;
  verified: boolean;
  match: "exact" | "approximate" | "none";
};

export type Field = { label: string; summary: string; claims: Claim[] };

export type Extraction = {
  fields: Record<"research_question" | "identification_strategy" | "key_assumptions", Field>;
  citation_stats: { claims: number; verified: number };
};

export type PaperSummary = {
  id: string;
  title: string;
  status: "uploading" | "processing" | "extracting" | "complete" | "failed";
  num_pages: number | null;
  created_at: string;
};

export type Paper = PaperSummary & {
  error: string | null;
  extraction: Extraction | null;
  pdf_url: string;
};

const CODE_KEY = "raa-access-code";
let apiUrl: string | null = null;

export class UnauthorizedError extends Error {}

export function getAccessCode(): string {
  try {
    return localStorage.getItem(CODE_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setAccessCode(code: string) {
  try {
    localStorage.setItem(CODE_KEY, code);
  } catch {
    /* storage unavailable; code lives only for this page load */
  }
  memoryCode = code;
}

let memoryCode = "";

async function base(): Promise<string> {
  if (!apiUrl) {
    // Local dev: set VITE_API_URL. Deployed: config.json is written by the CDK stack.
    const fromEnv = import.meta.env.VITE_API_URL as string | undefined;
    const url = fromEnv ?? (await fetch("/config.json").then((r) => r.json())).apiUrl;
    apiUrl = String(url).replace(/\/$/, "");
  }
  return apiUrl;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${await base()}${path}`, {
    ...init,
    headers: {
      "content-type": "application/json",
      "x-access-code": getAccessCode() || memoryCode,
      ...(init.headers ?? {}),
    },
  });
  if (res.status === 401) throw new UnauthorizedError("access code required");
  if (!res.ok) throw new Error(`${res.status}: ${await res.text()}`);
  return res.json() as Promise<T>;
}

export const listPapers = () => request<PaperSummary[]>("/papers");
export const getPaper = (id: string) => request<Paper>(`/papers/${id}`);
export const reprocess = (id: string) => request(`/papers/${id}/reprocess`, { method: "POST" });

export async function uploadPaper(file: File, title?: string): Promise<string> {
  const { id, upload } = await request<{
    id: string;
    upload: { url: string; fields: Record<string, string> };
  }>("/papers", { method: "POST", body: JSON.stringify({ filename: file.name, title }) });

  const form = new FormData();
  Object.entries(upload.fields).forEach(([k, v]) => form.append(k, v));
  form.append("file", file);
  const res = await fetch(upload.url, { method: "POST", body: form });
  if (!res.ok) throw new Error(`upload failed (${res.status})`);
  return id;
}
