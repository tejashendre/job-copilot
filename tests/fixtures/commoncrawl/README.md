# Common Crawl fixture

`cdx_sample.txt`: 44 real CDX index lines from crawl CC-MAIN-2026-39, read on 2026-10-13 from
data.commoncrawl.org. Seven sampled lines per host (jobs.lever.co, jobs.ashbyhq.com, *.recruitee.com,
*.teamtailor.com, boards.greenhouse.io, apply.workable.com) plus the first and last neighbouring line
of the same index block. Duplicate lines removed. `tests/test_commoncrawl.py` rebuilds gzip blocks and
a `cluster.idx` from them, so the index reader is tested in the real layout.
