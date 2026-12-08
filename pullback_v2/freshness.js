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
  function createUpdater({fetchIndex,view,applyIndex,load,notify}) {
    let running=false;
    return async function refresh() {
      if(running)return 'busy';
      running=true;
      try {
        const data=await fetchIndex();
        if(typeof data?.default!=='string'||!data.default||!Array.isArray(data.snapshots)||!data.snapshots.some(s=>s.file===data.default))return 'unavailable';
        // Read user intent after the request: a date change during fetch wins.
        const current=view();applyIndex(data);
        if(current.followLatest&&data.default!==current.file) {
          if(current.busy){notify('deferred');return 'deferred';}
          await load(data.default);return 'updated';
        }
        notify('current');return 'current';
      } catch(error) {return 'unavailable';}
      finally {running=false;}
    };
  }
  const api={expectedDate,createUpdater};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.V2Freshness=api;
})(globalThis);
