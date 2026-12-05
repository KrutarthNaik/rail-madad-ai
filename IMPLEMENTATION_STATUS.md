# Implementation status

This status is based on the repository source and documentation. It describes the prototype, not an official Rail Madad service.

## Completed

- Passenger registration and sign-in, plus railway staff and administrator sign-in by configured staff username (including email-shaped usernames), using PBKDF2 password hashes and HS256 JWTs in HttpOnly, SameSite=Strict cookies. Staff sign-in enables after backend readiness and non-empty credentials; roles restore from the session cookie on refresh and control the existing staff console.
- Role based access for administrator, staff, and viewer accounts. Passengers can submit and access only complaints linked to their account; staff can view and update complaints assigned to them, administrators manage all cases and assignments, and viewers have read-only dashboard access. Administrators manage staff accounts.
- Existing complaint records are preserved during schema migration; records created before passenger ownership was added remain unassigned and are accessible only to authorized staff.
- Complaint submission supports text and up to five image, audio, or video attachments, with description-or-file validation, size limits, image decoding and media signature checks, attachment previews/removal, and duplicate-click protection.
- Uploaded files are stored outside the public static directory or in private Vercel Blob storage. Only authorized complaint responses expose attachment metadata; no public media-serving route exists.
- Complaint submission with SQLite by default and PostgreSQL configuration support.
- Journey lookup validates 10-digit PNR format through a replaceable provider interface. Manual entry always remains available; the opt-in mock returns clearly labelled fictional data. PNR values are not stored with complaints.
- Rule based category, urgency, and department suggestions; tracking, feedback, dashboard analytics, and a preliminary rule based passenger assistant.
- Existing classifier categories route to their configured departments, with the existing critical emergency route preserved. Enabled, available staff with a matching department receive new complaints by lowest active workload; complaints remain in an administrator-visible unassigned queue when no eligible staff member exists.
- Administrators can reassign or unassign complaints. Assignment history records automatic assignment, queueing, assignment, and reassignment. Staff department and availability can be managed in the existing staff dashboard; complaint dashboards show department and assignee.
- Legacy staff accounts are preserved during additive department/availability schema migration. Assignment changes are administrator-only; status updates cannot change assignment fields.
- Complaint statuses follow explicit valid transitions. Status events are timestamped and actor-attributed; existing records receive a current-status snapshot on startup when prior history is unavailable. Passenger tracking displays status, department, assignee, timestamps, a progress indicator, and status history.
- Persistent in-app notifications are scoped to the passenger account or staff recipient, support unread/read state, and are refreshed by 15-second polling. Assignment and status changes notify passengers; assignment and escalation events notify staff.
- Email and SMS provider protocols are available for future configuration. No external delivery provider or credentials are configured, and no email/SMS is sent.
- Staff and administrator dashboards calculate total, pending, assigned, in-progress, resolved, critical and overdue counts; department and category distribution; average resolution time; staff active workload; and feedback sentiment-derived satisfaction from database records. Complaint search, status/category/department/severity filters, and pagination are supported.
- Text, image, audio, and video evidence are combined through the existing keyword classifier and optional local CLIP, Faster-Whisper, Tesseract OCR, and OpenCV adapters. CLIP/Whisper load lazily from local files only; configurable text and sampled-frame limits bound processing. Passengers can preview category, severity, summary, evidence sources, extracted text, and heuristic confidence before submission. Low-signal and critical predictions are flagged for staff review. Confidence is explicitly identified as a triage heuristic, not measured accuracy.
- Targeted auth, authorization, complaint validation, upload, journey identification, routing/assignment, status transition, tracking, notification, dashboard analytics, and mocked AI-pipeline tests pass (`59 passed`; one existing Starlette/httpx deprecation warning). Live local administrator and staff login/session checks also passed; browser automation was unavailable.

## Partial

- Automated pipeline tests use mocked adapter outputs. Real CLIP/Whisper inference and machine-specific OCR/OpenCV installations have not been verified.
- Vercel deployment configuration supports PostgreSQL and private Blob storage when configured. No external service configuration is included in the repository.
- Passenger accounts do not include email verification or password recovery. Cookie `Secure` is enabled according to the existing `SESSION_COOKIE_SECURE` setting and must be enabled for HTTPS deployments.
- A real journey-information provider is not implemented; lookup defaults to disabled. An authorized provider and official documentation are required before enabling a real integration.

## Pending

- Approved integration with official railway complaint systems and validation of routing, escalation, privacy, and operational policies.
- An authorized real journey-information provider and its official documentation/credentials.
- A trained and evaluated classifier based on an authorized, reviewed railway complaint dataset.

## Blocked

- Production railway integration requires approved official APIs and credentials; none are present in the source. No live railway integration is implemented.
