# Extracted verbatim from the older adapters.py, no CLI calls.
import json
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
