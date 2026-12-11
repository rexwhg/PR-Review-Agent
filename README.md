# PR Review Agent

[![CI](https://github.com/rexwhg/pr-review-agent/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/rexwhg/pr-review-agent/actions/workflows/ci.yml)

Evidence-driven pull request code review orchestration with bounded repository context retrieval, deterministic Git-object citation checks, and conservative claim-level verification.

## Architecture

```mermaid
flowchart LR
    A["Fixed Git Base/Head & Unique merge-base"] --> B["Diff Coordinate Mapping (old/new/rename)"]
    B --> C["Bounded Repo Context (<=2 rounds, <=6 ops, <=6k tokens)"]
    C --> D["Candidate Findings Revision"]
    D --> E["4D Evidence Contract (fact / trigger / impact / counterevidence)"]
    E --> F["Deterministic Rule Export (keep verified & uncertain, drop refuted)"]
```

## Core Engineering Highlights

- **Exact Git-Object Grounding (`adapter/repo_context.py`, `adapter/diff_locations.py`)**: Computes a strict unique `merge-base -> head` diff baseline (rejecting ambiguous multi-merge-base histories), maps `old_line` / `new_line` / rename pairs explicitly, and reads source slices directly from Git blobs (`git ls-tree` / `git cat-file`) with hooks, LFS smudge, symlinks, and binaries disabled.
- **Bounded Context Retrieval (`adapter/repo_review.py`)**: Enforces hard budgets (at most 2 selection rounds + 1 revision round, 6 tool operations, 200 lines per read, 24 KB bytes, and 6,000 local tokenizer tokens) with automatic rollback and safe fallback on budget overflow or invalid citations.
- **Conservative Evidence Verifier (`adapter/evidence_contract_v2.py`, `adapter/evidence_v2_pilot.py`, `adapter/evidence_verify.py`)**: Compresses Git citations to per-candidate local IDs (`r0`, `r1`, ...) to prevent hash hallucination, evaluates `fact`, `trigger`, `impact`, and `counterevidence`, and computes final `verified` / `uncertain` / `rejected` states deterministically in code—retaining `uncertain` findings unless explicit source counterevidence refutes the claim.

## Quickstart & Offline Verification

Requires Python 3.10+ and Git. Offline regression tests generate temporary synthetic Git repositories and use scripted model responses (zero network or API calls required):

```bash
python3 -m pip install -r requirements-offline.txt
python3 -B -m unittest discover -s tests -p 'test_*.py' -q
```

To configure an OpenAI-compatible HTTPS endpoint for live runs, copy `.env.example` and supply `PR_REVIEW_ENDPOINT`, `PR_REVIEW_MODEL`, and `OPENAI_API_KEY` via environment variables.

## Scope & Upstream References

- **Included**: Core context retrieval, Git coordinate mapping, evidence verification contracts, tokenizer provenance, and offline synthetic test suite (104 unit tests).
- **Excluded from Public Snapshot**: Internal container/gateway deployment wrappers, live run logs, third-party benchmark datasets, and upstream repositories.
- **Upstream References**:
  - [PR-Agent](https://github.com/The-PR-Agent/pr-agent) (pinned commit `10f6429f22c2fafb54d54600085e299efbc8190e`)
  - [ReviewBench](https://github.com/review-bench/ReviewBench) (pinned commit `228f2a8d662c9c1c12d25757e23c52c9a6170d5a`)
  - Tokenizer license and provenance: `configs/tokenizer-v41/LICENSE` and `configs/tokenizer-v41/provenance.json`.
