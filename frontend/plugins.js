// The two things the build does besides Vite's own. Plain JavaScript, because
// it runs in Node, whose types would otherwise be added to the page's code.
import { brotliCompressSync, constants, gzipSync } from "node:zlib";
import { readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { build as bundle } from "esbuild";

const HERE = dirname(fileURLToPath(import.meta.url));

/**
 * What the page asks for before its bundle has arrived.
 *
 * src/early.ts goes into index.html itself, where its comment stands, so that
 * the first requests leave with the page. Beside it, in a build, go the hints
 * for what the bundle would only find out it needs once it had run: the face,
 * and the map with its worker and its lettering.
 */
export function early(api) {
  return {
    name: "early",
    transformIndexHtml: {
      order: "post",
      async handler(html, ctx) {
        const out = await bundle({
          entryPoints: [resolve(HERE, "src/early.ts")], bundle: true, write: false, minify: true, format: "iife", target: "es2020",
          define: { "import.meta.env.VITE_API_BASE": JSON.stringify(api) },
        });
        // A closing tag inside a string would end the script.
        const script = out.outputFiles[0].text.trim().replace(/<\/(script)/gi, "<\\/$1");
        let page = html.replace("<!-- early.ts -->", () => `<script>${script}</script>`);
        // The loading screen's drawing, which the app has as well (components/ui/Plate.tsx).
        page = page.replace("<!-- plate.svg -->", () => readFileSync(resolve(HERE, "src/plate.svg"), "utf8").replace(/\s*\n\s*/g, ""));
        if (!ctx.bundle) return page;
        const files = Object.values(ctx.bundle);
        const named = (re) => files.find((f) => re.test(f.fileName))?.fileName;
        const map = files.find((f) => f.type === "chunk" && f.isDynamicEntry && f.facadeModuleId?.endsWith("MapView.tsx"));
        const face = named(/hanken-grotesk-latin-wght-normal/), worker = named(/maplibre-gl-worker/), font = named(/hanken-grotesk-latin-500-normal.*woff2$/);
        if (!map || map.type !== "chunk" || !face || !worker || !font) throw new Error("early: the build has no map, worker, face or lettering to name");
        const look = [...(map.viteMetadata?.importedCss ?? [])];
        page = page
          .replace("<!-- face -->", `<link rel="preload" as="font" type="font/woff2" href="/${face}" crossorigin />`)
          .replace("null /* the map's files */", () => JSON.stringify({ code: [map.fileName, ...map.imports].map((f) => `/${f}`), look: look.map((f) => `/${f}`), worker: `/${worker}`, font: `/${font}` }));
        // The app's stylesheet stands after the loading screen instead of in
        // the head, where it kept that screen from being drawn until it had
        // come. The app is mounted by a module, which waits for it either way.
        const sheet = /\s*<link rel="stylesheet"[^>]*>/.exec(page)?.[0];
        if (!sheet) throw new Error("early: the page names no stylesheet");
        return page.replace(sheet, "").replace("<!-- styles -->", sheet.trim());
      },
    },
  };
}

/** Leaves a brotli and a gzip copy beside every file worth packing, at the
 *  slowest and smallest setting, for app/pages.py to send as they are. */
export function packed() {
  let out = "";
  return {
    name: "packed",
    apply: "build",
    configResolved(c) {
      out = resolve(c.root, c.build.outDir);
    },
    closeBundle() {
      for (const name of readdirSync(out, { recursive: true })) {
        const path = join(out, name);
        if (!/\.(js|mjs|css|html|svg|json|txt)$/.test(name) || !statSync(path).isFile()) continue;
        const plain = readFileSync(path);
        if (plain.length < 1024) continue;
        writeFileSync(`${path}.br`, brotliCompressSync(plain, { params: { [constants.BROTLI_PARAM_QUALITY]: 11, [constants.BROTLI_PARAM_SIZE_HINT]: plain.length } }));
        writeFileSync(`${path}.gz`, gzipSync(plain, { level: 9 }));
      }
    },
  };
}
