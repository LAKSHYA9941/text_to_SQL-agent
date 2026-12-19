import React, { useEffect, useState } from "react";

const API_URL = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/$/, "");
const API_KEY = import.meta.env.VITE_API_KEY || "";

const FALLBACK_EXAMPLES = [
  "How many customers are from Delhi?",
  "What are the top 5 products by quantity sold?",
  "Show revenue by product category for delivered orders.",
  "What is the average order value for non-cancelled orders?",
  "How many orders were placed in the last 30 days, by status?",
  "Which payment method is used most often?",
];

const EXAMPLE_SCHEMA = `CREATE TABLE doctors (
  id SERIAL PRIMARY KEY,
  full_name VARCHAR(100) NOT NULL,
  specialty VARCHAR(80) NOT NULL
);

CREATE TABLE patients (
  id SERIAL PRIMARY KEY,
  name VARCHAR(100) NOT NULL,
  email VARCHAR(200),
  doctor_id INT REFERENCES doctors(id),
  admitted_on DATE NOT NULL
);

CREATE TABLE appointments (
  id SERIAL PRIMARY KEY,
  patient_id INT REFERENCES patients(id),
  doctor_id INT REFERENCES doctors(id),
  appointment_date DATE NOT NULL,
  status TEXT NOT NULL -- One of: scheduled, completed, cancelled
);

COMMENT ON COLUMN appointments.status IS 'One of: scheduled, completed, cancelled';
COMMENT ON TABLE appointments IS 'One row per scheduled appointment. Cancelled visits are not completed visits.';`;

const READONLY_SNIPPET = `CREATE ROLE text2sql_ro LOGIN PASSWORD 'choose-a-strong-password';
GRANT CONNECT ON DATABASE your_db TO text2sql_ro;
GRANT USAGE ON SCHEMA public TO text2sql_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO text2sql_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO text2sql_ro;
ALTER ROLE text2sql_ro SET default_transaction_read_only = on;
ALTER ROLE text2sql_ro SET statement_timeout = '5s';`;

const MODE_LABELS = {
  demo: "Demo database",
  schema_only: "SQL only (not executed)",
  connected: "Connected (read-only)",
};

const SQL_KEYWORDS = new Set(
  `SELECT FROM WHERE JOIN LEFT RIGHT INNER OUTER FULL CROSS ON GROUP BY ORDER LIMIT OFFSET AS AND OR NOT IN IS NULL DISTINCT SUM COUNT AVG MIN MAX ROUND CASE WHEN THEN ELSE END HAVING UNION ALL WITH ASC DESC CURRENT_DATE INTERVAL COALESCE EXISTS BETWEEN LIKE ILIKE TO_CHAR DATE_TRUNC EXTRACT FILTER OVER PARTITION`.split(
    " "
  )
);

function authHeaders(extra = {}) {
  const headers = { ...extra };
  if (API_KEY) headers["X-API-Key"] = API_KEY;
  return headers;
}

async function readError(resp) {
  let detail = "";
  try {
    const data = await resp.json();
    if (typeof data.detail === "string") detail = data.detail;
    else if (data.detail) detail = JSON.stringify(data.detail);
  } catch {
    // ignore parse failure
  }
  if (resp.status === 429) return detail || "Rate limit reached. Wait a moment and try again.";
  if (resp.status === 401) return detail || "API key missing or invalid.";
  if (resp.status === 503) return detail || "The backend or database is not ready right now.";
  return detail || `Request failed (HTTP ${resp.status}).`;
}

function highlightSql(sql) {
  const regex = /(--[^\n]*|\/\*[\s\S]*?\*\/|'(?:''|[^'])*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g;
  const nodes = [];
  let last = 0;
  let match;
  let key = 0;
  while ((match = regex.exec(sql)) !== null) {
    if (match.index > last) nodes.push(sql.slice(last, match.index));
    const token = match[0];
    let cls = "";
    if (token.startsWith("--") || token.startsWith("/*")) cls = "tok-com";
    else if (token.startsWith("'")) cls = "tok-str";
    else if (/^\d/.test(token)) cls = "tok-num";
    else if (SQL_KEYWORDS.has(token.toUpperCase())) cls = "tok-kw";
    nodes.push(
      cls ? (
        <span key={key++} className={cls}>
          {token}
        </span>
      ) : (
        token
      )
    );
    last = regex.lastIndex;
  }
  if (last < sql.length) nodes.push(sql.slice(last));
  return nodes;
}

function formatCell(value) {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function ResultsTable({ result }) {
  const maxDisplay = 200;
  const rows = result.rows || [];
  const shown = rows.slice(0, maxDisplay);
  const total = result.row_count ?? rows.length;
  return (
    <div>
      <p className="muted small">
        {total} row(s), showing first {shown.length}
        {result.cached ? " · loaded from cache" : ""}
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {(result.columns || []).map((col, i) => (
                <th key={`${col}-${i}`}>{col}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((row, r) => (
              <tr key={r}>
                {row.map((cell, c) => (
                  <td key={c} className={cell === null || cell === undefined ? "null" : ""}>
                    {formatCell(cell)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length === 0 ? <p className="muted small">No rows matched the question.</p> : null}
    </div>
  );
}

function SchemaSidebar({ tables }) {
  return (
    <aside className="panel sidebar">
      <h2>Schema</h2>
      <p className="muted small">The agent sees table and column names, comments and keys. It never scans whole tables.</p>
      {tables.map((table) => (
        <div className="table-block" key={table.name}>
          <h3>{table.name}</h3>
          {(table.columns || []).map((col) => (
            <div key={col.name}>
              <code>
                {col.name} · {col.type}
              </code>
            </div>
          ))}
        </div>
      ))}
    </aside>
  );
}

export default function App() {
  const [mode, setMode] = useState("demo");

  const [demoSchema, setDemoSchema] = useState({ tables: [], examples: FALLBACK_EXAMPLES });
  const [schemaError, setSchemaError] = useState("");

  const [question, setQuestion] = useState("");
  const [statuses, setStatuses] = useState([]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState(null);
  const [copied, setCopied] = useState(false);

  const [schemaDdl, setSchemaDdl] = useState("");
  const [dialect, setDialect] = useState("postgres");
  const [glossary, setGlossary] = useState("");

  const [uri, setUri] = useState("");
  const [consent, setConsent] = useState(false);
  const [includeSamples, setIncludeSamples] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [connected, setConnected] = useState(null);
  const [connectError, setConnectError] = useState("");
  const [snippetCopied, setSnippetCopied] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetch(`${API_URL}/schema`)
      .then(async (resp) => {
        if (!resp.ok) throw new Error("schema failed");
        return resp.json();
      })
      .then((data) => {
        if (cancelled) return;
        setDemoSchema({
          tables: data.tables || [],
          examples: data.examples && data.examples.length ? data.examples : FALLBACK_EXAMPLES,
        });
        setSchemaError("");
      })
      .catch(() => {
        if (!cancelled) setSchemaError("Could not load the demo schema. The backend may be starting up.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  function switchMode(next) {
    if (loading || connecting || next === mode) return;
    setMode(next);
    setQuestion("");
    setResult(null);
    setError("");
    setStatuses([]);
    setFeedback(null);
    setConnectError("");
  }

  async function askQuestion(override) {
    const q = (override ?? question).trim();
    if (!q || loading) return;
    if (mode === "schema_only" && !schemaDdl.trim()) {
      setError("Paste a CREATE TABLE schema first.");
      return;
    }
    if (mode === "connected" && !connected?.token) {
      setError("Connect a database first.");
      return;
    }
    setQuestion(q);
    setResult(null);
    setError("");
    setStatuses(["Checking question"]);
    setFeedback(null);
    setLoading(true);

    const body = { question: q, mode };
    if (mode === "schema_only") {
      body.schema_ddl = schemaDdl;
      body.dialect = dialect;
      if (glossary.trim()) body.glossary = glossary;
    }
    if (mode === "connected") {
      body.include_samples = Boolean(includeSamples && connected.samplesAllowed);
      if (glossary.trim()) body.glossary = glossary;
    }

    const headers = authHeaders({ "Content-Type": "application/json" });
    if (mode === "connected") headers.Authorization = `Bearer ${connected.token}`;

    try {
      const resp = await fetch(`${API_URL}/ask/stream`, {
        method: "POST",
        headers,
        body: JSON.stringify(body),
      });
      if (!resp.ok) {
        setError(await readError(resp));
        return;
      }
      if (!resp.body) {
        setError("Streaming is not supported in this browser.");
        return;
      }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buffer.indexOf("\n\n")) !== -1) {
          const chunk = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          const line = chunk.split("\n").find((l) => l.startsWith("data:"));
          if (!line) continue;
          let evt;
          try {
            evt = JSON.parse(line.slice(5).trim());
          } catch {
            continue;
          }
          if (evt.type === "status") {
            setStatuses((prev) => (prev.includes(evt.message) ? prev : [...prev, evt.message]));
          } else if (evt.type === "result") {
            setResult(evt.data);
          } else if (evt.type === "error") {
            setError(evt.message);
          }
        }
      }
    } catch {
      setError("Cannot reach the backend. It may be starting up. Try again in a moment.");
    } finally {
      setLoading(false);
    }
  }

  async function handleConnect(event) {
    event.preventDefault();
    if (connecting) return;
    if (!consent) {
      setConnectError("Please confirm you are authorized and using a read-only account.");
      return;
    }
    if (!uri.trim()) {
      setConnectError("Enter a PostgreSQL connection URI.");
      return;
    }
    setConnecting(true);
    setConnectError("");
    setError("");
    try {
      const resp = await fetch(`${API_URL}/connect`, {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ uri: uri.trim(), include_samples: includeSamples }),
      });
      if (!resp.ok) {
        setConnectError(await readError(resp));
        return;
      }
      const data = await resp.json();
      setConnected({
        token: data.token,
        tables: data.tables || [],
        starter_questions: data.starter_questions || [],
        schema_summary: data.schema_summary || "",
        samplesAllowed: includeSamples,
      });
      setUri("");
      setResult(null);
      setStatuses([]);
      setQuestion("");
    } catch {
      setConnectError("Cannot reach the backend. It may be starting up. Try again in a moment.");
    } finally {
      setConnecting(false);
    }
  }

  function disconnect() {
    setConnected(null);
    setUri("");
    setConsent(false);
    setIncludeSamples(false);
    setResult(null);
    setError("");
    setStatuses([]);
    setQuestion("");
    setFeedback(null);
  }

  async function copyText(text, setFlag) {
    try {
      await navigator.clipboard.writeText(text);
      setFlag(true);
      setTimeout(() => setFlag(false), 1500);
    } catch {
      setError("Copy failed. Select the text and copy it manually.");
    }
  }

  async function sendFeedback(rating) {
    if (!result || feedback) return;
    const selected = rating === 1 ? "up" : "down";
    setFeedback(selected);
    try {
      const resp = await fetch(`${API_URL}/feedback`, {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          question: result.question,
          sql: result.sql,
          rating,
          mode: result.mode || mode,
        }),
      });
      if (resp.ok) setFeedback("sent");
      else {
        setFeedback(null);
        setError("Feedback could not be saved right now.");
      }
    } catch {
      setFeedback(null);
      setError("Feedback could not be saved right now.");
    }
  }

  const examples = demoSchema.examples?.length ? demoSchema.examples : FALLBACK_EXAMPLES;
  const showSidebar = (mode === "demo" && demoSchema.tables.length > 0) || (mode === "connected" && connected);
  const sidebarTables = mode === "connected" ? connected?.tables || [] : demoSchema.tables;

  const askPanel = (
    <section className="panel">
      <h2>Ask your database</h2>
      <form
        className="ask-row"
        onSubmit={(event) => {
          event.preventDefault();
          askQuestion();
        }}
      >
        <input
          type="text"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="Ask a question in plain English..."
          aria-label="Your question"
          maxLength={2000}
          disabled={loading}
        />
        <button className="btn primary" type="submit" disabled={loading || !question.trim()}>
          {loading ? "Working..." : "Ask"}
        </button>
      </form>

      {mode === "demo" ? (
        <div className="chips">
          {examples.map((example) => (
            <button
              key={example}
              type="button"
              className="chip"
              disabled={loading}
              onClick={() => askQuestion(example)}
            >
              {example}
            </button>
          ))}
        </div>
      ) : null}

      {mode === "connected" && connected?.starter_questions?.length ? (
        <div className="chips">
          {connected.starter_questions.map((example) => (
            <button
              key={example}
              type="button"
              className="chip"
              disabled={loading}
              onClick={() => askQuestion(example)}
            >
              {example}
            </button>
          ))}
        </div>
      ) : null}

      {loading && statuses.length > 0 ? (
        <div className="status-box" aria-live="polite">
          <div className="status-steps">
            {statuses.map((status) => (
              <span className="status-step" key={status}>
                {status}
              </span>
            ))}
          </div>
        </div>
      ) : null}
      {error ? <div className="error">{error}</div> : null}
    </section>
  );

  return (
    <div className="app">
      <header className="header">
        <h1>Text-to-SQL Analyst Agent</h1>
        <p>Ask your database questions in plain English and see the exact SQL behind every answer.</p>
      </header>

      <div className="tabs" role="tablist" aria-label="Data source">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "demo"}
          className={`tab ${mode === "demo" ? "active" : ""}`}
          onClick={() => switchMode("demo")}
        >
          Demo DB
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "schema_only"}
          className={`tab ${mode === "schema_only" ? "active" : ""}`}
          onClick={() => switchMode("schema_only")}
        >
          Paste schema
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "connected"}
          className={`tab ${mode === "connected" ? "active" : ""}`}
          onClick={() => switchMode("connected")}
        >
          Connect my DB
        </button>
      </div>

      <div className="badges">
        <span className={`badge ${mode === "schema_only" ? "sqlonly" : ""} ${mode === "connected" ? "connected" : ""}`}>
          {MODE_LABELS[mode]}
        </span>
        <span className="badge">Read-only queries only</span>
        {mode === "demo" ? <span className="badge">Synthetic data</span> : null}
        {mode === "schema_only" ? <span className="badge sqlonly">Nothing is executed</span> : null}
      </div>

      <div className={`layout ${showSidebar ? "" : "single"}`}>
        <main>
          {mode === "demo" ? (
            <>
              {schemaError ? <div className="error">{schemaError}</div> : null}
              {askPanel}
            </>
          ) : null}

          {mode === "schema_only" ? (
            <>
              <section className="panel">
                <h2>Paste your schema</h2>
                <p className="muted small">
                  The agent writes SQL from this DDL. It never connects to a database and nothing is executed.
                </p>
                <div className="form-row">
                  <label htmlFor="dialect">Dialect</label>
                  <select id="dialect" value={dialect} onChange={(event) => setDialect(event.target.value)}>
                    <option value="postgres">PostgreSQL</option>
                    <option value="mysql">MySQL</option>
                    <option value="sqlite">SQLite</option>
                  </select>
                </div>
                <div className="form-row">
                  <label htmlFor="ddl">CREATE TABLE statements</label>
                  <textarea
                    id="ddl"
                    value={schemaDdl}
                    onChange={(event) => setSchemaDdl(event.target.value)}
                    placeholder="CREATE TABLE patients (id INT PRIMARY KEY, name TEXT);"
                    rows={12}
                    spellCheck={false}
                  />
                </div>
                <div className="form-row">
                  <label htmlFor="glossary">Business notes (optional)</label>
                  <textarea
                    id="glossary"
                    value={glossary}
                    onChange={(event) => setGlossary(event.target.value)}
                    placeholder="Example: revenue = sum(quantity * unit_price) for non-cancelled orders"
                    rows={2}
                    spellCheck={false}
                  />
                </div>
                <div className="chips">
                  <button
                    type="button"
                    className="btn small-btn"
                    onClick={() => {
                      setSchemaDdl(EXAMPLE_SCHEMA);
                      setDialect("postgres");
                    }}
                  >
                    Insert example schema
                  </button>
                </div>
              </section>
              {askPanel}
            </>
          ) : null}

          {mode === "connected" && !connected ? (
            <section className="panel">
              <h2>Connect a PostgreSQL database</h2>
              <p className="muted small">
                Connect with a <strong>read-only</strong> account. Writer and superuser accounts are blocked.
              </p>
              <form onSubmit={handleConnect}>
                <div className="form-row">
                  <label htmlFor="uri">Connection URI</label>
                  <input
                    id="uri"
                    type="password"
                    value={uri}
                    onChange={(event) => setUri(event.target.value)}
                    placeholder="postgresql://text2sql_ro:password@host:5432/database?sslmode=require"
                    autoComplete="off"
                    spellCheck={false}
                    disabled={connecting}
                  />
                </div>

                <h3>Create a read-only role first</h3>
                <p className="muted small">Run this on your database. Change the password, database name and table grants.</p>
                <pre className="snippet">{READONLY_SNIPPET}</pre>
                <button
                  type="button"
                  className="btn small-btn"
                  onClick={() => copyText(READONLY_SNIPPET, setSnippetCopied)}
                >
                  {snippetCopied ? "Copied" : "Copy SQL snippet"}
                </button>

                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={includeSamples}
                    onChange={(event) => setIncludeSamples(event.target.checked)}
                    disabled={connecting}
                  />
                  <span>
                    Include 3 sample rows per table (these are sent to the LLM provider). Off by default.
                  </span>
                </label>
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={consent}
                    onChange={(event) => setConsent(event.target.checked)}
                    disabled={connecting}
                  />
                  <span>I am authorized to query this database and I am using a read-only account.</span>
                </label>

                <button className="btn primary" type="submit" disabled={connecting || !uri.trim() || !consent}>
                  {connecting ? "Connecting..." : "Connect read-only"}
                </button>
              </form>

              <p className="notice" style={{ marginTop: "14px" }}>
                Your schema (and sample rows if enabled) is sent to third-party LLM providers. Free tiers may use
                prompts to improve their models. Do not connect databases with sensitive data.
              </p>
              {connectError ? <div className="error">{connectError}</div> : null}
            </section>
          ) : null}

          {mode === "connected" && connected ? (
            <>
              <section className="panel">
                <div style={{ display: "flex", justifyContent: "space-between", gap: "12px", flexWrap: "wrap" }}>
                  <div>
                    <h2 style={{ marginBottom: "2px" }}>Connected read-only</h2>
                    <p className="muted small" style={{ margin: 0 }}>
                      Session token is kept in memory only and expires after 30 minutes.
                    </p>
                  </div>
                  <button type="button" className="btn small-btn" onClick={disconnect}>
                    Disconnect
                  </button>
                </div>
              </section>
              {askPanel}
            </>
          ) : null}

          {result ? (
            <section className="panel" style={{ marginTop: "16px" }}>
              <h2>Answer</h2>
              {result.explanation ? <p className="explanation">{result.explanation}</p> : null}

              {result.sql ? (
                <div className="sql-panel" style={{ marginTop: "12px" }}>
                  <div className="sql-head">
                    <span>Generated SQL</span>
                    <button type="button" className="btn small-btn" onClick={() => copyText(result.sql, setCopied)}>
                      {copied ? "Copied" : "Copy SQL"}
                    </button>
                  </div>
                  <pre className="sql-code">
                    <code>{highlightSql(result.sql)}</code>
                  </pre>
                </div>
              ) : null}

              {result.mode !== "schema_only" && result.executed && (result.columns || []).length > 0 ? (
                <div style={{ marginTop: "14px" }}>
                  <ResultsTable result={result} />
                </div>
              ) : null}

              {result.mode !== "schema_only" && !result.executed && !result.blocked && !result.abstained ? (
                <p className="muted small">The query was not executed.</p>
              ) : null}

              <div className="feedback-row">
                <span className="muted small">Was this answer useful?</span>
                <button
                  type="button"
                  className={`feedback-btn ${feedback === "up" ? "active" : ""}`}
                  onClick={() => sendFeedback(1)}
                  disabled={Boolean(feedback)}
                  aria-label="Thumbs up"
                >
                  &#128077;
                </button>
                <button
                  type="button"
                  className={`feedback-btn ${feedback === "down" ? "active" : ""}`}
                  onClick={() => sendFeedback(-1)}
                  disabled={Boolean(feedback)}
                  aria-label="Thumbs down"
                >
                  &#128078;
                </button>
                {feedback === "sent" ? <span className="muted small">Thanks for the feedback.</span> : null}
              </div>

              <div className="footer-meta">
                <span>Model: {result.model_used || "none"}</span>
                <span>Attempts: {result.attempts}</span>
                <span>Latency: {result.latency_ms} ms</span>
                <span>Notional cost: ${Number(result.cost_usd_notional || 0).toFixed(6)}</span>
                {result.cached ? <span>Cached</span> : null}
              </div>
            </section>
          ) : null}
        </main>

        {showSidebar ? <SchemaSidebar tables={sidebarTables} /> : null}
      </div>
    </div>
  );
}
