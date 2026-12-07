// Replaces zod's locale index in the bundle. zod configures English itself; the other
// locales (about 160 KB minified) are never used here.
export { default as en } from "zod/v4/locales/en.js";
