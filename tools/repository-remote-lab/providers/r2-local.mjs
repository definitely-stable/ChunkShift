// Isolated Miniflare local R2 binding, no remote Worker or real account.
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
const require = createRequire(join(process.env.LOCAL_LAB_TOOLS, "package.json"));
const { Miniflare, convertV4MiniflareOptions } = require("miniflare");
const { bucket, port, accessKeyId, secretAccessKey } =
  JSON.parse(readFileSync("local.json", "utf8"));
const mf = new Miniflare(convertV4MiniflareOptions({
  host: "127.0.0.1",
  port,
  cf: false,
  workers: [{
    modules: true,
    compatibilityDate: "2026-12-17",
    script: "export default { fetch() { return new Response('local test only', {status:404}) } };",
    outboundService: () => new Response("No outbound requests", { status: 403 }),
    r2Buckets: { BUCKET: { id: bucket, s3Credentials: { accessKeyId, secretAccessKey } } },
  }],
  r2Persist: false,
  unsafeEnableSharedStorage: false,
}));
const stopped = new Promise((resolve) => {
  process.once("SIGTERM", resolve);
  process.once("SIGINT", resolve);
});
try {
  const url = await mf.ready;
  if (url.hostname !== "127.0.0.1" || Number(url.port) !== port) {
    throw new Error("Unexpected host");
  }
  writeFileSync("ready", "ok\n");
  await stopped;
} finally {
  await mf.dispose();
}
