#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
PYTHONPATH=.:tests python3 -B -m unittest -v \
  test_repo_review_imports.ImportsTest.test_one_real_model_stage_contains_located_import_type_and_window \
  test_evidence_contract_v2.ContractTest.test_only_all_claims_refuted_with_located_counterevidence_remove
