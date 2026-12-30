import { useState, type FormEvent } from "react";
import { Field } from "../../components/Field";
import { ACTIONS, DEPTHS, DIMENSIONS, LEVELS, STATUSES, type Skill } from "./types";

type Props = {
  /** Present when editing; absent for a new skill. */
  skill?: Omit<Skill, "score">;
  submitLabel: string;
  /** Receives only what the person changed (edit) or filled in (new). Throws to report an error. */
  onSubmit: (payload: Record<string, unknown>) => Promise<void>;
  onCancel?: () => void;
  /** Fields and submit are off, the draft stays visible; Cancel still works. */
  locked?: boolean;
};

const SAME = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

// One alias per line, so an alias with a comma stays whole; blanks are dropped.
const parseAliases = (text: string) =>
  text
    .split("\n")
    .map((a) => a.trim())
    .filter(Boolean);

const aliasText = (skill?: Omit<Skill, "score">) => (skill?.aliases ?? []).join("\n");

function NotSetSelect({
  label,
  value,
  choices,
  onChange,
}: {
  label: string;
  value: string;
  choices: { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  return (
    <Field label={label}>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Not set</option>
        {choices.map((c) => (
          <option key={c.value} value={c.value}>
            {c.label}
          </option>
        ))}
      </select>
    </Field>
  );
}

export function SkillForm({ skill, submitLabel, onSubmit, onCancel, locked = false }: Props) {
  const [name, setName] = useState(skill?.name ?? "");
  const [key, setKey] = useState("");
  const [description, setDescription] = useState(skill?.description ?? "");
  const [aliases, setAliases] = useState(aliasText(skill));
  const [status, setStatus] = useState<string>(skill?.status ?? "candidate");
  const [expert, setExpert] = useState(skill?.expert == null ? "" : String(skill.expert));
  const [dimension, setDimension] = useState(skill?.dimension ?? "");
  const [level, setLevel] = useState(skill?.target_level ?? "");
  const [depth, setDepth] = useState(skill?.target_depth ?? "");
  const [actions, setActions] = useState<string[]>(skill?.actions ?? []);
  const [errors, setErrors] = useState<{
    name?: string;
    expert?: string;
    form?: string;
  }>({});
  const [saving, setSaving] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (saving || locked) return;
    const problems: typeof errors = {};
    if (!name.trim()) problems.name = "Enter a name.";
    const expertText = expert.trim();
    const expertValue = expertText === "" ? null : Number(expertText);
    if (expertValue !== null && !(Number.isFinite(expertValue) && expertValue >= 0 && expertValue <= 1))
      problems.expert = "Expert must be between 0 and 1.";
    setErrors(problems);
    if (problems.name || problems.expert) return;

    const aliasList = parseAliases(aliases);
    const wanted: Record<string, unknown> = {
      name: name.trim(),
      description,
      aliases: aliasList,
      status,
      expert: expertValue,
    };
    if (skill) {
      wanted.dimension = dimension || null;
      wanted.target_level = level || null;
      wanted.target_depth = depth || null;
      // Keep the order of the fixed list, so the same set always sends the same array.
      wanted.actions = ACTIONS.map((a) => a.value).filter((v) => actions.includes(v));
    }
    let payload: Record<string, unknown>;
    if (skill) {
      const before: Record<string, unknown> = {
        ...skill,
        expert: skill.expert ?? null,
        dimension: skill.dimension ?? null,
        target_level: skill.target_level ?? null,
        target_depth: skill.target_depth ?? null,
        actions: skill.actions ?? [],
      };
      payload = Object.fromEntries(Object.entries(wanted).filter(([k, v]) => !SAME(v, before[k])));
      // Untouched text is not re-sent, so stored values are never reshaped by parsing.
      if (aliases === aliasText(skill)) delete payload.aliases;
      if (name === skill.name) delete payload.name;
    } else {
      payload = { ...wanted };
      if (key.trim()) payload.key = key.trim();
      if (expertValue === null) delete payload.expert;
    }
    setSaving(true);
    try {
      await onSubmit(payload);
    } catch (err) {
      setErrors({
        form: err instanceof Error ? err.message : "Could not save the skill.",
      });
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={(e) => void submit(e)} className="stack" noValidate>
      {/* Locked while the save is out, so nothing typed after submission can be lost. */}
      <fieldset className="form-lock stack" disabled={saving || locked}>
        {errors.form && <p role="alert">{errors.form}</p>}
        <Field label="Name" error={errors.name}>
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={255} />
        </Field>
        {!skill && (
          <Field label="Key" hint="Lowercase words joined by hyphens. Left blank, it is made from the name.">
            <input value={key} onChange={(e) => setKey(e.target.value)} maxLength={100} />
          </Field>
        )}
        <Field label="Description">
          <textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={3} />
        </Field>
        <Field label="Aliases" hint="One per line.">
          <textarea value={aliases} onChange={(e) => setAliases(e.target.value)} rows={3} />
        </Field>
        <div className="field-row">
          <Field label="Status">
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Expert" hint="0 to 1. Blank means not set." error={errors.expert}>
            <input value={expert} onChange={(e) => setExpert(e.target.value)} inputMode="decimal" />
          </Field>
        </div>
        {skill && (
          <>
            <div className="field-row">
              <NotSetSelect label="Dimension" value={dimension} choices={DIMENSIONS} onChange={setDimension} />
              <NotSetSelect label="Target level" value={level} choices={LEVELS} onChange={setLevel} />
              <NotSetSelect label="Target depth" value={depth} choices={DEPTHS} onChange={setDepth} />
            </div>
            <fieldset>
              <legend>Actions</legend>
              {ACTIONS.map((a) => (
                <div key={a.value}>
                  <label>
                    <input
                      type="checkbox"
                      checked={actions.includes(a.value)}
                      onChange={(e) =>
                        setActions((cur) => (e.target.checked ? [...cur, a.value] : cur.filter((v) => v !== a.value)))
                      }
                    />{" "}
                    {a.label}
                  </label>
                </div>
              ))}
            </fieldset>
          </>
        )}
      </fieldset>
      {/* Outside the fieldset, so Cancel stays available while the draft is locked as stale. */}
      <div className="field-row">
        <button type="submit" className="button-primary" disabled={saving || locked}>
          {submitLabel}
        </button>
        {onCancel && (
          <button type="button" disabled={saving} onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}
