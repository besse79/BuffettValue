'use client';
import {useEffect,useState} from 'react';

const initial={growth:'',discount:'',terminal_growth:'',years:''};
const labels={
  growth:'Croissance future hypothétique (ex. 5 %)',
  discount:'Taux d’actualisation (ex. 10 %)',
  terminal_growth:'Croissance terminale hypothétique (ex. 2 %)',
  years:'Horizon de projection (années)'
};
const percent=(value)=>typeof value==='number'&&Number.isFinite(value)
  ?`${(100*value).toFixed(2)} %`:'Non disponible';

export default function Page(){
  const [a,setA]=useState(initial);
  const [cik,setCik]=useState('');
  const [id,setId]=useState('');
  const [currency,setCurrency]=useState('USD');
  const [result,setResult]=useState(null);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [paperStatus,setPaperStatus]=useState(null);

  useEffect(()=>{
    let active=true;
    fetch('/api/paper-status',{cache:'no-store'})
      .then(response=>response.json())
      .then(data=>{if(active)setPaperStatus(data)})
      .catch(()=>{if(active)setPaperStatus({mode:'RESEARCH_ONLY',paper_enabled:false,
        initial_capital_eur:'500.00',positions:[],
        ineligibility_reasons:['API de statut indisponible; portefeuille non activé.']})});
    return ()=>{active=false};
  },[]);

  async function submit(e){
    e.preventDefault(); setBusy(true); setError(''); setResult(null);
    if(!cik.trim()||!id.trim()){
      setError('Un CIK SEC et un UUID MKD sont requis pour obtenir des données sourcées.');
      setBusy(false); return;
    }
    try{
      const payload={
        cik:Number(cik), instrument_id:id, currency,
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
          <legend>Données SEC et MKD vérifiables</legend>
          <label>CIK SEC<input inputMode="numeric" pattern="[0-9]{1,10}" value={cik}
            onChange={e=>setCik(e.target.value)} placeholder="Identifiant SEC" required/></label>
          <label>UUID de l’instrument MKD<input value={id} onChange={e=>setId(e.target.value)}
            placeholder="UUID MKD" required/></label>
          <label>Devise du cours MKD<select value={currency} onChange={e=>setCurrency(e.target.value)}>
            <option>USD</option><option>EUR</option>
          </select></label>
          <p>Les flux de trésorerie, la dette, le nombre d’actions et le cours proviennent de SEC et MKD.
            Le CIK et l’UUID doivent correspondre à la même entreprise.</p>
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
        <button disabled={busy||!cik.trim()||!id.trim()}>
          {busy?'Chargement des sources…':'Récupérer SEC + cours MKD et valoriser'}
        </button>
      </form>
      <p>Le CIK SEC et l’UUID MKD doivent désigner la même société. L’application ne déduit pas leur correspondance.</p>
      {error&&<p role="alert">{error}</p>}
    </section>
    {result&&<section>
      <h2>Résultats</h2>
      <div className="metrics">
        <article>Valeur intrinsèque<strong>{Number(result.intrinsic_per_share).toFixed(2)} {result.currency||'USD'}</strong></article>
        <article>Marge de sécurité<strong>{result.margin_of_safety==null?'Indisponible':(100*result.margin_of_safety).toFixed(2)+' %'}</strong></article>
        {result.intrinsic_eur!=null&&<article>Valeur intrinsèque<strong>{Number(result.intrinsic_eur).toFixed(2)} €</strong></article>}
      </div>
      {result.sec&&<p>{result.sec.entity_name} · FCF SEC au {result.sec.fcf.period_end}
        · dépôts {result.sec.fcf.operating_filed}/{result.sec.fcf.capex_filed}
        · accession {result.sec.fcf.accession||'non fourni'}
        {result.sec.net_debt&&' · dette nette publiée le '+result.sec.net_debt.filed}</p>}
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
          · cutoff point-in-time : {result.fundamental_quality.as_of}</p>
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
            <article>ROE<strong>{percent(result.fundamental_quality.latest.roe)}</strong></article>
          </div>
        </>:<p>Ratios non calculés : {result.fundamental_quality.reason||'faits SEC incomplets ou non concordants'}.</p>}
        <p>Résilience FCF : {result.fundamental_quality.fcf_resilience?.score==null
          ?`non disponible (${result.fundamental_quality.fcf_resilience?.reason||'historique insuffisant'})`
          :`${result.fundamental_quality.fcf_resilience.score}/${result.fundamental_quality.fcf_resilience.max_score}`}
          · description de recherche uniquement; aucun signal ni ordre n’est généré.</p>
      </section>}
    </section>}
    <section aria-live="polite">
      <h2>Portefeuille PAPER · recherche uniquement</h2>
      {!paperStatus?<p>Chargement du statut…</p>:<>
        <p>Mode : {paperStatus.mode} · capital initial : {paperStatus.initial_capital_eur} EUR</p>
        <p>Liquidités : {paperStatus.cash_eur==null?'non disponibles':paperStatus.cash_eur+' EUR'}
          · valeur : {paperStatus.equity_eur==null?'non disponible':paperStatus.equity_eur+' EUR'}
          · positions : {paperStatus.positions?.length??0}
        </p>
        <p>Éligibilité PAPER : non · ordres réels : impossibles</p>
        <ul>{(paperStatus.ineligibility_reasons||[]).map((reason,index)=>
          <li key={index}>{reason}</li>)}</ul>
        <p>{paperStatus.data_notice||'Le moteur de simulation reste inactif.'}</p>
      </>}
    </section>
  </main>;
}
