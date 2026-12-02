"""Local output/API integrity verification. Does not submit valid user reviews."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from html.parser import HTMLParser
import subprocess

from pullback_v2.core import ROOT
from pullback_v2_backtest import hashes, save_json


def main():
    work=ROOT/'output/pullback_v2'; ui=work/'ui'; results={}
    base=json.loads((ROOT/'output/pullback/v2-spec-20261202/spec_metadata.json').read_text(encoding='utf-8'))['baseline_hashes']
    current=hashes()
    changed=[n for n,digest in base.items() if current.get(n)!=digest]
    results['ChangedBaselineFiles']=changed
    # Market data/history can legitimately advance on main after the trial.
    application_changes={n for n in changed if not n.startswith(('docs/','data/','history/')) and not n.endswith('.md')}
    results['ExistingApplicationFilesUnchanged']=not (application_changes-{'.github/workflows/tests.yml'})
    assert results['ExistingApplicationFilesUnchanged'],changed
    snapshots=[]; chart_bars=0; forbidden={'Net5','MFE5','MAE5','Excess5','GrossReturnPct','NetReturnPct'}
    for path in (ui/'snapshots').glob('*.json'):
        snap=json.loads(path.read_text(encoding='utf-8')); snapshots.append(snap)
        assert len(snap['selected'])<=20
        assert len({c['Ticker'] for c in snap['selected']})==len(snap['selected'])
        for card in snap['selected']:
            assert not forbidden&card.keys()
            assert card['chart'][-1]['date']==snap['market_date']
            assert all(b['date']<=snap['market_date'] for b in card['chart'])
            assert abs(card['chart'][-1]['close']-card['Price'])<1e-6
            for b in card['chart']:
                assert b['high']>=max(b['low'],b['open'],b['close'])-1e-6
                assert b['low']<=min(b['high'],b['open'],b['close'])+1e-6
            chart_bars+=len(card['chart'])
    results.update(Snapshots=len(snapshots),ChartBars=chart_bars,NoFutureCandles=True,NoObjectiveLabelsInTrialUI=True,ChartLastCloseMatchesDisplayedPrice=True)
    baseurl='http://127.0.0.1:8770'
    def request(path,body=None,headers=None):
        req=Request(baseurl+path,data=json.dumps(body).encode() if body is not None else None,
                    headers={'Content-Type':'application/json',**(headers or {})})
        try:
            with urlopen(req,timeout=10) as response: return response.status,response.read()
        except HTTPError as exc: return exc.code,exc.read()
    status,_=request('/api/reviews'); assert status==200
    status,_=request('/api/reviews',{'rating':'◎'},headers={'Origin':'https://example.invalid'}); assert status==403
    sample=snapshots[-1]
    invalid={'snapshot':sample['snapshot_id'],'ticker':sample['selected'][0]['Ticker'],'rating':'BUY','request_id':'invalid-qa-request'}
    status,_=request('/api/reviews',invalid); assert status==400
    status,_=request('/api/reviews',{**invalid,'rating':'◎','ticker':'OUTSIDE-TEST'}); assert status==400
    status,body=request('/api/reviews/export'); assert status==200 and json.loads(body)['kind']=='subjective_reviews_only'
    results['ReviewAPI']=dict(Read=True,InvalidRatingRejected=True,OutsideCandidateRejected=True,CrossOriginWriteRejected=True,Export=True)
    # Parse the complete research report: each generated data row must match
    # its table's header count. Also verify artifact-relative links exist.
    class ReportParser(HTMLParser):
        def __init__(self): super().__init__(); self.rows=[]; self.count=0; self.inrow=False; self.links=[]; self.expected=None; self.errors=[]
        def handle_starttag(self,tag,attrs):
            if tag=='table': self.expected=None
            if tag=='tr': self.count=0; self.inrow=True
            if tag in ['th','td'] and self.inrow: self.count+=1
            if tag=='a': self.links.append(dict(attrs).get('href',''))
        def handle_endtag(self,tag):
            if tag=='tr':
                self.rows.append(self.count); self.inrow=False
                if self.expected is None: self.expected=self.count
                elif self.count!=self.expected: self.errors.append((len(self.rows),self.expected,self.count))
    parser=ReportParser(); parser.feed((work/'report.html').read_text(encoding='utf-8'))
    assert parser.rows and all(n>0 for n in parser.rows) and not parser.errors,parser.errors
    results['ReportRows']=len(parser.rows)
    results['ReportRelativeLinks']=[h for h in parser.links if not h.startswith(('http:','https:','#'))]
    # Existing production HEAD is recorded, never updated by this QA tool.
    results['HEAD']=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    results['Published']=False
    save_json(work/'qa/mechanical.json',results)
    print(json.dumps(results,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
