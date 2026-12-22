# lockdoc evaluation report

Generated 2026-10-12 by `eval/report.py` from `eval/results/`.

## Extraction coverage

- **pypi** top 100 (2026-10-11, commit b863b9b): full 87.0% · partial 13.0% · failed 0.0% · not installable 0 · cold extract p50 0.084 s, p95 2.445 s
  - partial: setuptools, botocore, numpy, protobuf, multidict, rpds-py, aiohttp, greenlet, python-multipart, pyarrow, lxml, jiter, scipy
- **npm** top 50 (2026-10-11, commit b863b9b): full 100.0% · partial 0.0% · failed 0.0% · not installable 0 · cold extract p50 0.182 s, p95 0.696 s

## Latency

- warm lookup p50 0.1 ms / p95 0.38 ms (n=400); search p50 1.67 ms / p95 2.13 ms (2026-10-11, commit b863b9b, Linux x86_64, Python 3.12.15)
- cold extraction: python:acme-internal==2.1.0 0.007 s, python:attrs==26.1.0 0.076 s, python:pydantic==2.13.5 0.54 s, node:openai==7.27.0 1.168 s, node:zod==4.6.5 1.733 s

## Benchmark tasks

15 tasks (pydantic v1→v2, SQLAlchemy 1.x→2.x, NumPy 1.x→2.x). Harness check, not a model result: reference solutions pass 15/15; old-API solutions pass 0/15.
API-misuse detector (`lockdoc check`): flags 0/15 correct solutions (false positives) and 8/15 old-API solutions. It only sees module and class attributes, not instance methods (`user.json()`) or call shapes (`select([...])`), so it undercounts.

## Agent benchmark (with vs without lockdoc)

### claude-haiku-5-5

| Condition | Runs | Pass rate (mean ± sd over runs) | Bad API usage | Tokens / task | Cost / task | Turns | Wall s |
|---|---|---|---|---|---|---|---|
| without lockdoc | 3 | 100.0% ± 0.0 | 0.0% | 9379 | $0.0007 | 4.4 | 10 |
| with lockdoc | 3 | 100.0% ± 0.0 | 0.0% | 15157 | $0.0008 | 4.7 | 10 |

## Limitations

- 15 tasks in three Python libraries, written for this project. Small N; task selection favours libraries with well-known breaking changes.
- One agent (Claude Code) and one model per table; results don't transfer to other agents automatically.
- Hidden tests treat DeprecationWarning as an error, so code that runs but uses a deprecated API fails. That is deliberate, and stricter than many real CI setups.
- Runs are isolated in fresh directories, not containers.

