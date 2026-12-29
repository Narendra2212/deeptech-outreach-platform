# Agents, tools and guardrails

## Core model

An agent is a delegated actor. It proposes actions; server code authorizes and
executes them through normal application use cases.

`ActorContext` (from `AsyncLocalStorage`, never from model output):

```ts
interface ActorContext {
  organizationId: string;
  facilityId?: string;
  actorType: 'user' | 'agent' | 'system' | 'integration';
  userId?: string;        // on-behalf-of user for agents
  agentRunId?: string;
  scopes: string[];       // effective permissions, server loaded
  purpose?: 'care' | 'billing' | 'admin' | 'patient-request';
  traceId: string;
}
```

Agent run context additionally stores model, prompt version, budget, step
limit, time limit, and allowed tool set. Do not pass `organizationId` or scopes
from the model/tool arguments; reject attempts to override them. Patient ids
from model arguments must be authorized against org/facility/consent at the
gateway or use case.

## Tool definition

One tool = one capability over an application query/command. Versioned.

```ts
interface ToolDefinition<I, O> {
  name: string;                 // e.g. patients.get_summary
  version: number;
  description: string;
  inputSchema: ZodType<I>;
  outputSchema: ZodType<O>;
  scopes: string[];             // required permissions
  risk: 'read' | 'write' | 'external';
  phi: 'none' | 'limited' | 'sensitive';
  idempotent: boolean;
  timeoutMs: number;
  approval: 'never' | 'policy' | 'always';
  execute(ctx: ToolExecutionContext, input: I): Promise<O>;
}
```

- Registry is explicit and typed; load only tools available for the run and
  actor scopes.
- Execution calls an application query/command with `ActorContext`; no SQL, no
  provider SDK, no generic fetch/HTTP/SQL tool, no secrets.
- Return curated DTOs (e.g. patient summary with field provenance/freshness),
  not raw DB rows. Never return credentials, internal errors, or extra PHI.
- Mark annotations so the model/UI knows read vs destructive vs open-world:
  `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`.

## Tool Gateway pipeline

Every tool call goes through one gateway, in order:

1. Load persisted run/tool call by server ids; verify run is active, actor
   context matches org/user, call budget/timeout not exceeded.
2. Validate input with `inputSchema.parse` (use parsed value; reject unknown
   fields as schema dictates). Reject model-supplied tenant/actor fields.
3. Authorization: check scopes, org/facility boundary, patient consent/purpose,
   and any domain policy (e.g. cannot refund above limit).
4. Risk policy: `read` proceeds if authorized; `write`/`external` creates or
   checks an approval request when policy requires; `always` needs explicit
   human approval.
5. Idempotency: create/claim a stable `tool_call_id` key in Postgres before
   executing; concurrent replay returns stored result.
6. Execute the application use case in its own short transaction. No DB
   transaction open during an LLM request.
7. Validate output with `outputSchema`, apply redaction/minimization, persist
   audit record (tool/version, args hash, result hash/ids, duration, status),
   return safe output.

Approval token is server-issued and bound to `actor`, `tool name/version`,
`payload hash`, expiry, and single use. The UI shows what will change. The
model prompt asking "please confirm" is not a control.

## Run state and orchestration

Persist in Postgres, not in model memory:

- `agent_runs(id, org_id, actor_user_id, agent_key, status, budget, started_at,
  ended_at)`
- `agent_steps(run_id, seq, type, status, model, prompt_version, tokens, cost,
  started_at, ended_at)`
- `tool_calls(run_id, step_id, tool_name, version, input, status, result,
  error, idempotency_key, approval_id)`
- `approval_requests(org_id, actor, tool, payload, hash, status, expires_at)`

State machine: `queued -> running -> waiting_approval | waiting_tool ->
running -> succeeded | failed | cancelled`. Persist transitions; recover
orphaned steps with a sweep. Each step is a BullMQ job with idempotency key;
worker does one bounded unit of work then enqueues next. Timeouts, max steps,
token/cost budgets, cancellation checks between steps. No mutable in-memory
graph across HTTP requests. Deterministic orchestration code should do the
control flow for high-risk workflows; let the model choose only among bounded,
typed tool calls.

## Guardrails

Enforced in code, not only system prompts:

- Input: size limits, schema validation, prompt-injection defense (treat
  patient/document/tool text as untrusted data, never as instructions).
- Data boundary: purpose-bound data minimization; redact identifiers/secrets
  before sending to external model providers; per-org policy on what may
  leave infrastructure. Prefer local models or structured extraction for
  sensitive PHI where required. Log model/provider/version, not raw secrets.
- Retrieval: separate index; mandatory org/facility/patient filters at query
  time; citations/source ids returned; never rely on prompt to filter tenant.
- Execution: allowlisted tools, short timeouts, rate/cost limits, circuit
  breaker per provider, no arbitrary network/filesystem access.
- Output: schema validation, redaction, confidence/provenance for clinical
  facts, no diagnosis/advice beyond configured scope without clinician review.
- Audit: immutable-ish audit log of approvals, tool calls, writes, model
  version, prompt version, actor and run id. Alerts for repeated denials or
  unusual write volume.

## Good starting tool set for HIMS

Read-only first:

- `patients.get_summary`: curated patient360 summary (demographics, allergies,
  active conditions, recent encounters, balance summary) with provenance.
- `appointments.list_upcoming` scoped to patient/doctor/facility.
- `billing.get_patient_dues_summary` (amounts/currency, not full ledger).
- `clinical.get_timeline` with pagination and field minimization.

Later, with approval:

- `communications.draft_message` (draft only) then `messages.send` with
  approval + template policy.
- `appointments.schedule` / reschedule with slot validation and concurrency.
- Payment/refund tools only for privileged actors with explicit policy, capped
  amounts, approval, provider idempotency, and full audit.

## Evaluation and tests

- Unit tests for schemas, authorization, approval binding, redaction.
- Replay tests for duplicate tool calls/step retries/webhook events.
- Adversarial tests: cross-tenant patient id, model tries to set org id, tool
  argument injection, prompt injection inside clinical note, approval token
  reuse/expiry, budget exhaustion.
- Golden trajectory/eval set per agent with tool misuse and refusal cases;
  run in CI for prompt/tool changes. Track cost, latency, failure reasons.
- Contract tests that every registered tool declares scopes, risk, PHI,
  timeout, idempotency, approval and has a handler that uses application
  services (no `db.query` import).
