// Day headers for the "Newest" list: Today / Yesterday / "Mon, Nov 16" (viewer's local time).

const pad = (n: number) => String(n).padStart(2, "0");
const localKey = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

export interface DayGroup<T> {
  key: string;
  label: string;
  items: T[];
}

export function dayLabel(iso: string, now: Date): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Undated";
  const today = localKey(now);
  const y = new Date(now);
  y.setDate(now.getDate() - 1);
  const key = localKey(d);
  if (key === today) return "Today";
  if (key === localKey(y)) return "Yesterday";
  return new Intl.DateTimeFormat(undefined, { weekday: "short", month: "short", day: "numeric" }).format(d);
}

/** Splits an already date-sorted list into consecutive same-day runs. */
export function groupByDay<T extends { first_seen: string }>(items: readonly T[], now: Date): DayGroup<T>[] {
  const out: DayGroup<T>[] = [];
  for (const it of items) {
    const d = new Date(it.first_seen);
    const key = Number.isNaN(d.getTime()) ? "undated" : localKey(d);
    const last = out[out.length - 1];
    if (last && last.key === key) last.items.push(it);
    else out.push({ key, label: dayLabel(it.first_seen, now), items: [it] });
  }
  return out;
}
