# Prototype validation
- Six Python integration/rule checks passed in CPython 3.12: genuine PNG/QR inference in both branches, SHA-256 and exact original, isolation across accounts, typed review and exports, conservative absent-PPE/count treatment, invalid-media/cross-origin rejection, decoded MP4 frame times.
- JavaScript parsed with `node --check frontend/site.js`.
- Headless Chromium acceptance passed using a local fallback browser: registration, site creation, genuine PNG upload, contradiction, rendered evidence frame, 390 px no-overflow fit and sign-out.
- The synthetic QR demo also exposed a one-branch pedestrian false positive; it was not promoted to a supported observation.
- No actual warehouse footage, PPE weights, real-site safety performance, Windows execution, or Docker startup tested. No defensible operational accuracy or compliance claim.

## Alert Lab policy checks

Nine deterministic Node tests passed for the 3-minute warning, 10-minute escalation, clear-before/escalation-boundary behavior, source outages, fresh-observation restart, opt-in freezer help, urgent welfare checks, role routing and separate acknowledgement. These tests use synthetic events and do not measure safety detector accuracy. No real equipment, monitoring connection, emergency dispatch, or audible alert was tested.

## December 26, 2026 — secure evidence handoff candidate

Local regression run on CPython 3.12.16, pinned app requirements and fallback headless Chromium:
- 10 Python integration/rule tests passed (2.577 seconds). Covers authenticated and cross-workspace evidence integrity, missing/modified source and frame rejection, export restrictions and JSON integrity manifest, persisted human review export, invalid image/TIFF rejection, transactional queue reservation (including concurrent different-workspace requests and demo cap), original QR inference and MP4 sampling.
- 9 deterministic Alert Lab policy tests passed.
- Browser test passed: register account, create site, upload fixture through the real upload form, two-pass QR contradiction, visible evidence, verify stored digests, save human review, download JSON report and check integrity/review fields, 390px layout without overflow, sign out. Chromium was a separately installed test binary, not a product dependency.
- Git object integrity check and parser verification of 21 tracked images, JSON, SVG and JavaScript assets passed. No corrupted tracked asset was identified.
- Direct pinned dependency audit returned Pillow 13.0.0 advisory [CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9). The affected ImageMath integer operations are not used; uploads already exclude TIFF and now explicitly restrict Pillow decoding to JPEG and PNG. No fixed release was available on PyPI at test time. Track the advisory; the audit is not a clean bill of health and Pillow remains pinned pending a tested upstream release.
- Integrity checks are not cryptographic signatures: a privileged local process with write access to both media and SQLite could change both. Review exports contain the current saved human decisions; they do not imply regulatory compliance. No actual field footage, installed Windows, Docker, multi-tenant hosting, continuous CCTV ingestion or live safety alarms were tested. Deployment remains evaluation-only.

## December 26, 2026 — operator retention milestone

- 14 Python tests passed (3.233 seconds), including explicit purge confirmation and cross-workspace/unauthenticated rejection, queued-job rejection, removal of actual generated source/frame files, idempotent repeated removal, preserved human review and JSON audit metadata, blocked evidence reads and PDF/CSV exports, simulated storage-lock failure with durable pending state and recovery through the real startup lifecycle, retained unrelated media, and migration of a populated v1 SQLite schema.
- Nine Node Alert Lab policy tests passed unchanged.
- Actual local Chromium browser workflow passed: an operator cancelled a media removal confirmation and still saw the original evidence, then explicitly confirmed removal. The UI showed evidence unavailable, the source URL returned HTTP 410, the JSON export retained human review and disclosed `media_purged`, and the owned media folder was absent. Existing account/site/upload/review/integrity/mobile/sign-out workflow still passed.
- No customer or pre-existing user media was removed: all files were created in temporary test workspaces. This addresses local media retention only, not complete data-subject deletion or forensic secure wipe. Hosted authentication/TLS, backup retention, pilot agreements, actual customer/operator roles, Windows, Docker, camera feeds and field validation remain unverified. No production deployment is authorized.
