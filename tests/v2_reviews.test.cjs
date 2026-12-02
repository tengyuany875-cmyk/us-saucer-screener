const {test}=require('node:test');
const assert=require('node:assert/strict');
const {browserStore,prefix}=require('../pullback_v2/reviews.js');
function memory(){const m=new Map();return {get length(){return m.size},key:i=>[...m.keys()][i],getItem:k=>m.get(k)??null,setItem:(k,v)=>m.set(k,v)};}
const row=(id='request-0001',rating='◎')=>({snapshot:'live:config:2026-12-02:stamp',ticker:'AAPL',rating,note:'支持線を確認 <script>',request_id:id,observed_at:'2020-01-01T01:00:00.000Z'});
test('ratings and notes survive a new store; append and clear preserve history',async()=>{
  const storage=memory(),a=browserStore(storage);await a.import({kind:'subjective_reviews_only',reviews:[row()]});
  const b=browserStore(storage);assert.deepEqual(await b.list(),[row()]);await b.save({...row('request-0002',''),note:''});
  assert.equal((await a.list()).length,2);assert.equal((await a.list()).at(-1).rating,'');
});
test('two tabs append independent keys instead of replacing a stale array',async()=>{
  const storage=memory(),a=browserStore(storage),b=browserStore(storage);
  await Promise.all([a.save(row('request-0001')),b.save(row('request-0002','○'))]);assert.equal((await a.list()).length,2);
});
test('export/import roundtrip and repeat import deduplicate; no objective fields',async()=>{
  const a=browserStore(memory());await a.import({kind:'subjective_reviews_only',reviews:[{...row(),Net5:100}]});
  const exported=await a.export(),b=browserStore(memory());await b.import(exported);await b.import(exported);
  assert.deepEqual(await a.list(),await b.list());assert.equal((await b.list()).length,1);assert.equal('Net5' in exported.reviews[0],false);
});
test('invalid imports and ID conflicts leave existing history intact',async()=>{
  const a=browserStore(memory());await a.import({kind:'subjective_reviews_only',reviews:[row()]});
  for(const bad of [{kind:'objective',reviews:[]},{kind:'subjective_reviews_only',reviews:[row('request-0002'),{...row(),rating:'BUY'}]},
    {kind:'subjective_reviews_only',reviews:[row('request-0002'),row('request-0001','×')]}])await assert.rejects(()=>a.import(bad));
  assert.deepEqual(await a.list(),[row()]);
});
test('storage disabled/quota errors are surfaced; unrelated keys remain untouched',async()=>{
  const storage=memory();storage.setItem('other-app','private');const a=browserStore(storage);assert.deepEqual(await a.list(),[]);
  storage.setItem=()=>{throw new Error('QuotaExceededError')};await assert.rejects(()=>a.save(row()));assert.equal(storage.getItem('other-app'),'private');
});
test('corrupt stored reviews are not silently erased',async()=>{
  const storage=memory();storage.setItem(prefix+'request-0001','{broken');await assert.rejects(()=>browserStore(storage).list());assert.equal(storage.length,1);
});
