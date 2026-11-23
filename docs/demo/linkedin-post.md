# LinkedIn post kit

Everything here is optional. Nothing is published for you.

## The honest framing

Post this as **an engineering build**, not as "I automated job hunting".

Safe to say:

- I built a local tool that discovers public postings, scores them against a
  candidate profile with an explainable breakdown, and tracks every application.
- It can fill and submit **public** ATS forms (Greenhouse, Lever, Ashby,
  Workable) and send an email application **only** from an address the posting
  publishes.
- Every send passes a policy gate plus a two-step confirmation. Login-only
  portals (Naukri, LinkedIn Easy Apply, Indeed, Workday) stay manual by design.
  Captchas are never bypassed; a human tick is required.
- 758 offline tests; no invented facts in generated content.

Do **not** say (not true, and the first comment will call it out):

- "It applies to hundreds of jobs for me." Real volume is small and gated.
- "It writes my resumes." It hands a job packet to a separate resume harness.
- "Fully automatic, zero human work." Turnstile and unknown questions need a
  human.
- Any salary / interview / callback numbers you cannot show.

## What someone might challenge, and the honest answer

| Challenge | Answer |
| --- | --- |
| "This is just scraping." | No: public APIs, official careers pages, RSS/Atom feeds and job-alert emails. Restricted platforms are refused by the connector itself. |
| "This is application spam." | One application per job, daily limits, duplicate protection, cooldown, published-address-only rule. Nothing goes to a guessed address. |
| "You are bypassing captchas." | No. The bot fills the form and stops; the person ticks the box, then the confirmation is recorded. |
| "Does it lie on forms?" | No. A missing answer blocks the attempt and is reported. |
| "Why not LinkedIn Easy Apply automation?" | Account-ban and terms-of-service risk. It stays a manual link. |

## Video

- `docs/demo/linkedin-demo.mp4` — 1080p, 31 seconds, 1.4 MB, terminal only.
- Upload as a native LinkedIn video (H.264 MP4). Keep the sound off; the
  terminal is the content and LinkedIn adds captions automatically.
- Square or 16:9 both work. The 1080p file is 16:9.

## Caption option A — English (recommended)

> I kept losing track of security roles, so I built CareerPilot AI: a local
> tool that discovers public postings, scores them with an explainable
> breakdown, and keeps the application trail in one place.
>
> It is deliberately boring where it matters:
> • only public ATS forms (Greenhouse, Lever, Ashby, Workable) are filled
> • email applications only to an address the posting publishes
> • one policy gate, a daily limit and a two-step confirmation before any send
> • login-only portals and captchas stay manual — no bypass, no farming
>
> 758 offline tests, and the digest is built from database facts only.
>
> 30-second offline demo below (throwaway data, sample postings). Code is
> private for now; happy to walk through the design.
>
> #cybersecurity #python #automation #appsec #buildinpublic

## Caption option B — short

> Small build I finished this week: CareerPilot AI — job discovery + explainable
> matching + gated application tracking, running locally on my laptop.
>
> The interesting part is not the automation, it is the restraint: public forms
> only, published emails only, human tick for captchas, nothing invented.
>
> 30s demo (offline, sample data). #cybersecurity #python #automation

## Before you post

- [ ] Decide visibility: repo private (post video + offer a walkthrough) or
      public (see the checklist below).
- [ ] Do not put your phone number, Gmail address or resume paths in the post.
- [ ] Watch the video once end to end; it shows only sample postings.
- [ ] Keep the comment section ready with the table above.

## If you make the repository public

1. Add a `LICENSE` (MIT is the usual choice).
2. Sanitize `config/settings.yaml`: the resume library points at
   `~/Documents/resume/...` files that carry your name. Replace them with
   placeholders before publishing.
3. Check `git log` for personal data (nothing secret was ever committed here,
   but re-check after future commits).
4. Re-run `pytest` and `careerpilot config-check` on the public tree.
5. Then: `gh repo edit ANKIT48274/careerpilot-ai --visibility public`.

## Should you post at all?

Yes, if the goal is visibility for security/automation roles and you keep the
engineering framing above. No, if you would rather not explain an
application-automation tool to recruiters — in that case post the
architecture/testing story without the screen recording.
