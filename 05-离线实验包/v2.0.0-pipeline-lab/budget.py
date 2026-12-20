"""2026-12-12 public snapshot. No implied conversion to subscription messages."""
import argparse
from decimal import Decimal as D
RATES={'Astra 6.3 API': ('8','.4','40'), 'Neon API': ('3','.15','15'),
       'Go 1017 off-peak allowance': ('.15','.003','.60'),
       'Go 1017 peak allowance': ('.30','.006','1.20')}
def estimate(fresh=20000,cached=80000,output=4000):
    if min(fresh,cached,output)<0 or fresh+cached>272000:
        raise ValueError('example restricted to regular short-context rates')
    return {k:sum(D(p)*n for p,n in zip(r,(fresh,cached,output)))/D(10**6)
            for k,r in RATES.items()}

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for arg,n in [('fresh',20000),('cached',80000),('output',4000)]:
        parser.add_argument('--'+arg,type=int,default=n)
    amounts=estimate(**vars(parser.parse_args()))
    for label,v in amounts.items():
        print(label, format(v,'f'), 'USD' if 'API' in label else 'USD-equivalent allowance units')
    print('Idealized low -> medium break-even:',round(1-.52/1.05,4))
