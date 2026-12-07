"""V2 pilot transport with short local citation IDs and an independent approval gate."""
import argparse
import copy
import json
import os
from pathlib import Path

from adapter.evidence_contract_v2 import DIMENSIONS, review_strict_batch
from adapter.repo_review import GatewayModel, MockModel, TokenCounter, compact, isolated_gateway_call

REF_FIELDS = ('commit', 'blob', 'path', 'start_line', 'end_line')


class CompactModel:
    def __init__(self, model, counter):
        self.model, self.counter = model, counter
        self.source = getattr(model, 'source', 'unknown')
        self.request = self.raw_response = None
        self.calls = 0

    def complete(self, request):
        wire = copy.deepcopy(request)
        old = ('Each reference contains exactly\ncommit,blob,path,start_line,end_line and must be one of '
               'THIS candidate\'s supplied references.')
        if wire['messages'][0]['content'].count(old) != 1:
            raise ValueError('v2 prompt layout changed')
        wire['messages'][0]['content'] = wire['messages'][0]['content'].replace(old,
            'Return dimension references as local reference_id strings (for example ["r0"]). '
            'IDs are scoped to THIS candidate; never invent IDs or return full reference objects.')
        wire['messages'][0]['content'] += '\nKeep each explanation concise (aim for 12 words), with precise conditions and scope.'
        payload = json.loads(wire['messages'][1]['content'])
        tables = {}
        for candidate in payload['candidates']:
            table = tables[candidate['candidate_id']] = {}
            for index, ref in enumerate(candidate['references']):
                identity = 'r' + str(index)
                table[identity] = {k:ref[k] for k in REF_FIELDS}
                ref['reference_id'] = identity
        wire['messages'][1]['content'] = compact(payload)
        if self.counter.count(compact(wire)) > 24000:
            raise ValueError('compact pilot prompt limit exceeded')
        self.request, self.calls = wire, 1
        response = self.model.complete(wire)
        self.raw_response = copy.deepcopy(response)
        answer = json.loads(response['choices'][0]['message']['content'])
        if not isinstance(answer, dict) or set(answer) != {'assessments'} or not isinstance(answer['assessments'], list):
            raise ValueError('invalid compact response')
        for row in answer['assessments']:
            table = tables[row['candidate_id']]
            for claim in row['claims']:
                for name in DIMENSIONS:
                    refs = claim[name]['references']
                    if (not isinstance(refs, list) or any(not isinstance(r,str) or r not in table for r in refs)):
                        raise ValueError('invalid local reference ID')
                    claim[name]['references'] = [copy.deepcopy(table[r]) for r in refs]
        expanded = copy.deepcopy(response)
        expanded['choices'][0]['message']['content'] = compact(answer)
        return expanded


def review_pilot(repo, findings, roots, evidence, inventory, model, counter):
    transport = CompactModel(model, counter)
    result = review_strict_batch(repo, findings, roots, evidence, inventory, transport, counter)
    trace = result['trace']
    trace['canonical_request'] = trace['request']
    trace['expanded_response'] = trace['raw_response']
    trace.update(request=transport.request, raw_response=transport.raw_response,
                 calls=transport.calls, wire_version='v2-local-reference-ids')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('repo','findings','evidence','claims','output'):
        parser.add_argument('--'+name,required=True)
    parser.add_argument('--root',action='append',required=True)
    transport = parser.add_mutually_exclusive_group(required=True)
    transport.add_argument('--mock-responses')
    transport.add_argument('--isolated-gateway',action='store_true')
    args = parser.parse_args()
    if args.isolated_gateway and (os.environ.get('PRLAB_EVIDENCE_V2_APPROVED') != '1'
                                 or not os.environ.get('OPENAI_API_KEY')):
        parser.error('v2 real pilot requires separate approval and environment credentials')
    findings = json.loads(Path(args.findings).read_text())
    evidence = [json.loads(s) for s in Path(args.evidence).read_text().splitlines()]
    inventory = json.loads(Path(args.claims).read_text())
    model = GatewayModel(isolated_gateway_call) if args.isolated_gateway else MockModel(json.loads(Path(args.mock_responses).read_text()))
    result = review_pilot(args.repo,findings,args.root,evidence,inventory,model,
        TokenCounter(Path(__file__).resolve().parents[1]/'configs/tokenizer-v41/tokenizer.json'))
    os.umask(0o077)
    output = Path(args.output); output.mkdir(parents=True,exist_ok=False)
    (output/'findings').mkdir()
    (output/'findings/candidate.json').write_text(json.dumps(result['findings'],ensure_ascii=False,indent=2)+'\n')
    (output/'evidence.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in result['evidence']))
    (output/'trace.json').write_text(json.dumps(result['trace'],ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:result['trace'][k] for k in ('status','calls','usage_source','reason')}))
    if result['trace']['status'] != 'ok':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
