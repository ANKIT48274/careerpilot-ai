# Resume Harness integration

CareerPilot AI and the Resume Harness are **independent projects**. The
integration uses the harness's documented CLI only:

- read-only profile projection;
- manual job-packet handoff;
- **headless setup** of the company / job / application records;
- **document generation** through the harness's own truth → lint → build →
  check → export commands, with the exported file verified on disk.

Resume *writing* stays in the harness. CareerPilot never authors resume text.

## Hard boundary

CareerPilot never:

- edits `~/resume-harness` files (scripts, skills, `AGENTS.md`, config, schema);
- reads `contact.json`, `contact-form.txt`, or generated documents;
- invents a harness command or an undocumented endpoint;
- marks a resume ready without a verified file;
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

## Headless setup and generation (v2.0)

The harness already exposes everything needed to prepare an application and
render its documents. `integrations/resume_harness/generate.py` drives those
documented commands with a fixed argument vector.

### `careerpilot resume prepare <application-id>`

Runs, in order:

```text
company find <name>                 (or company create --name <name>)
job find <company> --title --jd-file (or job create --title --jd-file --url)
app find <person> --company --job    (or app create --company --job)
app settings <person> <app> --region india --pages 1 --paper a4 --photo off                             --cover-letter off --apply-routes on --cv off
app files <person> <app>
```

- The JD file is the job packet written by `resume handoff`.
- The start menu matches the operator's saved defaults.
- `rh_person` and `rh_app_id` are stored on `resume_handoff`; the packet path is
  preserved.
- If the harness reports a **similar title with different text**, CareerPilot
  stops and asks you to decide. It never guesses whether two postings are the
  same job.

### `careerpilot resume generate <application-id>`

Runs, in order:

```text
truth  <person> <app>
lint   <person> <app>
build  <person> <app> --paper a4 --pages 1
check  <person> <app> --pdf <built pdf> --max-pages 1
export <person> <app>
```

Result handling:

| Outcome | Handoff status | Application status |
| --- | --- | --- |
| All checks pass **and** the PDF/DOCX exists on disk | `resume_ready` | `RESUME_READY` + `resume_ref` |
| Documents built, a check failed | `built_needs_review` | unchanged |
| Build failed | `harness_error` | unchanged |
| No output file could be verified | `build_needs_review` | unchanged |

The PDF is preferred; DOCX is accepted when no TeX engine produced a PDF. The
LaTeX source and Overleaf zip paths are recorded when present.

### What is still manual

`rh.py` has no command that writes resume text from a job description. The
harness authors the resume through its own agent workflow
(`app save resume-md`). CareerPilot cannot and does not fill that gap. If no
resume text exists yet, `resume generate` fails inside `truth`/`build` and
reports it; nothing is fabricated.

## What the harness still owns

- Candidate facts, interview, truth gate, and resume presentation rules.
- Resume and cover-letter generation, ATS lint, review, and export.
- Contact details and application submission decisions.

CareerPilot only supplies the job-side data and records the returned reference.
