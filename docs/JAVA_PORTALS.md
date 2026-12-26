# Browser contract for the Java portals

The source of truth for the pages, scripts and CSS is the Python demo's
[customer static directory](../Insurance_Claims/local_apps/client_portal/static/)
and [adjuster static directory](../Insurance_Claims/local_apps/adjuster_portal/static/).
Maven copies those assets into the respective JARs during packaging. Edit the
originals once and rebuild. Keep the two origins separate, even in development.

| Method and path | Input and expected behavior |
| --- | --- |
| GET /healthz | Public health result with status ok. No user data. |
| GET /api/identity | JSON role is null locally or the verified customer or adjuster role on AWS. |
| GET /auth/callback | Verify the login flow and Cognito token, set the secure session cookie and redirect home. |
| POST /api/session | JSON with optional policy_number. Respond with session_id and policy_number. |
| POST /api/session/{id}/message | Multipart text and repeated images fields. Return reply_text, claim_id, needs_more_photos, outcome and rate_limited. |
| GET /api/session/{id}/history | Restore the visible transcript and latest outcome. Never expose the assessment or adjuster notes. |
| GET /api/policies | List available policies for adjusters. |
| POST /api/policies | JSON policyholder_name, vin, listed_drivers, collision, comprehensive, deductible, limits, effective_date, expiration_date and exclusions. Return identifiers. |
| GET /api/queue | Pending packages filtered by priority and q. |
| GET /api/claims/{id} | One adjuster package including the policy, incident, evidence and recommendation. |
| GET /api/claims/{id}/photos/{index} | Stream the zero-based photo using its image MIME type. |
| POST /api/claims/{id}/decision | JSON action approve or deny, amount for approval and reason. Redirect in the browser to history.html after success. |
| GET /api/history | Resolved claims and decision metadata filtered by date_from, date_to and override_only. |

In the Java demo, local customer access also requires the HttpOnly
`claims_local` cookie scoped to `/api/session`. The portal calls the runtime
over loopback HTTP locally and signs AgentCore requests using the AWS SDK
in cloud mode. Cloud sign-out uses POST /auth/logout followed by the
registered /signed-out redirect.

The customer browser sends a UUID Idempotency-Key on creation and each
message. Preserve this key on retry. The start page keeps claims_start_id
in sessionStorage until success. It then saves claims_session_id in
localStorage and opens chat.html. Reload or refresh the decision to read
history again after an adjuster acts. Both portals use claims_demo_role
for navigation only. The adjuster opens queue.html then claim.html?id=...
and confirms a decision in a modal.

Local access checks the loopback host, peer and browser origin. On AWS the
Python reference uses __Host-claims-login and __Host-claims-id cookies.
Browser navigation without a login redirects to Cognito. API requests
without login return 401, a different role or bad origin returns 403, and
unknown or inaccessible sessions and photos return 404. Responses containing
claim data must bypass caches.

The Python reference returns JSON detail on errors. Expect 400 for an
invalid request ID, invalid photo, more than six photos, invalid policy or
invalid decision, 409 for a conflicting retry or duplicate decision, 413
for a photo over 10 MB and 422 for schema validation. An unavailable
assistant returns 502. Busy session creation returns 503. Preserve an
unfinished turn on throttling. Use the returned rate_limited flag to retry.
