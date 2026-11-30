import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { ApiError, VersionConflictError, apiGet, apiPatch } from "../../api/client";
import { useAuth } from "../../app/auth";

type Settings = { version: number; weights: Record<string, number> };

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

  const save = async (event: FormEvent) => {
    event.preventDefault();
    reset();
    const load = loadCount.current;
    const weights = Object.fromEntries(WEIGHTS.map(([key]) => [key, Number(values[key])]));
    try {
      const settings = await apiPatch<Settings>(`/departments/${departmentId}/settings`, {
        version,
        weights,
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
