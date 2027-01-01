# GuardSite

**Evidence before action.** GuardSite is Areeba Azam’s prototype for reviewing visual inspection claims in warehouses and construction environments. It compares two passes over a frame, records disagreements and links findings to the source pixels so a human can decide what deserves follow-up.

[Open interactive demo](https://areebaaazam.github.io/GuardSite/) · [Run the local prototype](#run-the-local-prototype) · [Architecture](docs/ARCHITECTURE.md) · [Validation](docs/VALIDATION.md)

Built by Areeba Azam · [LinkedIn](https://www.linkedin.com/in/areeba-azam-aa76ab358/) · [Portfolio](https://areebaaazam.github.io/areeba-portfolio/)

## The demo: a missing pallet tag

The sample claim is **“Zero QR tags are visible.”** Both OpenCV passes decoded the same tag, `SG-PALLET-042`, from an original 960 × 600 synthetic image. The two boxes overlap exactly in this sample (IoU **1.0**). That is enough to contradict zero in this frame. It is not a count of all inventory and is not a measured accuracy figure.

The public site replays those saved results. Switch between the original frame, the original-color decode, the thresholded decode and the matched result, then download the JSON report or the input image. The two passes share a QR decoder; they differ only in preprocessing. No public visitor footage, uploads, cameras, model calls, inference service or account is involved.

## System architecture

```text
Authorized image or short video
          │
          ├── Original bytes + SHA-256
          │
          ▼
    Decoded/sampled frames
          │
          ├──── Pass A: original frame ──────┐
          └──── Pass B: alternate preprocessing / detector ─┤
                                                              ▼
                        Class + overlapping boxes + QR payload check
                                                              │
                                                         Site policy
                                                              │
                                      Evidence + disagreement + report
                                                              │
                                                        Human review
```

| Layer | Implementation | Scope |
| --- | --- | --- |
| Public demo | HTML, CSS, JavaScript + exported synthetic evidence on GitHub Pages | Saved replay and JSON/input download only |
| Local workspace | Browser UI + FastAPI + SQLite | Password-protected local accounts, site policies, run history and review |
| Visual observations | Two bundled OpenCV HOG/SVM person detectors; QR decoder in two preprocessing paths | Missed observations and false positives are possible. The local app can configure separate, licensed YOLO models; no PPE weights or validated PPE results ship |
| Adjudication | Same-class pairing, overlap, QR payload matching and bounded site rules | A supported finding is a review cue, not an enforcement or regulatory decision |
| Local exports | PDF, CSV and JSON; original files and SHA-256 retained locally | Media stays on the machine unless exported or shared by the operator |
| Local evaluation | User-labeled frame-level TP/FP/FN, precision, recall, F1 and mean IoU; optional class and exact QR identity scope | Scores describe those labeled sampled frames only, not general deployment performance |

### Walkthrough

1. **Submit:** Create a site and provide an authorized image or short clip, or start with the synthetic QR fixture.
2. **Compare:** Inspect each pass and the matched boxes. When the passes disagree, leave the observation in the review queue.
3. **Review:** Open the frame and provider details, add a human decision and export the evidence report. Choose **Verify stored evidence** to compare current original and frame bytes with recorded SHA-256 hashes. The JSON report includes the integrity manifest and current human reviews; PDF and CSV also include human reviews and are blocked if evidence is missing or modified. JSON remains available with the failure statuses for investigation. The backend refuses to serve individual evidence files whose contents fail the recorded digest check. This check does not authenticate a person, prove signed provenance, or certify a site as safe. An unseen object is not proof of absence.

## Run the local prototype

**Windows (Python 3.12):** Open PowerShell in the extracted source and run `./setup.ps1`, then `./start.ps1`. If script execution is restricted, use the commands inside those files or the equivalent manual steps below.

**Linux or macOS (Python 3.12):**

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8080 --workers 1 --lifespan on
```

**Docker:** `docker compose up --build` uses local port 8080 and a named data volume. The Windows and Docker commands are supplied but were not exercised in this release.

**Workspace ownership and recovery:** Run exactly one server process against each private `SITEGUARDS_DATA` directory. Starting a second updated server process on the same directory is refused before it changes SQLite, sessions, or media. Stop any older release before upgrading; it may not honor the new lock. Keep the persistent `.workspace.lock` file in place; it is not a stale-lock indicator, and deleting it while a process holds it is unsafe. Do not use multiple Uvicorn workers, disable ASGI lifespan, or put the workspace on an unverified shared/network filesystem. Stop the current process and wait for accepted inspections to finish before moving or backing up the directory. If it was forcibly terminated, the next startup marks interrupted jobs failed; the operator can re-upload to retry, and previously approved media removal is resumed. This is recovery, not automatic resumption of interrupted inference. No redundant-server or remote-storage deployment is supported.

Open [http://127.0.0.1:8080](http://127.0.0.1:8080). Choose **Create a new workspace**, then **Run QR demo**. The local demo runs inference; the public replay does not. Real uploads stay out of demo totals. Webcam capture is manual and only sends a snapshot to the local app on explicit submission. Inventory reconciliation uses visible, matching QR items and an expected-item list, and does not mark obscured items absent.

### Recorded file batch

From **New inspection**, choose **Recorded file batch** and select 2–8 nonempty JPEG, PNG or MP4 files from your device, a site, zone, and camera/source label. The local console enforces a total of 160 MiB and 40 MiB per file; the existing server validates each accepted upload and clip independently. Each file is submitted only when the previous accepted inspection reaches a definite terminal state, so a mixed batch can contain completed reports, rejected uploads and failed inspections. The normal per-record rules snapshot, evidence integrity, review, retention and deletion controls remain in effect. No claim, review, alert or combined safety verdict is generated by the batch itself.

**Stop remaining uploads** releases the unsent selections; it does not cancel or delete a request already in progress or an accepted inspection. An uncertain POST response, processing timeout, or unknown status stops the remaining queue without automatic retries. Before retrying, check **Saved batch records** and normal inspection history. Keep the tab open until completion; navigation within the console is blocked while the batch is active, but sign-out, refresh, or closing the page discards unsubmitted selections and local progress. Accepted records remain in the owner workspace and follow existing worker recovery. This is a tab-scoped serial upload process, not durable background ingestion, live CCTV monitoring, or a field-safety guarantee.

**Saved batch records** reconstructs up to 20 recent groups directly from surviving accepted inspection rows, even after browser refresh or server restart. Each accepted slot carries its original ordinal and selection count; duplicate surviving slots are rejected transactionally. An absent slot does not establish whether the file was unsent, rejected, removed or still arriving. The view never stores or displays names of unaccepted files, never automatically resubmits anything and never produces a group-level verdict. A permanently deleted inspection disappears from saved batch records; if all accepted rows are removed, the group disappears. Groups created before schema v5 remain ordinary inspection history and cannot be reconstructed retrospectively. Individual inspection review, retention and deletion remain unchanged.

### Human review queue

A human operator deliberately saves a finding to the review queue. Reopening that queue item opens the exact finding and shows its existing status, notes, reviewer alias and revision. **Acknowledged** records that an operator has acknowledged evidence; it is not automatically resolved, dispatched, or cleared. **Resolution recorded** is the operator’s documented disposition, not a certification of safe conditions. No external notification or enforcement is triggered.

Every review update includes the revision that the operator read. If another tab or independent browser has changed it first, the stale update is refused, preserving the current saved decision and the unsaved draft in the rejected tab. Choose **Reload saved review** and explicitly discard the draft to inspect the latest decision before updating. Current review revisions accompany JSON/PDF/CSV reports; new audit entries preserve the previous and next revision. Older installations retain the existing review content and start its current revision at 1; historical audit entries are not retroactively rewritten.

### Evidence download integrity

Original and frame downloads are made from the same bounded temporary copy whose bytes were checked against the recorded SHA-256 digest, not from a second read of the original path. GuardSite processes up to four concurrent evidence downloads (40 MiB maximum per source or frame; copies above 1 MiB use private temporary storage). It rechecks account authorization and removal state after copying and refuses a mismatched source, unavailable file or unsupported file type. Single HTTP byte ranges are supported for media seeking; multi-range requests are rejected. Temporary copies are closed after sending or abandoning the response. These checks do not protect against a compromised operating system or database, certify provenance, or revoke a response already transmitted.

### Detector failure and historical reports

A successful decoder run is not enough to publish an inspection: both configured observation passes must finish without a reported detector error. A failed detector stops automatic adjudication even if another detector successfully observed a QR or person. The console marks the inspection failed, retains the original and decoded evidence for integrity checking or owner-directed removal, and requires re-upload after correcting the detector setup. It does not present partial results or export a completed report.

### Research evaluation

In **Research evaluation**, select a normal completed inspection and paste exhaustive ground-truth labels for the chosen sampled frames. Use normalized boxes and optional `class_scope` (for example `["qr"]` means score QR only). With `require_qr_identifier: true`, every QR truth object must include its exact identifier, and a wrong decoded identifier cannot match a correct box. Omit both options for the original all-class localization metric.

The result shows TP/FP/FN, precision/recall/F1, mean matched IoU and number of annotated versus sampled frames; JSON additionally includes per-frame metrics, source SHA-256, evidence integrity status and exact supplied labels. A retained report can still be scored after media removal, but its integrity status is explicitly not verified media. The evaluation uses saved detector observations, not new inference or ground-truth verification.

Generate an independent artificial 12-second QR clip and measure the actual local inspection API using `python -m tools.evaluate_recorded_qr ./test-output/recorded-qr-run` (choose a fresh folder). The benchmark uses generated pixels only, predetermined geometry and exact code labels. See `docs/JAN02-RECORDED-QR-RESULTS.json` for a measured run, including the tiny QR missed by both passes and a separate person-negative control. It is not a person-positive, PPE, field-safety or deployment benchmark.

Earlier installations may have retained reports marked complete while a detector was degraded. These historical records are not deleted or rewritten. Their findings are excluded from overview totals, the console flags them, and review editing, PDF/CSV exports, inventory reconciliation and evaluation metrics are blocked. Prior saved reviews and audit history remain accessible as historical read-only records; queue rows are explicitly labeled incomplete and not clearance. JSON remains available for investigation and explicitly includes `vision_report_complete: false`. A true value only means the two observation passes reported successful completion, not continuous coverage, correctness or operational acceptance.

### Shared-console session privacy

Sign out before a different operator uses the same browser profile. The workspace immediately clears its displayed records, selections, draft notes, evaluation download links, camera preview and tracking requests. If the server cannot confirm sign-out, the local console remains locked and offers **Retry sign out**. Other open console tabs in the same profile clear their views when the browser session changes; their old request reference cannot access or change the replacement workspace. Signing in replaces that browser's old session without ending independently authenticated browsers. Use separate operating-system and browser profiles for different operators; this is not hosted role-based tenancy. Already opened external evidence tabs, downloaded reports, screenshots, and other operating-system copies cannot be remotely erased. A connection failure is not proof of server-side revocation; retry before leaving a shared computer.

### Evidence media retention

For completed or failed inspections, choose **Remove stored evidence media**. A second confirmation is required. This removes the original file and decoded frame files from local storage, not the inspection report, review notes, QR payloads, timestamps, or audit history. Export anything you still need before removal. Evidence access is blocked as soon as the request is durably recorded; unsuccessful removals remain pending and can be retried from the same inspection. Startup automatically retries a previously approved pending removal, without removing unrelated retained files. JSON exports disclose the removal state and preserve review information; ordinary PDF/CSV evidence exports are unavailable.

### Separate full-inspection removal

If the report itself must be removed, choose **Delete entire inspection record** on a finished or failed inspection and type `DELETE INSPECTION` to confirm. This is distinct from the media-only button. The owner’s approved request is persisted before deletion; pending records expose only a retryable identifier and state, not their report, source, claims, reviews, or evidence files. The review queue, exports, evaluation and inventory views cannot retrieve pending content. On restart, previously approved unfinished requests are retried under the workspace lock.

After successful logical removal, the stored files, inspection row, report, notes, incident review rows and content-bearing inspection audit history are removed. Only an opaque inspection ID, deletion action, owning workspace and timestamp are retained in the audit table for safe retries; no report payload is retained in that marker. Duplicate references in other inspections are cleared without deleting those inspections. Existing installations are migrated additively; current schema v4 also versions human review decisions.

No automatic retention expiry is enabled. Neither removal operation is forensic secure erasure: previously downloaded files, copies, OS backups, database WAL/storage remnants, already-open external evidence tabs and existing in-flight responses are outside its guarantee. Separate site rules and expected inventory are not deleted by this action. Private data copied into other records may remain there. Customer pilot policies must define authority, legal holds, deletion requests, backup handling and retention before deployment.

### Settings and deployment boundary

`SITEGUARDS_DATA` selects a private storage directory. The optional `SITEGUARDS_PRIMARY_WEIGHTS` and `SITEGUARDS_VERIFIER_WEIGHTS` settings require distinct, trusted local weights and a compatible Ultralytics runtime. Model class names constrain which rules can run. The supplied backend is for local evaluation only. Intake shares a transactional per-workspace limit of five active inspections and a global limit of twenty, including demo runs. It rejects non-loopback Host headers, cross-site API requests and unbounded request bodies; authenticated media access and encrypted transport remain separate protections. The public replay uses a restrictive browser Content Security Policy and cannot access the local API. Do not deploy it to the public internet as-is, publish workplace footage, or use its output to make safety or disciplinary decisions. No worker identity recognition, live surveillance or automated enforcement is implemented.

## Reproduce and test

```sh
python -m pip install -r requirements-test.txt
node --check frontend/site.js
python -m unittest discover -s tests -v
python -m playwright install chromium
python -m tests.browser_check
python -m tests.browser_batch_check
python -m tools.evaluate_recorded_qr ./test-output/recorded-qr-run
python -m tools.generate_public_fixture demo
python -m http.server 8000 --directory demo
```

Then open [http://127.0.0.1:8000](http://127.0.0.1:8000). The generator exports only the synthetic fixture and its QR outputs. It neither reads nor exports workspace footage.

## Alert Lab

[Open the Alert Lab on GitHub Pages](https://areebaaazam.github.io/GuardSite/alerts/) or choose **Alert Lab** in the local console. The lab needs no account and does not access private workspace data. In the extracted Pages ZIP, serve the directory over HTTP and open `/alerts/`. All inputs, recipients and actions are fixtures. No camera, microphone, files, live detectors, provider keys or external notifications are used.

| Scenario | Replay rule | Simulated routing | Release boundary |
| --- | --- | --- | --- |
| Blocked zone | Starts on a synthetic CCTV observation with an exact zone; warning at 3 minutes and escalation at 10 continuously observed minutes | Shift supervisor; warning and escalation are distinct records | Fresh clearance stops the clock; lost visibility interrupts it without inferring safety |
| Possible collapse | A fixture marks a person-down candidate in a camera view with no one else visible | On-site response lead and shift supervisor, immediately in simulation | Requires urgent human confirmation; not a diagnosis, model, or health monitoring service |
| Camera-free freezer call | Hardwired inside call switch is the primary design input; mechanical inside release is not controlled by software. A consent-enabled edge help signal is only represented by an event | Safety desk and shift supervisor | No microphone recording, processing, retention or always-listening feature is implemented |
| Camera or panel-link outage | No simulated heartbeat for 60 seconds | Site maintenance and shift supervisor | Restored heartbeat does not restore prior evidence or certify the area; fresh observation is needed |

```text
Scripted observations + heartbeats
  → monotonic simulated clock
  → source availability
  → condition / timer rules
  → severity + exact zone + simulated role routing
  → acknowledgement and decision trail
```

Events at the same simulated second are evaluated as heartbeat → availability → observations → timers. A verified clear observation at exactly 10 minutes prevents escalation; stale visibility cannot prove clearance. Acknowledgement does not indicate that a hazard was resolved or anyone was dispatched. The state and journal live in browser memory and reset on reload or replay reset. The local inspection engine and its observation models are unchanged. This drill must not be installed or treated as a safety alarm system.

Run the deterministic policy tests with `node --test tests/test_alert_lab.mjs`. The Alert Lab frontend also ships in `frontend/alerts/` for Docker/local use and in `demo/alerts/` for GitHub Pages.

## Rights and permissions

© 2026 Areeba Azam. All rights reserved for original GuardSite materials she owns. No open-source license is granted. See [LICENSE](LICENSE) for reuse terms; third-party tools, models and assets retain their existing terms.
