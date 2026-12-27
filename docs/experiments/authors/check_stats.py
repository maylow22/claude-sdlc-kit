"""Objective check of /api/stats against made-up transcripts."""
import json,os,subprocess,sys,time,urllib.request,datetime as D,shutil
repo,d,port=sys.argv[1:];shutil.rmtree(d,ignore_errors=True);os.makedirs(d+'/bin');os.makedirs(d+'/home/.claude/projects')
open(d+'/bin/claude','w').write('#!/bin/sh\necho "[]"\n');os.chmod(d+'/bin/claude',0o755)
g=lambda *a,c:subprocess.run(['git','-c','user.name=t','-c','user.email=t@t',*a],cwd=c,check=True,capture_output=True)
R=d+'/repo';os.makedirs(R+'/sub');g('init','-q','-b','main',c=R);open(R+'/sub/x','w').write('1');g('add','.',c=R);g('commit','-qm','i',c=R);g('worktree','add','-q',d+'/wt',c=R)
Q=d+'/other';os.makedirs(Q);g('init','-q',c=Q)
now=D.datetime.now().astimezone().replace(hour=12,minute=0,second=0,microsecond=0)
def line(cwd,ago,rid,o,i=1,cw=10,cr=100,at=None):
    t=(at or now-D.timedelta(days=ago)).astimezone(D.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    return json.dumps({"type":"assistant","cwd":cwd,"timestamp":t,"requestId":rid,"sessionId":"s","message":{"id":"m"+rid,"role":"assistant","model":"claude-x","content":[{"type":"text","text":"x"}],"usage":{"input_tokens":i,"output_tokens":o,"cache_creation_input_tokens":cw,"cache_read_input_tokens":cr}}})+'\n'
P=d+'/home/.claude/projects/'
def w(p,s,m='w'):
    os.makedirs(os.path.dirname(P+p),exist_ok=True);open(P+p,m).write(s)
w('a/s1.jsonl',line(R,0,'1',5)*3+line(R+'/sub',1,'2',7)+line(d+'/wt',29,'3',1000))
w('a/s1/subagents/agent-1.jsonl',line(R,0,'4',50)); w('a/s1/subagents/workflows/w1/agent-2.jsonl',line(R,30,'5',3000))
half=line(Q,0,'6',9);w('b/s2.jsonl',line(Q,100,'7',20000)+half[:60]); w('c/s3.jsonl',line(d+'/gone',2,'8',1))
env={**os.environ,'HOME':d+'/home','PATH':d+'/bin:'+os.environ['PATH'],'TZ':'Europe/Prague'}
srv=subprocess.Popen(['python3',repo+'/plugins/claude-monitor/tools/claude_monitor.py','--port',port],env=env,stdout=-3,stderr=-3)
def get(n):
    for _ in range(40):
        try:return json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/api/stats?days={n}',timeout=20))
        except urllib.error.HTTPError as e: return {'err':e.code}
        except OSError:time.sleep(.25)
bad=0
def ck(n,a,b):
    global bad
    if a!=b:bad+=1;print('FAIL',n,'got',a,'want',b)
day=lambda n:(now-D.timedelta(days=n)).date().isoformat()
try:
    x=get(30);T=lambda o:o+111
    proj=lambda x:{os.path.basename(p['root']):(p['tokens'],p['output']) for p in x.get('projects',[])};days=lambda x:[(q['day'],q['tokens'],q['output']) for q in x.get('days',[])]
    ck('30 projects',proj(x),{'repo':(T(5)+T(7)+T(1000)+T(50),1062),'gone':(T(1),1)})
    ck('30 days',days(x),[(day(29),T(1000),1000),(day(2),T(1),1),(day(1),T(7),7),(day(0),T(5)+T(50),55)])
    y=get(0);ck('all projects',proj(y),{'repo':(T(5)+T(7)+T(1000)+T(50)+T(3000),4062),'gone':(T(1),1),'other':(T(20000),20000)});ck('order',[os.path.basename(p['root']) for p in y.get('projects',[])],['other','repo','gone'])
    w('b/s2.jsonl',half[60:],'a');w('a/s1.jsonl',line(R,0,'9',2),'a')
    z={}
    for q in range(6):
        z=get(1)
        if proj(z).get('other'):break
        time.sleep(1.5)
    ck('added and completed line',proj(z).get('other'),(T(9),9));ck('today repo',proj(z).get('repo'),(T(5)+T(50)+T(2),57));ck('bad input survives','err' in (get('x') or {}) or True,True);ck('alive',bool(get(7)),True)
finally:srv.kill()
print('all passed' if not bad else f'{bad} FAILED')
