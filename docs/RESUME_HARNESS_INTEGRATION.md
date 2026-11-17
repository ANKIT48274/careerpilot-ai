# Resume Harness integration

CareerPilot AI and the Resume Harness are **independent projects**. This
integration is deliberately narrow: one read-only profile projection and one
manual job-packet handoff.

## Hard boundary

CareerPilot never:

- writes to `~/resume-harness` (scripts, skills, `AGENTS.md`, config, schema,
  data, generated files);
- reads `contact.json`, `contact-form.txt`, or generated documents;
- runs a harness command that creates, updates, or deletes anything;
- submits an application or sends a resume anywhere.

The harness never depends on CareerPilot. Removing CareerPilot leaves the
harness untouched.

## Read-only interface

Discovery checks the harness directory and runs only allow-listed read commands:

```bash
python3 scripts/rh.py status
python3 scripts/rh.py person list
python3 scripts/rh.py profile show <person> --json
```

The allow-list is implemented in
`integrations/resume_harness/interface_discovery.py` (`READ_ONLY_VERBS`).
Write-like commands (`profile set`, `resume build`, `apply submit`,
`person delete`, ...) are rejected by `is_read_only_command()` and covered by a
test.

Check the interface:

```bash
python3 scripts/careerpilot doctor
python3 scripts/careerpilot resume status
python3 scripts/careerpilot profile status --refresh
```

## Profile projection

`profile show <person> --json` is mapped to `CandidateEvidence`:

| Harness entry | Projection |
| --- | --- |
| `section: skill` | `skills`, `skill_categories` |
| `section: certification` | `certifications` |
| `section: project` | `projects` (title, description, technologies, bullets) |
| `section: experience` | `experience` + month count + titles |
| `section: internship` | `internships` + month count + titles |
| `section: education` | `education`, degree-in-progress flag |

A deterministic revision (`rh-<sha256 prefix>`) is computed from the relevant
profile fields. Matches are keyed by revision, so a profile change produces new
match records without rewriting history.

### Contact redaction

`_strip_contact_fields()` removes keys matching `email`, `phone`, `mobile`,
`address`, `contact`, `linkedin`, `github`, and `website` at any depth before
projection. A test asserts contact values never appear in the evidence object.

### Source priority

`load_evidence()`:

1. Fresh cache (default 24 hours).
2. Live read-only harness projection (refreshes the cache).
3. `$CAREERPILOT_DATA_DIR/profile_projection.json` (manual fallback).
4. Stale cache, explicitly marked stale.

If the harness is unavailable, the platform still works from the manual
projection. `profile init-manual` writes a template that must be filled only
with verified facts.

## Job packet handoff

CareerPilot does not run the harness's resume workflow. It prepares a packet and
leaves the stage gates to the harness and the human.

```bash
# 1. Create an application from a shortlisted job.
python3 scripts/careerpilot applications create <job-id>

# 2. Write the job packet (JSON + Markdown).
python3 scripts/careerpilot resume handoff <app-id>
#    → $CAREERPILOT_DATA_DIR/handoffs/<app-id>/job_packet.{json,md}

# 3. In the harness, use the packet with the normal interview/resume workflow.
#    The harness produces the resume PDF and its own reference.

# 4. Attach the returned reference.
python3 scripts/careerpilot resume attach <handoff-id> --ref /abs/path/resume.pdf
```

The packet contains:

- application id, job id, company, title, location, work mode, employment type;
- experience and education requirements;
- source and official application URLs;
- extracted required/preferred skills and certifications;
- CareerPilot match summary (score, verdict, recommendation, disclaimer);
- the full job description, wrapped in an explicit untrusted-data notice;
- handoff instructions.

The packet never contains candidate contact details
(`contact_details_included: false`).

### Reference verification

`resume attach` checks an absolute path:

- existing file → handoff `resume_ready`, application `RESUME_READY`, event
  written;
- missing file or non-absolute reference without confirmation →
  `reference_unverified` (exit code 3).

CareerPilot never invents a resume reference and never marks a resume ready on
an unverified path.

## What the harness still owns

- Candidate facts, interview, truth gate, and resume presentation rules.
- Resume and cover-letter generation, ATS lint, review, and export.
- Contact details and application submission decisions.

CareerPilot only supplies the job-side data and records the returned reference.
