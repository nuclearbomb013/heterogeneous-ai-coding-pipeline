"""CLI adapter examples and opt-in smoke check. Only synthetic data leaves this lab."""
import argparse,json
from pathlib import Path
from tempfile import TemporaryDirectory
from subprocess import run, DEVNULL
from demo import git

PROFILES=('astra-low','astra-medium','astra-high','astra-xhigh','astra-max',
          'neon-high','neon-xhigh','go-1017')

def argv(profile, prompt, write=False):
    if profile not in PROFILES: raise ValueError('unregistered profile')
    vendor,effort=profile.split('-')
    if vendor=='astra':
        return ['codex','exec','--ephemeral','--json','--model','gpt-6.3-astra',
         '-c','model_reasoning_effort='+json.dumps(effort),'--sandbox',
         'workspace-write' if write else 'read-only',prompt]
    if vendor=='neon':
        if write: raise ValueError('Neon review/plan roles only in this example')
        return ['agy','-p',prompt,'--model','gemini-4-neon-'+effort,'--output-format','json']
    return ['opencode','run','--model','opencode-go/deepseek-v4.1-flash','--format','json',prompt]

def parse_events(profile,raw):
    if profile.startswith('neon-'):
        d=json.loads(raw)
        if d.get('status')=='ERROR' or d.get('error') or not d.get('response'):
            raise ValueError('Antigravity error or empty response')
        return [d]
    events=[json.loads(s) for s in raw.splitlines() if s.strip()]
    if not events or any(not isinstance(e,dict) or e.get('type') in ('error','turn.failed')
                         for e in events):
        raise ValueError('empty or failed event stream')
    if profile.startswith('astra-') and not any(e.get('type')=='turn.completed' for e in events):
        raise ValueError('incomplete Codex session')
    return events

def smoke(profile,live=False):
    prompt='No tools or changes. In one sentence, explain why None and False are distinct in Python.'
    args=argv(profile,prompt)
    if not live:
        print(json.dumps(args,ensure_ascii=False))
        return
    with TemporaryDirectory(prefix='cli-probe-') as d:
        git(Path(d),'init','-q')
        p=run(args,stdin=DEVNULL,cwd=d,capture_output=True,encoding='utf-8',timeout=180)
        if p.returncode: raise RuntimeError(f'{args[0]} failed, exit={p.returncode}. Check CLI login, version and quota.')
        events=parse_events(profile,p.stdout)
        print('CLI responded, transport only. Events:',len(events))
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('profile',choices=PROFILES)
    a.add_argument('--live',action='store_true',help='Execute one synthetic CLI request using your CLI account. May consume quota.')
    args=a.parse_args()
    smoke(args.profile,args.live)
