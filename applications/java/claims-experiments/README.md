# Offline Java claim experiment

Step 8.8 runs all [20 synthetic scenarios](../../../evaluations/README.md) through the
customer portal and Java runtime. Prepare the [locked Python validation environment](../../../docs/LOCAL_SETUP.md#offline-validation),
Java 21 and the Maven cache first. From a Git checkout at the repository root, run

~~~sh
bash applications/java/claims-experiments/run.sh
~~~

The command validates the fixtures and invokes the test-only `offline-experiments`
Maven profile with offline resolution. It needs no credentials, cloud resources,
running portals, Docker or open ports. For a new machine with empty caches, also
prepare this profile's test dependencies before disconnecting. From
`applications/java`, use `mvn -B -ntp -Poffline-experiments -pl claims-experiments -am test-compile`
during the authorized dependency setup. Use the normal Maven profile for application packaging.

## What runs

1. Verify the [reviewed baseline](../../../evaluations/rubrics/golden-v1.md#review-record),
   fixture digest, catalog and WebP assets. Each case gets its own temporary SQLite
   database, policy, evidence directory, session and fixed business clock.
2. [Spring MockMvc](src/test/java/io/github/ynvbalu/claims/customer/OfflineCustomer.java)
   sends the ordered text and multipart uploads through the actual customer routes.
   An in-process adapter invokes the runtime controller with the serialized request.
   Browser rendering, network transport and AWS authentication are outside this check.
3. [The workflow](src/test/java/io/github/ynvbalu/claims/runtime/GoldenReplay.java)
   uses Google ADK and the Java claim service. The [scripted model](src/test/java/io/github/ynvbalu/claims/runtime/ScriptedModel.java)
   gets selected extraction and vision responses only. No tool path, verdict or
   price from the answer key enters the workflow. The images are validated and passed
   through the upload and model preparation code. Vision accuracy requires separate testing.
4. [TurnTrace](src/test/java/io/github/ynvbalu/claims/runtime/TurnTrace.java)
   sorts local OpenTelemetry spans by their recorded order. Parent span IDs establish
   which agent ran a tool. Receipt data supplies handoff payloads and the claim context.
   The recorder joins those with lookup and submit arguments, the actual scripted
   extraction and the observed photo count. Only the in-memory collector receives spans.
5. [SavedOutcome](src/test/java/io/github/ynvbalu/claims/runtime/SavedOutcome.java)
   verifies customer history against stored outcomes and counts nonautomatic decisions.
   [The scorer](../claims-evals/README.md) compares the normalized observations with
   the answer key. A missing observation, unexpected exception or failed check fails the run.

## Reading results

Open `applications/java/claims-experiments/target/golden-results.json` locally.
The next run replaces this ignored report. It includes the dataset digest, Git
revision (with `-dirty` for local edits), script version, a fingerprint of the
Java source files containing prompts, and the deterministic rubric version.
The fingerprint can change with unrelated edits in those files. Use the launcher
to record the Git revision. A direct Maven test without that property records
`unavailable`.

- `verified_totals` counts only cases that passed. It excludes the initial portal
  greeting and the extra regression check. Agent visits include resumed intake.
- `cases.G19.turns` shows one submission, one receipt replay and a rejected second
  submission. Only the first message should have agent or tool activity.
- `cases.G01.evaluation.results` lists checks by turn and tool position. A zero
  position is a whole-turn or whole-case check. A mismatch reports codes and
  positions. Raw observations, claim references, cookies and photos stay out of the report.
- `negative_control` repeats G01 in a separate store after raising the hood price
  from $600 to $601. The low, high and insurable amounts must all fail comparison.
  This proves a real catalog change reaches the scorer. It never edits the shared seed.

A passing run establishes agreement with the reviewed scripted baseline. Live Mistral
judging, human calibration, Langfuse uploads and paired Python replay remain separate.
No adjuster action is performed. The ordinary demo rules can produce synthetic automatic
outcomes in the temporary store.
