import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { ApiError, VersionConflictError, apiGet, apiPatch } from "../../api/client";
import { useAuth } from "../../app/auth";

type Settings = { version: number; weights: Record<string, number>; sources: unknown };
type SourceMap = { greenhouse?: string[]; lever?: string[]; hn?: boolean };

// Same rules as the backend: only these keys, names of 1-100 safe characters, no duplicates.
const NAME = /^[A-Za-z0-9_-]{1,100}$/;
const SOURCE_KEYS = ["greenhouse", "lever", "hn"];
const BAD_STORED = "Stored job sources are not in the expected shape.";

const isNameList = (v: unknown) =>
  Array.isArray(v) &&
  v.every((n) => typeof n === "string" && NAME.test(n)) &&
  new Set(v).size === v.length;

function sourcesToText(value: unknown): string | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  const s = value as Record<string, unknown>;
  if (!Object.keys(s).every((k) => SOURCE_KEYS.includes(k))) return null;
  if (s.greenhouse !== undefined && !isNameList(s.greenhouse)) return null;
  if (s.lever !== undefined && !isNameList(s.lever)) return null;
  if (s.hn !== undefined && typeof s.hn !== "boolean") return null;
  return [
    ...((s.greenhouse as string[] | undefined) ?? []).map((n) => `greenhouse:${n}`),
    ...((s.lever as string[] | undefined) ?? []).map((n) => `lever:${n}`),
    ...(s.hn === true ? ["hn"] : []),
  ].join("\n");
}

function textToSources(text: string): { sources: SourceMap } | { error: string } {
  const sources: SourceMap = {};
  const seen = new Set<string>();
  for (const [i, raw] of text.split("\n").entries()) {
    const line = raw.trim();
    if (!line) continue;
    const match = /^(greenhouse|lever):(.*)$/.exec(line);
    if (line !== "hn" && !(match && NAME.test(match[2]))) {
      return { error: `Line ${i + 1} is not a job source: "${line}".` };
    }
    if (seen.has(line)) {
      return { error: `Line ${i + 1} repeats an earlier job source: "${line}".` };
    }
    seen.add(line);
    if (!match) sources.hn = true;
    else (sources[match[1] as "greenhouse" | "lever"] ??= []).push(match[2]);
  }
  return { sources };
}

const WEIGHTS = [
  ["demand", "Demand"],
  ["growth", "Growth"],
  ["gap", "Gap"],
  ["expert", "Expert"],
] as const;

export function SettingsPage() {
  const { user } = useAuth();
  const departments = user?.departments ?? [];
  const [selected, setSelected] = useState<number | null>(null);
  const departmentId = selected ?? departments[0]?.id;
  const [version, setVersion] = useState(0);
  const [values, setValues] = useState<Record<string, string>>({});
  const [sourcesText, setSourcesText] = useState("");
  // Set when the stored sources fail the shape check; blocks Save sources until the text is edited.
  const [badStored, setBadStored] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [reloads, setReloads] = useState(0);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  // Bumped on every load, so a save that finishes after a switch or reload is ignored.
  const loadCount = useRef(0);

  useEffect(() => {
    if (departmentId === undefined) return;
    let active = true;
    loadCount.current += 1;
    setLoaded(false);
    apiGet<Settings>(`/departments/${departmentId}/settings`)
      .then((settings) => {
        if (!active) return;
        setVersion(settings.version);
        setValues(
          Object.fromEntries(WEIGHTS.map(([key]) => [key, String(settings.weights[key])])),
        );
        const text = sourcesToText(settings.sources);
        setSourcesText(text ?? "");
        setBadStored(text === null);
        if (text === null) setError(BAD_STORED);
        setLoaded(true);
      })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e.message : "Could not load settings.");
      });
    return () => {
      active = false;
    };
  }, [departmentId, reloads]);

  const reset = () => {
    setSaved(false);
    setError(null);
    setConflict(false);
  };

  const submit = async (body: { weights: Record<string, number> } | { sources: SourceMap }) => {
    reset();
    const load = loadCount.current;
    try {
      const settings = await apiPatch<Settings>(`/departments/${departmentId}/settings`, {
        version,
        ...body,
      });
      if (load !== loadCount.current) return;
      setVersion(settings.version);
      setSaved(true);
    } catch (e) {
      if (load !== loadCount.current) return;
      if (e instanceof VersionConflictError) setConflict(true);
      else if (e instanceof ApiError) {
        // Field errors (e.g. the weight sum) arrive in details, not in message.
        const fields = e.details && typeof e.details === "object" ? Object.values(e.details) : [];
        setError([e.message, ...fields.flat()].join(" "));
      } else setError("Could not save settings.");
    }
  };

  const save = (event: FormEvent) => {
    event.preventDefault();
    void submit({ weights: Object.fromEntries(WEIGHTS.map(([key]) => [key, Number(values[key])])) });
  };

  const saveSources = (event: FormEvent) => {
    event.preventDefault();
    const parsed = badStored ? { error: BAD_STORED } : textToSources(sourcesText);
    if ("error" in parsed) {
      reset();
      setError(parsed.error);
      return;
    }
    void submit({ sources: parsed.sources });
  };

  return (
    <main>
      <h1>Settings</h1>
      {departments.length > 1 && (
        <label>
          Department
          <select
            value={departmentId}
            onChange={(e) => {
              reset();
              setSelected(Number(e.target.value));
            }}
          >
            {departments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.code} - {d.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {loaded && (
        <form onSubmit={save}>
          {WEIGHTS.map(([key, label]) => (
            <label key={key}>
              {label}
              <input
                type="number"
                step="any"
                value={values[key]}
                onChange={(e) => setValues({ ...values, [key]: e.target.value })}
              />
            </label>
          ))}
          <button type="submit">Save</button>
        </form>
      )}
      {loaded && (
        <form onSubmit={saveSources}>
          <label>
            Job sources
            <textarea
              value={sourcesText}
              onChange={(e) => {
                setSourcesText(e.target.value);
                setBadStored(false);
                setError(null);
              }}
            />
          </label>
          <p>One per line: greenhouse:&lt;board&gt;, lever:&lt;company&gt; or hn.</p>
          <button type="submit">Save sources</button>
        </form>
      )}
      {saved && <p role="status">Settings saved.</p>}
      {error && <p role="alert">{error}</p>}
      {conflict && (
        <div role="alert">
          Another person changed these settings.
          <button
            type="button"
            onClick={() => {
              reset();
              setReloads((n) => n + 1);
            }}
          >
            Reload
          </button>
        </div>
      )}
      <Link to="/">Back to home</Link>
    </main>
  );
}
