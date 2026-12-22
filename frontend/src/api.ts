import { initializeApp } from "firebase/app";
import { GoogleAuthProvider, getAuth, onAuthStateChanged, signInWithPopup, signOut as fbSignOut, User } from "firebase/auth";

const env = (import.meta as any).env;
const API: string = env.VITE_API_URL ?? "http://localhost:8000";

// Guest mode must work without Firebase, so only start it when a real key is set.
const key: string = env.VITE_FIREBASE_API_KEY ?? "";
const app = key && !key.startsWith("<") ? initializeApp({
  apiKey: env.VITE_FIREBASE_API_KEY,
  authDomain: env.VITE_FIREBASE_AUTH_DOMAIN,
  projectId: env.VITE_FIREBASE_PROJECT_ID,
}) : null;
const auth = app ? getAuth(app) : null;
const need = () => { if (!auth) throw new Error("Firebase is not configured in frontend/.env.local"); return auth; };

export type Mode = "guest" | "auth";
export type Link = { code: string; url: string; short_url: string; created_at: string; clicks: number; last_click_at: string | null };
export type Doc = { doc_id: number; source: string; chunks: number };
export type Citation = { n: number; doc_id: number; source: string; page: number | null; section: string | null; snippet: string };
export type Answer = { answer: string; citations: Citation[] };

let mode: Mode = "guest";
export const setMode = (m: Mode) => { mode = m; };
export const onUser = (cb: (u: User | null) => void) => auth ? onAuthStateChanged(auth, cb) : () => {};
export const signIn = () => signInWithPopup(need(), new GoogleAuthProvider());
export const signOut = () => fbSignOut(need());

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const h = new Headers(init.headers);
  if (mode === "guest") h.set("X-Guest-Mode", "true");
  else {
    const t = await auth?.currentUser?.getIdToken();
    if (!t) throw new Error("Sign in first");
    h.set("Authorization", `Bearer ${t}`);
  }
  const r = await fetch(API + path, { ...init, headers: h });
  if (r.status === 429) throw new Error(`Rate limited. Retry in ${r.headers.get("Retry-After")}s`);
  if (!r.ok) {
    const d = (await r.json().catch(() => ({}))).detail;
    throw new Error(Array.isArray(d) ? d.map((e: any) => e.msg).join(", ") : d ?? r.statusText);
  }
  return r.status === 204 ? (undefined as T) : r.json();
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const listLinks = () => req<Link[]>("/links");
export const createLink = (url: string, alias?: string) => req<Link>("/links", json({ url, alias }));
export const deleteLink = (code: string) => req<void>(`/links/${encodeURIComponent(code)}`, { method: "DELETE" });

export function ingest(file?: File, url?: string) {
  const f = new FormData();
  if (file) f.append("file", file);
  else if (url) f.append("url", url);
  return req<Doc>("/rag/ingest", { method: "POST", body: f });
}
export const query = (question: string, doc_id?: number) => req<Answer>("/rag/query", json({ question, doc_id }));
