import { useLang } from "./context";

/** Translated label for a backend enum value, or the value made readable. */
export function labelFor(
  map: Readonly<Record<string, string>> | undefined,
  value: string | null | undefined,
  fallback = "—",
): string {
  if (value === null || value === undefined || value === "") return fallback;
  const hit = map?.[value] ?? map?.[value.toLowerCase()] ?? map?.[value.toUpperCase()];
  return hit ?? value.replace(/_/g, " ");
}

/** BCP 47 locale for dates and times in the current UI language. */
export function useDateLocale(): "sv-SE" | "en-GB" {
  const { lang } = useLang();
  return lang === "sv" ? "sv-SE" : "en-GB";
}

/** Replace {name} placeholders: fill("{n} trades", { n: 3 }) -> "3 trades". */
export function fill(
  template: string,
  vars: Readonly<Record<string, string | number>>,
): string {
  return template.replace(/\{(\w+)\}/g, (match, key: string) =>
    key in vars ? String(vars[key]) : match,
  );
}
