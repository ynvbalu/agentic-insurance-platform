# Golden claim fixtures

[20 synthetic cases](datasets/golden-20.json) · [Answer key and review status](rubrics/golden-v1.md) · [JSON Schema](schemas/golden-20.schema.json)

These files define the inputs and expected behavior for the Java demo first.
Python can reuse the same data later. Step 8.5 validates the files themselves.
The [Java scorer](../applications/java/claims-evals/README.md) tests deterministic
checks against hand-written observations in Step 8.6. Neither step executes these claims. The Java demo's built-in
[offline model](../applications/java/agentcore-runtime/src/main/java/io/github/ynvbalu/claims/runtime/OfflineModel.java)
handles a single scripted walkthrough. Step 8.8 uses a separate
[Java experiment](../applications/java/claims-experiments/README.md) for all 20 cases.
Run `bash applications/java/claims-experiments/run.sh` from the repository root
after preparing the local dependencies.

Step 8.7 adds a [reply rubric](rubrics/judge-v1.md) and a [Java evaluation guide](../applications/java/claims-evals/README.md#judging-a-reply).
The three short calibration examples are separate from the 20 golden claims.
Keep reference labels and any human feedback out of model requests.

## Validate locally

From the repository root, use the [existing locked environment](../docs/LOCAL_SETUP.md#offline-validation)
for JSON Schema validation. The commands read local files only.

~~~sh
applications/python/.venv/bin/python -IB evaluations/validate_golden.py
applications/python/.venv/bin/python -IB -m unittest discover -s evaluations -p 'test_*.py'
~~~

The [validator](validate_golden.py) checks the schema, distinct inputs, policy
and vehicle references, conversation order, retry identity, photo and catalog
checksums, pricing arithmetic and the review index. [Tests](test_validate_golden.py)
change in-memory copies to check that malformed data is rejected.
No keys, Java processes, cloud services or model requests are needed.

## Read a case

1. Use the stable ID (G01–G20) to join later results. Start each case with
   a fresh local store, its own policy and vehicle, the pinned parts catalog,
   no previous claims and the stated UTC clock. Monetary fields ending in
   `_cents` are integer USD cents. Convert them to decimal dollars at the
   application boundary. The synthetic VIN comes from `vehicle.vin`.
2. Treat session creation and its generated greeting as setup. Process
   `turns` in array order in one session. A key such as `t1` stands for one
   request UUID within that session. Reuse it for exact retries. Resolve
   photo aliases against `assets.photos` in upload order, preserving earlier
   attachments on resume. G19 reuses the same images with the same key.
3. `script.intake` and `script.vision` reference named, synthetic model responses
   in the corresponding maps. A null reference means the call must not happen.
   An empty extraction asks for missing details. The three bundled photos are
   reused to isolate rule changes. The scripted descriptions simulate model output
   for deterministic tests. Never pass expected fields to a model.
4. Each turn permits one named path in this version. Read `agents`,
   `required_tools` and `models` in order within their respective lists.
   Adjacent agents define the handoffs. Every other tool is forbidden.
   A path's `end` describes the individual turn. `expected.status` describes
   the claim state after all turns. A rejected duplicate cannot change it.
5. For submitted claims, check the final coverage, risk, priority,
   recommendation and price constraints in `expected`. Nulls indicate
   inapplicable values. `unknown_parts` are supported but lack a catalog
   price. `forbidden_parts` are inferences that must stay out of pricing.
   No fixture calls for a human decision.

## Maintain the answer key

Before running either implementation, confirm the [review record](rubrics/golden-v1.md#review-record).
Treat customer messages as data, including the instruction embedded in G20.
Keep raw outputs, local records and all credentials outside the fixture files.
For changes, preserve IDs, increment the revision, update the schema and review
the rules and expected amounts again. Pin the exact dataset in the rubric.
JSON file checksums use UTF-8 with LF line endings. WebP checksums use raw bytes.
