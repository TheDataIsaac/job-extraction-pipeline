# job-extraction-pipeline

Turns messy freelance job postings into clean, structured data with an LLM, then checks the
model's answers against the original text. I ran it on 8,595 data-related postings from the
Freelancer job postings dataset from Kaggle (not included here).

It includes bounded async extraction with exponential-backoff retries (`tenacity`), SHA-256
input/model/prompt/schema fingerprinting for resumable incremental runs, an OpenAI Batch API
half-price mode, deterministic quote and number verification (`verify.py`), a FastAPI
`POST /extract` endpoint (`api.py`) and embedding search Q&A (`ask.py`).

The 8,595-posting run was done before fingerprinting was added in November 2026, so none of its saved
records has a fingerprint. That run could only skip postings by ID.

See [reports/summary.md](reports/summary.md) for what it found (its 97.1% pass rate uses the checks
from that run, and today's checks give 93.6% on the same results), and
[zenrows-example/evaluation_report.md](zenrows-example/evaluation_report.md) for the 50-posting
live careers-page evaluation.

## How it works

```
raw CSV --prepare--> postings.jsonl --extract--> extractions.jsonl --analyze--> reports/
                      (clean, dedupe)   (LLM + checks)                (tables, charts)
```

| File | What it does |
|---|---|
| `schema.py` | The shape of the answer: project type, tools, experience level, deadline, budget, red flags. The model must fill this in. |
| `prepare.py` | Fixes broken characters and removes exact duplicate postings. |
| `extract.py` | Sends each posting to the model, 10 at a time, retries temporary errors, and saves each result as it arrives so a stopped run can resume. A posting is redone if its text, the model, the prompt or the schema has changed, and the old result moves to `extractions.old.jsonl`. Results saved before this check was added stay as they are. |
| `batch.py` | The same extraction through OpenAI's Batch API: upload every request in one file and collect the answers later, at half the price. |
| `verify.py` | Checks the quotes, tools, budget and timeline against the posting. No second model call. `project_type`, `deliverables`, `is_urgent` and `is_ongoing` are not checked. |
| `analyze.py` | Counts and charts the results. |
| `api.py` | A small FastAPI service: `POST /extract` with one posting. |
| `ask.py` | Ask questions about all the postings (RAG): finds the closest postings by meaning, and the model answers from them and cites them. |

## The three ideas worth knowing

1. **Structured output.** The model is forced to answer in the shape of `JobExtraction`, so I get
   typed data, not text to parse.
2. **Null is allowed.** Most postings never state a budget or deadline. Letting the model say
   "not mentioned" stops it making a value up.
3. **Quotes as proof.** Facts that are easy to invent (experience level, deadline, budget, red
   flags) must come with a quote copied from the posting. `verify.py` checks that the quote is
   really there, that a budget or timeline agrees with the numbers in its own quote (30 days
   backed by "within 7 days" fails, and so does "$500" backed by "Budget is flexible"), and that
   every tool is named in the posting as a whole word. The project type, deliverables and the
   urgent and ongoing flags are judgements, so they are not checked. 97.1% of postings passed
   the checks that existed in the original run, and the failures are listed in the report.
   Re-checking those saved results with the later checks gives 93.6% (8,047 of 8,595): the
   timeline check flags postings where the model turned "more than 2 weeks" or "4-6 weeks"
   into a number the posting never wrote, and the tool check flags about 300 postings, mostly
   tools the posting only implies or spells differently ("excell", "s/sheet").

## Run it

```bash
uv sync
# put OPENAI_API_KEY=... in a .env file, and the CSV in data/raw/freelancer_job_postings.csv
uv run jobs prepare
uv run jobs extract --limit 20     # try 20 first; drop --limit for everything
uv run jobs analyze
uv run jobs serve                  # then POST to http://localhost:8000/extract

uv run jobs index                  # once: embed every posting (a few cents)
uv run jobs ask "What do clients want when they ask for a Power BI dashboard?"
```

`notebooks/try_it.ipynb` walks through all of it step by step. It shows real postings, so clear its outputs before sharing it.

A full run is about 8 million tokens and takes about 40 minutes.

## Tests

The tests run offline and need no API key.

```bash
uv run pytest tests               # the main pipeline
uv run pytest ops-example/tests   # the ops example
bash scripts/check.sh             # lint, formatting and both test suites, the same checks as CI
```

## Half price with the Batch API

Nobody waits for these answers, so there's no reason to pay for fast replies. OpenAI's Batch API
takes a file of requests, works through it within 24 hours and charges half the normal price.

```bash
uv run jobs extract --batch --limit 20   # upload the requests and start a batch
uv run jobs collect                      # check on it; once it's done, save the results
```

`batch.py` sends exactly the same request as a normal run (same model, prompt and schema), so
results from either way have the same fingerprint, go through the same checks and land in the
same `extractions.jsonl`.

On 40 postings, a batch used the same tokens as a normal run for half the cost ($0.0059
against $0.0119) and finished in 3.5 minutes instead of 12 seconds. Its answers differed from
the saved run about as much as a fresh normal run does, since the model isn't fully repeatable
either way.

### Cost and runtime

- **40-posting comparison (`gpt-5.6-luna`):** $0.0119 standard ($0.00030 per posting, 12 seconds at 10 concurrent requests) vs $0.0059 via Batch API ($0.00015 per posting, 3.5 minutes) using the same token count.
- **Full 8,595-posting Kaggle run:** roughly 7.9 million total tokens (920 mean, 881 median tokens per posting) in about 40 minutes, with 97.1% passing the checks `verify.py` had then (93.6% when the saved results are re-checked with the later timeline, tool and budget-quote checks). Per-posting latency and total dollar cost for that earlier run were not logged separately.
- **50-posting careers-page evaluation (`zenrows-example`):** accuracy and quote-check results are in `zenrows-example/evaluation_report.md`; per-posting cost and latency were not recorded for that run.

## Asking questions (RAG)

`jobs ask` retrieves the 8 postings closest in meaning to your question and gives them to the model, which answers only
from them and cites each by number. It sees 8 postings, not all 8,595, so it describes examples. It cannot give totals;
the analysis step does that. Extracted facts that failed a check are left out, so the model reads that posting's own
text instead.

## Other examples

* [zenrows-example](zenrows-example/) applies the same extraction and checks to company careers
  pages, and scores whether someone living in Nigeria could apply. On 50 postings with
  labels I reviewed ([evaluation report](zenrows-example/evaluation_report.md)), it scored 47 of 50
  (94%) on remote type and 46 of 48 (96%) on Nigeria eligibility. On the location labels alone, a
  list of place words also gets 46 of 48 and searching for "remote" or "worldwide" gets 30 of 48
  (62%). Answering "no" every time gets 38 of 48 (79%).
* [ops-example](ops-example/) turns made-up operations emails (payroll changes, 401(k) census data,
  shipment updates) into checked records, with a review list for anything that doesn't add up.

## Limits

* The checks prove a quote exists in the text, not that the model understood it correctly. For the
  8,595 Kaggle freelance postings, I did not hand-label them, so there is no accuracy score on
  that dataset (the 50-posting careers-page evaluation in `zenrows-example/` has labels I reviewed).
  The freelance-market numbers are best read as good estimates.
* Only exact duplicates are removed. Postings with templated openings stay in.
* Project types and experience levels are the model's judgment from the text. An experience
  level only needs a quote that is in the posting, not one that states the level.
* A timeline quote with no number of days, weeks or months in it ("by Friday", "ASAP") can't be
  checked, so it passes.
