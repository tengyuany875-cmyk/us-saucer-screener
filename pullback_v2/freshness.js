'use strict';
(function(root){
  function expectedDate(sessions, status, now=Date.now()) {
    let expected=/^\d{4}-\d{2}-\d{2}$/.test(status?.expected_market_date||'')?status.expected_market_date:'';
    for(const session of sessions||[]) {
      const ready=Date.parse(session.available_at_utc);
      if(Number.isFinite(ready)&&ready<=now&&/^\d{4}-\d{2}-\d{2}$/.test(session.date)&&session.date>expected)expected=session.date;
    }
    return expected;
  }
  const api={expectedDate};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.V2Freshness=api;
})(globalThis);
