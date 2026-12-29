'use client';
import Ledger from './ledger.jsx';
import Coverage from './coverage';
import {useEffect,useState} from 'react';

const initial={growth:'',discount:'',terminal_growth:'',years:''};
const labels={
  growth:'Croissance future hypothétique (0,05 pour 5 %)',
  discount:'Taux d’actualisation (0,10 pour 10 %)',
  terminal_growth:'Croissance terminale hypothétique (0,02 pour 2 %)',
  years:'Horizon de projection (années)'
};
const percent=(value)=>typeof value==='number'&&Number.isFinite(value)
  ?`${(100*value).toFixed(2)} %`:'Non disponible';

export default function Page(){
  const [a,setA]=useState(initial);
  const [ticker,setTicker]=useState('');
  const [identity,setIdentity]=useState(null);
  const [identityError,setIdentityError]=useState('');
  const [identityBusy,setIdentityBusy]=useState(false);
  const [result,setResult]=useState(null);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [daily,setDaily]=useState(null);
  useEffect(()=>{
    fetch('/api/daily',{cache:'no-store'}).then(r=>r.ok?r.json():null)
      .then(d=>setDaily(d?.latest_daily_scan?d:null)).catch(()=>setDaily(null));
  },[]);
  const [paperStatus,setPaperStatus]=useState(null);

  useEffect(()=>{
    let active=true;
    fetch('/api/paper-status',{cache:'no-store'})
      .then(response=>{if(!response.ok)throw Error();return response.json()})
      .then(data=>{if(active)setPaperStatus(data)})
      .catch(()=>{if(active)setPaperStatus({mode:'N/D',
        ineligibility_reasons:['API de statut indisponible; portefeuille non activé.']})});
    return ()=>{active=false};
  },[]);

  async function resolveTicker(){
    setIdentityBusy(true);setIdentityError('');setIdentity(null);setResult(null);
    try{
      const response=await fetch('/api/identity',{method:'POST',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({ticker}),cache:'no-store'});
      const data=await response.json();
      if(!response.ok)throw Error(data.detail||'Résolution SEC/MKD refusée');
      setIdentity(data);
    }catch(err){setIdentityError(err.message)}finally{setIdentityBusy(false)}
  }

  async function submit(e){
    e.preventDefault(); setBusy(true); setError(''); setResult(null);
    if(!identity){
      setError('Résolvez d’abord le ticker dans SEC et MKD.');
      setBusy(false); return;
    }
    try{
      const payload={
        cik:identity.cik, instrument_id:identity.instrument_id, currency:identity.currency,
        growth:Number(a.growth), discount:Number(a.discount),
        terminal_growth:Number(a.terminal_growth), years:Number(a.years)
      };
      const response=await fetch('/api/dcf',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(payload)
      });
      const data=await response.json();
      if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail));
      setResult(data);
    }catch(err){setError(err.message)}finally{setBusy(false)}
  }

  const visibleFields=['growth','discount','terminal_growth','years'];

  return <main>
    <header>
      <h1>BuffettValue</h1>
      <p>Analyse fondamentale · simulation de recherche uniquement</p>
    </header>
    <section>
      <h2>Valorisation DCF</h2>
      <p className="notice">
        Aucun résultat n’est calculé sans Company Facts SEC et cours MKD accompagnés de leur provenance.
        Les observations MKD restent staged_unverified; cette recherche ne les certifie pas et n’autorise aucun ordre.
      </p>
      <form onSubmit={submit}>
        <fieldset>
          <legend>Résolution d’identité SEC et MKD</legend>
          <label>Ticker<input value={ticker} onChange={e=>{setTicker(e.target.value.toUpperCase());setIdentity(null);setResult(null);setIdentityError('')}}
            placeholder="AAPL" maxLength={24} required/></label>
          <button type="button" disabled={identityBusy||!ticker.trim()} onClick={()=>void resolveTicker()}>
            {identityBusy?'Vérification des référentiels…':'Résoudre dans SEC et MKD'}
          </button>
          {identityError&&<p role="alert">{identityError}</p>}
          {identity&&<p role="status">Identité rapprochée : {identity.sec_name} · SEC CIK {identity.cik} ·
            {identity.exchange}/{identity.mic} · MKD {identity.mkd_name} · {identity.currency} ·
            validée au {identity.as_of}. Aucune éligibilité financière n’est déduite.</p>}
          <p>Les flux de trésorerie, la dette, le nombre d’actions et le cours proviennent de SEC et MKD.
            La résolution est exacte et échoue en cas d’ambiguïté ou de nom discordant.</p>
        </fieldset>
        <fieldset>
          <legend>Hypothèses de projection</legend>
          <div className="fields">
            {visibleFields.map(k=><label key={k}>{labels[k]}
              <input required type="number" step={k==='years'?1:'any'} min={k==='years'?1:undefined}
                value={a[k]}
                onChange={e=>setA({...a,[k]:e.target.value})}/>
            </label>)}
          </div>
        </fieldset>
        <button disabled={busy||!identity}>
          {busy?'Chargement des sources…':'Récupérer SEC + cours MKD et valoriser'}
        </button>
      </form>
      <p>Le rattachement ticker–CIK–MIC–UUID MKD est affiché avant le calcul et ne peut pas produire un signal ou un ordre.</p>
      {error&&<p role="alert">{error}</p>}
    </section>
    {result&&<section>
      <h2>Résultats</h2>
      <div className="metrics">
        <article>Valeur intrinsèque<strong>{Number(result.intrinsic_per_share).toFixed(2)} {result.currency||'USD'}</strong></article>
        <article>Marge de sécurité<strong>{result.margin_of_safety==null?'Indisponible':(100*result.margin_of_safety).toFixed(2)+' %'}</strong></article>
        {result.intrinsic_eur!=null&&<article>Valeur intrinsèque<strong>{Number(result.intrinsic_eur).toFixed(2)} €</strong></article>}
      </div>
      {result.research_sensitivity&&<section aria-labelledby="sensitivity-title">
        <h3 id="sensitivity-title">Sensibilité sur dix ans</h3>
        <p>Les trois scénarios de recherche utilisent des hypothèses fixes, indépendantes du formulaire.
          La marge est calculée sur le même cours. Aucun scénario ne déclenche un ordre.</p>
        <div className="metrics">
          {Object.entries({pessimistic:'Pessimiste',central:'Central',optimistic:'Optimiste'}).map(([key,label])=>{
            const scenario=result.research_sensitivity.results[key];
            const [growth,discount,terminal]=result.research_sensitivity.assumptions[key];
            return <article key={key}>{label}
              <strong>{scenario.intrinsic_per_share.toFixed(2)} USD</strong>
              <p>Marge de sécurité · {percent(scenario.margin_of_safety)}</p>
              <p>Croissance {percent(growth)} · actualisation {percent(discount)}
                · croissance terminale {percent(terminal)}</p>
            </article>
          })}
        </div>
      </section>}
      {result.sec_receipt&&<p>Première réception locale de cette version SEC le {result.sec_receipt.observed_at}.
        Les dates de dépôt ne prouvent pas sa disponibilité locale antérieure.</p>}
      {result.sec&&<p>{result.sec.entity_name} · FCF SEC au {result.sec.fcf.period_end}
        · dépôts {result.sec.fcf.operating_filed}/{result.sec.fcf.capex_filed}
        · accession {result.sec.fcf.accession||'non fourni'}
        {result.sec.net_debt&&' · dette nette publiée le '+result.sec.net_debt.filed}</p>}
      {result.sec?.net_debt?.value_usd!=null&&<p>
        Dette nette SEC : {new Intl.NumberFormat('fr-FR',{maximumFractionDigits:0}).format(result.sec.net_debt.value_usd)} USD
        · période {result.sec.net_debt.period_end}
        · dépôt {result.sec.net_debt.filed}
        · accession {result.sec.net_debt.accession||'non fourni'}
      </p>}
      <p>Prix : {result.price_source||'hypothèses manuelles'}
        {result.price_eur!=null&&' · '+Number(result.price_eur).toFixed(2)+' EUR'}
        {result.price_provider&&' · fournisseur '+result.price_provider}
        {result.price_date&&' · séance '+result.price_date}
        {result.price_quality&&' · qualité '+result.price_quality}
        {result.published_at&&' · publié '+result.published_at}
        {result.first_available_at&&' · disponible '+result.first_available_at}
        {result.observed_at&&' · observé '+result.observed_at}</p>
      <p>Fondamentaux : {result.fundamentals_source||'hypothèses utilisateur'}
        {result.fundamentals_as_of&&' · cutoff '+result.fundamentals_as_of}
        · PAPER éligible : non</p>
      {result.fundamental_quality&&<section aria-labelledby="fundamental-quality-title">
        <h3 id="fundamental-quality-title">Qualité des fondamentaux SEC</h3>
        <p>État : {result.fundamental_quality.status} · source : {result.fundamental_quality.source}
          · dépôts retenus jusqu’au {result.fundamental_quality.as_of}</p>
        {result.fundamental_quality.latest?<>
          <p>Période : {result.fundamental_quality.latest.period_start} au {result.fundamental_quality.latest.period_end}
            · déposé le {result.fundamental_quality.latest.filed}
            · accession SEC {result.fundamental_quality.latest.accession}
            · provenance complète : {result.fundamental_quality.latest.provenance_complete?'oui':'non'}</p>
          <div className="metrics" aria-label="Ratios issus des faits SEC">
            <article>Marge opérationnelle<strong>{percent(result.fundamental_quality.latest.operating_margin)}</strong></article>
            <article>Marge nette<strong>{percent(result.fundamental_quality.latest.net_margin)}</strong></article>
            <article>Marge FCF<strong>{percent(result.fundamental_quality.latest.fcf_margin)}</strong></article>
            <article>Croissance du revenu<strong>{percent(result.fundamental_quality.latest.revenue_growth)}</strong></article>
            <article>ROIC<strong>{percent(result.fundamental_quality.latest.roic)}</strong></article>
            <article>Flux opérationnel sur bénéfice net<strong>{percent(result.fundamental_quality.latest.cash_conversion)}</strong></article>
            <article>ROE<strong>{percent(result.fundamental_quality.latest.roe)}</strong></article>
          </div>
        </>:<p>Ratios non calculés : {result.fundamental_quality.reason||'faits SEC incomplets ou non concordants'}.</p>}
        {result.fundamental_quality.quarterly&&<p>
          Trimestre autonome du {result.fundamental_quality.quarterly.period_start} au {result.fundamental_quality.quarterly.period_end}
          · marge opérationnelle {percent(result.fundamental_quality.quarterly.operating_margin)}
          · marge nette {percent(result.fundamental_quality.quarterly.net_margin)}
          · dépôt {result.fundamental_quality.quarterly.accession}
        </p>}
        <p>Résilience FCF : {result.fundamental_quality.fcf_resilience?.score==null
          ?`non disponible (${result.fundamental_quality.fcf_resilience?.reason||'historique insuffisant'})`
          :`${result.fundamental_quality.fcf_resilience.score}/${result.fundamental_quality.fcf_resilience.max_score}`}
          · description de recherche uniquement; aucun signal ni ordre n’est généré.</p>
      </section>}
    </section>}
    <section aria-live="polite">
      <h2>Dernière recherche quotidienne</h2>
      {daily?<p>{daily.latest_daily_scan.as_of} · {daily.latest_daily_scan.status} · {daily.latest_daily_scan.excluded_count??'N/D'} exclusions · {daily.blockers?.join(' · ')}</p>:<p>Recherche N/D · statut quotidien requis</p>}
      <h2>Portefeuille PAPER · {paperStatus?.paper_enabled ? 'simulation autorisée' : paperStatus ? (paperStatus.mode==='N/D'?'état indisponible':'recherche uniquement') : 'vérification'}</h2>
      {!paperStatus?<p>Chargement du statut…</p>:<>
        <p>Mode : {paperStatus.mode} · capital initial : {paperStatus.initial_capital_eur??'N/D'} EUR</p>
        <p>Liquidités : {paperStatus.cash_eur==null?'non disponibles':paperStatus.cash_eur+' EUR'}
          · valeur : {paperStatus.equity_eur==null?'non disponible':paperStatus.equity_eur+' EUR'}
          · positions : {paperStatus.positions?.length??'N/D'}
        </p>
        <p>Ordres réels désactivés · consultation en lecture seule</p>
        <p>Transactions enregistrées · {paperStatus.trade_count ?? '—'}</p>
        <p>Valorisation du registre · {paperStatus.last_valuation?.date??'N/D'}</p>
        {paperStatus.ledger_status==='AVAILABLE'?<Ledger status={paperStatus}/>:<p>Registre N/D · API requise</p>}
        {paperStatus.recent_signals?.map(s=><p key={s.signal_key}>{s.payload?.signal_at??s.updated_at} · {s.payload?.symbol} · {s.side} · {s.status} · {s.reason??'Motif N/D'}</p>)}
        {(paperStatus.recent_cycles||[]).slice(0,5).map(c=><article key={c.cycle_date}>
          <strong>{c.cycle_date} · {c.result?.status}</strong>
          <p>{c.result?.candidate_count ?? '—'} candidats · {c.result?.fills?.length ?? '—'} exécutions · {c.result?.pending_count ?? '—'} en attente</p>
          {c.result?.candidate_count===0 && <p>Aucun signal DCF qualifié.</p>}
        </article>)}
        <ul>{(paperStatus.ineligibility_reasons||[]).map((reason,index)=>
          <li key={index}>{reason}</li>)}</ul>
        <p>{paperStatus.data_notice||'Consultation seule.'}</p>
      </>}
    </section>
    <Coverage/>
  </main>;
}
