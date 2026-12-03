const {test}=require('node:test');
const assert=require('node:assert/strict');
const {expectedDate}=require('../pullback_v2/freshness.js');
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
