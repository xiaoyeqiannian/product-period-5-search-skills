import json, sys
p=json.load(open(sys.argv[1]))
a=p.get('quality_assessment',{}); audit=a.get('audit_trail',{}); failures=audit.get('failures',[])
assert isinstance(failures,list)
ids=[f.get('failure_id') for f in failures]
assert len(ids)==len(set(ids))
source_ids={s.get('source_id') for s in audit.get('source_files',[]) if isinstance(s,dict)}
gaps=set(a.get('summary',{}).get('unresolved_gaps',[]))
for f in failures:
    assert f.get('failure_id') and f.get('kind') and f.get('stage')
    if f.get('source_id') is not None and source_ids: assert f['source_id'] in source_ids
    assert f['failure_id'] in gaps or not f.get('effect_on_result')
print('failure-contract: OK', len(failures))
