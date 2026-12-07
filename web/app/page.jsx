'use client';
import {useEffect,useState} from 'react';

const initial={
  free_cash_flow:1000000000, growth:.05, discount:.1, terminal_growth:.02,
  years:10, net_debt:2000000000, shares:500000000, price:25
};
const labels={
  free_cash_flow:'Flux de trésorerie libre (USD)',
  growth:'Croissance (0,05 = 5 %)',
  discount:'Actualisation',
  terminal_growth:'Croissance terminale',
  years:'Horizon (années)',
  net_debt:'Dette nette (USD)',
  shares:'Nombre de titres',
  price:'Cours manuel'
};

export default function Page(){
  const [a,setA]=useState(initial);
  const [sec,setSec]=useState(null);
  const [cik,setCik]=useState('');
  const [id,setId]=useState('');
  const [currency,setCurrency]=useState('USD');
  const [result,setResult]=useState(null);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [paperStatus,setPaperStatus]=useState(null);
  const automatic=Boolean(cik.trim());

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
    try{
      let payload;
      if(automatic){
        payload={
          cik:Number(cik), instrument_id:id, currency,
          growth:Number(a.growth), discount:Number(a.discount),
          terminal_growth:Number(a.terminal_growth), years:Number(a.years)
        };
      }else if(sec){
        const {free_cash_flow,shares,...assumptions}=a;
        payload={...assumptions,sec_document:JSON.parse(await sec.text())};
      }else if(id){
        payload={instrument_id:id,currency,assumptions:a};
      }else{
        payload=a;
      }
      const response=await fetch('/api/dcf',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(payload)
      });
      const data=await response.json();
      if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail));
      setResult(data);
    }catch(err){setError(err.message)}finally{setBusy(false)}
  }

  const visibleFields=automatic
    ? ['growth','discount','terminal_growth','years']
    : Object.keys(a).filter(k=>!sec||!['free_cash_flow','shares'].includes(k));

  return <main>
    <header>
      <h1>BuffettValue</h1>
      <p>Analyse fondamentale · simulation de recherche uniquement</p>
    </header>
    <section>
      <h2>Valorisation DCF</h2>
      <p className="notice">
        Les données MKD restent staged_unverified. Le calcul est réservé à la recherche;
        il n’autorise aucun ordre PAPER ou réel.
      </p>
      <form onSubmit={submit}>
        <fieldset>
          <legend>SEC et marché</legend>
          <label>CIK SEC pour récupérer Company Facts automatiquement
            <input inputMode="numeric" pattern="[0-9]{1,10}" value={cik}
              onChange={e=>setCik(e.target.value)} placeholder="ex. 320193"/>
          </label>
          <label>Identifiant instrument MKD
            <input value={id} onChange={e=>setId(e.target.value)}
              placeholder="UUID MKD" required={automatic}/>
          </label>
          <label>Devise du cours MKD
            <select value={currency} onChange={e=>setCurrency(e.target.value)}
              disabled={Boolean(sec)}>
              <option>USD</option><option>EUR</option>
            </select>
          </label>
          {!automatic&&<label>Fichier SEC Company Facts (facultatif)
            <input type="file" accept=".json,application/json"
              onChange={e=>setSec(e.target.files[0]??null)}/>
          </label>}
        </fieldset>
        <fieldset>
          <legend>{automatic?'Hypothèses de projection':'Entrées DCF'}</legend>
          <div className="fields">
            {visibleFields.map(k=><label key={k}>{labels[k]}
              <input required type="number" step={k==='years'?1:'any'}
                value={a[k]}
                onChange={e=>setA({...a,[k]:e.target.value===''?'':Number(e.target.value)})}/>
            </label>)}
          </div>
        </fieldset>
        <button disabled={busy||(automatic&&!id.trim())}>
          {busy?'Chargement des sources…':automatic?'Récupérer SEC + valoriser avec MKD':'Calculer'}
        </button>
      </form>
      {automatic&&<p>Le CIK et l’identifiant MKD doivent désigner la même société. L’application ne déduit pas leur correspondance.</p>}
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
