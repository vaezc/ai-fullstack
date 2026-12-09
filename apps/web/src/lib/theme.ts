import { createColorScheme, createLocalStorage } from "@ui-sdk/core";

export const THEME_STORAGE_KEY = "ai-fullstack-color-scheme";

export const colorScheme = createColorScheme({
  storage: createLocalStorage(THEME_STORAGE_KEY),
  global: true,
});
