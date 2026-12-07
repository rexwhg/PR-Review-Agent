"""Offline assessment replay with Git-object citation checks and conservative export."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path

from adapter.repo_context import RepoContext
from adapter.repo_review import _pr_input, compact


def candidate_ids(findings):
    pr, _, candidates = _pr_input(findings)
    occurrences = Counter()
    ids = []
    for candidate in candidates:
        digest = hashlib.sha256(compact({'pr': pr, 'finding': candidate}).encode()).hexdigest()
        occurrences[digest] += 1
        ids.append(f'{digest}:{occurrences[digest]}')
    return ids


def verify(repo, findings, roots, assessments):
    pr, agent, candidates = _pr_input(findings)
    ids = candidate_ids(findings)
    records = [dict(candidate_id=identity, finding=candidate, status='uncertain',
                    reason='no offline assessment', references=[], trigger='', behavior='',
                    impact='', counterevidence='', assessment_source='offline_static_review')
               for identity, candidate in zip(ids, candidates)]
    try:
        context = RepoContext(repo, pr['base'], pr['head'], roots)
        if not isinstance(assessments, list):
            raise ValueError('assessments must be a list')
        mapping = {}
        fields = {'candidate_id', 'status', 'reason', 'references', 'trigger', 'behavior', 'impact', 'counterevidence'}
        for assessment in assessments:
            if (not isinstance(assessment, dict) or set(assessment) != fields
                    or assessment['candidate_id'] not in ids or assessment['candidate_id'] in mapping):
                raise ValueError('invalid or duplicate assessment identity/fields')
            mapping[assessment['candidate_id']] = assessment
        for record in records:
            assessment = mapping.get(record['candidate_id'])
            if assessment is None:
                continue
            try:
                state = assessment['status']
                if state not in ('verified', 'uncertain', 'rejected'):
                    raise ValueError('invalid assessment status')
                for field in ('reason', 'trigger', 'behavior', 'impact', 'counterevidence'):
                    if not isinstance(assessment[field], str):
                        raise ValueError('invalid assessment explanation')
                if not assessment['reason'].strip():
                    raise ValueError('missing assessment reason')
                if not isinstance(assessment['references'], list):
                    raise ValueError('invalid references')
                references = []
                for reference in assessment['references']:
                    if set(reference) != {'commit', 'blob', 'path', 'start_line', 'end_line'}:
                        raise ValueError('invalid reference fields')
                    if reference['commit'] not in context.commits.values():
                        raise ValueError('reference commit outside frozen task')
                    actual = context._read(reference['commit'], reference['path'],
                                           reference['start_line'], reference['end_line'])[0]
                    if actual['blob'] != reference['blob']:
                        raise ValueError('reference blob mismatch')
                    references.append(actual)
                complete = references and all(assessment[k].strip() for k in ('trigger', 'behavior', 'impact'))
                if state == 'verified' and not complete:
                    raise ValueError('incomplete verification chain')
                if state == 'rejected' and not (references and assessment['counterevidence'].strip()):
                    raise ValueError('rejection requires explicit located counterevidence')
                record.update({k: assessment[k] for k in ('reason', 'trigger', 'behavior', 'impact', 'counterevidence')})
                record.update(status=state, references=references)
            except (ValueError, TypeError, KeyError, OSError) as error:
                record.update(status='uncertain', reason='assessment validation failed: ' + str(error), references=[])
    except (ValueError, TypeError, KeyError, OSError) as error:
        for record in records:
            record.update(status='uncertain', reason='verification unavailable: ' + str(error), references=[])
    exported = [dict(item, producer=agent) for item, record in zip(candidates, records) if record['status'] != 'rejected']
    return {'findings': {'pr': pr, 'agent': agent, 'findings': exported}, 'evidence': records}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--findings', required=True)
    parser.add_argument('--root', action='append', required=True)
    parser.add_argument('--assessments')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    os.umask(0o077)
    source = Path(args.findings).read_bytes()
    findings = json.loads(source)
    assessments = []
    failure = None
    if args.assessments:
        try:
            assessments = json.loads(Path(args.assessments).read_text())
        except (ValueError, OSError) as error:
            failure = type(error).__name__
    result = verify(args.repo, findings, args.root, assessments)
    if failure:
        for record in result['evidence']:
            record['reason'] = 'assessment file unavailable: ' + failure
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    (output / 'findings').mkdir()
    (output / 'findings/candidate.json').write_text(json.dumps(result['findings'], ensure_ascii=False, indent=2) + '\n')
    (output / 'evidence.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in result['evidence']))
    summary = dict(source_sha256=hashlib.sha256(source).hexdigest(), mode='offline_static_review',
                   semantic_assessments_automatically_proven=False, model_requests=0, api_cost=0,
                   statuses=dict(Counter(r['status'] for r in result['evidence'])))
    (output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
