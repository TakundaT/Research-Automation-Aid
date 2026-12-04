import { useCallback, useEffect, useState } from "react";
import {
  Claim,
  Paper,
  PaperSummary,
  UnauthorizedError,
  getAccessCode,
  getPaper,
  listPapers,
  reprocess,
  setAccessCode,
  uploadPaper,
} from "./api";

const IN_PROGRESS = new Set(["uploading", "processing", "extracting"]);
const FIELD_ORDER = ["research_question", "identification_strategy", "key_assumptions"] as const;

function useHashRoute(): string {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const on = () => setHash(window.location.hash);
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash.replace(/^#/, "") || "/";
}

export default function App() {
  const route = useHashRoute();
  const [needsCode, setNeedsCode] = useState(!getAccessCode());
  const onAuthError = useCallback((e: unknown) => {
    if (e instanceof UnauthorizedError) setNeedsCode(true);
    else throw e;
  }, []);

  const match = route.match(/^\/papers\/([0-9a-f-]{36})$/);
  return (
    <div className="shell">
      <header>
        <a href="#/" className="brand">
          Research Automation Aid
        </a>
        <span className="tagline">Research question, identification and assumptions, with a page for every claim</span>
      </header>
      {needsCode ? (
        <AccessGate onDone={() => setNeedsCode(false)} />
      ) : match ? (
        <PaperView id={match[1]} onAuthError={onAuthError} />
      ) : (
        <Library onAuthError={onAuthError} />
      )}
    </div>
  );
}

function AccessGate({ onDone }: { onDone: () => void }) {
  const [code, setCode] = useState("");
  return (
    <form
      className="card gate"
      onSubmit={(e) => {
        e.preventDefault();
        setAccessCode(code.trim());
        onDone();
      }}
    >
      <h2>Enter access code</h2>
      <p className="muted">Ask the project owner for the code.</p>
      <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="Access code" autoFocus />
      <button disabled={!code.trim()}>Continue</button>
    </form>
  );
}

function Library({ onAuthError }: { onAuthError: (e: unknown) => void }) {
  const [papers, setPapers] = useState<PaperSummary[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const refresh = useCallback(() => listPapers().then(setPapers).catch(onAuthError), [onAuthError]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    if (!papers?.some((p) => IN_PROGRESS.has(p.status))) return;
    const t = setInterval(refresh, 5000);
    return () => clearInterval(t);
  }, [papers, refresh]);

  async function onFile(file: File | undefined) {
    if (!file) return;
    if (file.type !== "application/pdf") return setError("Please choose a PDF.");
    setError("");
    setBusy(true);
    try {
      await uploadPaper(file);
      await refresh();
    } catch (e) {
      if (e instanceof UnauthorizedError) onAuthError(e);
      else setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <label
        className={`drop card ${busy ? "busy" : ""}`}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          onFile(e.dataTransfer.files[0]);
        }}
      >
        <input type="file" accept="application/pdf" hidden onChange={(e) => onFile(e.target.files?.[0])} />
        <strong>{busy ? "Uploading…" : "Drop a paper PDF here, or click to choose"}</strong>
        <span className="muted">Text-based PDFs up to 40 MB. Scanned images aren't supported yet.</span>
      </label>
      {error && <p className="error">{error}</p>}

      <h2>Papers</h2>
      {papers === null ? (
        <p className="muted">Loading…</p>
      ) : papers.length === 0 ? (
        <p className="muted">No papers yet.</p>
      ) : (
        <ul className="list">
          {papers.map((p) => (
            <li key={p.id}>
              <a href={`#/papers/${p.id}`}>{p.title}</a>
              <StatusPill status={p.status} />
              <span className="muted small">{p.num_pages ? `${p.num_pages} pp` : ""}</span>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}

function StatusPill({ status }: { status: string }) {
  return <span className={`pill ${status}`}>{status}</span>;
}

function PaperView({ id, onAuthError }: { id: string; onAuthError: (e: unknown) => void }) {
  const [paper, setPaper] = useState<Paper | null>(null);
  const load = useCallback(() => getPaper(id).then(setPaper).catch(onAuthError), [id, onAuthError]);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (!paper || !IN_PROGRESS.has(paper.status)) return;
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [paper, load]);

  if (!paper) return <p className="muted">Loading…</p>;
  const ex = paper.extraction;
  const pageLink = (page: number) => `${paper.pdf_url}#page=${page}`;

  return (
    <main>
      <a href="#/" className="back">
        ← All papers
      </a>
      <div className="title-row">
        <h1>{paper.title}</h1>
        <StatusPill status={paper.status} />
      </div>
      <p className="muted small">
        <a href={paper.pdf_url} target="_blank" rel="noreferrer">
          Open PDF
        </a>
        {paper.num_pages ? ` · ${paper.num_pages} pages` : ""}
        {ex ? ` · ${ex.citation_stats.verified} of ${ex.citation_stats.claims} quotes matched to the page text` : ""}
      </p>

      {paper.status === "failed" && (
        <div className="card error-card">
          <p>Processing failed: {paper.error}</p>
          <button onClick={() => reprocess(id).then(load).catch(onAuthError)}>Retry extraction</button>
        </div>
      )}
      {IN_PROGRESS.has(paper.status) && <p className="muted">Working on it: {paper.status}…</p>}

      {ex &&
        FIELD_ORDER.map((key) => {
          const field = ex.fields[key];
          return (
            <section key={key} className="card">
              <h2>{field.label}</h2>
              <p>{field.summary}</p>
              <ol className="claims">
                {field.claims.map((c, i) => (
                  <ClaimItem key={i} claim={c} pageLink={pageLink} />
                ))}
              </ol>
            </section>
          );
        })}
    </main>
  );
}

function ClaimItem({ claim, pageLink }: { claim: Claim; pageLink: (p: number) => string }) {
  return (
    <li className={claim.verified ? "" : "unverified"}>
      <div>{claim.text}</div>
      <blockquote>“{claim.quote}”</blockquote>
      <div className="small">
        {claim.page ? (
          <a href={pageLink(claim.page)} target="_blank" rel="noreferrer" className="page">
            p. {claim.page}
          </a>
        ) : null}
        {!claim.verified && <span className="warn">Quote not found in the paper text; check before relying on it</span>}
        {claim.verified && claim.match === "approximate" && <span className="muted"> near-exact match</span>}
        {claim.verified && claim.cited_page !== null && claim.cited_page !== claim.page && (
          <span className="muted"> (page corrected from {claim.cited_page})</span>
        )}
      </div>
    </li>
  );
}
