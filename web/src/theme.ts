/** Light, dark, or whatever the system says. The choice is kept in localStorage; the resolved theme is written to
 * <html data-theme>, which the dark tokens in styles.css (and the 3D scene) follow. */
import { useSyncExternalStore } from "react";

export type ThemeChoice = "system" | "light" | "dark";
const KEY = "prove-theme";
const media = () => window.matchMedia("(prefers-color-scheme: dark)");

export function themeChoice(): ThemeChoice {
  try {
    const saved = localStorage.getItem(KEY);
    return saved === "light" || saved === "dark" ? saved : "system";
  } catch {
    return "system";
  }
}

export const resolvedTheme = (choice = themeChoice()): "light" | "dark" =>
  choice === "system" ? (media().matches ? "dark" : "light") : choice;

export function applyTheme(): void {
  const root = document.documentElement;
  const theme = resolvedTheme();
  if (root.dataset.theme !== theme) {
    root.dataset.theme = theme;
    window.dispatchEvent(new CustomEvent("prove:theme", { detail: theme }));
  }
  root.dataset.themeChoice = themeChoice();
}

export function setThemeChoice(choice: ThemeChoice): void {
  try {
    if (choice === "system") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, choice);
  } catch {
    // private browsing: the choice lasts for this page
  }
  applyTheme();
  window.dispatchEvent(new Event("prove:theme-choice"));
}

/** Call once at start: applies the theme before the first paint and follows the system while the choice is "system". */
export function startTheme(): void {
  applyTheme();
  media().addEventListener("change", applyTheme);
  window.addEventListener("storage", (event) => { if (event.key === KEY) applyTheme(); }); // another tab changed it
}

const subscribe = (notify: () => void) => {
  window.addEventListener("prove:theme-choice", notify);
  window.addEventListener("storage", notify);
  return () => {
    window.removeEventListener("prove:theme-choice", notify);
    window.removeEventListener("storage", notify);
  };
};
export const useThemeChoice = () => useSyncExternalStore(subscribe, themeChoice);
