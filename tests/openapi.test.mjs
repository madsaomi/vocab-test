import assert from "node:assert/strict";
import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import test from "node:test";

const rootDir = path.resolve(import.meta.dirname, "..");
const specPath = path.join(rootDir, "openapi", "v1.json");
const apiDir = path.join(rootDir, "src", "app", "api");

function resolveJsonPointer(doc, ref) {
  assert.ok(typeof ref === "string" && ref.startsWith("#/"), `External or invalid $ref: ${ref}`);
  const segments = ref
    .slice(2)
    .split("/")
    .map((segment) => segment.replaceAll("~1", "/").replaceAll("~0", "~"));
  let current = doc;
  for (const segment of segments) {
    assert.ok(
      current !== null && typeof current === "object" && Object.hasOwn(current, segment),
      `Unresolved $ref ${ref} at segment "${segment}"`,
    );
    current = current[segment];
  }
  return current;
}

function collectRefs(node, refs = []) {
  if (Array.isArray(node)) {
    for (const item of node) collectRefs(item, refs);
  } else if (node !== null && typeof node === "object") {
    for (const [k, v] of Object.entries(node)) {
      if (k === "$ref" && typeof v === "string") refs.push(v);
      else collectRefs(v, refs);
    }
  }
  return refs;
}

function resolveSchema(doc, schema, seen = new Set()) {
  if (!schema || typeof schema !== "object") return schema;
  if (typeof schema.$ref === "string") {
    assert.equal(seen.has(schema.$ref), false, `Cyclic $ref detected: ${schema.$ref}`);
    seen.add(schema.$ref);
    return resolveSchema(doc, resolveJsonPointer(doc, schema.$ref), seen);
  }
  return schema;
}

function collectVariants(doc, schema) {
  const resolved = resolveSchema(doc, schema);
  if (!resolved || typeof resolved !== "object") return [];
  const composite = resolved.oneOf ?? resolved.anyOf;
  if (Array.isArray(composite)) {
    return composite.flatMap((variant) => collectVariants(doc, variant));
  }
  if (Array.isArray(resolved.allOf)) {
    const merged = { type: "object", properties: {}, required: [] };
    for (const part of resolved.allOf) {
      const sub = resolveSchema(doc, part);
      if (sub?.properties) Object.assign(merged.properties, sub.properties);
      if (Array.isArray(sub?.required)) merged.required.push(...sub.required);
    }
    return [merged];
  }
  return [resolved];
}

async function discoverApiRoutes(dir, prefix = "/api") {
  const entries = await readdir(dir, { withFileTypes: true });
  const discovered = [];
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      const segment = entry.name.startsWith("[") && entry.name.endsWith("]")
        ? `{${entry.name.slice(1, -1)}}`
        : entry.name;
      discovered.push(...(await discoverApiRoutes(full, `${prefix}/${segment}`)));
    } else if (entry.isFile() && entry.name === "route.ts") {
      const source = await readFile(full, "utf8");
      const methods = [...source.matchAll(/export\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE)\b/g)]
        .map((match) => match[1].toLowerCase());
      assert.ok(methods.length > 0, `Route ${full} exports no HTTP method handlers`);
      discovered.push({ apiPath: prefix, methods });
    }
  }
  return discovered;
}

test("openapi/v1.json is valid OpenAPI 3.0.3 with full ref resolution and security schemes", async () => {
  const raw = await readFile(specPath, "utf8");
  const spec = JSON.parse(raw);

  assert.equal(spec.openapi, "3.0.3");
  assert.ok(typeof spec.info?.title === "string" && spec.info.title.length > 0);
  assert.ok(typeof spec.info?.version === "string" && spec.info.version.length > 0);

  assert.ok(Array.isArray(spec.servers) && spec.servers.length >= 2);
  const serverUrls = spec.servers.map((s) => s.url);
  assert.ok(serverUrls.includes("http://localhost:3000"));
  assert.ok(serverUrls.includes("/"));

  const schemes = spec.components?.securitySchemes;
  assert.ok(schemes && typeof schemes === "object");
  assert.equal(schemes.SupabaseSessionCookie?.type, "apiKey");
  assert.equal(schemes.SupabaseSessionCookie?.in, "cookie");
  assert.equal(schemes.TelegramWebhookSecret?.type, "apiKey");
  assert.equal(schemes.TelegramWebhookSecret?.in, "header");
  assert.equal(schemes.TelegramWebhookSecret?.name, "x-telegram-bot-api-secret-token");
  assert.equal(schemes.CronBearerAuth?.type, "http");
  assert.equal(schemes.CronBearerAuth?.scheme, "bearer");

  const refs = collectRefs(spec);
  assert.ok(refs.length > 0, "Expected component $refs in OpenAPI spec");
  for (const ref of refs) {
    resolveJsonPointer(spec, ref);
  }
});

test("openapi/v1.json documents 100% of src/app/api routes and HTTP methods", async () => {
  const spec = JSON.parse(await readFile(specPath, "utf8"));
  const routes = await discoverApiRoutes(apiDir);
  assert.ok(routes.length >= 11, `Expected at least 11 API route files, found ${routes.length}`);

  for (const { apiPath, methods } of routes) {
    const pathItem = spec.paths?.[apiPath];
    assert.ok(pathItem, `Missing OpenAPI path entry for ${apiPath}`);
    for (const method of methods) {
      const operation = pathItem[method];
      assert.ok(operation, `Missing OpenAPI operation ${method.toUpperCase()} ${apiPath}`);
      assert.ok(
        operation.responses && Object.keys(operation.responses).length > 0,
        `Missing responses for ${method.toUpperCase()} ${apiPath}`,
      );
      for (const [status, rawResp] of Object.entries(operation.responses)) {
        assert.match(status, /^[1-5]\d\d|default$/);
        const resp = resolveSchema(spec, rawResp);
        assert.ok(typeof resp.description === "string" && resp.description.length > 0);
      }
    }
  }
});

test("openapi/v1.json schemas match /api/sessions/{id}/answers and /finish contracts", async () => {
  const spec = JSON.parse(await readFile(specPath, "utf8"));

  // 1. POST /api/sessions/{id}/answers
  const answersOp = spec.paths?.["/api/sessions/{id}/answers"]?.post;
  assert.ok(answersOp);
  const answerParams = [...(spec.paths["/api/sessions/{id}/answers"].parameters ?? []), ...(answersOp.parameters ?? [])]
    .map((p) => resolveSchema(spec, p));
  assert.ok(answerParams.some((p) => p.name === "id" && p.in === "path" && p.required === true));

  const ansReqSchema = resolveSchema(spec, answersOp.requestBody?.content?.["application/json"]?.schema);
  assert.ok(ansReqSchema);
  assert.ok(ansReqSchema.required?.includes("client_event_id"));
  assert.ok(ansReqSchema.required?.includes("question"));
  assert.equal(ansReqSchema.properties?.client_event_id?.minLength, 1);
  assert.equal(ansReqSchema.properties?.client_event_id?.maxLength, 120);
  assert.equal(ansReqSchema.properties?.question?.type, "integer");
  assert.equal(ansReqSchema.properties?.question?.minimum, 1);
  assert.equal(ansReqSchema.properties?.answer?.maxLength, 250);
  assert.deepEqual(ansReqSchema.properties?.session_kind?.enum, ["check", "followup", "review"]);
  assert.equal(ansReqSchema.properties?.round_number?.minimum, 0);
  assert.deepEqual(ansReqSchema.properties?.step?.enum, ["write", "skip", "correction_write", "correction_skip"]);
  assert.equal(ansReqSchema.properties?.skip?.type, "boolean");

  const ans200 = resolveSchema(spec, answersOp.responses["200"])?.content?.["application/json"]?.schema;
  const ansVariants = collectVariants(spec, ans200);
  const pronVariant = ansVariants.find((v) => v.properties?.phase?.enum?.includes("pronunciation"));
  assert.ok(pronVariant, "Expected pronunciation response variant on /answers 200");
  for (const forbidden of ["expected", "word", "audio", "reference_audio", "verdict"]) {
    assert.equal(
      Object.hasOwn(pronVariant.properties ?? {}, forbidden),
      false,
      `Pronunciation response variant must not declare ${forbidden}`,
    );
  }
  const corrVariant = ansVariants.find((v) => v.properties?.phase?.enum?.includes("correction_feedback"));
  assert.ok(corrVariant, "Expected correction_feedback response variant on /answers 200");

  for (const code of ["400", "401", "403", "409", "429"]) {
    assert.ok(answersOp.responses[code], `Missing ${code} response on /answers`);
  }
  const ans429 = resolveSchema(spec, answersOp.responses["429"]);
  assert.ok(ans429.headers?.["Retry-After"], "Expected Retry-After header on /answers 429");

  // 2. POST /api/sessions/{id}/finish
  const finishOp = spec.paths?.["/api/sessions/{id}/finish"]?.post;
  assert.ok(finishOp);
  assert.notEqual(finishOp.requestBody?.required, true, "/finish requestBody must be optional");
  const finReqSchema = resolveSchema(spec, finishOp.requestBody?.content?.["application/json"]?.schema);
  assert.deepEqual(finReqSchema?.properties?.session_kind?.enum, ["check", "followup", "review"]);
  assert.equal(finReqSchema?.properties?.round_number?.minimum, 0);

  const fin200 = resolveSchema(spec, finishOp.responses["200"])?.content?.["application/json"]?.schema;
  const finVariants = collectVariants(spec, fin200);
  assert.ok(finVariants.some((v) => v.properties?.session_kind?.enum?.includes("check")));
  assert.ok(finVariants.some((v) => v.properties?.phase?.enum?.includes("retake_ready")));
  assert.ok(
    finVariants.some(
      (v) =>
        v.properties?.session_kind?.enum?.includes("followup") && v.properties?.phase?.enum?.includes("result"),
    ),
  );
  assert.ok(finVariants.some((v) => v.properties?.session_kind?.enum?.includes("review")));

  for (const code of ["400", "401", "403", "409", "429"]) {
    assert.ok(finishOp.responses[code], `Missing ${code} response on /finish`);
  }
  const fin429 = resolveSchema(spec, finishOp.responses["429"]);
  assert.ok(fin429.headers?.["Retry-After"], "Expected Retry-After header on /finish 429");
});
