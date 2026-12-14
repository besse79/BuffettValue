'use client';
import {useEffect,useState} from 'react';

const labels={
  FCF_MISSING:'Flux de trésorerie disponible absent', FCF_UNRESOLVED:'Flux de trésorerie non rapproché',
  SHARES_MISSING:'Nombre d’actions absent', SHARES_UNRESOLVED:'Nombre d’actions ambigu',
  DEBT_AGGREGATE_MISMATCH:'Écart entre le total et les composantes de dette',
  DEBT_UNMODELED_DEBT_COMPONENT:'Composante de dette non modélisée',
  DEBT_MISSING:'Dette absente', DEBT_UNRESOLVED:'Dette non rapprochée',
  NO_VERIFIED_QUOTE:'Cours absent', IDENTITY_CURRENCY_OR_SPLIT:'Identité, devise ou fractionnement à vérifier',
  QUOTE_NOT_OBSERVED:'Réception du cours non établie à la clôture',
  SEC_NOT_OBSERVED:'Comptes reçus après la séance ou le jour même',
  IDENTITY_NOT_DATED:'Validité historique de l’identité non démontrée',
  FCF_STALE:'Flux de trésorerie périmé', SHARES_STALE:'Nombre d’actions périmé', DEBT_STALE:'Dette périmée',
  FCF_PROVENANCE:'Dépôt du flux incomplet', SHARES_PROVENANCE:'Dépôt du nombre d’actions incomplet',
  DEBT_PROVENANCE:'Dépôt de dette incomplet',
  operating_margin:'Marge opérationnelle',net_margin:'Marge nette',fcf_margin:'Marge FCF',
  roe:'ROE',roic:'ROIC',cash_conversion:'Conversion du bénéfice',revenue_growth:'Croissance du revenu',
  fcf_resilience:'Résilience FCF'
};
const names={VALUED:'DCF standard',REVIEWED:'DCF après revue de dette',EXCLUDED:'DCF indisponible'};
const describe=items=>items.map(key=>labels[key]||key).join(' · ')||'Aucun';

export default function Coverage(){
  const [report,setReport]=useState(null);
  const [filter,setFilter]=useState('');
  const [category,setCategory]=useState('');
  const [limit,setLimit]=useState(8);
  useEffect(()=>{
    const controller=new AbortController();
    fetch('/api/coverage',{cache:'no-store',signal:controller.signal})
      .then(response=>response.ok?response.json():false)
      .then(data=>{if(!controller.signal.aborted)setReport(data)})
      .catch(()=>{if(!controller.signal.aborted)setReport(false)});
    return ()=>controller.abort();
  },[]);
  const query=filter.trim().toUpperCase();
  const rows=(report?.issuers||[]).filter(row=>
    (!category||row.status===category)&&
    (row.symbols.some(symbol=>symbol.includes(query))||String(row.cik).includes(query)));
  return <section aria-labelledby="coverage-title" className="coverage">
    <h2 id="coverage-title">Couverture par émetteur</h2>
    {!report?<p>{report===null?'Chargement de l’archive…':'Archive absente ou incohérente. Aucune couverture publiée.'}</p>:<>
      <p>Archive de recherche du <strong>{report.session}</strong> · {report.issuer_count} émetteurs.
        Les résultats sont historiques. Ils ne déclenchent aucun ordre.</p>
      <div className="metrics">
        <article>DCF standard<strong>{report.standard_count}</strong></article>
        <article>Après revue de dette<strong>+{report.reviewed_count}</strong></article>
        <article>Avec réception locale vérifiée<strong>{report.receipt_count}</strong></article>
      </div>
      <div className="fields">
        <label>Rechercher un symbole ou CIK<input type="search" value={filter}
          onChange={event=>{setFilter(event.target.value);setLimit(8)}}/></label>
        <label>Calcul de recherche<select value={category}
          onChange={event=>{setCategory(event.target.value);setLimit(8)}}>
          <option value="">Tous les émetteurs</option>
          {Object.entries(names).map(([key,name])=><option key={key} value={key}>{name}</option>)}
        </select></label>
      </div>
      <p role="status">{rows.length} résultat{rows.length===1?'':'s'}</p>
      {rows.slice(0,limit).map(row=><article key={row.cik}>
        <h3>{row.symbols.join(' / ')} · CIK {row.cik}</h3>
        <p>{names[row.status]} · comptes reçus le {row.observed.slice(0,10)} UTC</p>
        <p>Obstacles avant revue · {describe(row.blockers)}</p>
        <p>Indicateurs annuels manquants · {describe(row.missing)}</p>
        <p>Contrôles de réception · {describe(row.receipt_blockers)}</p>
      </article>)}
      {rows.length>limit&&<button type="button" onClick={()=>setLimit(limit+12)}>Afficher la suite</button>}
    </>}
  </section>
}
