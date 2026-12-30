# ATS fixtures

Real responses saved on 2026-10-12, trimmed to 2 jobs (Recruitee: `translations` dropped; em dashes in posting text replaced with hyphens, per the repo rule):
greenhouse_stripe, lever_spotify, ashby_ramp, smartrecruiters_ubisoft2, recruitee_bunq,
personio_personio-gmbh, teamtailor_tibber.

`workable_blueground.json` is a real response (board `blueground`, trimmed to 2 jobs), captured
from a home network on 12 Oct 2026: apply.workable.com answers 429 (Cloudflare 1015) from cloud
build environments, so the Workable `live` test must be run from a local machine. Em dashes in the
third-party text were replaced with hyphens.

`workday_nvidia_list_p1.json`, `workday_nvidia_list_p2.json` and `workday_nvidia_detail.json` are real
responses from NVIDIA's public Workday site (board `nvidia.wd5/NVIDIAExternalCareerSite`), captured on
3 Nov 2026 after observing the site's own network calls in a browser. Page 1 is trimmed to 3 postings
plus one title-less stub (the real list contains such stubs), with `total` set to 5 so the adapter reads
exactly two pages; the description is cut to 1,500 characters.

`bamboohr_1010games*.json`, `breezy_alltrade-industrial-contractors.json`, `pinpoint_armstrongwatson.json` and
`rippling_aalo-atomics*.json` are real responses captured on 3 Nov 2026 (boards found in the Common Crawl
index), trimmed to 2 jobs, long text fields cut to 1,200-1,500 characters, Breezy street addresses removed.

`ashby_form_notion.json` is a real Ashby `ApiJobPosting` GraphQL response (board `notion`, one posting's
application form), captured from a cloud session on 20 Nov 2026. It holds a required sponsorship question.
