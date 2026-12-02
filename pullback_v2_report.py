"""Reproducible local report; descriptive analysis does not tune the detector."""
from __future__ import annotations
import argparse
from html import escape
import json
from pathlib import Path
import numpy as np
import pandas as pd
from pullback_v2.core import ROOT, LABELS, config_hash, load_config
from pullback_v2.artifacts import reference, write
from pullback_v2.evaluation import stats


def table(frame):
    return '<div class="table">'+frame.to_html(index=False,border=0,float_format=lambda x:f'{x:.3f}',na_rep='—',escape=True)+'</div>'


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--run',default='output/pullback_v2/backtest/verified'); args=parser.parse_args()
    run=ROOT/args.run; work=ROOT/'output/pullback_v2'; config=load_config()
    summary=json.loads((run/'summary.json').read_text()); verification=json.loads((run/'verification.json').read_text())
    intervals=json.loads((run/'confidence_intervals.json').read_text()); metadata=reference()
    metrics=pd.read_csv(run/'metrics.csv'); daily=pd.read_csv(run/'daily_ranks.csv.gz'); first=pd.read_csv(run/'first_events.csv.gz')
    raw=pd.read_csv(run/'raw_observations.csv.gz'); freq=pd.read_csv(run/'daily_frequency.csv')
    coverage=pd.read_csv(run/'daily_coverage.csv'); market=pd.read_csv(run/'market.csv'); matching=pd.read_csv(run/'matching_summary.csv')
    sectors={ticker:entry.get('sector') or '不明' for ticker,entry in metadata['entries'].items()}
    daily['Sector']=daily.Ticker.map(sectors).fillna('不明'); top=daily.loc[daily.Selected].copy()
    proportions=top.groupby(['MarketDate','Sector']).size().rename('Count').reset_index()
    proportions['Share']=proportions.Count/proportions.groupby('MarketDate').Count.transform('sum')
    concentration=proportions.groupby('MarketDate').Share.agg(MaxSectorShare='max',HHI=lambda x:float((x*x).sum())).reset_index()
    concentration.to_csv(run/'sector_concentration.csv',index=False)
    sector_counts=top.Sector.value_counts().rename_axis('Sector').reset_index(name='ReviewAppearances')
    sector_counts['SharePct']=sector_counts.ReviewAppearances/len(top)*100
    sector_counts.to_csv(run/'sector_distribution.csv',index=False)
    freq=freq.merge(market[['MarketDate','Regime']],on='MarketDate',validate='one_to_one'); freq['Year']=freq.MarketDate.str[:4]
    grouped=[]
    for dimension in ['Year','Regime']:
        for value,part in freq.groupby(dimension):
            grouped.append(dict(Group=dimension,Value=value,Days=len(part),MeanCandidates=float(part.Candidates.mean()),
                                MedianCandidates=float(part.Candidates.median()),MeanSelected=float(part.Selected.mean()),
                                Under20Pct=float(part.Under20.mean()*100),ReplacementPct=float(part.ReplacementPct.mean())))
    groups=pd.DataFrame(grouped); groups.to_csv(run/'frequency_by_year_regime.csv',index=False)
    type_freq=[]
    for kind,part in raw.groupby('Type'):
        counts=part.groupby('MarketDate').Ticker.nunique().reindex(freq.MarketDate,fill_value=0)
        type_freq.append(dict(Type=LABELS[kind],FirstEvents=int((first.Type==kind).sum()),MeanDaily=float(counts.mean()),
                              MedianDaily=float(counts.median()),ZeroDayPct=float(counts.eq(0).mean()*100)))
    type_freq=pd.DataFrame(type_freq); type_freq.to_csv(run/'frequency_by_type.csv',index=False)
    # Exact transaction-cost sensitivity from the same gross price path.
    sensitivity=[]
    for kind,part in first.groupby('Type'):
        gross=(1+part.Net5/100)*(1+.001)/(1-.001)
        for bps in [10,20]:
            net=(gross*(1-bps/10000)/(1+bps/10000)-1)*100
            sensitivity.append(dict(Type=LABELS[kind],CostBpsPerSide=bps,Complete=int(net.notna().sum()),MeanNet5=float(net.mean())))
    sensitivity=pd.DataFrame(sensitivity); sensitivity.to_csv(run/'cost_sensitivity.csv',index=False)
    selection_metrics=metrics.loc[metrics.Cohort.isin(['first_event_top20','first_event_outside20','first_event_top5','first_event_top10'])&metrics.Horizon.eq(5),['Cohort','Complete','Mean','Median','WinRate','PF','Excess','MFE','MAE']]
    type_metrics=metrics.loc[metrics.Cohort.eq('type'),['Value','Horizon','Complete','Mean','Median','WinRate','PF','Excess','MFE','MAE']].copy()
    type_metrics['Value']=type_metrics.Value.map(LABELS)
    benchmarks=pd.read_csv(run/'daily_equal_weight_benchmarks.csv')
    ci_rows=[]
    for key,value in intervals.items():
        if 'MeanNet5' in value: ci_rows.append(dict(Cohort=key,Net5Low=value['MeanNet5'][0],Net5High=value['MeanNet5'][1],ExcessLow=value['MeanExcess5'][0],ExcessHigh=value['MeanExcess5'][1]))
    sector_summary=dict(metadata_date=metadata.get('fetched_at_utc'),point_in_time=False,
                        mean_largest_sector_share_pct=float(concentration.MaxSectorShare.mean()*100),
                        median_largest_sector_share_pct=float(concentration.MaxSectorShare.median()*100),
                        mean_hhi=float(concentration.HHI.mean()),unknown_review_share_pct=float(top.Sector.eq('不明').mean()*100),
                        dominant_sector=sector_counts.iloc[0].to_dict())
    write(run/'sector_summary.json',sector_summary)
    replacements=float(freq.Entries.mean()); yearend=first.groupby('Year').size().rename('Events').reset_index()
    type5=metrics.loc[metrics.Cohort.eq('type')&metrics.Horizon.eq(5),['Value','Mean','Excess','WinRate','PF']].copy(); type5.Value=type5.Value.map(LABELS)
    validation_path=run/'expanded_validation.json'; validation=json.loads(validation_path.read_text()) if validation_path.exists() else {}
    comparison_path=ROOT/'output/pullback/backtest/20261126T132526580560Z-full/primary_5y_5d.csv'
    comparison=pd.read_csv(comparison_path) if comparison_path.exists() else pd.DataFrame()
    paragraphs=[]
    def section(title,content): paragraphs.append(f'<section><h2>{escape(title)}</h2>{content}</section>')
    section('今回の判断',f'''<p><strong>20銘柄を確認する道具としては試用できますが、順位規則の収益上の有効性は確認できませんでした。</strong></p>
    <p>全候補は1日平均 {summary['MeanCandidates']:.1f} 銘柄、中央値 {summary['MedianCandidates']:.0f}。表示は平均 {summary['MeanSelected']:.1f} 銘柄で、20件未満は {summary['Under20Days']} / {summary['Sessions']} 日（{summary['Under20Pct']:.1f}%）。
    前日から新しく入る割合は平均 {summary['MeanReplacementPct']:.1f}%（約 {replacements:.1f} 銘柄 / 日）。チャートの見立ての評価はユーザーによる試用で確認します。</p>
    <p>初回検出時に上位20件のタイプ別イベントの5営業日平均損益は {summary['Top20FirstEvent5']['Mean']:.3f}%、選外は {summary['Outside20FirstEvent5']['Mean']:.3f}%。
    共通日に揃えた日次平均の差は {intervals['paired_daily_top_minus_outside']['Mean']:.3f} ポイント、95%区間 {intervals['paired_daily_top_minus_outside']['CI'][0]:.3f} ～ {intervals['paired_daily_top_minus_outside']['CI'][1]:.3f} ポイントです。上位が優れているとは判断できません。</p>
    <p>条件・閾値・順位の優先順は結果を見て調整していません。実装確認中に、売買代金不足をイベント終了とせず、一時非表示にする仕様整合の修正を行い、全銘柄を再計算しました。</p>''')
    section('検証範囲と再現方法',f'''<p>固定期間 2021-11-26 ～ 2026-11-25、NYSE {summary['Sessions']} 営業日。固定ユニバース 5,129 銘柄、保存済みYahoo価格のファイルSHA256を既存検証データと照合。利用できた履歴は {verification['Available']} 銘柄です。全銘柄の検出から集計まで {verification['Seconds']:.1f} 秒。</p>
    <p>基準日の翌NYSE営業日始値で買い、購入日を含む1・3・5・10営業日目の終値で決済。片道0.1%の費用。損切り・利確水準は参考表示で、これらで自動決済した成績ではありません。MFE・MAEは費用前の期間中最大値・最小値です。</p>
    <p>タイプごとにイベントの初回検出を1件とし、連日検出を水増ししません。日次上位20件は別表に保存し、日々の同じ銘柄やタイプ重複を独立した投資と扱いません。株ごとに資金配分した実運用ポートフォリオではありません。</p>
    <p>SPY環境：終値&gt;SMA50かつSMA50の20日前比&gt;1%を上昇、終値&lt;SMA50かつ同&lt;−1%を下落、それ以外を横ばい・移行期。検出の除外条件には使いません。</p>
    <p>検証時のconfig SHA256：<code>{config_hash(config)}</code>。CIは暦上の20営業日ブロックを2,000回復元抽出、seed42。ゼロ件の日と同日の銘柄相関を含めています。</p>''')
    section('実装した検出条件', '''<p>共通条件：有効な252本以上の日足、株価10ドル以上、20日平均売買代金2,000万ドル以上、終値&gt;SMA200、SMA50&gt;SMA200。反発は必須にしません。RSI・MACD・RRは参考、RS63は順位だけに使います。</p>
    <div class="table"><table><tr><th>種類</th><th>起点・期間</th><th>調整と現在位置</th></tr><tr><td>浅い押し目</td><td>前20日高値（当日を除外、同値は最新）から2～6営業日</td><td>起点ATRの0.5～1.5倍の調整、EMA20 ≥ SMA50、終値はEMA20−0.5～＋1 ATR</td></tr><tr><td>深い押し目</td><td>同じ高値から5～15営業日</td><td>起点ATRの1.5～3倍の調整、終値はSMA50−0.75～＋1 ATR</td></tr><tr><td>ブレイク後リテスト</td><td>終値が前20日高値＋0.5 ATR以上に出た日から2～10営業日</td><td>直近3日に突破水準±0.5起点ATRへの接触、現在終値は突破水準−0.5～＋0.75起点ATR</td></tr></table></div>
    <p>浅い・深い押し目の調整深さは起点日で固定したATR、現在位置の帯は当日のATRを使います。リテストの帯はすべてブレイク日のATRです。</p>
    <p>起点のATR・突破水準は固定。終値が前日高値を超え支持水準以上なら「初動反発あり」、それ以外は「反発前・形成中」。どちらも候補として扱い、反発状態による順位加点はありません。複数タイプを兼ねる場合も1銘柄にまとめます。支持水準以上を優先し、RS63降順、平均売買代金降順、支持距離ATR昇順、銘柄コード昇順で最大20件です。</p>''')
    section('検出頻度・入れ替わり',table(type_freq)+table(groups)+f'<p>入れ替わり率＝今日の上位20件のうち前日にはなかった銘柄の割合。初日は集計外、ゼロ件の日は分母ゼロで未定義。Jaccard入れ替わり率の平均は {summary["MeanJaccardTurnoverPct"]:.1f}%です。タイプを兼ねる銘柄は頻度表では重複しますが、画面は銘柄単位で1件です。</p>')
    section('タイプ別成績（主評価：5営業日）',table(type5)+table(type_metrics)+table(pd.DataFrame(ci_rows))+table(sensitivity))
    section('順位規則の比較',table(selection_metrics)+'''<p>初回検出時の順位で区分しています。後日選ばれた時点を遡って「上位だった」と扱いません。日次比較は、まず銘柄を日内で等加重、次に日を等加重します。同日の候補が再登場するので、独立取引の件数ではありません。</p>'''+table(benchmarks)+'''<p>全トレンド銘柄は共通必須条件のみ、単純RS上位20は同じ母集団からRS63・売買代金・銘柄コード順で選びます。日次の成績はその日の選択群の短期成績であり、同時保有を合成した資産曲線ではありません。</p>''')
    section('同等のトレンド銘柄との比較',table(matching)+'''<p>同じ日の非候補からADV比1/3～3、ATR比1/1.5～1.5、RS63差10ポイント以内、50日線の20日変化率差3ポイント以内。4変数の正規化距離で近い5銘柄、最低3銘柄。選択時には将来の価格の有無を使いません。選んだ対照銘柄の将来値が欠ける場合、その比較は未完了にし、別銘柄へ差し替えません。同じ対照を複数イベントで使う依存性が残ります。</p><p>Differenceは候補−対照の損益（ポイント）。リテストは5日でわずかな正値ですが、この点推定だけで優位性とは判断できません。</p>''')
    section('年別・市場環境・状態別',table(metrics.loc[metrics.Cohort.isin(['first_event_Year','first_event_Regime','stage','first_event_Period'])&metrics.Horizon.eq(5),['Cohort','Value','Observations','Complete','Mean','Median','WinRate','PF','Excess']])+table(yearend))
    section('セクターの偏り（現在の分類による参考値）',f'''<p>Nasdaq取得日時 {escape(str(metadata.get('fetched_at_utc')))}。採用候補の最大セクター占有率は日平均 {sector_summary['mean_largest_sector_share_pct']:.1f}%、中央値 {sector_summary['median_largest_sector_share_pct']:.1f}%、平均HHI {sector_summary['mean_hhi']:.3f}。不明も分母に残し、その比率は {sector_summary['unknown_review_share_pct']:.2f}%です。</p><p><strong>現在の分類を過去の候補に当てた参考集計です。過去時点の分類・銘柄構成を復元した検証ではありません。</strong>分類は検出・順位付け・対照銘柄選択に使いません。時価総額の参考順位もNasdaqの全参考リスト {metadata.get('ranked_count',0):,} 銘柄が母数です。</p>'''+table(sector_counts))
    section('検証済みの実装',f'''<p>小規模12銘柄で先に検出と集計を実行。追加の独立参照チェック：移動平均・ATR・RSI {validation.get('IndicatorReferenceChecks','未実行')} 件、約定日と損益・MFE・MAE {validation.get('ExecutionReferenceChecks','未実行')} 件、未来の全行を切り落としたイベント照合 {validation.get('FutureSuffixEpisodeChecks','未実行')} 件。</p>
    <p>形成中→初動反発の遷移は {validation.get('FormingToReboundTransitions','未集計')} 件。履歴は独立保存し、非表示から再登場しても同じイベントIDを使います。検出不能な価格データは、候補なし・イベント終了の根拠に使いません。</p>
    <p>週足・Ver.1の検出、データ、履歴、公開HTMLと更新ワークフローは維持します。共通テストワークフローにはVer.2の対象ファイルとJSテストを追加しています。検出設定と本体はハッシュ照合で確認します。</p>''')
    section('ローカル試用と保存先', '''<p><a href="./">候補画面に戻る</a>。60営業日のローソク足・出来高・EMA20・SMA50、拡大で90営業日。タイプの絞り込みは選ばれた20件の範囲内です。将来のチャート・売買成績はこの画面に混ぜていません。</p>
    <p>◎・○・△・×、評価解除、自由記述メモを追記保存します。ローカルPythonサーバーではSQLite、公開用の静的画面では利用中のブラウザ内に保存します。JSONを書き出し・読み込みして端末間で移せます。自動同期はありません。評価を変えても検出・順位・客観成績は変わりません。</p>
    <p>主観評価：<code>output/pullback_v2/subjective/reviews.sqlite</code>。実データ観察：<code>output/pullback_v2/observations/live/</code>。前向き対象：<code>output/pullback_v2/forward/snapshots/</code>。客観成績：<code>output/pullback_v2/objective/forward/</code>。いずれも既存の履歴とは独立しています。</p>
    <pre>.venv-pullback\\Scripts\\python.exe pullback_v2_app.py serve --port 8770
.venv-pullback\\Scripts\\python.exe pullback_v2_app.py scan
.venv-pullback\\Scripts\\python.exe pullback_v2_app.py evaluate-forward</pre>
    <p>scanは米国市場終了後30分を過ぎた最新の確定営業日だけを受け付けます。取得成功95%以上・SPY正常・全ユニバース走査が揃わなければ最新表示を差し替えず、低品質の受領記録を別保存します。必要な履歴日数に満たない新規上場は、取得失敗とは別に扱います。TLS検証は有効です。</p>
    <p>仕様を固定した時刻より後の引けで、かつ翌営業日始値より前に受領した候補だけを前向き検証に採用します。コードやconfigが変われば別コホート。過去データ試験は前向き成績に入りません。126営業日＋最長10日の成績待ちを想定。ゼロ件の正常な日も観測日として記録します。独立した日次更新ワークフローをローカルで準備していますが、本番未反映です。</p>''')
    attempts=[json.loads(p.read_text(encoding='utf-8')) for p in (work/'observations/live').glob('*/*.json')]
    if attempts:
        latest=max(attempts,key=lambda x:x['generated_at_utc'])
        adoption='取得品質基準を満たし、最新の実データ表示に採用しました。' if latest['healthy'] else '取得品質基準に届かないため最新表示を差し替えていません。'
        section('最新データ取得の実測',f'''<p>試行の基準日 {latest['market_date']}（受領 {latest['generated_at_utc']}）。価格取得成功 {latest['price_present_count']:,} / {latest['universe_count']:,} 銘柄（{latest['price_present_rate']*100:.1f}%）、判定可能 {latest['quality_count']:,} 銘柄。{adoption}前向き成績への採否は、さらに固定日時・翌営業日の始値前の受領条件で決めます。</p><p>差分取得とキャッシュを使い、分割・不整合時は全期間を再取得します。取得元のレート制限は残るため、成功しない日は前回の正常結果を維持します。未取得の銘柄を「候補なし」に置き換えていません。TLS検証は有効で、有料データは導入していません。</p>''')
    section('残る制約と次の判断', '''<ul><li>現在の生存銘柄を使うため、上場廃止・合併された銘柄が欠けます。過去の指数構成も復元していません。</li><li>価格・分割・配当は取得時点のベンダー修正値です。同一窓内の比率は整合させていますが、当日に配信された価格の完全再現ではありません。</li><li>過去の決算予定は再現できません。今回の成績は決算回避を適用しない価格ベースの比較です。現在も不明は警告表示して残します。</li><li>2021～2023を条件決定、2024を開発確認、2025～2026を既知過去確認と区分。境界手前10営業日のラベルは期間別集計から除外。5年間を既に調べているため、後半を未使用の最終検証とは呼びません。</li><li>上位20件が選外より良いとは言えず、3タイプとも5日で明瞭な収益優位は未確認です。現状はチャート確認候補の選択という仮説段階です。</li><li>入れ替わりが多く、RS63優先は短期の値動きの大きい銘柄を上位に寄せる可能性があります。型ごとの質、継続して見る価値、確認の負担を◎○△×で蓄積してから、順位変更を別版で事前登録する余地があります。</li><li>主観評価が良いという理由だけで収益優位と扱いません。裁量評価と将来損益を結合する分析は、観察期間終了後に別途行います。</li></ul>''')
    if len(comparison): section('保存済みVer.1の比較資料', '<p>Ver.1は既存の保存結果を参照しています。対象群・決算の制約・タイプ定義が異なるため、単純な優劣判定には使いません。</p>'+table(comparison))
    html='''<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>日足Ver.2 ローカル試作・検証結果</title><style>body{background:#f4f6f4;color:#243a33;font:14px/1.9 system-ui,"Yu Gothic",sans-serif;margin:0}main{max-width:1160px;margin:auto;padding:30px 22px 70px}h1{font-size:27px;line-height:1.5}h2{font-size:20px;border-bottom:1px solid #c6d7cb;padding-bottom:8px;margin-top:35px}a{color:#176d53}section{margin-bottom:30px}.table{overflow:auto;background:white;border:1px solid #d5e1d9;margin:15px 0}table{border-collapse:collapse;font-size:12px;min-width:650px;width:100%}td,th{padding:8px 10px;border-bottom:1px solid #e2e9e4;text-align:right}td:first-child,th:first-child{text-align:left}th{background:#eaf1eb}code,pre{background:#e9efea;font-size:12px}code{word-break:break-all}pre{overflow:auto;padding:15px}.lead{border-left:4px solid #297c5a;padding:10px 18px;background:white}.note{color:#586f62;font-size:12px}</style></head><body><main><h1>日足スクリーナー Ver.2<br>ローカル試作・検証結果</h1><p class="note">作成：2026-12-03 JST · 本番未反映 · 条件の最適化なし</p><p class="lead">チャート確認用の独立試験版を実装。既存の週足・日足Ver.1は維持。結果を見て採用条件を変更せず、頻度・順位・成績を評価しました。</p>'''+''.join(paragraphs)+'</main></body></html>'
    (work/'report.html').write_text(html,encoding='utf-8')
    if (work/'ui').exists(): (work/'ui/report.html').write_text(html,encoding='utf-8')
    # A small public-to-local artifact manifest, without user review contents.
    write(work/'result_manifest.json',dict(config_hash=config_hash(config),run=str(run.relative_to(ROOT)),
        summary=summary,sector=sector_summary,verification=verification,scope='local_only',commit=False,push=False,published=False))
    print(json.dumps(sector_summary,ensure_ascii=False,indent=2)); print(work/'report.html')


if __name__=='__main__': main()
