import { execFileSync } from "node:child_process";
import { mkdir, readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
const pkg = JSON.parse(
  await readFile(
    new URL("../node_modules/openapi-typescript/package.json", import.meta.url),
    "utf8",
  ),
);
const entry =
  typeof pkg.bin === "string" ? pkg.bin : pkg.bin["openapi-typescript"];
const schema = new URL(
  "../../docs/evaluation/turnstile-openapi.json",
  import.meta.url,
);
const output = new URL("../../.local/current-api-check.d.ts", import.meta.url);
await mkdir(new URL("../../.local/", import.meta.url), { recursive: true });
execFileSync(
  process.execPath,
  [
    fileURLToPath(
      new URL("../node_modules/openapi-typescript/" + entry, import.meta.url),
    ),
    fileURLToPath(schema),
    "-o",
    fileURLToPath(output),
  ],
  { stdio: "pipe" },
);
const expected = await readFile(
  new URL("../src/generated/api.d.ts", import.meta.url),
  "utf8",
);
const actual = await readFile(output, "utf8");
if (expected.replaceAll("\r\n", "\n") !== actual.replaceAll("\r\n", "\n"))
  throw new Error(
    "API types drifted. Run npm run generate:api, then inspect the generated contracts.",
  );
console.log(
  "Generated API contracts match the saved public Turnstile OpenAPI schema.",
);
