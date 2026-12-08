const {test}=require('node:test');
const assert=require('node:assert/strict');
const {expectedDate,createUpdater}=require('../pullback_v2/freshness.js');
const row=(date,time='21:30')=>({date,available_at_utc:`${date}T${time}:00Z`});
const current=date=>({status:'current',expected_market_date:date});

test('an old current status cannot hide a missed scheduled update',()=>{
  assert.equal(expectedDate([row('2026-12-01'),row('2026-12-02')],current('2026-12-01'),Date.parse('2026-12-03T20:00:00Z')),'2026-12-02');
});
test('new data becomes due only after the session close and acquisition delay',()=>{
  const days=[row('2026-12-01'),row('2026-12-02')];
  assert.equal(expectedDate(days,current('2026-12-01'),Date.parse('2026-12-02T21:29:59Z')),'2026-12-01');
  assert.equal(expectedDate(days,current('2026-12-01'),Date.parse('2026-12-02T21:30:00Z')),'2026-12-02');
});
test('weekends keep the last completed trading day',()=>{
  assert.equal(expectedDate([row('2026-12-04'),row('2026-12-07')],null,Date.parse('2026-12-06T23:59:59Z')),'2026-12-04');
});
test('holiday and half-day handling uses supplied exchange close times',()=>{
  const days=[row('2026-11-25'),row('2026-11-27','18:30')];
  assert.equal(expectedDate(days,null,Date.parse('2026-11-27T18:29:59Z')),'2026-11-25');
  assert.equal(expectedDate(days,null,Date.parse('2026-11-27T18:30:00Z')),'2026-11-27');
});
test('legacy snapshots and invalid calendar records remain safe',()=>{
  assert.equal(expectedDate(undefined,current('2026-12-01'),0),'2026-12-01');
  assert.equal(expectedDate([{date:'2026-12-02',available_at_utc:'invalid'}],null,0),'');
});

function fixture(){
  const state={file:'old.json',followLatest:true,busy:false},calls=[];
  const data={default:'new.json',snapshots:[{file:'new.json'},{file:'old.json'}]};
  const refresh=createUpdater({fetchIndex:async()=>data,view:()=>({...state}),
    applyIndex:value=>calls.push(['index',value.default]),load:async file=>{calls.push(['load',file]);state.file=file;},notify:value=>calls.push(['notice',value])});
  return {state,calls,refresh};
}
test('a page left open advances to the latest day once and retains its snapshot when unchanged',async()=>{
  const f=fixture();assert.equal(await f.refresh(),'updated');assert.equal(f.state.file,'new.json');
  assert.equal(await f.refresh(),'current');assert.deepEqual(f.calls.filter(c=>c[0]==='load'),[['load','new.json']]);
});
test('a historical date is preserved while the date selector learns about new data',async()=>{
  const f=fixture();f.state.followLatest=false;
  assert.equal(await f.refresh(),'current');assert.equal(f.state.file,'old.json');
  assert.deepEqual(f.calls,[['index','new.json'],['notice','current']]);
});
test('unsaved notes, saving and an expanded chart defer replacement until safe',async()=>{
  const f=fixture();f.state.busy=true;
  assert.equal(await f.refresh(),'deferred');assert.equal(f.state.file,'old.json');
  f.state.busy=false;assert.equal(await f.refresh(),'updated');
});
test('overlapping focus checks cannot race and a date selected during fetch wins',async()=>{
  let finish;const f=fixture(),calls=[];
  const refresh=createUpdater({fetchIndex:()=>new Promise(resolve=>{finish=resolve;}),view:()=>f.state,
    applyIndex:()=>calls.push('index'),load:async()=>calls.push('load'),notify:()=>{}});
  const pending=refresh();assert.equal(await refresh(),'busy');f.state.followLatest=false;
  finish({default:'new.json',snapshots:[{file:'new.json'}]});assert.equal(await pending,'current');
  assert.deepEqual(calls,['index']);
});
test('network failure or an incomplete index leaves the old view intact and permits retry',async()=>{
  let response;const calls=[];
  const refresh=createUpdater({fetchIndex:async()=>{if(response instanceof Error)throw response;return response;},
    view:()=>({file:'old',followLatest:true}),applyIndex:()=>calls.push('index'),load:async()=>calls.push('load'),notify:()=>{}});
  response=new Error('offline');assert.equal(await refresh(),'unavailable');response={snapshots:[]};
  assert.equal(await refresh(),'unavailable');assert.deepEqual(calls,[]);
  response={default:'new',snapshots:[{file:'new'}]};assert.equal(await refresh(),'updated');
});
