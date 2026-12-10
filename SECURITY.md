# Security

## Threat model

Signal in the Noise is a public educational demo. Browsers can submit untrusted text, URLs, and PDFs. Remote publishers, documents, and model responses can be hostile. The protected boundaries are the browser UI, the host network, provider secrets, and the integrity and availability of the evidence and forecast workflow.

Evidence and forecast records are visible to visitors of the same instance. Use public material and keep personal data, credentials, and private documents out of Inject. The app has no user accounts or tenant isolation.

## Controls and deployment

- A restrictive Content Security Policy allows scripts, styles, and API calls from the same origin. Application content is rendered with DOM nodes and text. Responses deny framing and browser device permissions and set MIME sniffing and referrer protections.
- Only same-origin browser writes are accepted. The app grants no cross-origin CORS permissions. The evidence submission limit is 10 requests per observed client IP per minute per process. Body, text, PDF, and fetched-document limits apply independently. Where a trusted reverse proxy is present, set `FORWARDED_ALLOW_IPS` to that proxy's actual addresses or networks so Uvicorn can recover the client IP. Keep direct access to the app restricted to those proxies and have them overwrite forwarded headers. Use ingress rate limits for distributed or multi-worker deployments.
- URL downloads connect directly to a public IPv4 or IPv6 address validated by the app, retaining certificate and hostname verification for HTTPS. Each redirect is validated independently. Plain HTTP has no transport authentication and cannot establish trusted publisher provenance. Set outbound network rules at the hosting layer for defense in depth.
- PDF content type, signature, size, readable text, and page limits are checked. The scanner and citation verifier remain independent of the model. This is a text inspection pipeline and should be operated with current dependency pins and hosting resource limits.
- Keep `.env` local and pass deployed credentials through the host's secret settings. Provider errors expose status codes and fixed messages, while logs omit provider bodies and raw exception messages on request failures. The production Docker image runs with UID/GID 10001. Restrict access to its SQLite volume and keep backups if you need durable records.

## Report a vulnerability

Use **Report a vulnerability** in the repository's **Security** tab if private reporting is available. Otherwise contact a repository maintainer privately and ask for a confidential reporting channel. Include the affected commit or deployment, the affected component, expected and observed behavior, and a minimal reproduction using disposable test data. Remove credentials, personal data, and submitted documents from the report. Keep exploit details out of public issues while maintainers assess the report.
