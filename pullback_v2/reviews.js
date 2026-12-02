'use strict';
// Each append is a separate storage key so tabs cannot overwrite a journal.
(function(root){
  const prefix='us-saucer:daily-v2:subjective:1:';
  const ratings=['◎','○','△','×',''];
  function validate(row){
    if(!row||typeof row!=='object'||typeof row.snapshot!=='string'||!row.snapshot||row.snapshot.length>300||
      typeof row.ticker!=='string'||!/^[A-Z][A-Z0-9-]{0,9}$/.test(row.ticker)||!ratings.includes(row.rating)||
      typeof row.note!=='string'||row.note.length>1000||typeof row.request_id!=='string'||
      !/^[A-Za-z0-9_-]{8,100}$/.test(row.request_id)||typeof row.observed_at!=='string'||!Number.isFinite(Date.parse(row.observed_at)))
      throw new Error('評価履歴の形式が正しくありません。');
    return {snapshot:row.snapshot,ticker:row.ticker,rating:row.rating,note:row.note,request_id:row.request_id,observed_at:row.observed_at};
  }
  function browserStore(storage){
    const list=()=>{const rows=[];for(let i=0;i<storage.length;i++){const key=storage.key(i);if(key?.startsWith(prefix))rows.push(validate(JSON.parse(storage.getItem(key))));}return rows.sort((a,b)=>a.observed_at.localeCompare(b.observed_at)||a.request_id.localeCompare(b.request_id));};
    const put=row=>{row=validate(row);const key=prefix+row.request_id,old=storage.getItem(key);if(old&&JSON.stringify(validate(JSON.parse(old)))!==JSON.stringify(row))throw new Error('同じIDの異なる評価があります。');if(!old)storage.setItem(key,JSON.stringify(row));};
    return {mode:'browser',list:async()=>list(),save:async body=>put({...body,observed_at:new Date().toISOString()}),
      export:async()=>({schema:1,kind:'subjective_reviews_only',reviews:list()}),
      import:async value=>{
        if(value?.kind!=='subjective_reviews_only'||!Array.isArray(value.reviews)||value.reviews.length>50000)throw new Error('評価履歴ファイルを確認してください。');
        const rows=value.reviews.map(validate),seen=new Map();
        // Validate all conflicts before changing storage. Quota failures remain
        // resumable: the journal is append-only and repeated imports deduplicate.
        for(const row of rows){const key=prefix+row.request_id,old=storage.getItem(key)||seen.get(key);if(old&&JSON.stringify(validate(JSON.parse(old)))!==JSON.stringify(row))throw new Error('評価IDが競合しています。');seen.set(key,JSON.stringify(row));}
        for(const row of rows)put(row);return rows.length;
      }};
  }
  async function create(){
    if(['127.0.0.1','localhost'].includes(location.hostname)){
      const response=await fetch('api/reviews',{cache:'no-store'});
      if(response.ok){
        const request=async(path,options)=>{const r=await fetch(path,{cache:'no-store',...options});if(!r.ok)throw new Error(`HTTP ${r.status}`);return r.json();};
        return {mode:'server',list:()=>request('api/reviews'),save:body=>request('api/reviews',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}),export:()=>request('api/reviews/export')};
      }
      if(![404,405].includes(response.status))throw new Error('評価サーバーに接続できません。');
    }
    return browserStore(localStorage);
  }
  const api={create,browserStore,validate,prefix};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.V2Reviews=api;
})(globalThis);
