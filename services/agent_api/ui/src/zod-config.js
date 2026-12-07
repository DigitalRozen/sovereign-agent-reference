// Turns off zod's JIT before any zod schema exists. Import this module first.
//
// A ZodObject reads zod's `allowsEval` probe (`new Function("")`) when the schema is
// created, unless `jitless` is already set. The probe is caught, but the page's CSP
// (no 'unsafe-eval') still reports it as a securitypolicyviolation. lang-core and
// react-lang create schemas at module load, so the setting has to come before them.
// This writes the shared globalThis.__zod_globalConfig, so it covers every zod import
// ("zod", "zod/v4", "zod/v4/core") in the bundle.

import { config } from "zod/v4/core";

config({ jitless: true });
