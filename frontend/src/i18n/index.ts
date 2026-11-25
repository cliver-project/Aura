import type { TranslationBundle } from "cliver-playbook-app-basic/i18n/createI18n.ts";

import en from "../locales/en.json";
import zh from "../locales/zh.json";

/** Aura's own translations, merged over the packages' bundles. */
export const projectTranslations: TranslationBundle = { en, zh };
