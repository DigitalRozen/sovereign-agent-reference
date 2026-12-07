// Replaces @openuidev/devtools in the bundle. The real package loads a script from
// cdn.jsdelivr.net at runtime; this app must make no external requests.
export function OpenUIDevtools() {
  return null;
}
export function mountOpenUIDevtoolsFromCdn() {
  return () => {};
}
