import { useEffect, useMemo, useState } from "react";

interface Props {
  from: string;
  to: string;
  onChange: (from: string, to: string) => void;
}

const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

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

function DateRangePicker({ from, to, onChange }: Props) {
  const { start, end } = useMemo(() => fromExternal(from, to), [from, to]);

  const today = useMemo(() => {
    const n = new Date();
    return new Date(n.getFullYear(), n.getMonth(), n.getDate());
  }, []);

  const [viewMonth, setViewMonth] = useState<Date>(() => {
    const anchor = start ?? end ?? today;
    return new Date(anchor.getFullYear(), anchor.getMonth(), 1);
  });
  const [hover, setHover] = useState<Date | null>(null);

  useEffect(() => {
    const anchor = start ?? end;
    if (!anchor) return;
    setViewMonth((prev) =>
      prev.getFullYear() === anchor.getFullYear() &&
      prev.getMonth() === anchor.getMonth()
        ? prev
        : new Date(anchor.getFullYear(), anchor.getMonth(), 1),
    );
  }, [from, to]);

  const monthLabel = `${MONTHS[viewMonth.getMonth()]} ${viewMonth.getFullYear()}`;

  const days = useMemo(() => {
    const cells: (Date | null)[] = [];
    const monthStart = new Date(
      viewMonth.getFullYear(),
      viewMonth.getMonth(),
      1,
    );
    const monthEnd = new Date(
      viewMonth.getFullYear(),
      viewMonth.getMonth() + 1,
      0,
    );
    for (let i = 0; i < monthStart.getDay(); i++) cells.push(null);
    for (let d = 1; d <= monthEnd.getDate(); d++) {
      cells.push(new Date(viewMonth.getFullYear(), viewMonth.getMonth(), d));
    }
    while (cells.length % 7 !== 0) cells.push(null);
    return cells;
  }, [viewMonth]);

  const navMonth = (delta: number) => {
    setViewMonth(
      new Date(viewMonth.getFullYear(), viewMonth.getMonth() + delta, 1),
    );
  };

  const pickingEnd = !!start && !end;

  const handleClick = (day: Date) => {
    if (!pickingEnd) {
      const next = toExternal(day, null);
      onChange(next.from, next.to);
      setHover(null);
      return;
    }
    if (start && day.getTime() >= start.getTime()) {
      const next = toExternal(start, day);
      onChange(next.from, next.to);
    } else {
      const next = toExternal(day, null);
      onChange(next.from, next.to);
    }
    setHover(null);
  };

  const handleClear = () => {
    onChange("", "");
    setHover(null);
  };

  const previewEnd =
    pickingEnd && hover && start && hover.getTime() >= start.getTime()
      ? hover
      : end;
  const previewStart = start;

  const formatRange = () => {
    if (!previewStart && !previewEnd) return "Select a start date";
    const fmt = (d: Date) =>
      d.toLocaleDateString(undefined, {
        month: "short",
        day: "numeric",
        year: "numeric",
      });
    if (previewStart && previewEnd) {
      if (sameDay(previewStart, previewEnd)) return fmt(previewStart);
      const total = diffDays(previewStart, previewEnd) + 1;
      return `${fmt(previewStart)} — ${fmt(previewEnd)} (${total} day${total === 1 ? "" : "s"})`;
    }
    if (previewStart) return `${fmt(previewStart)} — select end date`;
    return fmt(previewEnd!);
  };

  return (
    <div className="daterange">
      <div className="daterange-summary">
        <span className="daterange-summary-text">{formatRange()}</span>
        {(start || end) && (
          <button
            type="button"
            className="daterange-clear"
            onClick={handleClear}
          >
            Clear
          </button>
        )}
      </div>
      <div className="daterange-header">
        <button
          type="button"
          className="daterange-nav"
          onClick={() => navMonth(-1)}
          aria-label="Previous month"
        >
          ‹
        </button>
        <div className="daterange-title">{monthLabel}</div>
        <button
          type="button"
          className="daterange-nav"
          onClick={() => navMonth(1)}
          aria-label="Next month"
        >
          ›
        </button>
      </div>
      <div className="daterange-weekdays">
        {WEEKDAYS.map((w) => (
          <div key={w} className="daterange-weekday">
            {w}
          </div>
        ))}
      </div>
      <div className="daterange-grid" onMouseLeave={() => setHover(null)}>
        {days.map((d, i) => {
          if (!d)
            return <span key={i} className="daterange-day empty" aria-hidden />;
          const isStart = sameDay(d, previewStart);
          const isEnd = sameDay(d, previewEnd);
          const inRange =
            !!previewStart &&
            !!previewEnd &&
            d.getTime() > previewStart.getTime() &&
            d.getTime() < previewEnd.getTime();
          const isToday = sameDay(d, today);
          const isSingle =
            !!previewStart &&
            !!previewEnd &&
            sameDay(previewStart, previewEnd) &&
            isStart;
          const cls = [
            "daterange-day",
            isStart ? "is-start" : "",
            isEnd ? "is-end" : "",
            inRange ? "is-in-range" : "",
            isToday ? "is-today" : "",
            isSingle ? "is-single" : "",
          ]
            .filter(Boolean)
            .join(" ");
          return (
            <button
              key={i}
              type="button"
              className={cls}
              onClick={() => handleClick(d)}
              onMouseEnter={() => pickingEnd && setHover(d)}
            >
              <span className="daterange-day-num">{d.getDate()}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

export default DateRangePicker;
