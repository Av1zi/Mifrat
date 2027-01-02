// The Metrics tab: visitors, people on the site now, hot parts and hot builds.

import { weekStart, type ActivityStats, type HotItems } from "../activity";
import { BUILD_SLOTS } from "../build";
import { mergeAliases, type VisitorStats } from "../popular";
import { productPath } from "../state";
import type { IndexRow } from "../types";
import { html, type Html } from "../ui/html";
import { ilDateKey, ilDay, ilTime, ils, n, pct } from "./format";

export interface MetricsData {
  /** This browser is left out of the counts (visit.ts). */
  ignored?: boolean;
  visitors: VisitorStats | null;
  activity: ActivityStats | null;
  index: IndexRow[] | null;
  /** Retired product id -> the id that replaced it. */
  aliases: Record<string, string>;
}

type Point = { day: string; visitors: number | null };

const DAY_MS = 86_400_000;
const CHART_DAYS = 30;
const PARTS_SHOWN = 20;

function shift(day: string, by: number): string {
  return new Date(Date.parse(`${day}T00:00:00Z`) + by * DAY_MS).toISOString().slice(0, 10);
}

/** The `count` days ending at `last`; null before counting began, 0 on a day nobody came. */
export function daySeries(days: VisitorStats["days"], last: string, count: number): Point[] {
  const byDay = new Map(days.map((d) => [d.period, d.visitors]));
  const first = days.at(-1)?.period ?? "9999";
  return Array.from({ length: count }, (_, i) => {
    const day = shift(last, i - count + 1);
    return { day, visitors: day < first ? null : byDay.get(day) ?? 0 };
  });
}

export function average(points: Point[]): number | null {
  const known = points.flatMap((p) => (p.visitors === null ? [] : [p.visitors]));
  return known.length ? known.reduce((a, b) => a + b, 0) / known.length : null;
}

/** Weekly counts began a day after daily ones; the first week's real total replaces the short one. */
export function mergeFirstWeek(weeks: ActivityStats["weeks"], first: VisitorStats["firstWeek"]): ActivityStats["weeks"] {
  if (!first) return weeks;
  return [...weeks.filter((w) => w.period !== first.period), first].sort((a, b) => b.period.localeCompare(a.period));
}

/** Full weeks only: this week is still running, and the first counted one began partway. */
export function weeklyAverage(weeks: ActivityStats["weeks"], today: string): number | null {
  const full = weeks.slice(0, -1).filter((w) => w.period < weekStart(today));
  return full.length ? full.reduce((a, w) => a + w.visitors, 0) / full.length : null;
}

function avgText(value: number | null): string {
  return value === null ? "–" : value.toLocaleString("en-US", { maximumFractionDigits: value < 10 ? 1 : 0 });
}

/** A round, even number at or above the largest value, so half of it is whole too. */
export function axisTop(max: number): number {
  if (max <= 4) return 4;
  const unit = 10 ** Math.floor(Math.log10(max));
  return [1, 1.5, 2, 3, 4, 5, 6, 8, 10, 20].map((m) => m * unit).find((v) => v >= max && v % 2 === 0) ?? max;
}

type Tone = "new" | "back" | "plain";

const TONE_LABEL: Record<Tone, string> = { new: "New", back: "Returning", plain: "" };

interface Column {
  /** Shown under the column; most are blank to keep the axis quiet. */
  tick: string;
  /** null: nothing to show there, so the column does not react. */
  tip: { title: string; text: string; note?: string } | null;
  /** Stacked from the bottom up. */
  parts: Array<{ tone: Tone; value: number }>;
}

const sum = (c: Column): number => c.parts.reduce((total, p) => total + p.value, 0);

/** Stacked columns from zero. The hovered or tapped one shows its numbers right above it. */
function columns(label: string, cols: Column[]): Html {
  const top = axisTop(Math.max(0, ...cols.map(sum)));
  const labelled = cols.length <= 14;
  const side = (i: number) => (i < cols.length / 3 ? "start" : i >= (2 * cols.length) / 3 ? "end" : "mid");
  return html`<div class="colchart" role="group" aria-label="${label}">
    <div class="colchart__axis" aria-hidden="true"><span>${n(top)}</span><span>${n(top / 2)}</span><span>0</span></div>
    <div class="colchart__plot">
      ${cols.map((c, i) => {
        if (!c.tip) return html`<div class="colchart__col"></div>`;
        const total = sum(c);
        const split = c.parts.length > 1;
        const spoken = [c.tip.title, c.tip.text, ...(split ? c.parts.map((p) => `${TONE_LABEL[p.tone]} ${p.value}`) : []), c.tip.note ?? ""];
        return html`<div class="colchart__col is-live" tabindex="0" role="img" aria-label="${spoken.filter(Boolean).join(", ")}" style="${`--h:${(100 * total) / top}%`}">
          <span class="colchart__stack">${[...c.parts].reverse().filter((p) => p.value > 0).map((p) => html`<span class="colchart__part colchart__part--${p.tone}" style="${`flex-grow:${p.value}`}"></span>`)}</span>
          ${labelled && total > 0 ? html`<span class="colchart__value" aria-hidden="true">${n(total)}</span>` : ""}
          <span class="colchart__tip colchart__tip--${side(i)}" aria-hidden="true">
            <span class="colchart__when">${c.tip.title}</span>
            <strong>${c.tip.text}</strong>
            ${split ? [...c.parts].reverse().map((p) => html`<span class="colchart__row"><span class="colchart__key colchart__part--${p.tone}"></span>${TONE_LABEL[p.tone]}<b>${n(p.value)}</b></span>`) : ""}
            ${c.tip.note ? html`<span class="colchart__when">${c.tip.note}</span>` : ""}
          </span>
        </div>`;
      })}
    </div>
    <div class="colchart__ticks${cols.length > 14 ? " colchart__ticks--tight" : ""}" aria-hidden="true">${cols.map((c) => html`<span>${c.tick}</span>`)}</div>
  </div>`;
}

function dayLabel(day: string): string {
  return ilDay(`${day}T12:00:00Z`);
}

function plural(value: number, one: string): string {
  return `${n(value)} ${one}${value === 1 ? "" : "s"}`;
}

function visitorChart(days: VisitorStats["days"], today: string): Html {
  // Starts at the first counted day, so a young site is not a mostly empty graph.
  const counted = days.length ? (Date.parse(today) - Date.parse(days.at(-1)!.period)) / DAY_MS + 1 : 0;
  const size = Math.min(CHART_DAYS, Math.max(7, counted));
  const fresh = new Map(days.map((d) => [d.period, d.fresh]));
  const cols = daySeries(days, today, size).map(({ day, visitors }, i): Column => {
    const isNew = fresh.get(day) ?? 0;
    return {
      tick: size <= 14 || (size - 1 - i) % 7 === 0 ? dayLabel(day).replace(/^\w+,? /, "") : "",
      tip: visitors === null ? null : { title: dayLabel(day), text: plural(visitors, "visitor"), note: day === today ? "Today, so far" : undefined },
      parts: visitors === null ? [] : [{ tone: "back", value: visitors - isNew }, { tone: "new", value: isNew }],
    };
  });
  return html`<section class="panel">
    <h2 class="panel__title">Visitors per day</h2>
    <p class="legend"><span class="legend__item"><span class="colchart__key colchart__part--new"></span>New devices</span><span class="legend__item"><span class="colchart__key colchart__part--back"></span>Returning devices</span></p>
    ${columns("Visitors per day", cols)}
  </section>`;
}

/** The busiest 5 minutes of each of the last 24 hours. */
function liveChart(live: ActivityStats["live"], now: Date): Html {
  const hour = 3_600_000;
  const current = Math.floor(now.getTime() / hour);
  const peak = new Map<number, number>();
  for (const w of live) {
    const h = Math.floor(Date.parse(w.at) / hour);
    peak.set(h, Math.max(peak.get(h) ?? 0, w.browsers));
  }
  const cols = Array.from({ length: 24 }, (_, i): Column => {
    const h = current - 23 + i;
    const time = (at: number) => ilTime(new Date(at * hour).toISOString());
    const value = peak.get(h) ?? 0;
    return {
      tick: (23 - i) % 4 === 0 ? time(h) : "",
      tip: {
        title: h === current ? `Since ${time(h)}` : `${time(h)} to ${time(h + 1)}`,
        text: value ? `Up to ${n(value)} at once` : "Nobody",
      },
      parts: [{ tone: "plain", value }],
    };
  });
  return html`<section class="panel">
    <h2 class="panel__title">On the site, last 24 hours</h2>
    <p class="panel__lede">The busiest 5 minutes of each hour, Israel time.</p>
    ${columns("People on the site at once, by hour", cols)}
  </section>`;
}

/** Parts by id with retired ids folded in; parts that left the catalog are dropped. */
export function rankParts(items: HotItems["parts"], d: MetricsData): Array<{ row: IndexRow; views: number }> {
  const byId = new Map((d.index ?? []).map((row) => [row[0], row]));
  return mergeAliases(items.map((p) => ({ id: p.id, builds: p.views })), new Map(Object.entries(d.aliases)))
    .flatMap(({ id, builds }) => {
      const row = byId.get(id);
      return row ? [{ row, views: builds }] : [];
    })
    .slice(0, PARTS_SHOWN);
}

function hotParts(items: HotItems, d: MetricsData): Html {
  const rows = rankParts(items.parts, d);
  if (!rows.length) return html`<p class="panel__lede">No part views counted in this period yet.</p>`;
  return html`<div class="table-wrap"><table class="table">
    <thead><tr><th>Part</th><th class="num">Views</th><th>Category</th><th class="num">From</th></tr></thead>
    <tbody>${rows.map(({ row: [id, category, price, , name], views }) => html`<tr>
      <td class="title"><a href="${`/${productPath(category, id)}`}" target="_blank" rel="noopener">${name ?? id}</a></td>
      <td class="num">${n(views)}</td><td>${category.replace(/_/g, " ")}</td><td class="num">${ils(price)}</td>
    </tr>`)}</tbody>
  </table></div>`;
}

function hotBuilds(items: HotItems, d: MetricsData): Html {
  if (!items.builds.length) return html`<p class="panel__lede">No build links opened in this period yet.</p>`;
  const byId = new Map((d.index ?? []).map((row) => [row[0], row]));
  return html`<div class="table-wrap"><table class="table">
    <thead><tr><th>Build</th><th class="num">Opens</th><th>Main parts</th><th class="num">Parts</th><th class="num">Price now</th></tr></thead>
    <tbody>${items.builds.map(({ id, views, build }) => {
      const ids = BUILD_SLOTS.flatMap((slot) => build[slot.id] ?? []);
      const rowOf = (part: string) => byId.get(d.aliases[part] ?? part);
      const main = ["cpu", "gpu"].flatMap((slot) => build[slot] ?? []).flatMap((part) => rowOf(part)?.[4] ?? []);
      const prices = ids.map((part) => rowOf(part)?.[2] ?? null);
      const total = prices.reduce<number>((sum, p) => sum + (p ?? 0), 0);
      const unpriced = prices.filter((p) => p === null).length;
      return html`<tr>
        <td class="nowrap"><a href="${`/list/${encodeURIComponent(id)}`}" target="_blank" rel="noopener"><code>${id}</code></a></td>
        <td class="num">${n(views)}</td>
        <td class="title">${main.length ? main.join(" · ") : html`<span class="text-dim">No processor or graphics card</span>`}</td>
        <td class="num">${ids.length}</td>
        <td class="num">${ils(total)}${unpriced ? html`<br><span class="text-dim">${unpriced} without a price</span>` : ""}</td>
      </tr>`;
    })}</tbody>
  </table></div>`;
}

function periodTable(title: string, list: ActivityStats["weeks"], label: (period: string) => string): Html {
  return html`<div><h3>${title}</h3><div class="table-wrap"><table class="table">
    <thead><tr><th>Period</th><th class="num">Visitors</th></tr></thead>
    <tbody>${list.length
      ? list.map((r) => html`<tr><td>${label(r.period)}</td><td class="num">${n(r.visitors)}</td></tr>`)
      : html`<tr><td colspan="2" class="empty">Nothing counted yet.</td></tr>`}</tbody>
  </table></div></div>`;
}

export function metricsView(d: MetricsData, now: Date, days: number): Html {
  const { visitors, activity } = d;
  if (!visitors && !activity) {
    return html`<section class="panel"><h2 class="panel__title">Metrics</h2>
      <p class="panel__lede">Not available here. The counts come from the Worker on the deployed site.</p></section>`;
  }
  const today = ilDateKey(now);
  const count = (list: ActivityStats["weeks"] | undefined, period: string) =>
    list ? list.find((r) => r.period === period)?.visitors ?? 0 : null;
  const weeks = mergeFirstWeek(activity?.weeks ?? [], visitors?.firstWeek ?? null);
  const freshOn = (from: string) =>
    visitors ? visitors.days.filter((r) => r.period >= from).reduce((total, r) => total + r.fresh, 0) : null;
  // Averages use finished days, so a morning does not drag them down.
  const finished = daySeries(visitors?.days ?? [], shift(today, -1), 30);
  const last7 = average(finished.slice(-7));
  const before = finished.slice(-14, -7);
  const previous = before.every((p) => p.visitors !== null) ? average(before) : null;
  const trend = last7 !== null && previous ? `, ${pct(last7 - previous, previous)} on the week before` : "";
  const tile = (value: string, label: string, id = "") =>
    html`<div class="tile"><span class="tile__v"${id ? html` id="${id}"` : ""}>${value}</span><span class="tile__k">${label}</span></div>`;
  const period = days === 30 ? 30 : 7;
  const hot = activity ? (period === 30 ? activity.month : activity.week) : null;
  const choice = (value: number) =>
    html`<a class="btn btn--ghost btn--sm" href="${`#visitors${value === 7 ? "" : `?days=${value}`}`}"${value === period ? html` aria-current="true"` : ""}>Last ${value} days</a>`;
  return html`
    <section class="tiles">
      ${tile(n(activity?.now), "on the site now", "live-now")}
      ${tile(n(count(visitors?.days, today)), "visitors today")}
      ${tile(n(activity || visitors ? count(weeks, weekStart(today)) : null), "visitors this week")}
      ${tile(n(count(visitors?.months, today.slice(0, 7))), "visitors this month")}
      ${tile(n(visitors?.all), "visitors since counting began")}
    </section>
    <section class="tiles">
      ${tile(n(freshOn(today)), "new devices today")}
      ${tile(n(freshOn(shift(today, -6))), "new devices, last 7 days")}
      ${tile(avgText(last7), `daily average, last 7 days${trend}`)}
      ${tile(avgText(average(finished)), "daily average, last 30 days")}
      ${tile(avgText(weeklyAverage(weeks, today)), "weekly average, full weeks")}
    </section>
    <p class="metrics__self">${d.ignored ? "This browser is not counted." : "Your own visits from this browser are counted."}
      <button type="button" class="btn btn--ghost btn--sm" id="ignore-me">${d.ignored ? "Count this browser" : "Don't count this browser"}</button></p>
    ${visitors ? visitorChart(visitors.days, today) : ""}
    ${activity ? liveChart(activity.live, now) : ""}
    ${hot ? html`
      <div class="metrics__period">${choice(7)}${choice(30)}</div>
      ${activity?.capped ? html`<p class="panel warn">Today passed the daily limit for counting views, so later views today are missing below. Visitor numbers are not affected.</p>` : ""}
      <section class="panel">
        <h2 class="panel__title">Hot parts</h2>
        <p class="panel__lede">Most viewed part pages. A visitor counts once per part per day.</p>
        ${hotParts(hot, d)}
      </section>
      <section class="panel">
        <h2 class="panel__title">Hot builds</h2>
        <p class="panel__lede">Build links opened most. A visitor counts once per link per day; building something without opening its link does not count.</p>
        ${hotBuilds(hot, d)}
      </section>` : html`<p class="panel">Live counts, hot parts and hot builds did not load. Try Reload.</p>`}
    <section class="panel">
      <details>
        <summary>All numbers, and how they are counted</summary>
        <p class="panel__lede metrics__how">A visitor is a browser: one person on a phone and a PC counts twice, and clearing site data counts again. A device is new the first time its browser is ever counted. Browsers that ask not to be tracked, Claude's test browsers and browsers you leave out above are not counted. "On the site now" is browsers with the page visible in the last 5 to 10 minutes. The weekly average skips the current week and the first one counted. Views are kept for 90 days.</p>
        <div class="metrics__tables">
          ${periodTable("By day", visitors?.days ?? [], dayLabel)}
          ${periodTable("By week", weeks, (p) => `From ${dayLabel(p)}`)}
          ${periodTable("By month", visitors?.months ?? [], (p) => p)}
        </div>
      </details>
    </section>`;
}
