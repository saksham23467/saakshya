import { getIdentity } from "../cursor/identity.js";

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const headers = JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}");
const identity = await getIdentity(headers);
if (!identity.verified || (identity.kind !== "person" && identity.kind !== "key") || !identity.sub) {
  process.stdout.write(JSON.stringify({ verified: false }));
} else {
  process.stdout.write(
    JSON.stringify({
      verified: true,
      sub: identity.sub,
      name: identity.name || "",
      kind: identity.kind,
      simulated: identity.simulated === true,
    }),
  );
}
