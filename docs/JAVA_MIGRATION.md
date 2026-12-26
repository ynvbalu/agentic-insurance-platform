# Java migration plan

**Phase 5 in progress. The live Java claim reached approval.** The [Java 21 Maven parent](../Insurance_Claims_Java/pom.xml)
and six module boundaries are in place on `feature/java-agentcore-deployment`.
The Python application at `4bc31d4` (v1.0.0) remains the reference for the
quick start. See the [Java local guide](JAVA_LOCAL.md) for the Java path. This plan grants no
permission to use a live model, provision AWS resources or publish a release.

### Verify Step 1.1 locally

Use JDK 21 and Maven (validated with 3.9.6). Run from the repository root.

```sh
mvn -f Insurance_Claims_Java/claims-core/pom.xml clean verify
mvn -f Insurance_Claims_Java/pom.xml clean verify
```

The first build can download dependencies from Maven Central. Add `-o` for
subsequent offline builds once dependencies and plugins are cached. The
Spring Boot 4.2.1 parent manages the compiler plugin (3.16.0), JUnit Jupiter
(6.1.3) and Mockito (5.24.0). The reactor pins Surefire 3.5.6 for repeatable
fixture loading. Each module has classpath boundary tests. The full suite
starts loopback servers. The core builds independently without ADK.

### Step 1.2 — ADK text integration verified

[The model factory](../Insurance_Claims_Java/claims-agents/src/main/java/io/github/ynvbalu/claims/agents/MistralModel.java)
connects ADK Java and its LangChain4j bridge (both 2.0.1) to LangChain4j
Mistral 1.23.0. The parent aligns transitive versions and runs Maven
Enforcer dependency convergence in every module. The agent module excludes
unused cloud, Arrow, Anthropic and Docker integrations.

The offline build above passed 11 tests. A loopback stub verified one
authenticated POST to `/v1/chat/completions` with model `mistral-small-latest`
and one user text part containing “Reply with only the word READY.”
The approved live check returned **READY** using the same ADK request.
This check covers text only.

Normal builds skip the live check. To repeat it after approval, first build
the reactor and privately supply `MISTRAL_API_KEY` in the process environment.
The test consumes Mistral quota. Never paste a key into the command.
From the repository root, run the following and confirm one test ran
with zero skipped. Maven offline mode prevents dependency downloads.
The test itself sends the synthetic prompt to Mistral.

```sh
CLAIMS_MISTRAL_LIVE=true mvn -o -f Insurance_Claims_Java/pom.xml \
  -pl claims-agents -am -Dtest=MistralLiveIT -Dsurefire.failIfNoSpecifiedTests=false test
```

### Step 1.3 — Photo handling and live findings

[PhotoRequest](../Insurance_Claims_Java/claims-agents/src/main/java/io/github/ynvbalu/claims/agents/PhotoRequest.java)
keeps the last occurrence of each evidence reference in turn order. The
caller supplies a resolver scoped to the claim. Only the outbound copy
contains bytes. The Mistral connector in 1.23.0 defaults raw base64 to
JPEG, so the adapter builds data URIs with the actual declared media type.

The offline suite passed 14 tests. A loopback server checked two replays
against the [three WebP fixtures](../Insurance_Claims/data/seed/photos/CLM-93776584/).
Each request contained the three original files once each in order.
The serialized ADK input stayed reference-only. Captured logs and test
reports contained no photo payloads or key. Step 1.6 covers durable session persistence.

**Live result — passed with Mistral Medium.** The Java photo factory
`withPhotos` selects `mistral-medium-latest`. The text factory `create`
continues to select `mistral-small-latest`. The offline test checks the
outgoing vision model and temperature zero on both replays.

The earlier Small run returned ROOF. With the same prompt, photos and
temperature, one live Java request to Medium returned **HOOD** and matched
the three scene details in order. The expected answer and scene checks
were unchanged. This validates the three sample views of one vehicle.
It does not establish accuracy on other claims.

Only repeat with approval and a privately supplied `MISTRAL_API_KEY`.
This sends the sample photos to Mistral and uses quota. From the repository
root after the offline build, run the following and check for one test run
with no skips.

```sh
CLAIMS_MISTRAL_VISION_LIVE=true mvn -o -f Insurance_Claims_Java/pom.xml \
  -pl claims-agents -am -Dtest=MistralVisionLiveIT -Dsurefire.failIfNoSpecifiedTests=false test
```

### Step 1.4 — Policy tool calling verified

[PolicyToolTurn](../Insurance_Claims_Java/claims-agents/src/main/java/io/github/ynvbalu/claims/agents/PolicyToolTurn.java)
offers one ADK function at a time. The model requests `identify_policy`,
receives its result and, for a found policy, requests `verify_coverage`.
Each result carries the original call ID. The final request has no tools.
The caller supplies a customer-scoped lookup. The synthetic fixture checks
active status and incident type only. Full coverage rules belong to Phase 2.

The offline reactor passed 31 tests. The loopback tests checked image
retention, tool order and IDs, missing policies, invalid arguments, duplicate
calls and batches. A timeout or HTTP 429 retries the affected model request
once after one second. The lookup executes once even during recovery.

Live Small (text) and Medium (three photos) each completed both calls
and reported the synthetic $4,873 limit supplied only by the coverage tool.
Medium initially failed the visual check. Asking for a separate observation
with the Step 1.3 panel choices produced the expected HOOD on retest.
This is a tool integration check on one fixture. No claim was approved.

After a cached build, repeat only with approval and a private
`MISTRAL_API_KEY`. The following two tests use quota. Each successful turn
normally calls Mistral three times. The vision turn sends the sample photos
with each request. Confirm two tests ran with no skips.

```sh
CLAIMS_MISTRAL_TOOLS_LIVE=true mvn -o -f Insurance_Claims_Java/pom.xml \
  -pl claims-agents -am -Dtest=PolicyToolLiveIT -Dsurefire.failIfNoSpecifiedTests=false test
```

### Step 1.5 — Four-agent orchestration verified

[ClaimsWorkflow](../Insurance_Claims_Java/claims-agents/src/main/java/io/github/ynvbalu/claims/agents/ClaimsWorkflow.java)
runs four Google ADK Java function nodes in order. Intake checks the
submitted fields and calls the scoped policy tools directly. Missing details,
missing evidence or an unknown policy trigger an ADK input request before
any model call. Each edge carries the preceding agent's summary and the
same typed claim, evidence references, coverage flag and limit.

The offline reactor passed 35 tests. The workflow tests compared each
downstream model input with the preceding ADK output, checked both waiting
paths and verified that an empty assessment stops the graph.

The live test paused for missing evidence. A separate run with the completed
synthetic claim produced three handoffs from Intake to Assessment to
Escalation to Reply. Mistral Small handled the three text roles. Only
Assessment sent the three sample WebP photos to Mistral Medium, which
identified the hood. Reply mentioned review. No approval or payment occurs.
Step 1.6 adds recovery around this in-memory graph.

With a cached build, explicit approval and a private `MISTRAL_API_KEY`,
run this opt-in test from the repository root. It uses Mistral quota for
four requests. Confirm one test ran with no skips.

```sh
CLAIMS_MISTRAL_WORKFLOW_LIVE=true mvn -o -f Insurance_Claims_Java/pom.xml \
  -pl claims-agents -am -Dtest=ClaimsWorkflowLiveIT -Dsurefire.failIfNoSpecifiedTests=false test
```

### Step 1.6 — Local checkpoint and recovery verified

[DurableTurns](../Insurance_Claims_Java/agentcore-runtime/src/main/java/io/github/ynvbalu/claims/runtime/DurableTurns.java)
binds a session to an authenticated owner and a fixed claim ID. Each successful
turn saves a versioned ADK session, claim fields, evidence references and
response receipts. The next turn supplies only changed fields. Intake uses
the outstanding request ID because ADK can retain several earlier answers.

[SessionFiles](../Insurance_Claims_Java/agentcore-runtime/src/main/java/io/github/ynvbalu/claims/runtime/SessionFiles.java)
uses a private local POSIX directory, JVM and file locks, and atomic replacement.
Use synthetic data only. Checkpoints contain plaintext claim information.
Tests use temporary directories. Keep other local runs under ignored `.local/`.
This store requires the same filesystem across restarts. Distributed storage
and HTTP endpoints are outside this step.

The offline reactor passed 43 tests. Coverage includes successive intake
corrections, mismatched owners, incompatible checkpoints, conflicting turn
IDs, concurrent retries and stale writes. A failed lookup left the prior
checkpoint unchanged. A retry with the same turn ID and request fingerprint
returns the recorded response. A crash before the atomic save may require
repeating an uncommitted model call.

The live test started a synthetic claim with three photo references and a
missing description. A second JVM restored intake, supplied the description
and completed all three handoffs with Mistral. A third JVM without the API
key replayed both turns. The completed response digest matched and the
checkpoint was unchanged. The checkpoint contained no API key or photo bytes.

With a cached build, approval and a private `MISTRAL_API_KEY`, run from the
repository root. The resume process sends the sample photos and uses quota
for four model requests. Confirm one test ran with no skips.

```sh
CLAIMS_MISTRAL_RECOVERY_LIVE=true mvn -o -f Insurance_Claims_Java/pom.xml \
  -pl agentcore-runtime -am -Dtest=RecoveryLiveIT -Dsurefire.failIfNoSpecifiedTests=false test
```

### Step 1.7 — Spring Boot HTTP contract verified locally

[RuntimeApplication](../Insurance_Claims_Java/agentcore-runtime/src/main/java/io/github/ynvbalu/claims/runtime/RuntimeApplication.java)
listens on `127.0.0.1:8080` by default. The
[controller](../Insurance_Claims_Java/agentcore-runtime/src/main/java/io/github/ynvbalu/claims/runtime/RuntimeController.java)
serves `GET /ping` and `POST /invocations`. The portal must first open an
owner-bound session through `DurableTurns.open`. The HTTP interface trusts
a local caller to supply the authenticated user ID. Keep it on loopback.

An invocation accepts `user_id`, UUIDs `session_id` and `turn_id`, `text`
and `images` (reference and MIME type pairs). When supplied, the
`X-Amzn-Bedrock-AgentCore-Runtime-Session-Id` header must match the session.
The PoC recognizes a policy number such as `POL-A1234567` and incident type
such as `collision` in the text. Step 2.4 connects the default runtime to the local
policy store. The original fixture remains available in offline tests.

The default reference `s3://local-demo/photos/<session-id>/front.jpg` maps
to `.local/runtime/photos/<session-id>/front.jpg` on disk. Set
`claims.evidence-root` and `claims.directory` to change those roots.
No S3 client is used. The runtime returns a customer-safe status and keeps
the assessment private. Before submission, model timeouts and throttling
return `rate_limited: true` and leave the turn available for retry.

From the repository root, rerun the eight HTTP tests on a free port 8080
after caching Maven dependencies. Omit the port option for ephemeral ports.

```sh
mvn -o -f Insurance_Claims_Java/pom.xml -pl agentcore-runtime -am \
  -Dclaims.test.port=8080 -Dtest=RuntimeApplicationTest,RuntimeHttpTest \
  -Dsurefire.failIfNoSpecifiedTests=false test
```

All 50 offline tests passed. The HTTP tests used real loopback requests,
temporary sessions and a simulated model for the four-agent path. They
covered startup, health, intake, completion, retries, conflicts, malformed
input, invalid evidence, owner checks, timeouts, throttling and model failure.
No live model or cloud account was needed.

### Step 1.8 — Local Linux ARM64 runtime verified

The [Dockerfile](../Insurance_Claims_Java/agentcore-runtime/Dockerfile)
packages only the executable Spring Boot JAR on a digest-pinned Temurin
21 JRE. The image runs as UID/GID 10001 and stores checkpoints in
`/data`. Inside Docker it listens on port 8080 on all container interfaces.
Keep this trusted-caller PoC isolated. The smoke test disables networking
outside the container and publishes no ports.

Use Java 21, Maven, Python 3, Bash, Docker with ARM64 support, Buildx and
Trivy. Start in the repository root. Prepare the dependencies and local
patched base with network access. Rebuild the base after a digest change
or when refreshing OS security updates. The base stage downloads signed
Alpine packages. Nothing is pushed to a registry.

```sh
cd Insurance_Claims_Java
mvn -B -ntp clean verify
docker buildx build --platform linux/arm64 --target patched --no-cache \
  --load -t claims-java-base:security agentcore-runtime
trivy image --download-db-only
trivy image --download-java-db-only
```

Run offline from `Insurance_Claims_Java`. The smoke script uses the prepared
base and verifies Docker reports the service healthy via `/ping`. The image
scan checks both installed Alpine packages and the libraries inside the JAR.

```sh
mvn -o -B -ntp clean verify
bash agentcore-runtime/smoke-arm64.sh
trivy fs --offline-scan --skip-db-update --skip-java-db-update --skip-check-update \
  --include-dev-deps --scanners vuln,secret,misconfig --exit-code 1 .
trivy image --image-src docker --scanners vuln,secret --image-config-scanners misconfig,secret \
  --offline-scan --skip-db-update --skip-java-db-update --exit-code 1 claims-java-runtime:step-1.8
```

The [smoke test](../Insurance_Claims_Java/agentcore-runtime/smoke-arm64.sh)
keeps the local image and removes its two temporary containers, test volume
and staging directory. The test client and three WebP files are copied into
the disposable container filesystem after the build.

1. The packaged service answers `/ping` and saves an incomplete
   `/invocations` turn with three evidence references.
2. A fresh JVM in a second container restores the claim, supplies the
   incident, decodes all three WebPs and runs the four ADK roles. Only this
   phase injects a test model. The runtime validates WebP pixels with
   TwelveMonkeys ImageIO 3.12.0 and limits decoded WebP dimensions to
   25 million pixels to bound memory use.
3. The original service restarts and replays the completed and waiting
   turns from the shared volume without a model key.

**Phase 1 decision.** Retain Java ADK 2.0.1, LangChain4j Mistral 1.23.0 and
Spring Boot (upgraded to 4.2.1 after Step 2.1). The ARM64 run used Temurin 21.0.13.1, Maven 3.9.6,
Docker 29.5.2 and Buildx 0.39.1. All 50 offline tests and the three
container checks passed. Live Mistral was verified in earlier JVM checks.
The container test used no live provider or AWS services. Production
deployment and Phase 2 business rules remain untested here.

The archive check found a sample private key in Google HTTP Client 2.1.0's
test fixtures during development. Packaging now excludes that testing
package and retains the runtime classes. The rebuilt archive passed the
nested scan and the final Trivy image and configuration secret scan
reported zero findings. The subsequent security review also covers vulnerabilities.

### Local security review after Step 2.1

The upgrade uses Spring MVC 7, Tomcat 11, Guava 33.8.0-jre and the
OkHttp 5.5.1 BOM. Spring MVC reads request trees with Jackson 3. The ADK
adapters and saved checkpoints retain Jackson 2 using Boot-managed patches.
The HTTP tests exercise wrong types, duplicate keys and trailing documents.
The Google HTTP Client packaging step retains runtime classes, native-image
metadata and Maven artifact identity. Its upstream build POM refers to an
Android Guava version. Verify the resolved runtime with
`mvn -o -pl agentcore-runtime -am dependency:tree -Dincludes=com.google.guava:guava`
and the packaged libraries with the image scan above.

The offline run after Step 2.1 passed 54 Java tests, 295 Python tests,
13 reference cases and 12 deployment previews. The ARM64 smoke test
verified the Docker health check, three WebP decodes, completion after
restart and exact replay. Trivy 0.77.0 reported zero findings across the
six project POMs, Dockerfile and rebuilt ARM64 image with the cached
2026-12-25 database. The model was simulated. Repeat these checks after
refreshing the databases or changing dependencies.

The Java scan is separate from the existing Python and CloudFormation
[demo review](../Insurance_Claims/deploy/aws/README.md#step-610-security-review).
No Java exceptions were added to the scanner.

## Scope and reuse

Deliver the same synthetic claims demonstration in Java 21 and Spring Boot.
Keep Google ADK, Mistral, both browser interfaces and the
[existing AWS architecture](../Insurance_Claims/docs/architecture.md).
Use the [claims policy](../Insurance_Claims/docs/claims_handling_policy.md)
and [Python walkthrough](DEMO_WALKTHROUGH.md) as the behavioral reference.
Keep Python available for comparison and rollback throughout the migration.

Build the proof of concept (PoC) directly in the planned Maven project
`Insurance_Claims_Java/`. Keep working adapters, tests and Docker builds.
Replace temporary test doubles through interfaces as real services are added.

| Module | Responsibility | Python reference |
| --- | --- | --- |
| `claims-core` | Domain records, money, business rules, storage interfaces and adapters. No ADK dependency. | [Shared domain package](../Insurance_Claims/packages/claims_core/) |
| `claims-agents` | Four agents, prompts, tool wrappers, Mistral adapter and workflow | [Agent package](../Insurance_Claims/agent/insurance_claim_agent/) |
| `portal-common` | Shared storage, CSRF, identity and Cognito authorization | [Portal security](../Insurance_Claims/local_apps/portal_auth/) |
| `customer-portal` | Customer authentication, chat, uploads and signed runtime calls | [Customer portal](../Insurance_Claims/local_apps/client_portal/) |
| `adjuster-portal` | Policy creation, review queue, decisions and history | [Adjuster portal](../Insurance_Claims/local_apps/adjuster_portal/) |
| `agentcore-runtime` | HTTP entry point, durable turns, session restoration and readiness | [Runtime contract](../Insurance_Claims/local_apps/client_portal/agentcore_runtime.py) |

Keep decisions in core services. Tools invoke those services. Locally the
customer portal calls a separate runtime over loopback HTTP. In AWS only that portal
invokes AgentCore. The adjuster writes decisions through the shared store.
Retain the Python deployment and cleanup tooling initially. A fully Java
operator toolchain and migration of existing customer records are out of scope.

## Phase 1 — Reusable local proof of concept

Prove the risky integrations before building the full portals. Start offline
with synthetic fixtures. A live Mistral check consumes quota and sends text
and images outside the machine. Use only an approved key supplied privately.
No AWS account or deployment is needed for this phase.

| Step | Planned work | Evidence required |
| --- | --- | --- |
| 1.1 | Create the Java 21 Maven parent and module boundaries above. Pin compatible Spring Boot, compiler and test versions. Add JUnit 5 and Mockito. | A clean build runs a test in each populated module. Core compiles independently of ADK. |
| 1.2 | Connect ADK Java to Mistral through the ADK LangChain4j bridge. Start with ADK and its bridge at 2.0.1 and LangChain4j Mistral at 1.23.0. Check dependency convergence before locking versions. | Record a stubbed request and, with approval, one live text response from `mistral-small-latest`. No Google key or alternate provider is used. |
| 1.3 | Port [photo handling](../Insurance_Claims/agent/insurance_claim_agent/model.py). Load image bytes only for the outgoing model request, deduplicate repeated references and preserve their turn order. | Three synthetic photos reach the model once each. Replaying the conversation adds no duplicates. Session storage and logs contain no image bytes. |
| 1.4 | Wrap policy lookup and coverage checks as typed tools. Validate arguments, preserve call IDs and execute state changes serially. | A model turn requests tools, consumes their results and replies. Test combined images and tools, malformed arguments, timeouts and HTTP 429 retries. |
| 1.5 | Recreate the [workflow](../Insurance_Claims/agent/insurance_claim_agent/agent.py) using Java ADK graph nodes. Pass the preceding result and typed claim context at each edge. | Intake → Assessment → Escalation → Reply produces three ordered handoffs for one claim. Missing information keeps intake waiting. |
| 1.6 | Save a versioned checkpoint after each completed turn. Restore it in a new process. Check session ownership, turn IDs, request fingerprints and concurrent writes. | Restart during intake, supply the missing fact and complete the same claim. Identical retries replay one response. Conflicting reuse is rejected. |
| 1.7 | Expose Spring Boot `GET /ping` and `POST /invocations` on port 8080. Match the Python request, response and error shapes. | Local HTTP contract tests cover health, valid turns, invalid uploads, wrong owners, duplicate requests and model unavailability. |
| 1.8 | Package the runtime as an ARM64 Linux container and smoke-test it locally with Docker Buildx. | Confirm health, invocation, image decoding and restart recovery inside the container. Verify the image contains no credentials. |

**Decision after 1.8.** Record versions, tested scenarios and any skipped
live checks. A successful compile alone does not prove model compatibility.
Resolve failures in the affected module before expanding the migration.

- If the bridge loses tool IDs, image content or sequential execution,
  implement a Mistral HTTP adapter behind ADK's `BaseLlm` and repeat 1.2–1.4.
- If Java ADK resume cannot preserve intake state, persist the current stage,
  missing fields and completed tool results in the application checkpoint.
  Re-enter at the recorded stage and repeat 1.5–1.6.
- Keep these choices behind interfaces. Do not silently change model providers
  or rewrite the four agents into a different workflow.

Design references include [ADK Java workflows](https://adk.dev/2.0/adk-java/),
[ADK resume support](https://adk.dev/runtime/resume/) and the
[AgentCore HTTP contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-http-protocol-contract.html).

## Phase 2 — Business rules and persistence

1. **2.1** Capture synthetic Python inputs and expected outputs for policies,
   claims, evidence, coverage, risk, estimates, priority and decisions. Define
   shared JSON names, status values, timestamps and rounding rules.
2. **2.2** Port deterministic rules into `claims-core`. Use decimal money or
   integer cents. Test expired policies, missing coverage, policy limits,
   deductibles, duplicate claims and both automatic and manual outcomes.
3. **2.3** Implement SQLite/JDBC and local photo storage in an isolated
   directory. Implement DynamoDB and S3 adapters with AWS SDK for Java v2
   against local doubles. Test conditional writes and transaction rollback.
4. **2.4** Connect the real services to the PoC tools. Preserve distinctions
   between reported damage, visible damage and model inference. Check that
   an uncovered claim skips unnecessary risk and cost work.
5. **2.5** Store versioned session events, evidence references and decisions.
   Reject incompatible snapshots explicitly. Use new synthetic sessions for
   Java and leave existing Python data untouched.

**Exit check.** The same fixed inputs produce the same rule outcomes in both
languages. Retrying a turn or decision creates no duplicate record.

### Step 2.1 — Python reference contract

The [version 1 fixture](../Insurance_Claims_Java/claims-core/src/test/resources/contracts/claims-v1.json)
contains 13 independent synthetic cases. Each has a unique `name`, the
complete `input` and the Python `expected` result. The
[capture script](../Insurance_Claims_Java/claims-core/capture_contract.py)
uses the existing Python policy, claim and decision functions with temporary
SQLite stores, fixed clocks and repeatable UUID prefixes. The examples
reuse identifiers across isolated stores. Never load them into a shared
customer database. Photo references are synthetic and no model is called.

Run both checks from the repository root with the existing Python environment
and Maven cache. The Python check rebuilds the outputs in memory and fails
on any difference. Only use `--write` after reviewing an intentional contract
change. The [Java fixture tests](../Insurance_Claims_Java/claims-core/src/test/java/io/github/ynvbalu/claims/core/PythonContractTest.java)
read the same JSON with Jackson and check the shape and reference
values. Step 2.2 also evaluates each case with the Java rules.

```sh
Insurance_Claims/.venv/bin/python -IB Insurance_Claims_Java/claims-core/capture_contract.py
mvn -o -f Insurance_Claims_Java/pom.xml clean verify
```

#### Shared JSON conventions

Use UTF-8, snake_case keys, JSON booleans and finite numbers. Preserve array
order. Object key order is immaterial to consumers. A missing stage differs
from an explicit `null` in a package. The capture sorts object keys for
repeatable file comparison.

| Record | Names and values |
| --- | --- |
| Policy | `policy_number`, `policyholder_id`, `coverage`, `listed_drivers`, `effective_date`, `expiration_date`, `exclusions` and `created_at` follow Python. Lookup uses `found` or `unverified`. Stored VIN stays outside the package policy. |
| Claim and evidence | `intake` binds `claim_id` to `incident`. `evidence` records `photo_refs`, descriptions, consistency and `vin_match`. An evidence `error` ends the case before packaging. |
| Coverage and risk | `package.coverage_result.status` is `covered`, `not_covered` or `needs_review`. Uncovered cases have null `risk_result` and `cost_estimate`. Otherwise `risk_flag` is `clean` or `needs_closer_look`, with separate `hard_fraud_signals`. |
| Estimate and priority | `part_provenance` distinguishes `photo_confirmed` and `claimed_only`. Retain `priced_parts` and `unknown_parts`. `priority_result.priority` is `low`, `medium` or `high`. |
| Decision | `recommendation.recommended_action` is `approve`, `deny` or `needs_manual_review`. Initial `package.status` is `pending_review`, `auto_approved` or `auto_denied`. A valid adjuster decision changes `final_status` to `resolved`. Preserve the literal `claims_log.final_decision` string, including the amount suffix on approvals. A rejected amount leaves the claim pending. |

Dates use `YYYY-MM-DD`. Incident time is local wall time `HH:MM` with no
inferred time zone. Creation, queue, resolution and log timestamps use
ISO 8601 UTC with `+00:00` and optional six-digit fractions. Automatic
outcomes resolve at queue time. Manual outcomes use the decision log time.

#### Monetary comparisons

Amounts are USD JSON numbers. Compare numeric values to the cent without
requiring trailing zeros. Python uses `round(value, 2)` on binary floats,
with ties to even for exact ties. Preserve the recorded results when moving
to decimal arithmetic. Round individual bounds separately and sum unrounded
bounds before rounding totals. Check the limit against the unrounded upper
total. Cap the rounded upper total for `insurable_amount`. Recommendations
use the midpoint of rounded bounds, capped before subtracting the deductible,
floored at zero and rounded to cents.

In `rounding`, two displayed upper bounds of $125.12 produce a $250.25
total and a $215.22 recommendation. The `manual_4859` fixture has four
visible parts and customer-reported suspension noise. The estimate is
$3,591–$4,987.50 and the synthetic adjuster approves $4,859. The remaining
cases cover expired and missing coverage, policy caps, the deductible
floor, exact priority thresholds, hard and soft risk, mismatched VIN,
insufficient photos and missing pricing.

### Step 2.2 — Deterministic rules in Java

The deterministic rules take fixed inputs, timestamps and prior records from
their caller. They require no running database, model or cloud service.

- [ClaimRules](../Insurance_Claims_Java/claims-core/src/main/java/io/github/ynvbalu/claims/core/ClaimRules.java)
  validates policy terms and evidence, checks local VIN lookup, applies
  coverage conditions and identifies risk signals.
- [RepairRules](../Insurance_Claims_Java/claims-core/src/main/java/io/github/ynvbalu/claims/core/RepairRules.java)
  checks each proposed part against its source. It uses BigDecimal and
  rounds each line and each aggregate independently to cents, ties to even.
- [DecisionRules](../Insurance_Claims_Java/claims-core/src/main/java/io/github/ynvbalu/claims/core/DecisionRules.java)
  calculates priority and recommendations, applies automatic outcomes and
  validates adjuster decisions. Supply the current outcome on a retry.
  A duplicate submission returns that outcome and a second decision is
  rejected. Database-level concurrency and rollback belong to Step 2.3.

Run the two Step 2.1 commands above. The [comparison tests](../Insurance_Claims_Java/claims-core/src/test/java/io/github/ynvbalu/claims/core/ClaimParityTest.java)
evaluate all 13 saved Python inputs and compare the complete expected JSON
trees, including reasons, money, status, history and decision logs.
Numbers are compared by value. The [boundary tests](../Insurance_Claims_Java/claims-core/src/test/java/io/github/ynvbalu/claims/core/ClaimRulesTest.java)
also exercise the date and confidence cutoffs, driver exclusions, policy
limits, vehicle reuse, unsupported parts and repeated submissions.
The recorded cases agree. Exact decimal arithmetic can differ from Python
binary floating point on other inputs near half-cent boundaries.

### Step 2.3 — Storage adapters and offline checks

The [storage package](../Insurance_Claims_Java/claims-core/src/main/java/io/github/ynvbalu/claims/core/storage/)
provides two independent interfaces. Use a private directory reserved for
Java demo data. The tests use temporary directories and synthetic records.

| Interface | Local adapter | AWS SDK for Java v2 adapter |
| --- | --- | --- |
| `DocumentStore` | `SqliteStore` uses SQLite JDBC 3.55.0.0 and a separate `claims-java.sqlite3` database with WAL and immediate write transactions. | `DynamoStore` uses consistent reads, paginated queries and conditional transaction writes keyed by `collection` and `id`. |
| `PhotoStore` | `LocalPhotoStore` writes a temporary file and atomically replaces the destination under `photos/<session>/`. | `S3PhotoStore` validates the bucket, prefix, session, filename and MIME extension before accessing a reference. |

A document contains JSON and a positive revision. `putIfRevision` uses zero
for a missing document. Repeated writes within a transaction advance its
revision once. A stale expected revision fails the transaction. DynamoDB
also checks documents read without modification and previously missing keys.
Only conflicts can replay the callback, up to six attempts. Keep photo
uploads, model calls and other external side effects outside that callback.
Document transactions do not roll back photo files or objects.

The caller supplies and closes SDK 2.61.7 clients. Tests supply anonymous
credentials, an in-memory DynamoDB transport and a loopback S3 server.
They require no AWS sign-in. The SQLite tests force a database error on the
second write and verify that reopening the store shows no partial decision.
They also exercise concurrent writers, nested updates and duplicate history
entries. The [storage tests](../Insurance_Claims_Java/claims-core/src/test/java/io/github/ynvbalu/claims/core/storage/)
run with the normal offline build. Cache Maven dependencies first as in
Step 1.1, then run from the repository root.

```sh
mvn -o -B -ntp -f Insurance_Claims_Java/pom.xml clean verify
```

The Step 1.8 ARM64 smoke script also checks the packaged SQLite driver
and photo store in a separate directory on the temporary volume. The
first JVM writes a synthetic document and a WebP. Subsequent processes
check the revision and compare the recovered photo byte for byte.

### Step 2.4 — Connect the four agents to the claims services

The Spring Boot runtime opens the Java SQLite database under
`claims.directory`. It needs a synthetic policy, parts prices and uploaded
photos. The offline [workflow tests](../Insurance_Claims_Java/agentcore-runtime/src/test/java/io/github/ynvbalu/claims/runtime/ServiceWorkflowTest.java)
create these in a temporary directory and use scripted model responses.
Run the Step 2.3 Maven command above. No key or cloud account is needed.

1. Intake looks up the policy for the authenticated owner or checks the
   customer-supplied VIN for a local policy without an owner binding. Supply
   the incident details together, including the date in YYYY-MM-DD format,
   driver, location, damage, drivability, injuries, other party and police
   report information. The tool checks extracted text against the report.
2. Assessment reads two to six distinct session photo references. Only the
   outgoing vision request contains pixels. The structured response separates
   visible parts, reported symptoms and hypotheses. The tool checks visible
   parts against photo descriptions and reported parts against customer text.
   Hypotheses stay in the assessment handoff and do not enter pricing.
3. Escalation calls [ClaimService](../Insurance_Claims_Java/claims-core/src/main/java/io/github/ynvbalu/claims/core/ClaimService.java).
   One transaction rechecks the policy and writes the package, history and
   applicable automatic decision log. For `not_covered`, it skips risk
   evaluation, VIN searches and pricing. It still records the submission.
   A retry by the same owner retrieves the existing outcome.
4. Reply uses the stored decision for the portal response. Model wording
   cannot authorize payment. If wording generation fails after submission,
   the recorded decision remains available.

### Step 2.5 — Versioned turns and recovery

The runtime records format 2 checkpoints under `java_sessions`. Version 1
events retain ordered turn IDs, timestamps, evidence references, waiting or
completed state and the customer outcome. A short lease isolates concurrent
updates. Only references cross the session boundary. The decision is stored
separately under `claims_log`. Incompatible checkpoints fail explicitly.
Use a fresh Java session. Existing Python records are never migrated.

### Local verification record

| Phase | Local evidence and limitations |
| --- | --- |
| 2 | Commit `6815e73` added shared storage and versioned session tests. All 13 Python reference scenarios were checked offline. |
| 3 | Steps 3.1–3.5 culminated in `67363ee`. Both portals run on loopback with [shared assets](JAVA_PORTALS.md). The security code accompanies the first portal so the intermediate build can compile. Step 3.4 adds its independent security tests. |
| 4 | Chrome exercise `a328c18` and report generator `6643e8b` verified the synthetic three-photo case. A scripted model produced four visible parts, one reported symptom and one unpriced hypothesis. The server rejected $5,001. A single user-authorized automated $4,859 approval appeared in history and after customer refresh. The isolated run's HTML and PDF are private under `.local/browser-*/`. |
| 4.3 | Commit `23f156a` packaged both targets. One local Docker run reached healthy in 47 s for customer, 31 s for adjuster and 5 s for runtime. Observed memory was about 332, 325 and 127 MiB respectively. These are local measurements with AMD64 emulation. |
| 4.4–4.6 | Commits `c7d43e6` and `1b8363c` cover CI and deployment selection. Codex tested a fresh local clone of `1b8363c` with cached dependencies and no application data or credentials. The [validation commands](JAVA_LOCAL.md#offline-validation-and-packaging) passed locally. Claude Code, hosted GitHub Actions, live Mistral through the new portals and live AWS have not been exercised for this phase. |

The final local suite passed 121 Java tests and 310 Python tests. Both
Java image scans were clean. The repository scan retained the 19 existing
findings. The fresh clone passed all Java tests, start, status, occupied
port refusal, restart, stop and the Chrome walkthrough up to pending review.
A separate export of the same approved Git tree built all three JARs offline.
The browser approval was exercised once in the original checkout only.

## Phase 3 — Customer and adjuster portals

1. **3.1** Inventory the existing browser API calls. Capture routes, cookies,
   JSON, multipart uploads, redirects, error codes and refresh behavior.
   Reuse the HTML, CSS and JavaScript with a documented source of truth.
2. **3.2** Implement customer chat and evidence upload with Spring MVC.
   Preserve loopback-only local access, VIN lookup, evidence validation
   and the six-photo limit. Support local and signed AgentCore backends.
3. **3.3** Implement adjuster policy creation, queue, photo review, approval,
   denial and history. Enforce a single decision atomically and reject
   over-limit requests on the server.
4. **3.4** Integrate Spring Security with the existing Cognito clients and
   groups. Test role separation, session ownership, logout, CSRF protection
   and direct requests for another customer's evidence using local fixtures.
5. **3.5** Run both Java portals locally against separate test data. Keep
   the existing browser URLs where possible and detect occupied ports.
   Never stop unrelated local processes.

**Exit check.** A reviewer can complete the acceptance scenario below in
both portals. A customer cannot read internal notes or approve a claim.

## Phase 4 — Verification, packaging and documentation

1. **4.1** Run unit, repository, HTTP contract, integration and browser tests.
   Compare Python and Java on the same fixtures. Test interrupted sessions,
   concurrent decisions and model failures. Separate live tests from CI.
2. **4.2** Produce sanitized HTML and PDF evidence from actual Java events.
   Preserve the claim timeline, tool results, handoffs and the distinct
   human decision. Exclude private identifiers, credentials and raw images.
3. **4.3** Build an AMD64 image shared by both Fargate portals and the ARM64
   AgentCore image. Smoke-test both portal modes and the runtime. Check JVM
   startup time, memory use, health probes and image dependencies.
4. **4.4** Extend offline validation and GitHub Actions for Maven, dependency
   checks, secret scanning, image scans and template checks. Run the existing
   Python suite too. Review [known security findings](SECURITY.md) separately
   and investigate new findings before deployment.
5. **4.5** Adapt the [AWS tooling](../Insurance_Claims/deploy/aws/) to select
   Java explicitly. Preserve Python defaults, image identity checks, run
   ownership, inventory checkpoints and teardown safeguards. Preview both
   deployment modes and failure recovery offline.
6. **4.6** Document Java prerequisites, local setup, start, status, walkthrough,
   reporting and stop. Update the assistant guides and test from a fresh clone.
   Record which assistants and live checks were actually exercised.

**Exit check.** Both implementations remain usable. A fresh checkout can
reproduce Java setup and the offline tests without cloud credentials.

## Phase 5 — AWS acceptance, cleanup and release

### Progress on 26 December 2026 (UTC)

| Step | Evidence and remaining work |
| --- | --- |
| 5.1–5.3 | Account checks, four-hour cleanup schedule, AgentCore and both Cognito-protected Fargate portals ran. The live runtime used Mistral Medium for text and photos. |
| 5.4 | The synthetic claim ending CB20 reached manual review. The adjuster approved $4,740.50 and the customer confirmed completion after refresh. Live negative scenarios and a controlled AWS restart remain unverified. |
| 5.5 | Verify teardown against the baseline twice, including old ECS revisions and the independent executor. A scheduled deadline alone does not establish cleanup. |
| 5.6 | Separate automatic cleanup rehearsal pending. |
| 5.7 | Merge and release deferred. |

The [HTML trace](demo/claim-trace-CB20.html) and [PDF](demo/claim-trace-CB20.pdf)
cover the same synthetic claim. The live amount differs from the $4,859
offline fixture. All three photos matched stored evidence. Four agents
completed three handoffs in a 13.382-second portal request. DynamoDB
contained one decision and no pending review for this claim.

To follow a submission in CloudWatch, match the customer portal and AgentCore
JSON events by `turn_id` and order them by timestamp. Inspect `stage` and
`duration_ms`. Adjuster requests have separate IDs. One earlier decision
request failed with only the error type recorded. Its cause and association
with this claim remain unconfirmed.

### Operator checklist

All live steps require the appropriate authorization. Follow the
[deployment guide](AWS_DEPLOYMENT.md) and [cleanup guide](AWS_CLEANUP.md).
Python remains the default. Explicit Java selection is documented in the
[operator guide](../Insurance_Claims/deploy/aws/README.md).

1. **5.1** Preview resources and costs offline. With approval, check the
   temporary AWS identity, region, Free Plan eligibility, credits, quotas,
   permissions, Mistral access and baseline inventory. Review cost exposure
   and obtain deployment and teardown approval for this exact run.
2. **5.2** Provision cleanup controls first. Verify the independent executor,
   EventBridge Scheduler deadline and CodeBuild target. Keep the four-hour
   demo timer separate from any 30-minute rehearsal.
3. **5.3** Deploy storage, secrets, IAM and ECR through CloudFormation. Push
   the two reviewed images. Verify AgentCore health and photo handling before
   deploying both Fargate services and enabling Cognito access.
4. **5.4** Run the acceptance scenario on AWS. Check CloudWatch service logs,
   saved workflow events, S3 evidence and DynamoDB decisions. Verify both
   portal views and save sanitized reports before teardown.
5. **5.5** On failure stop provisioning. Use the approved cleanup path for
   the exact run and preserve its original baseline. On success perform the
   same teardown after inspection. Avoid racing the timer and manual cleanup.
   Wait for pending ECS revisions, resume cleanup and remove the independent
   executor after verifying dependencies. Repeat cleanup and compare the
   final inventory twice. Record remaining credits and unresolved differences.
6. **5.6** Validate automatic cleanup separately in an approved timed run.
   Confirm the scheduled job completed and verify the final operator steps.
   If this test is deferred, describe the gap explicitly.
7. **5.7** Review the code, comparison results, known limitations and cleanup
   evidence. Keep Python v1.0.0 intact. Obtain separate approval for merge
   and any Java release. To roll back, use the Python revision with a fresh
   deployment and compatible data after verifying Java teardown.

## Acceptance scenario for both languages

Follow the [guided demo](DEMO_WALKTHROUGH.md) with a fresh synthetic
collision policy, a $5,000 limit and a $500 deductible. Use three sample
photos and report suspension noise. Pause intake before providing all the
facts, restart the runtime, then finish the same claim.

- Confirm four agents and three handoffs under one claim ID. Check that
  assessment waited for complete intake. Compare facts and decisions rather
  than requiring identical model wording or estimates.
- Use a controlled manual-review fixture to verify rejection above $5,000.
  The human adjuster may approve **$4,859** once. No money moves.
- Confirm one resolved decision, an empty pending entry for that claim,
  duplicate rejection and the refreshed customer outcome.
- Record the revision, test mode, pass or fail result, evidence location
  and unresolved issues for each phase. Keep private artifacts outside Git.
