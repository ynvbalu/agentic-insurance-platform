# Step 5.11 — Live synthetic claim test

December 24, 2026 · AWS Ohio · Claim ending 5CB3 · Policy ending AC56

**Passed.** The adjuster recorded one $4,859 approval. No money moved. Separate authenticated HTTPS sessions exercised the deployed customer and adjuster APIs. This test did not exercise Chrome rendering or update browser-local session storage.

| Stage | Observed result |
|---|---|
| Policy | Taylor Demo, active collision coverage, $5,000 limit and $500 deductible |
| Intake | Confirmed December 20 pole collision and undrivable car. Three WebP photos matched the originals byte for byte. |
| Assessment | Covered. No unusual history detected. Estimated repairs of $4,770–$6,625. |
| Escalation | High priority. The upper estimate exceeded the limit. Manual review requested. |
| Reply | Pending review. Customer history excluded the internal recommendation and S3 references. |
| Above limit | $5,001 rejected with HTTP 400. Still pending with zero decisions. |
| Decision | $4,859 accepted. Duplicate rejected with HTTP 409. |
| Final reads | One adjuster history record for the claim, zero matching queue entries, DynamoDB resolved, customer history approved for $4,859. |

The saved ADK workflow had three handoffs. Each preserved the claim ID, policy number and three photo references. Assessment added coverage, risk and pricing. Escalation added priority. The approved amount was a scripted adjuster input, not an automatically calculated payout.

## Follow-up before using real data

- The agent revealed the full policy VIN before the customer provided it. Require independent customer ownership verification and protect the VIN.
- The written grinding noise was saved, but the priced items did not include a suspension repair. Review hidden damage separately.

The temporary test session ended. The deployment and its original automatic cleanup schedule were left intact. Step 5.12 was not started.
