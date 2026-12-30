const TONES: Record<string, string[]> = {
  busy: ["running", "queued", "parsing"],
  ok: ["succeeded", "indexed", "approved", "confirmed", "active", "delivered", "ready", "ok"],
  bad: ["failed", "rejected"],
  warn: ["needs_course", "watch", "in_review", "proposed", "draft", "planned"],
};

const toneOf = (status: string) =>
  Object.keys(TONES).find((tone) => TONES[tone].includes(status)) ?? "neutral";

export function StatusBadge({ status }: { status: string }) {
  return <span className={`badge badge-${toneOf(status)}`}>{status.replaceAll("_", " ")}</span>;
}
