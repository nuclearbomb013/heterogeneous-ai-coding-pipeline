"""Offline audit probes. Python 3.11+, Git 2.31+. No network or actual agents.
A PASS means a counterexample and/or a control was observed, not that V4 passed.
"""
from pathlib import Path, PurePosixPath
import contextlib, hashlib, itertools, json, math, os, platform, shutil
import sqlite3, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from fixtures import routing as old
from fixtures.parse_only import parse_events

results={}
def need(cond, label):
    if not cond:
        raise RuntimeError(label)

def result(key, kind, observed, check):
    need(key not in results and check,key+" unexpected observation: "+str(observed))
    results[key]=dict(kind=kind,observed=observed)

def write(p,s):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(s,encoding="utf-8",newline="\n")

def git(cwd,*args,ok=True):
    env={k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_TERMINAL_PROMPT='0',LC_ALL='C')
    p=subprocess.run(['git','-c','user.name=Fixture','-c','user.email=test@example.invalid',
       '-c','commit.gpgSign=false','-c','core.autocrlf=false',*args],
       cwd=cwd,env=env,capture_output=True,timeout=20)
    if ok and p.returncode:
        raise RuntimeError(p.stderr.decode(errors='replace'))
    return p.stdout.decode('utf-8').rstrip('\r\n') if ok else p

def changed(cwd,*args):
    return sorted(x for x in git(cwd,'diff','--name-only','-z',*args).split('\0') if x)

def git_cases(tmp):
    r=tmp/'repo'
    r.mkdir()
    git(r,'init','-q','-b','main')
    write(r/'rules.txt','daily=3\n')
    write(r/'.gitignore','*.local\n')
    git(r,'add','.')
    git(r,'commit','-qm','initial')
    base=git(r,'rev-parse','HEAD')
    def wt(name,rev=base):
        d=tmp/name
        git(r,'worktree','add','-q','--detach',str(d),rev)
        return d
    a,b=wt('A'),wt('B')
    idx=[Path(git(d,'rev-parse','--path-format=absolute','--git-path','index')) for d in (r,a,b)]
    for d in (a,b):
        write(d/'part.txt',d.name)
    lock=Path(str(idx[1])+'.lock')
    lock.touch(exist_ok=False)
    try:
        pa,pb=[git(d,'add','part.txt',ok=False) for d in (a,b)]
    finally:
        lock.unlink()
    result('T01','git',dict(distinct_indexes=len(set(idx)),A_locked=pa.returncode,B_locked=pb.returncode),
           len(set(idx))==3 and pa.returncode!=0 and b'index.lock' in pa.stderr and pb.returncode==0)
    def commit(d):
        git(d,'add','part.txt')
        git(d,'commit','-qm','isolated')
        return git(d,'rev-parse','HEAD')
    with ThreadPoolExecutor(max_workers=2) as ex:
        ca,cb=list(ex.map(commit,(a,b)))
    visible=(git(a,'status','--porcelain'),changed(a,'--cached'),changed(a,base,ca))
    result('T02','git',dict(distinct_commits=ca!=cb,status=visible[0],staged=visible[1],since_base=visible[2]),
           ca!=cb and visible==('',[],['part.txt']))
    d=wt('move')
    git(d,'mv','rules.txt','display.txt')
    git(d,'commit','-qm','move')
    one=changed(d,'-M',base,'HEAD')
    both=changed(d,'--no-renames',base,'HEAD')
    result('T03','git',dict(rename_detected=one,expanded=both),
           one==['display.txt'] and both==['display.txt','rules.txt'])
    ref='refs/heads/integration-sim'
    git(r,'update-ref',ref,base)
    checked=git(r,'rev-parse',ref)
    git(r,'update-ref',ref,cb,checked)
    rejected=git(r,'update-ref',ref,ca,checked,ok=False)
    stays=git(r,'rev-parse',ref)==cb
    result('T04','git',dict(stale_update_exit=rejected.returncode,intervening_commit_preserved=stays),
           rejected.returncode!=0 and stays and git(r,'rev-parse','main')==base)
    x,y=wt('X'),wt('Y')
    paths=['profile','profile/settings.py']
    cards=[old.Task(i,(),(p,),(),'routine',('ok',)) for i,p in zip('XY',paths)]
    picked=old.batch(cards,[])
    for dr,p in zip([x,y],paths):
        write(dr/p,'v=1\n')
        git(dr,'add','.')
        git(dr,'commit','-qm','part')
    merge=git(x,'merge','--no-edit',git(y,'rev-parse','HEAD'),ok=False)
    unmerged=bool(git(x,'ls-files','-u'))
    prefix=PurePosixPath(paths[0]) in PurePosixPath(paths[1]).parents
    result('T05','old+git',dict(old_batch=picked,git_merge_exit=merge.returncode,unmerged=unmerged,prefix_conflict=prefix),
           len(picked)==2 and merge.returncode!=0 and unmerged and prefix)
    write(b/'work.local','partial result')
    normal=git(b,'status','--porcelain')
    extra=git(b,'status','--porcelain','--ignored','-uall')
    result('T06','git',dict(plain_status=normal,including_ignored=extra),
           not normal and '!! work.local' in extra)
    # The two immutable checkouts run identical trusted test code.
    d=wt('baseline')
    write(d/'check.py','import math\n')
    git(d,'add','.')
    git(d,'commit','-qm','baseline')
    c=wt('candidate',git(d,'rev-parse','HEAD'))
    write(c/'check.py','import fixture_dep_never_installed_917\n')
    git(c,'commit','-qam','changed import')
    def pycheck(dr):
        return subprocess.run([sys.executable,'-I','-B','check.py'],cwd=dr,capture_output=True,timeout=10)
    start,end=pycheck(d),pycheck(c)
    result('T07','git+python',dict(base=start.returncode,candidate=end.returncode,error='ModuleNotFoundError'),
           start.returncode==0 and end.returncode!=0 and b'ModuleNotFoundError' in end.stderr)

def db_cases(tmp):
    with contextlib.ExitStack() as stack:
        def db(name='state.db'):
            c=stack.enter_context(contextlib.closing(sqlite3.connect(tmp/name,timeout=1,isolation_level=None)))
            c.execute('PRAGMA wal_autocheckpoint=0')
            return c
        w=db()
        need(w.execute('PRAGMA journal_mode=WAL').fetchone()==('wal',),'WAL missing')
        w.execute('CREATE TABLE card (id INTEGER PRIMARY KEY, epoch INTEGER, state TEXT)')
        w.execute("INSERT INTO card VALUES(1,1,'RUNNING')")
        w.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        r=db()
        r.execute('BEGIN')
        r.execute('SELECT * FROM card').fetchall()
        w.execute('UPDATE card SET epoch=2')
        err=None
        try:
            r.execute("UPDATE card SET state='OLD'")
        except sqlite3.OperationalError as exc:
            err=exc.sqlite_errorname
        finally:
            r.rollback()
        r.execute('BEGIN IMMEDIATE')
        n=r.execute("UPDATE card SET state='PATCH_READY' WHERE id=1 AND epoch=1 AND state='RUNNING'").rowcount
        r.commit()
        result('T08','sqlite',dict(deferred_upgrade=err,stale_epoch_rows=n),err=='SQLITE_BUSY_SNAPSHOT' and n==0)
        with r:
            r.execute('SELECT 1').fetchone()
        alive=r.execute('SELECT 1').fetchone()==(1,)
        r.execute('BEGIN')
        r.execute('SELECT * FROM card').fetchall()
        for _ in range(25):
            w.execute('UPDATE card SET epoch=epoch+1')
        pinned=w.execute('PRAGMA wal_checkpoint(PASSIVE)').fetchone()
        r.rollback()
        free=w.execute('PRAGMA wal_checkpoint(PASSIVE)').fetchone()
        result('T09','sqlite',dict(usable_after_with=alive,passive_with_reader=pinned,passive_after_release=free),
               alive and pinned[1]>pinned[2] and free[1]==free[2])
        w.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        w.execute("UPDATE card SET state='ACCEPTED'")
        # Quiescent private fixture only. Intentionally omit WAL in negative control.
        shutil.copyfile(tmp/'state.db',tmp/'stale.db')
        only=db('stale.db')
        good=db('backup.db')
        w.backup(good)
        states=[s.execute('SELECT state FROM card').fetchone()[0] for s in (only,good,w)]
        ok=only.execute('PRAGMA integrity_check').fetchone()[0]
        result('T10','sqlite',dict(main_file_only=states[0],integrity=ok,online_backup=states[1],actual=states[2]),
               states==['RUNNING','ACCEPTED','ACCEPTED'] and ok=='ok')
        w.execute('CREATE TABLE lease (id TEXT PRIMARY KEY, owner TEXT, epoch INT)')
        w.execute("INSERT INTO lease VALUES('module','B',2)")
        w.execute('SAVEPOINT naive')
        n=w.execute("DELETE FROM lease WHERE id='module'").rowcount
        w.execute('ROLLBACK TO naive')
        w.execute('RELEASE naive')
        rejected=w.execute("DELETE FROM lease WHERE id='module' AND owner='A' AND epoch=1").rowcount
        current=w.execute('SELECT owner FROM lease').fetchone()[0]
        result('T11','sqlite_model',dict(stale_delete_by_id=n,stale_delete_scoped=rejected,owner_after_guard=current),
               (n,rejected,current)==(1,0,'B'))
        w.executescript("""
        CREATE TABLE batch(id INT PRIMARY KEY, state TEXT);
        INSERT INTO batch VALUES (1,'WAIT');
        CREATE TABLE done(id TEXT PRIMARY KEY);
        CREATE TABLE queue(id INT PRIMARY KEY);
        """)
        for t in ['A','A','B','B']:
            w.execute('BEGIN IMMEDIATE')
            w.execute('INSERT OR IGNORE INTO done VALUES(?)',(t,))
            if w.execute("""UPDATE batch SET state='ASSEMBLING' WHERE id=1 AND state='WAIT'
                       AND (SELECT count(*) FROM done WHERE id IN ('A','B'))=2""").rowcount:
                w.execute('INSERT INTO queue VALUES(1)')
            w.commit()
            if t=='A': need(r.execute('SELECT count(*) FROM queue').fetchone()==(0,),'early join')
        q=r.execute('SELECT count(*) FROM queue').fetchone()[0]
        result('T12','sqlite_model',dict(events='AABB',assemblies_queued=q),q==1)

def json_cases():
    raw=['{"role":"a","role":"b"}','{"a":{"v":1,"v":2}}','{"q":NaN}','{"q":Infinity}','{"q":1e999}']
    def pairs(seq):
        if len(seq)!=len(dict(seq)): raise ValueError('duplicate')
        return dict(seq)
    def number(s):
        v=float(s)
        if not math.isfinite(v): raise ValueError('nonfinite')
        return v
    def parse(s): return json.loads(s,object_pairs_hook=pairs,parse_constant=number,parse_float=number)
    refused=0
    for entry in raw:
        json.loads(entry)
        try: parse(entry)
        except ValueError: refused+=1
    result('T13','python',dict(default_accepted=len(raw),strict_rejected=refused),
           refused==5 and parse('{"n":1}')=={'n':1})
    start='{"type":"step_start","sessionID":"one"}'
    got=parse_events('go-1017',start)
    result('T14','old',dict(returned_events=len(got),terminal_proven=False),len(got)==1)
    e=dict(base='b',candidate='c',spec='s',tests='t',checks='h',local=True,scope=True,integration=True)
    required=old.reviewers('critical','astra-high')
    votes=[dict(role=x,session=s,digest=old.digest(e),verdict='pass',blockers=[])
           for x,s in zip(required,['neon-r','writer-2','human-r'])]
    before=old.eligible(e,votes,required,'writer-1')
    writers={'writer-1','writer-2'}
    after=before and writers.isdisjoint(v['session'] for v in votes)
    result('T15','old+model',dict(single_author_guard=before,all_writer_guard=after),before and not after)
    # This caller has provided only one of three required windows to the old helper.
    windows=('rolling','weekly','monthly')
    subset={'rolling':(70,0,5,5)}
    accepted=old.can_reserve(list(subset.values()))
    after=set(subset)==set(windows) and accepted
    def policy(d):
        if any(v.get('status')=='rate-limited' for v in d.values()): return 'BLOCK'
        if set(d)!=set(windows) or not all(v.get('status')=='ok' and type(v.get('percent')) is int
                       and 0<=v['percent']<=100 for v in d.values()): return 'HOLD'
        if any(v['percent']==100 for v in d.values()): return 'HOLD'
        return 'CHECK_BUDGET'
    usage={k:dict(status='ok',percent=p) for k,p in zip(windows,[30,100,50])}
    usage['weekly']['status']='rate-limited'
    response=policy(usage)
    result('T16','old+model',dict(single_meter_helper=accepted,complete_input_guard=after,
               three_meter_decision=response,rolling_remaining=100-usage['rolling']['percent']),
               accepted and not after and response=='BLOCK' and policy({})=='HOLD')

def model_cases():
    # X replaces A1 by A2; A1 always arrives late. B and its retry R keep their order.
    orders=[''.join(p) for p in itertools.permutations('X12BR') if p.index('X')<min(p.index('1'),p.index('2'))
            and p.index('B')<p.index('R')]
    def simulate(p,guarded):
        expected={'A':'1','B':'B'}
        received={}
        joined=[]
        for action in p:
            if action=='X':
                expected['A']='2'
                continue
            who='A' if action in '12' else 'B'
            token='B' if who=='B' else action
            if guarded and expected[who]!=token: continue
            received[who]=token
            if not joined and received.keys()==expected.keys():
                joined.append(dict(received))
        return joined
    def violations(safe):
        return [p for p in orders if simulate(p,safe)!=[{'A':'2','B':'B'}]]
    failures=violations(False)
    safe=violations(True)
    result('T17','bounded_model',dict(valid_orders=len(orders),bad_if_id_only=len(failures),
           bad_with_generation=len(safe),example=failures[0]),len(orders)==20 and failures and not safe)
    # Six topological schedules of two independent check/commit pairs. Initial WIP=1, cap=2.
    paths=[''.join(p) for p in itertools.permutations('AaBb') if p.index('A')<p.index('a') and p.index('B')<p.index('b')]
    def step(p,atomic):
        wip=1
        go={}
        for ev in p:
            if ev.isupper(): go[ev]=wip<2
            elif go[ev.upper()] and (not atomic or wip<2): wip+=1
        return wip
    f=sum(step(p,False)>2 for p in paths)
    g=sum(step(p,True)>2 for p in paths)
    result('T18','bounded_model',dict(valid_orders=len(paths),bad_split=f,bad_atomic=g),len(paths)==6 and f==4 and g==0)
    # Simple wait-for graph, DFS through TopologicalSorter.
    from graphlib import TopologicalSorter,CycleError
    def cycle(edges):
        try: tuple(TopologicalSorter(edges).static_order())
        except CycleError: return True
        return False
    bad=cycle({'parent':['child'],'child':['parent']})
    ok=cycle({'parent':['child'],'child':[]})
    result('T19','model',dict(hold_parent_lock_deadlock=bad,transferred_deadlock=ok),bad and not ok)
    # Regressions, new acceptance, invalid reference case, unrelated failures.
    def classify(kind,b,c):
        if 'infra' in (b,c) or 'skipped' in (b,c): return 'UNRESOLVED'
        if c=='pass': return 'NO_REPRO'
        if (b=='pass' and kind=='preserve') or (b=='assertion' and kind=='new'):
            return 'CONFIRMED'  # expected assertion already mapped to trusted requirement in this fixture
        return 'UNRESOLVED'
    labels=[classify(*p) for p in [('preserve','pass','assertion'),('preserve','assertion','assertion'),
                    ('new','assertion','assertion'),('new','infra','assertion'),('new','assertion','pass')]]
    result('T20','model',dict(counterexamples=labels),labels==['CONFIRMED','UNRESOLVED','CONFIRMED','UNRESOLVED','NO_REPRO'])
    # A->B->C and independent D. Only A is recomputed so local epoch checks for B and C pass incorrectly.
    deps={'A':(), 'B':('A',), 'C':('B',), 'D':()}
    versions={'A':2,'B':1,'C':1,'D':1}
    direct={t for t in deps if versions[t]!=1}
    stale=set(direct)
    while True:
        expanded=stale|{t for t,req in deps.items() if not stale.isdisjoint(req)}
        if stale==expanded: break
        stale=expanded
    result('T21','model',dict(by_own_version=sorted(direct),invalidate=sorted(stale),keep=sorted(set(deps)-stale)),
           stale==set('ABC'))
    # An event stream can be syntactically valid but end in the wrong session.
    stream=[dict(session='A',kind='begin'),dict(session='B',kind='success')]
    naive=any(ev['kind']=='success' for ev in stream)
    strict=any(ev['kind']=='success' and ev['session']=='A' for ev in stream)
    result('T22','model',dict(any_success=naive,current_session_success=strict),naive and not strict)

    # Two candidates both need a repair. Counting them as in-flight but blocking *all*
    # writing leaves no path forward. Releasing both tokens loses the bound.
    batches={'A':'NEED_FIX','B':'NEED_FIX'}
    def may_start(root,already_admitted):
        if root in already_admitted:
            return already_admitted[root]=='NEED_FIX'
        return len(already_admitted)<2
    broad_stop=[k for k in "ABC" if len(batches)<2]
    fixed=[k for k in "ABC" if may_start(k,batches)]
    result('T23','model',dict(global_stop=broad_stop,allowed_with_admission_tokens=fixed),broad_stop==[] and fixed==['A','B'])

def cross_checks(tmp):
    # This is a small, independent SQL reference model. Only the fixture is opened.
    runs=0
    def open_db(p):
        c=sqlite3.connect(p,timeout=10,isolation_level=None)
        c.execute('PRAGMA synchronous=FULL')
        return c
    def apply(c,evt):
        c.execute('BEGIN IMMEDIATE')
        if evt=='X':
            c.execute("UPDATE member SET generation=2, ready=0 WHERE id='A' AND generation=1")
        else:
            card='A' if evt in '12' else 'B'
            generation=int(evt) if card=='A' else 1
            c.execute("UPDATE member SET ready=1 WHERE id=? AND generation=? AND ready=0",(card,generation))
        if c.execute("""UPDATE root SET state='ASSEMBLING' WHERE state='WAIT'
                        AND (SELECT count(*) FROM member WHERE ready=1 AND id IN ('A','B'))=2""").rowcount:
            manifest=tuple(c.execute("SELECT id,generation FROM member ORDER BY id"))
            c.execute("INSERT INTO queue VALUES(1,?)",(json.dumps(manifest),))
            c.execute("INSERT INTO reserved VALUES(1)")
    for k,p in enumerate(itertools.permutations('X12BR')):
        if not (p.index('X')<min(p.index('1'),p.index('2')) and p.index('B')<p.index('R')): continue
        # Re-open either before or after the commit at each of the five event boundaries.
        for cut,after_commit in itertools.product(range(5),(False,True)):
            path=tmp/f'batch-{k}-{cut}-{int(after_commit)}.db'
            c=open_db(path)
            try:
                c.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE root(state TEXT);
                INSERT INTO root VALUES('WAIT');
                CREATE TABLE member(id TEXT PRIMARY KEY, generation INT,ready INT);
                INSERT INTO member VALUES('A',1,0),('B',1,0);
                CREATE TABLE queue(id INT PRIMARY KEY, body TEXT);
                CREATE TABLE reserved(id INT PRIMARY KEY);
                """)
                for j,event in enumerate(p):
                    apply(c,event)
                    if j==cut:
                        if after_commit: c.commit()
                        c.close()  # uncommitted writes roll back; not power loss
                        c=open_db(path)
                        apply(c,event)  # same command is retried
                    c.commit()
                    if j < max(p.index('2'),p.index('B')):
                        need(c.execute('SELECT count(*) FROM queue').fetchone()==(0,),'early assembly')
                bodies=c.execute('SELECT body FROM queue').fetchall()
                need(len(bodies)==1 and json.loads(bodies[0][0])==[['A',2],['B',1]],'old manifest')
                need(c.execute('SELECT count(*) FROM reserved').fetchone()==(1,),'reservation count')
                runs+=1
            finally:
                c.close()
    result('T24','sqlite_model',dict(orders=20,cut_points=5,commit_sides=2,passed=runs),runs==200)
    path=tmp/'meter.db'
    with contextlib.closing(open_db(path)) as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE quota(window TEXT PRIMARY KEY, remaining INT CHECK(remaining>=0));
        INSERT INTO quota VALUES('rolling',1),('weekly',1),('monthly',1);
        CREATE TABLE receipts(root INT PRIMARY KEY);
        """)
    def take(root):
        with contextlib.closing(open_db(path)) as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute('SELECT 1 FROM receipts WHERE root=?',(root,)).fetchone():
                c.commit()
                return 'REPLAY'
            for k in ('rolling','weekly','monthly'):
                if not c.execute('UPDATE quota SET remaining=remaining-1 WHERE window=? AND remaining>0',(k,)).rowcount:
                    c.rollback()
                    return 'HOLD'
            c.execute('INSERT INTO receipts VALUES(?)',(root,))
            c.commit()
            return 'RESERVED'
    from threading import Barrier
    gate=Barrier(8,timeout=20)
    def compete(root):
        gate.wait()
        return take(root)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes=list(pool.map(compete,range(8)))
    def balance(c):
        return dict(c.execute('SELECT * FROM quota'))
    win=outcomes.index('RESERVED')
    replay=take(win)
    with contextlib.closing(open_db(path)) as c:
        vals=balance(c)
        result('T25','sqlite_model',dict(accepted=outcomes.count('RESERVED'),held=outcomes.count('HOLD'),
             repeated=replay,after=vals),outcomes.count('HOLD')==7 and set(vals.values())=={0} and replay=='REPLAY')
        c.execute("UPDATE quota SET remaining=1 WHERE window<>'monthly'")
        before=balance(c)
        denied=take(99)
        result('T26','sqlite_model',dict(before=before,after=balance(c),decision=denied),
               denied=='HOLD' and before==balance(c) and c.execute('SELECT count(*) FROM receipts').fetchone()==(1,))


def main():
    with tempfile.TemporaryDirectory(prefix="orch-audit-") as directory:
        tmp=Path(directory).resolve()
        git_cases(tmp)
        db_cases(tmp)
        version=git(tmp,'--version')
    json_cases()
    model_cases()
    with tempfile.TemporaryDirectory(prefix='orch-sql-') as directory:
        cross_checks(Path(directory).resolve())
    need(list(results)==['T%02d'%i for i in range(1,27)],'incomplete')
    print(json.dumps(dict(python=platform.python_version(),sqlite=sqlite3.sqlite_version,git=version,
           system=platform.system(),checks=len(results),results=results),ensure_ascii=True,indent=2,allow_nan=False))
if __name__=='__main__':
    main()
