"""The state of a run from its events alone. The model is never asked."""
import json,sys,glob,os
CHECK={'feature:plan-reviewer':'plan-review','feature:reviewer':'review','feature:doc-writer':'docs','feature:security-reviewer':'security','feature:linter':'lint','feature:e2e-tester':'e2e'}
def derive(rows):
    """[(second, step, why)], [what does not fit]"""
    out=[];odd=[];t0=rows[0]['t'];tree=None;step=None;reviewed=False;running=set();agents={};authors=set()
    def go(r,s,why):
        nonlocal step
        if s!=step: out.append((round(r['t']-t0),s,why)); step=s
    for r in rows:
        main=not r['agent'];e=r['e']
        if e=='UserPromptSubmit': go(r,'plan' if not reviewed else 'answer' if step=='wait' else step,'user')
        elif e=='SubagentStart':
            agents[r['agent']]=r['type']
            if r['type'] in CHECK: go(r,CHECK[r['type']],'started')
            if r['type'] in('fork','feature:author'): authors.add(r['agent']); running.add(r['agent']); go(r,'code' if reviewed else 'plan','author started')
        elif e=='SubagentStop' and r['type'] in CHECK:
            if r['type']=='feature:plan-reviewer': reviewed=True
            go(r,'between','finished')
        elif e=='SubagentStop' and r['agent'] in authors: running.discard(r['agent']); go(r,'between','author finished '+r['last'].split('STATUS:')[-1].strip())
        elif e=='PostToolUse' and r.get('tree'):
            if tree and r['tree']!=tree:
                who='main' if main else agents.get(r['agent'],'?')
                if main or r['agent'] in authors:
                    if not reviewed: odd.append(f"{round(r['t']-t0)}s {who} changed the product before the plan was reviewed")
                    elif step in CHECK.values(): odd.append(f"{round(r['t']-t0)}s {who} changed the product during {step}")
                    else: go(r,'code','content changed')
                elif agents.get(r['agent']) != 'feature:doc-writer': odd.append(f"{round(r['t']-t0)}s {who} changed the product")
            tree=r['tree']
        elif e=='Stop': 
            if not running and step in('between','plan','code'): go(r,'wait','turn ended')
    return out,odd
if __name__=='__main__':
    for f in sorted(glob.glob('runs/*.log')) if len(sys.argv)<2 else sys.argv[1:]:
        rows=[json.loads(l) for l in open(f)];out,odd=derive(rows)
        print(os.path.basename(f)[:-4],' '.join(f"{t}:{s}" for t,s,_ in out)); [print('   ODD',o) for o in odd]
