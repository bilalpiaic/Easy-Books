// Serwist always emits import("esbuild-wasm") next to the native esbuild
// import. This app sets useNativeEsbuild, and the service worker is generated
// during `next build`. OpenNext still has to resolve the wasm specifier.

async function build() {
  throw new Error("esbuild-wasm is not used; the service worker is built with native esbuild")
}

module.exports = { build }
