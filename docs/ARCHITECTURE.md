# Architecture
```text
Browser ── password/signed-in cookie ── FastAPI ── SQLite (accounts/sites/jobs/audits)
                         │                  │
                         │           Local original + SHA-256
                         │                  │
                         │             bounded job pool
                         │                  ▼
      Evidence viewport ◄── Frame ──► [Primary inference] ─┐
         reports/review          └──► [Verifier inference] ─┤
                                                            ▼
                                    [Site policies] → [Pair/disagree]
                                         → [Adjudicate] → [Report]
```
The two inference stages do not consume each other’s output. They use only the same original frame with separate weights or image processing. They can still share systematic blind spots. Pairing uses class plus intersection over union, and QR requires matching decoded payload. Report severity is an operator policy, not a probability; statuses distinguish both-pass support, one-pass review, contradiction, partial support and insufficient evidence. A report cannot prove safety from what was not observed.

The local API rejects unauthenticated cross-account reads and browser cross-origin writes. User-supplied notes are persisted as text, never instructions. Incidents are manually written. Evidence IDs reference a sampled frame, timestamp, coordinates and provider. Original byte hash identifies inputs, not their truth, author or authenticity. Frame sampling, policy provenance and detector parameters are documented by result; rules are snapshotted at submission and do not retroactively alter old inspections.

Production work: model licensing and field validation with authorized labeled clips, retention/deletion controls, role authorization, TLS/single sign-on, isolated untrusted file decoding, database-backed distributed jobs and audit/event delivery. Do not open this prototype to the internet as-is.

## Alert Lab (isolated simulation)

Both the local console and Pages link to the Alert Lab. Its static event fixtures use fictional zones and do not call the local API. The same deterministic JavaScript policy drives timer cutoffs, outages, exact-zone role routing and an in-memory acknowledgement journal. A missing heartbeat invalidates continuity before any timer fires. A qualified welfare or freezer call event becomes an urgent request for human review, without medical inference or connection to emergency services. No cameras, microphone permission, live sensor streams, messaging APIs or personally identifying data are used.
