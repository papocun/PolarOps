const DATE = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC",
});
const CLOCK = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });

export const stamp = (moment: string | null | undefined) =>
  moment ? `${DATE.format(new Date(moment))} UTC` : "not recorded";
export const clock = (moment: string) => CLOCK.format(new Date(moment));

export function age(moment: string | null | undefined): string {
  if (!moment) return "no telemetry";
  const seconds = (Date.now() - new Date(moment).getTime()) / 1000;
  if (seconds < 3600) return `${Math.max(Math.floor(seconds / 60), 0)} min old`;
  if (seconds < 172_800) return `${Math.floor(seconds / 3600)} h old`;
  return `${Math.floor(seconds / 86_400)} days old`;
}

export const celsius = (value: number | null | undefined) =>
  value === null || value === undefined ? "unknown" : `${value.toFixed(2)} °C`;
export const percent = (value: number | null | undefined) =>
  value === null || value === undefined ? "n/a" : `${Math.round(value * 100)}%`;
export const words = (value: string) => value.replaceAll("_", " ");
