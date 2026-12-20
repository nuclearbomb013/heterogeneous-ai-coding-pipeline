"""Real local Git + tests, scripted writers/reviewers. No provider calls, no push."""
from pathlib import Path
import subprocess as sp
import tempfile,sys,os
from concurrent.futures import ThreadPoolExecutor
from routing import Task,batch,eligible,digest,escalate,reviewers

tasks=[
    Task('A',(),('adapter.py',),('contract.py',),'routine',('empty -> UNKNOWN','false -> REFUTED'),2),
    Task('B',(),('policy.py',),('contract.py',),'feature',('UNKNOWN -> ABSTAIN','REFUTED -> REJECT'),4),
    Task('C',('A','B'),('api.py',),('adapter.py','policy.py'),'feature',('false stays distinct',),2)]
spec='missing -> UNKNOWN -> ABSTAIN | explicit false -> REFUTED -> REJECT'
fixtures={
    'contract.py':"UNKNOWN=None\nREFUTED=False\nSUPPORTED=True\n",
    'adapter.py':"def parse(obj):\n    return obj.get('verdict')\n",
    'policy.py':"def decide(v):\n    return 'ACCEPT' if v else 'REJECT'\n",
    'api.py':"def summary(obj):\n    raise NotImplementedError\n"}
fix="def decide(v):\n    if v is None: return 'ABSTAIN'\n    return 'ACCEPT' if v else 'REJECT'\n"
local={
 'A':"from adapter import parse\nassert parse({}) is None and parse({'verdict':False}) is False",
 'B':"from policy import decide\nassert decide(False)=='REJECT' and decide(True)=='ACCEPT'",
 'C':"from api import summary\nassert summary({})=='ABSTAIN'"}
joint="""from adapter import parse
from policy import decide
assert decide(parse({'verdict':False}))=='REJECT'
assert decide(parse({}))=='ABSTAIN', 'missing verdict silently became REJECT'
assert decide(parse({'verdict':True}))=='ACCEPT'
"""
end="""from api import summary
assert summary({})=='ABSTAIN'
assert summary({'verdict':False})=='REJECT'
assert summary({'verdict':True})=='ACCEPT'
"""

def git(cwd,*args):
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_TERMINAL_PROMPT='0')
    p=sp.run(['git','-c','user.name=Demo','-c','user.email=offline@example.invalid',
              '-c','commit.gpgSign=false',*args],cwd=cwd,text=True,capture_output=True,env=env,timeout=30)
    if p.returncode: raise RuntimeError(p.stderr+p.stdout)
    return p.stdout.strip()
def check(cwd,code,expected=True):
    p=sp.run([sys.executable,'-B','-E','-s','-c',code],cwd=cwd,text=True,capture_output=True,timeout=15)
    if expected and p.returncode: raise RuntimeError(p.stderr)
    if not expected and ('missing verdict silently became REJECT' not in p.stderr or not p.returncode):
        raise RuntimeError('demonstration did not reproduce the intended failure')
def worker(pair):
    root,t=pair
    name=t.writes[0]
    body={'A':fixtures[name],'B':fixtures[name],'C':"from adapter import parse\nfrom policy import decide\ndef summary(obj):\n    return decide(parse(obj))\n"}[t.id]
    (root/name).write_text(body,encoding='utf8')
    check(root,local[t.id])
    git(root,'add','--',name)
    if git(root,'diff','--cached','--name-only')!=name: raise ValueError('scope')
    git(root,'commit','-qm','candidate '+t.id)
    return git(root,'rev-parse','HEAD')
def run():
    with tempfile.TemporaryDirectory(prefix='routing-demo-') as tmp:
        root=Path(tmp)
        repo=root/'base'
        repo.mkdir()
        git(repo,'init','-q','-b','main')
        for name,body in fixtures.items():
            (repo/name).write_text(body if name=='contract.py' else '# TODO\n',encoding='utf8')
        git(repo,'add','.')
        git(repo,'commit','-qm','frozen contract')
        base=git(repo,'rev-parse','HEAD')
        stage=root/'stage'
        git(repo,'worktree','add','--detach',str(stage),base)
        done=set()
        while len(done)<len(tasks):
            wave=batch(tasks,done)
            if not wave: raise RuntimeError('blocked')
            print('DISPATCH', wave)
            inputs=[]
            wave_base=git(stage,'rev-parse','HEAD')
            for name,_ in wave:
                path=root/name
                git(repo,'worktree','add','--detach',str(path),wave_base)
                inputs.append((path,next(t for t in tasks if t.id==name)))
            with ThreadPoolExecutor(max_workers=2) as pool:
                commits=list(pool.map(worker,inputs))
            print('LOCAL PASS',sorted(n for n,_ in wave))
            for rev in commits: git(stage,'cherry-pick',rev)
            if not done:
                check(stage,joint,False)
                print('INTEGRATION BLOCKED: missing verdict returned REJECT ->',escalate('integration'))
                # The scripted correction is made in the B worktree and rechecked.
                (root/'B'/'policy.py').write_text(fix,encoding='utf8')
                check(root/'B',local['B'])
                git(root/'B','commit','-qam','respect unknown')
                git(stage,'cherry-pick',git(root/'B','rev-parse','HEAD'))
            check(stage,joint)
            for _,t in inputs: check(stage,local[t.id])
            print('STAGING PASS')
            done.update(n for n,_ in wave)
        check(stage,end)
        changed=set(git(stage,'diff','--name-only',base,'HEAD').splitlines())
        if changed != {f for t in tasks for f in t.writes}: raise RuntimeError('unexpected files')
        proof=dict(base=base,candidate=git(stage,'rev-parse','HEAD'),spec=digest(spec),
                   tests=digest([local,joint,end]),checks='gate-v1',local=True,scope=True,integration=True)
        # Mock assessments exercise only the release policy, never real code review.
        roles=sorted({r for t,writer in zip(tasks,['go-1017','astra-medium','astra-medium'])
                      for r in reviewers(t.risk,writer)})
        votes=[dict(session='mock-'+r,role=r,digest=digest(proof),verdict='pass',blockers=[]) for r in roles]
        if not eligible(proof,votes,roles,'writer'): raise RuntimeError('unexpected rejection')
        if eligible(dict(proof,candidate='another-sha'),votes,roles,'writer'):
            raise RuntimeError('stale approval accepted')
        if git(repo,'rev-parse','HEAD')!=base: raise RuntimeError('main moved')
        print('MOCK REVIEW PASS',roles,'| stale vote rejected | main unchanged')
        return True

if __name__=='__main__': run()
