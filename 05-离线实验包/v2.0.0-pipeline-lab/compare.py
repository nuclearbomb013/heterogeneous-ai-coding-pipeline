"""Paired bootstrap by task, not by individual attempt. No network."""
import argparse, csv, math, random
from collections import defaultdict
from statistics import mean

def quantile(values,p):
    v=sorted(values)
    return v[math.ceil(len(v)*p)-1]

def compare(rows,first,second,seed=42,n=10000):
    if first==second or n<1: raise ValueError('need 2 different policies and positive sample count')
    out={}
    pairs=defaultdict(dict)
    for row in rows:
        arm=row['policy'].strip()
        if arm not in (first,second): continue
        task,run=row['task'].strip(),row['run'].strip()
        if not task or not run or (task,run) in pairs[arm]: raise ValueError('empty field or duplicate')
        val=int(row['merge_ready'])
        minutes=float(row['minutes'])
        severe=int(row['severe_miss'])
        if val not in (0,1) or severe not in (0,1) or not math.isfinite(minutes) or minutes<0:
            raise ValueError('invalid result')
        if val and severe: raise ValueError('a known severe miss cannot be merge-ready')
        pairs[arm][task,run]=(val,minutes,severe)
    if not pairs[first] or pairs[first].keys()!=pairs[second].keys():
        raise ValueError('incomplete comparison: pair all attempts, including timeouts and failures')
    tasks=sorted(set(key[0] for key in pairs[first]))
    means={}
    for arm in first,second:
        records=pairs[arm]
        means[arm]={task:mean(v[0] for k,v in records.items() if k[0]==task) for task in tasks}
        elapsed=[v[1] for v in records.values()]
        out[arm]={'merge_ready':mean(means[arm].values()),'severe_misses':sum(v[2] for v in records.values()),
                  'minutes_p50':quantile(elapsed,.50),'minutes_p90':quantile(elapsed,.90)}
    delta=[means[second][t]-means[first][t] for t in tasks]
    rng=random.Random(seed)
    stats=[mean(rng.choices(delta,k=len(delta))) for _ in range(n)]
    return {'tasks':len(tasks),'attempts_per_policy':len(pairs[first]),'results':out,
            'second_minus_first':mean(delta),'paired_bootstrap_95':[quantile(stats,.025),quantile(stats,.975)],
            'pilot_only':len(tasks)<30}

if __name__=='__main__':
    import json
    p=argparse.ArgumentParser()
    p.add_argument('file')
    p.add_argument('first')
    p.add_argument('second')
    a=p.parse_args()
    with open(a.file,encoding='utf-8-sig',newline='') as f:
        print(json.dumps(compare(csv.DictReader(f),a.first,a.second),indent=2))
