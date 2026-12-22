import React, { useEffect, useState } from "react";
import * as api from "./api";

const css = `body{font:14px system-ui;margin:0;background:#f6f7f9;color:#111}
main{max-width:900px;margin:0 auto;padding:16px;display:grid;gap:16px}
section{background:#fff;border:1px solid #e3e5e8;border-radius:8px;padding:16px}
h1,h2{margin:0 0 12px}h1{font-size:20px}h2{font-size:16px}
input,select,button{font:inherit;padding:6px 10px;border:1px solid #ccd;border-radius:6px}
button{background:#111;color:#fff;cursor:pointer}button:disabled{opacity:.5}
button.alt{background:#fff;color:#111}button.on{background:#111;color:#fff}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px;align-items:center}.row input[type=text]{flex:1;min-width:140px}
table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:6px;border-bottom:1px solid #eee;word-break:break-all}
.err{color:#b00020}.cite{font-size:12px;color:#555;margin:2px 0}.q{font-weight:600;margin-top:12px}`;

export default function App() {
  const [mode, setMode] = useState<api.Mode>("guest");
  const [user, setUser] = useState<any>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [links, setLinks] = useState<api.Link[]>([]);
  const [url, setUrl] = useState("");
  const [alias, setAlias] = useState("");
  const [docs, setDocs] = useState<api.Doc[]>([]);
  const [docId, setDocId] = useState<number | undefined>();
  const [src, setSrc] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [q, setQ] = useState("");
  const [chat, setChat] = useState<{ q: string; a: api.Answer }[]>([]);

  const ready = mode === "guest" || !!user;

  const run = async (f: () => Promise<void>) => {
    setErr("");
    setBusy(true);
    try { await f(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const refresh = async () => setLinks(ready ? await api.listLinks() : []);

  useEffect(() => api.onUser(setUser), []);
  useEffect(() => {
    api.setMode(mode);
    setDocs([]); setDocId(undefined); setChat([]);
    run(refresh);
  }, [mode, user]);

  return (
    <>
      <style>{css}</style>
      <main>
        <section>
          <h1>LinkRAG</h1>
          <div className="row">
            <button className={mode === "guest" ? "on" : "alt"} onClick={() => setMode("guest")}>Guest demo</button>
            <button className={mode === "auth" ? "on" : "alt"} onClick={() => setMode("auth")}>Account</button>
            {mode === "auth" && (user
              ? <><span>{user.email}</span><button className="alt" onClick={() => api.signOut()}>Sign out</button></>
              : <button onClick={() => run(async () => { await api.signIn(); })}>Sign in with Google</button>)}
          </div>
          {err && <div className="err">{err}</div>}
        </section>

        <section>
          <h2>Shortener</h2>
          <div className="row">
            <input type="text" placeholder="https://example.com/long" value={url} onChange={(e) => setUrl(e.target.value)} />
            <input type="text" placeholder="alias (optional)" value={alias} onChange={(e) => setAlias(e.target.value)} style={{ maxWidth: 160 }} />
            <button disabled={busy || !ready || !url} onClick={() => run(async () => {
              await api.createLink(url, alias || undefined);
              setUrl(""); setAlias("");
              await refresh();
            })}>Shorten</button>
          </div>
          <table>
            <thead><tr><th>Short link</th><th>Target</th><th>Clicks</th><th>Last click</th><th /></tr></thead>
            <tbody>
              {links.map((l) => (
                <tr key={l.code}>
                  <td><a href={l.short_url} target="_blank" rel="noreferrer">{l.code}</a></td>
                  <td>{l.url}</td>
                  <td>{l.clicks}</td>
                  <td>{l.last_click_at ? new Date(l.last_click_at).toLocaleString() : "-"}</td>
                  <td><button className="alt" onClick={() => run(async () => { await api.deleteLink(l.code); await refresh(); })}>Delete</button></td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="row" style={{ marginTop: 8 }}><button className="alt" disabled={!ready} onClick={() => run(refresh)}>Refresh</button></div>
        </section>

        <section>
          <h2>Ask your sources</h2>
          <div className="row">
            <input key={docs.length} type="file" accept="application/pdf" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
            <input type="text" placeholder="or public URL" value={src} onChange={(e) => setSrc(e.target.value)} />
            <button disabled={busy || !ready || (!file && !src)} onClick={() => run(async () => {
              const d = await api.ingest(file ?? undefined, file ? undefined : src);
              setDocs((x) => [d, ...x]); setDocId(d.doc_id); setFile(null); setSrc("");
            })}>Ingest</button>
          </div>
          <div className="row">
            <select value={docId ?? ""} onChange={(e) => setDocId(e.target.value ? Number(e.target.value) : undefined)}>
              <option value="">All my documents</option>
              {docs.map((d) => <option key={d.doc_id} value={d.doc_id}>{d.source.slice(0, 60)} ({d.chunks} chunks)</option>)}
            </select>
            <input type="text" placeholder="Ask a question…" value={q} onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && q && !busy && ready && run(async () => {
                const a = await api.query(q, docId);
                setChat((c) => [...c, { q, a }]); setQ("");
              })} />
            <button disabled={busy || !ready || !q} onClick={() => run(async () => {
              const a = await api.query(q, docId);
              setChat((c) => [...c, { q, a }]); setQ("");
            })}>Ask</button>
          </div>
          {chat.map((m, i) => (
            <div key={i}>
              <div className="q">{m.q}</div>
              <div>{m.a.answer}</div>
              {m.a.citations.map((c) => (
                <div className="cite" key={c.n}>
                  [{c.n}] {c.source}{c.page ? ` · p.${c.page}` : ""}{c.section ? ` · ${c.section}` : ""} — {c.snippet}
                </div>
              ))}
            </div>
          ))}
        </section>
      </main>
    </>
  );
}
