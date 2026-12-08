'use strict';
const $=s=>document.querySelector(s);
const labels={shallow:'浅い押し目',deep:'深い押し目',retest:'ブレイク後リテスト'};
const stages={forming:'反発前・形成中',early_rebound:'初動反発あり'};
let snapshot,indexData,reviewStore,reviews=[],currentFilter='all',currentCap='large',busy=new Set(),loadVersion=0,loadedFile,followingLatest=true;
function element(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e;}
function money(v){return v==null?'—':`$${Number(v).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2})}`;}
function number(v,d=1){return v==null?'—':Number(v).toFixed(d);}
function signed(v){return v==null?'—':`${v>=0?'+':''}${Number(v).toFixed(1)}%`;}
function toast(text){const e=$('#toast');e.textContent=text;e.style.display='block';clearTimeout(toast.timer);toast.timer=setTimeout(()=>e.style.display='none',3000);}
function latest(ticker){return reviews.filter(r=>r.snapshot===snapshot.snapshot_id&&r.ticker===ticker).at(-1);}
async function json(url,options){const r=await fetch(url,{cache:'no-store',...options});if(!r.ok)throw new Error(`HTTP ${r.status}`);return r.json();}

function chart(card,large=false){
  const bars=card.chart.slice(large?-90:-60),w=large?1100:660,h=large?470:330;
  const left=12,right=58,top=18,bottom=38,priceBottom=h-77,volumeTop=h-66,volumeBottom=h-34;
  const prices=bars.flatMap(b=>[b.high,b.low,b.ema,b.sma]).filter(Number.isFinite);
  if(card.Support!=null)prices.push(card.Support);
  let low=Math.min(...prices),high=Math.max(...prices);const pad=Math.max((high-low)*.07,high*.002);low-=pad;high+=pad;
  const x=i=>left+(i+.5)*(w-left-right)/bars.length,y=p=>top+(high-p)/(high-low)*(priceBottom-top);
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
  svg.setAttribute('viewBox',`0 0 ${w} ${h}`);svg.setAttribute('role','img');svg.setAttribute('aria-label',`${card.Ticker}、${bars[0]?.date}から${bars.at(-1)?.date}の日足ローソク足と20日・50日移動平均線`);
  const add=(tag,attrs,text)=>{const e=document.createElementNS(ns,tag);for(const[k,v]of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;svg.append(e);return e;};
  const fs=large?12:14;
  for(let i=0;i<4;i++){const value=low+(high-low)*i/3,pos=y(value);add('line',{x1:left,x2:w-right+3,y1:pos,y2:pos,stroke:'#eaf0eb','stroke-width':1});add('text',{x:w-right+10,y:pos+4,fill:'#718277','font-size':fs,'font-family':'system-ui'},value.toFixed(value>1000?0:value>100?1:2));}
  const volMax=Math.max(...bars.map(b=>b.volume),1),body=Math.max(1.6,(w-left-right)/bars.length*.58);
  bars.forEach((b,i)=>{const color=b.close>=b.open?'#2c8565':'#c17468';const group=add('g',{});const tooltip=document.createElementNS(ns,'title');tooltip.textContent=`${b.date} 始${money(b.open)} 高${money(b.high)} 安${money(b.low)} 終${money(b.close)}`;group.append(tooltip);
    for(const[tag,attrs]of [['line',{x1:x(i),x2:x(i),y1:y(b.high),y2:y(b.low),stroke:color,'stroke-width':large?1.2:1.3}],['rect',{x:x(i)-body/2,y:Math.min(y(b.open),y(b.close)),width:body,height:Math.max(1.6,Math.abs(y(b.open)-y(b.close))),fill:color}],['rect',{x:x(i)-body/2,y:volumeBottom-(volumeBottom-volumeTop)*b.volume/volMax,width:body,height:(volumeBottom-volumeTop)*b.volume/volMax,fill:color,opacity:.3}]]){const shape=document.createElementNS(ns,tag);for(const[k,v]of Object.entries(attrs))shape.setAttribute(k,v);group.append(shape);}});
  for(const[key,color]of [['ema','#31866a'],['sma','#bd8d38']]){const path=bars.map((b,i)=>Number.isFinite(b[key])?`${i?'L':'M'}${x(i).toFixed(2)},${y(b[key]).toFixed(2)}`:'').join(' ');add('path',{d:path,fill:'none',stroke:color,'stroke-width':1.8,'stroke-linejoin':'round'});}
  if(card.Support!=null)add('line',{x1:left,x2:w-right,y1:y(card.Support),y2:y(card.Support),stroke:'#7c9b8c','stroke-width':1,'stroke-dasharray':'5 5'});
  for(const i of [0,Math.floor((bars.length-1)/2),bars.length-1])add('text',{x:x(i),y:h-8,'text-anchor':i===0?'start':i===bars.length-1?'end':'middle',fill:'#718277','font-size':fs,'font-family':'system-ui'},bars[i].date.slice(5).replace('-','/'));
  return svg;
}

function reason(c){const base=c.Type==='retest'?`ブレイクから${c.Age}営業日。突破した水準への戻りを検出。`:`高値から${c.Age}営業日、${number(c.DepthATR)} ATRの調整。`;
  const support=c.Type==='shallow'?'EMA20':c.Type==='deep'?'SMA50':'突破水準';return base+`${support}${c.SupportRecovered?'以上を維持。':'付近で推移、回復待ち。'}`;}
function capCards(){return snapshot.display_selection?snapshot.selected.filter(c=>c.CapGroup===currentCap):snapshot.selected;}
function updateProgress(){const cards=capCards(),count=cards.filter(c=>latest(c.Ticker)?.rating).length;$('#reviewed').textContent=count;$('#review-total').textContent=` / ${cards.length} 確認済み`;}
function history(list,ticker){list.replaceChildren();for(const r of reviews.filter(r=>r.ticker===ticker).slice(-30).reverse()){const date=new Date(r.observed_at).toLocaleString('ja-JP');const basis=r.snapshot.split(':')[2]||'';list.append(element('li','',`${r.rating||'評価解除'} · 基準日 ${basis}\n${date}${r.note?'\n'+r.note:''}`));}}
async function save(card,rating,note,button){
  const id=snapshot.snapshot_id,ticker=card.Ticker;if(busy.has(ticker))return;busy.add(ticker);if(button)button.disabled=true;
  const body={snapshot:id,ticker,rating,note,request_id:crypto.randomUUID()};
  try{if(!reviewStore)throw new Error('Storage unavailable');await reviewStore.save(body);reviews=await reviewStore.list();if(snapshot.snapshot_id===id){paintReview(card);updateProgress();}toast(`${ticker} の${rating?'評価':'メモ'}を保存しました`);}
  catch(error){toast('保存できませんでした。保存領域の設定・空き容量を確認してください。');}
  finally{busy.delete(ticker);if(button)button.disabled=false;void refreshLatest();}
}
function paintReview(card){const article=document.getElementById(`card-${card.Ticker}`);if(!article)return;const r=latest(card.Ticker);for(const button of article.querySelectorAll('.rating')){const active=r?.rating===button.dataset.rating;button.classList.toggle('chosen',active);button.setAttribute('aria-pressed',String(active));}article.querySelector('.review-state').textContent=r?`保存済み ${new Date(r.observed_at).toLocaleTimeString('ja-JP',{hour:'2-digit',minute:'2-digit'})}`:'';history(article.querySelector('.history'),card.Ticker);}

function renderCard(c){
  const article=element('article','card');article.id=`card-${c.Ticker}`;
  const head=element('div','card-header'),identity=element('div','identity'),line=element('div','ticker-line');
  line.append(element('span','rank',String(c.CapRank??c.Rank).padStart(2,'0')),element('strong','ticker',c.Ticker));identity.append(line,element('span','company',c.name));
  const price=element('div');price.append(element('div','price',money(c.Price)),element('div','sector',c.sector));head.append(identity,price);article.append(head);
  const tags=element('div','tags');for(const type of c.Types||[c.Type])tags.append(element('span','tag',labels[type]));tags.append(element('span','tag stage',stages[c.Stage]));
  const es=c.earnings?.status;if(es==='unknown'||es==='within_holding')tags.append(element('span','tag earnings',es==='unknown'?'決算日不明':'5営業日以内に決算'));article.append(tags);
  const chartBox=element('div','chart-box');chartBox.append(chart(c));const expand=element('button','expand','拡大');expand.setAttribute('aria-label',`${c.Ticker}のチャートを拡大`);expand.onclick=()=>{$('#dialog-title').textContent=c.Ticker;$('#large-chart').replaceChildren(chart(c,true));$('#chart-dialog').showModal();$('#large-chart').scrollLeft=$('#large-chart').scrollWidth;};chartBox.append(expand);article.append(chartBox);
  article.append(element('div','capline',`時価総額：${c.market_cap} ｜ 米国株内：${c.market_rank}`),element('p','reason',reason(c)));
  const review=element('div','review-row');review.append(element('span','rating-label','見立て'));
  for(const rating of ['◎','○','△','×']){const b=element('button','rating',rating);b.dataset.rating=rating;b.setAttribute('aria-label',`${c.Ticker}を${rating}で評価`);b.setAttribute('aria-pressed','false');b.onclick=()=>{const old=latest(c.Ticker);save(c,old?.rating===rating?'':rating,old?.note||'',b);};review.append(b);}
  const tv=element('a','chart-link','TradingView ↗');tv.href=`https://www.tradingview.com/chart/?symbol=${encodeURIComponent(c.Ticker)}`;tv.target='_blank';tv.rel='noopener noreferrer';review.append(tv);article.append(review);
  const details=element('details','details'),summary=element('summary','', '参考情報・評価メモ');details.append(summary);const grid=element('div','detail-grid');
  for(const[name,value]of [['RS63 / SPY比',signed(c.RS63)],['RSI14',number(c.RSI)],['ATR / 株価',`${number(c.ATRPct)}%`],['MACDヒストグラム',number(c.MACDHistogram,2)],['20日平均売買代金',`$${number(c.ADV20/1e6)}M`],['想定RR（参考）',c.RR==null?'算出不可':`${number(c.RR)}倍`],['支持の目安',money(c.Support)],['損切り目安（参考）',money(c.StopReference)],['戻り目安（参考）',money(c.TargetReference)],[c.Type==='retest'?'突破水準比':'高値からの下落率',`${number(c.Type==='retest'?-c.DrawdownPct:c.DrawdownPct)}%`]]){const item=element('div');item.append(element('span','',name),element('b','',value));grid.append(item);}details.append(grid);
  const label=element('label','note-label',`${c.Ticker}のチャート評価メモ`);label.htmlFor=`note-${c.Ticker}`;const note=element('textarea');note.id=label.htmlFor;note.maxLength=1000;note.placeholder='例：支持線は近い。出来高を確認したい。';note.value=latest(c.Ticker)?.note||'';details.append(label,note);
  const noteSave=element('button','note-save','メモを保存');noteSave.onclick=()=>save(c,latest(c.Ticker)?.rating||'',note.value,noteSave);details.append(noteSave,element('span','review-state'));
  const list=element('ul','history');history(list,c.Ticker);details.append(list);article.append(details);return article;
}

function render(){
  const cards=capCards(),filtered=cards.filter(c=>currentFilter==='all'||(c.Types||[c.Type]).includes(currentFilter));
  $('#all-count').textContent=cards.length;
  $('#cap-toolbar').hidden=!snapshot.display_selection;
  if(snapshot.display_selection){
    const policy=snapshot.display_selection.rules;
    for(const group of ['large','mid','small'])$(`#${group}-count`).textContent=snapshot.selected.filter(c=>c.CapGroup===group).length;
    const unit=value=>`${Number(value/1e8).toLocaleString('ja-JP')}億ドル`;
    $('#cap-range').textContent={large:`${unit(policy.large_min_usd)}以上`,mid:`${unit(policy.mid_min_usd)}〜${unit(policy.large_min_usd)}未満`,small:`${unit(policy.mid_min_usd)}未満`}[currentCap]+' · 時価総額順';
    document.querySelectorAll('[data-cap]').forEach(b=>{const active=b.dataset.cap===currentCap;b.classList.toggle('active',active);b.setAttribute('aria-pressed',String(active));});
  }
  $('#cards').replaceChildren(...filtered.map(renderCard));$('#empty').hidden=filtered.length!==0;
  for(const c of filtered)paintReview(c);updateProgress();
}
function updateNotice(){
  if(!snapshot)return;
  const expected=V2Freshness.expectedDate(indexData.market_sessions,indexData.update_status);
  $('#notice').textContent=!snapshot.healthy?'データ不足のため参考表示です。':followingLatest&&expected>snapshot.market_date?`最新データの更新待ちです。${snapshot.market_date} 時点の候補を表示しています。`:'';
}
function setIndex(data){
  const selected=$('#snapshot').value,old=$('#snapshot').selectedOptions[0]?.textContent;
  indexData=data;$('#snapshot').replaceChildren();
  for(const s of [...data.snapshots].reverse()){const option=element('option','',`${s.date} · ${s.mode==='live_trial'?'実データ':'過去データ'}`);option.value=s.file;$('#snapshot').append(option);}
  if(selected&&!data.snapshots.some(s=>s.file===selected)){const option=element('option','',old);option.value=selected;$('#snapshot').append(option);}
  $('#snapshot').value=selected||data.default;
}
async function load(file,keepFilter=false){
  const v=++loadVersion;
  try{const data=await json(file);if(v!==loadVersion)return;snapshot=data;loadedFile=file;if(!keepFilter)currentFilter='all';document.querySelectorAll('[data-filter]').forEach(b=>b.classList.toggle('active',b.dataset.filter===currentFilter));
    $('#market').textContent={up:'上昇基調',down:'下落基調',sideways:'横ばい・移行期'}[data.market.regime];$('#spy-price').textContent=`SPY ${money(data.market.close)} · SMA50 ${money(data.market.sma50)}`;
    $('#count').textContent=`${data.selected.length} 銘柄`;$('#all-count').textContent=data.selected.length;
    $('#pool-count').textContent=`全${data.candidates}候補`;$('#pool-count').hidden=data.candidates<=data.selected.length;
    updateNotice();
    $('#data-note').textContent=`更新：${new Date(data.generated_at_utc).toLocaleString('ja-JP')}`;
    const unknown=data.display_selection?.unknown_count||0;
    $('#metadata-note').textContent=`時価総額・セクター：${data.metadata_date?new Date(data.metadata_date).toLocaleDateString('ja-JP'):'不明'} 時点`+(unknown?` · 時価総額不明 ${unknown}件は区分対象外`:'');
    render();
  }catch(error){$('#notice').textContent='データを読み込めませんでした。時間をおいて再読み込みしてください。';console.error(error);}
}
document.querySelectorAll('[data-filter]').forEach(b=>b.onclick=()=>{currentFilter=b.dataset.filter;document.querySelectorAll('[data-filter]').forEach(x=>x.classList.toggle('active',x===b));render();});
document.querySelectorAll('[data-cap]').forEach(b=>b.onclick=()=>{currentCap=b.dataset.cap;render();});
$('#snapshot').onchange=e=>{followingLatest=e.target.value===indexData.default;load(e.target.value);};$('#close-chart').onclick=()=>{$('#chart-dialog').close();void refreshLatest();};
$('#unrated').onclick=()=>{const cards=capCards(),card=cards.find(c=>!latest(c.Ticker)?.rating);if(!card){toast(cards.length?'この区分の候補をすべて確認しました':'この区分に候補はありません');return;}if(!document.getElementById(`card-${card.Ticker}`)){currentFilter='all';document.querySelectorAll('[data-filter]').forEach(b=>b.classList.toggle('active',b.dataset.filter==='all'));render();}const target=document.getElementById(`card-${card.Ticker}`);target.scrollIntoView({behavior:'smooth',block:'center'});target.querySelector('.rating').focus({preventScroll:true});};
$('#export-reviews').onclick=async e=>{e.preventDefault();try{if(!reviewStore)throw new Error();const value=await reviewStore.export(),url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));const a=element('a');a.href=url;a.download='daily-v2-subjective-reviews.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(error){toast('評価履歴を書き出せませんでした。');}};
$('#import-reviews').onchange=async e=>{try{const file=e.target.files[0];if(!file)return;if(file.size>10000000)throw new Error('ファイルが大きすぎます。');await reviewStore.import(JSON.parse(await file.text()));reviews=await reviewStore.list();render();toast('評価履歴を読み込みました。');}catch(error){toast(error.message||'読み込めませんでした。');}finally{e.target.value='';}};
window.addEventListener('storage',async e=>{if(reviewStore?.mode==='browser'&&e.key?.startsWith(V2Reviews.prefix)){try{reviews=await reviewStore.list();if(snapshot)render();}catch(error){$('#review-error').textContent='評価履歴を読み込めません。書き出した履歴から復元してください。';}}});
const refreshController=V2Freshness.createUpdater({
  fetchIndex:async()=>{const[data,status]=await Promise.all([json('index.json'),json('status.json').catch(()=>null)]);return {...data,update_status:status};},
  view:()=>({file:loadedFile,followLatest:followingLatest,busy:busy.size>0||$('#chart-dialog').open||[...document.querySelectorAll('textarea')].some(note=>note.value!==(latest(note.id.slice(5))?.note||''))}),
  applyIndex:setIndex,
  load:async file=>{$('#snapshot').value=file;await load(file,true);},
  notify:state=>{if(state==='deferred')$('#notice').textContent='新しい候補があります。メモの保存・チャートの確認後に表示を更新します。';else updateNotice();}
});
async function refreshLatest(){if(snapshot){updateNotice();await refreshController();}}
window.addEventListener('focus',refreshLatest);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)void refreshLatest();});
$('#chart-dialog').addEventListener('close',refreshLatest);
setInterval(()=>{if(!document.hidden)void refreshLatest();},300000);
(async()=>{
  try{reviewStore=await V2Reviews.create();reviews=await reviewStore.list();$('#storage-note').textContent=reviewStore.mode==='browser'?'評価はこのブラウザに保存 · 端末間の自動同期なし':'評価はこのPCに保存';$('#import-label').hidden=reviewStore.mode!=='browser';}
  catch(error){$('#review-error').textContent='評価を保存できない環境です。ブラウザの保存設定を確認してください。';}
  const [data,status]=await Promise.all([json('index.json'),json('status.json').catch(()=>null)]);setIndex({...data,update_status:status});await load(data.default);
})().catch(()=>{$('#notice').textContent='データを読み込めませんでした。';});
