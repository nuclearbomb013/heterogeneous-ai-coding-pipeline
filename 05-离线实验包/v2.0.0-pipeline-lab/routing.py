"""Offline, fail-closed routing policy. Exact relative file names, not git globs."""
from dataclasses import dataclass
from graphlib import TopologicalSorter
from pathlib import PurePosixPath
from math import isfinite
from hashlib import sha256
from collections import Counter
import json

RISK = {'routine': 0, 'feature': 1, 'critical': 2}
WRITER = ('go-1017', 'astra-medium', 'astra-high')
CAP = {'go': 2, 'astra': 1, 'neon': 1}
def provider(name):
    return name.split('-')[0]

@dataclass(frozen=True)
class Task:
    id: str
    deps: tuple[str,...]
    writes: tuple[str,...]
    reads: tuple[str,...]
    risk: str
    acceptance: tuple[str,...]
    minutes: int = 1
    def __post_init__(self):
        if not self.id or not self.writes or not self.acceptance or not all(self.acceptance):
            raise ValueError('task id, write set and acceptance required')
        if self.risk not in RISK or not 0 < self.minutes < 100000:
            raise ValueError('unknown risk or invalid duration')
        for s in (*self.writes, *self.reads):
            p = PurePosixPath(s)
            if (not p.parts or p.is_absolute() or str(p)!=s or '..' in p.parts
                or '.git' in s.lower().split('/') or any(c in s for c in ':*?[]\\\0')):
                raise ValueError('need normalized exact relative file names')

def filekeys(paths):
    return {s.casefold() for s in paths}

def conflict(a,b):
    return bool(filekeys(a.writes)&filekeys(b.writes+b.reads)
                or filekeys(b.writes)&filekeys(a.reads))

def graph(tasks):
    nodes = {t.id:t for t in tasks}
    if len(nodes)!=len(tasks) or any(d not in nodes for t in tasks for d in t.deps):
        raise ValueError('duplicate id or missing dependency')
    order = list(TopologicalSorter({t.id:t.deps for t in tasks}).static_order())
    rank = {}
    for i in reversed(order):
        rank[i] = nodes[i].minutes + max((rank[t.id] for t in tasks if i in t.deps),default=0)
    return nodes,rank

def batch(tasks, done, active=(), disabled=(), total=3):
    """done = accepted on integration base. Returned tasks still need quota reservation."""
    nodes,rank = graph(tasks)
    done=set(done)
    if not done.issubset(nodes) or any(set(nodes[k].deps)-done for k in done):
        raise ValueError('invalid completion set')
    picked=[]
    busy=[nodes[i] for i in active]
    count=Counter(provider(WRITER[RISK[t.risk]]) for t in busy)
    for t in sorted(tasks,key=lambda x:(-rank[x.id],-RISK[x.risk],x.id)):
        if t in busy or t.id in done or set(t.deps)-done:
            continue
        name=WRITER[RISK[t.risk]]
        key=provider(name)
        if len(busy)>=total or key in disabled or count[key]>=CAP[key]:
            continue
        if any(conflict(t,b) for b in busy):
            continue
        picked.append((t.id,name))
        busy.append(t)
        count[key]+=1
    return picked

def can_reserve(windows):
    """Each tuple: remaining, already committed, this job P90, review reserve.
    Units: percentage points within THAT window. Empty / unknown -> hold."""
    return bool(windows) and all(len(w)==4 and
        all(type(n) in (float,int) and isfinite(n) and 0<=n<=100 for n in w) and
        w[2]>0 and w[0]>=sum(w[1:]) for w in windows)

def escalate(kind, local_repairs=0):
    if kind == 'provider_busy': return 'BACKOFF'
    if kind == 'pool_empty': return 'PAUSE_POOL'
    if kind == 'infra': return 'REPAIR_ENV'
    if kind == 'contract': return 'REPLAN'
    if kind == 'local' and local_repairs==0: return 'REPAIR_ONCE'
    if kind in {'local','repeat','integration'}: return 'STRONG_DIAGNOSIS'
    return 'HOLD'

def reviewers(risk,author):
    primary='neon-high' if provider(author)=='astra' else 'astra-medium'
    if risk=='critical':
        if author!='astra-high': raise ValueError('unexpected critical author')
        return ('neon-xhigh','astra-high','human')
    if risk not in RISK: raise ValueError('unknown risk')
    return (primary,)

def digest(record):
    return sha256(json.dumps(record,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def eligible(evidence,attestations,required,author_session):
    """A trusted controller supplies sessions and evidence. This is not authentication."""
    if not required or not author_session or any(not evidence.get(k) for k in
            ('base','candidate','spec','checks','tests')): return False
    if any(evidence.get(k) is not True for k in ('local','scope','integration')): return False
    sessions={author_session}
    seen=set()
    for a in attestations:
        if (not a.get('session') or a['session'] in sessions or a.get('role') not in required
            or a['role'] in seen or a.get('digest')!=digest(evidence)
            or a.get('verdict')!='pass' or a.get('blockers')!=[]): return False
        sessions.add(a['session'])
        seen.add(a['role'])
    return set(required)==seen
