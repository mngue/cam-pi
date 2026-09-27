import { useMemo } from "react";
import type { DateRange } from "react-day-picker";
import { Button } from "@/components/ui/button";
import { Calendar } from "@/components/ui/calendar";

interface Props {
  from: string;
  to: string;
  onChange: (from: string, to: string) => void;
}

function pad(n: number): string {
  return n.toString().padStart(2, "0");
}

function formatLocalDate(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function startOfDayString(d: Date): string {
  return `${formatLocalDate(d)}T00:00`;
}

function parseDateOnly(value: string): Date | null {
  if (!value) return null;
  const datePart = value.split("T")[0];
  const [y, m, d] = datePart.split("-").map(Number);
  if (!y || !m || !d) return null;
  return new Date(y, m - 1, d);
}

function addDays(d: Date, days: number): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + days);
}

function sameDay(a: Date | null, b: Date | null): boolean {
  if (!a || !b) return false;
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

function diffDays(a: Date, b: Date): number {
  const ms = b.getTime() - a.getTime();
  return Math.round(ms / 86400000);
}

function fromExternal(
  from: string,
  to: string,
): { start: Date | null; end: Date | null } {
  const start = parseDateOnly(from);
  const toDate = parseDateOnly(to);
  let end: Date | null = null;
  if (toDate) {
    // Convention: `to` is the exclusive upper bound at 00:00 of the day after the
    // selected end-day. If the time isn't 00:00, fall back to that day directly.
    const timePart = to.split("T")[1] ?? "";
    end =
      timePart === "00:00" || timePart === "" ? addDays(toDate, -1) : toDate;
  }
  return { start, end };
}

function toExternal(
  start: Date | null,
  end: Date | null,
): { from: string; to: string } {
  if (!start && !end) return { from: "", to: "" };
  if (start && !end) return { from: startOfDayString(start), to: "" };
  if (!start && end) return { from: "", to: startOfDayString(addDays(end, 1)) };
  return {
    from: startOfDayString(start!),
    to: startOfDayString(addDays(end!, 1)),
  };
}

function formatRange(start: Date | null, end: Date | null): string {
  if (!start && !end) return "Select a start date";
  const fmt = (d: Date) =>
    d.toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
      year: "numeric",
    });
  if (start && end) {
    if (sameDay(start, end)) return fmt(start);
    const total = diffDays(start, end) + 1;
    return `${fmt(start)} — ${fmt(end)} (${total} day${total === 1 ? "" : "s"})`;
  }
  if (start) return `${fmt(start)} — select end date`;
  return fmt(end!);
}

function DateRangePicker({ from, to, onChange }: Props) {
  const { start, end } = useMemo(() => fromExternal(from, to), [from, to]);
  const selected: DateRange | undefined =
    start || end
      ? { from: start ?? undefined, to: end ?? undefined }
      : undefined;

  // react-day-picker makes the first click a one-day range (from === to), so
  // a single click filters to that day and a second click extends it.
  const handleSelect = (range: DateRange | undefined) => {
    const next = toExternal(range?.from ?? null, range?.to ?? null);
    onChange(next.from, next.to);
  };

  return (
    <div className="w-fit space-y-2">
      <div className="flex min-h-8 items-center justify-between gap-2 text-sm">
        <span className="text-muted-foreground">{formatRange(start, end)}</span>
        {(start || end) && (
          <Button variant="ghost" size="sm" onClick={() => onChange("", "")}>
            Clear
          </Button>
        )}
      </div>
      <Calendar
        mode="range"
        selected={selected}
        onSelect={handleSelect}
        defaultMonth={start ?? end ?? undefined}
        className="w-fit rounded-md border"
      />
    </div>
  );
}

export default DateRangePicker;
