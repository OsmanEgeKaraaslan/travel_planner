import { mkdir, readFile, writeFile } from "node:fs/promises";
const source = new URL(
  "../../backend/data/demo/scenarios.json",
  import.meta.url,
);
const destination = new URL("../src/generated/", import.meta.url);
const demo = JSON.parse(await readFile(source, "utf8"));
if (
  demo.version !== "phase6-demo-v1" ||
  demo.live_execution !== false ||
  demo.scenarios.length !== 5
) {
  throw new Error(
    "Expected the versioned, source-backed Phase 6 demo artifact",
  );
}
await mkdir(destination, { recursive: true });
await writeFile(
  new URL("demo.json", destination),
  JSON.stringify(demo, null, 2) + "\n",
);
console.log(
  "Synchronized five source-backed static demo scenarios; no provider calls.",
);
