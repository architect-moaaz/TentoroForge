// One of Node's own modules (`fs`, `stream`, `node:crypto`) inside a browser preview.
// Server code a page's load reaches asks for them; the preview never runs that
// code for real. CommonJS, so every named import resolves; each value can be
// read, called, constructed and extended (`class X extends stream.Transform`),
// so a package's top level that only defines things still loads.
function stand() {
  const fn = function () {};
  return new Proxy(fn, {
    get(target, key) {
      if (key === "prototype") return target.prototype;
      if (key === "__esModule") return false;
      if (key === Symbol.toPrimitive) return () => "";
      if (key === "then") return undefined; // never mistaken for a promise
      return stand();
    },
    apply: () => undefined,
    construct: () => ({}),
  });
}
module.exports = stand();
