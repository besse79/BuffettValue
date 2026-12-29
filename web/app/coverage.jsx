'use client';
import {useEffect,useState} from 'react';
import ResearchWindows from './research-windows';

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
const reasons={
  AVAILABLE:'Disponible',NO_PERIOD:'Période absente',AMBIGUOUS_PERIOD:'Périodes concurrentes',
  MISSING_FACT:'Donnée requise absente',CONFLICT:'Montants ou dépôts concurrents',
  OTHER_FILING:'Dépôts différents',INVALID_DENOMINATOR:'Base du ratio invalide',
  UNRESOLVED_FCF:'Flux non vérifié',NO_PRIOR_PERIOD:'Comparatif non établi',
  UNRESOLVED_EQUITY:'Capitaux propres non utilisables',
  UNRESOLVED_TAX_OR_CAPITAL:'Impôt ou capital investi non vérifié',
  UNVERIFIED_FILING:'Dépôt non vérifié',INVALID_PERIOD_OR_UNIT:'Période ou unité incohérente'
};
const scopes={annual:'Exercice',quarter:'Trimestre'};
const scenarios={pessimistic:'Pessimiste',central:'Central',optimistic:'Optimiste'};

function Matrix({matrix}){
  return <details><summary>Disponibilité par indicateur</summary>
    {Object.entries(scopes).map(([scope,title])=><div key={scope}>
      <h4>{title} · {matrix[scope].period_end||'Clôture inconnue'}</h4>
      <dl className="research-grid">{Object.entries(matrix[scope].status).map(([key,status])=>
        <div key={key}><dt>{labels[key]}</dt><dd>{reasons[status]}</dd></div>)}</dl>
    </div>)}
  </details>
}
const names={VALUED:'DCF standard',REVIEWED:'DCF après revue de dette',EXCLUDED:'DCF indisponible'};
const describe=items=>items.map(key=>labels[key]||key).join(' · ')||'Aucun';

export default function Coverage(){
  const [report,setReport]=useState(null);
  const [archive,setArchive]=useState(null);
  useEffect(()=>{
    fetch('/api/dcf-archive',{cache:'no-store'}).then(r=>r.ok?r.json():null)
      .then(setArchive).catch(()=>setArchive(null));
  },[]);
  const historical=report?.issuers?.filter(r=>['VALUED','REVIEWED'].includes(r.status))||[];
  const matched=historical.map(r=>r.symbols.filter(s=>archive?.historical?.includes(s)));
  const coherent=archive&&archive.session===report?.session&&matched.every(m=>m.length===1)
    &&new Set(matched.flat()).size===historical.length&&historical.length===archive.historical.length;
  const [filter,setFilter]=useState('');
  const [category,setCategory]=useState('');
  const [indicator,setIndicator]=useState('');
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
    (!category||(category==='BOUNDED'?row.debt_ceiling_below_margin:row.status===category))&&
    (!indicator||row.missing.includes(indicator))&&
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
      {coherent?<details><summary>{historical.length+archive.additional.length} DCF dont {historical.length} historiques</summary>
        <p>Complément de recherche distinct de la couverture API · {archive.additional.join(', ')}</p>
        <p>Empreinte CSV <code style={{overflowWrap:'anywhere'}}>{archive.source}</code></p>
      </details>:<p>Complément DCF N/D · archive vérifiée de la même séance requise</p>}
      {report.backtest&&<ResearchWindows archive={report.backtest}/>}
      {report.indicator_counts&&<details>
        <summary>Couverture des indicateurs · {report.issuer_count} émetteurs</summary>
        <p>Chaque ratio utilise ses propres données dans un même dépôt. Les calculs peuvent rester possibles même si la DCF est exclue.</p>
        <dl className="research-grid">
          {Object.entries(report.indicator_counts).flatMap(([scope,items])=>
            Object.entries(items).map(([key,count])=><div key={scope+key}>
              <dt>{scopes[scope]} · {labels[key]}</dt><dd>{count} / {report.issuer_count}</dd>
            </div>))}
        </dl>
      </details>}
      <div className="fields">
        <label>Rechercher un symbole ou CIK<input type="search" value={filter}
          onChange={event=>{setFilter(event.target.value);setLimit(8)}}/></label>
        <label>Calcul de recherche<select value={category}
          onChange={event=>{setCategory(event.target.value);setLimit(8)}}>
          <option value="">Tous les émetteurs</option>
          {Object.entries(names).map(([key,name])=><option key={key} value={key}>{name}</option>)}
          {report.sensitivity_count>0&&<option value="BOUNDED">Sensibilité de dette ({report.sensitivity_count})</option>}
        </select></label>
        {report.indicator_counts&&<label>Indicateur annuel manquant<select value={indicator}
          onChange={event=>{setIndicator(event.target.value);setLimit(8)}}>
          <option value="">Tous les indicateurs</option>
          {Object.keys(report.indicator_counts.annual).map(k=><option key={k} value={k}>{labels[k]}</option>)}
        </select></label>}
      </div>
      <p role="status">{rows.length} résultat{rows.length===1?'':'s'}</p>
      {rows.slice(0,limit).map(row=><article key={row.cik}>
        <h3>{row.symbols.join(' / ')} · CIK {row.cik}</h3>
        <p>{names[row.status]} · comptes reçus le {row.observed.slice(0,10)} UTC</p>
        <p>Obstacles avant revue · {describe(row.blockers)}</p>
        <p>Indicateurs annuels manquants · {describe(row.missing)}</p>
        <p>Contrôles de réception · {describe(row.receipt_blockers)}</p>
        {row.matrix&&<Matrix matrix={row.matrix}/>}
        {row.debt_ceiling_below_margin&&<details>
          <summary>Sensibilité à la dette · DCF exclue</summary>
          <p>Fourchette exploratoire de dette nette. La marge de sécurité est testée au plafond de valeur.
            Aucune conclusion d’admission.</p>
          {Object.entries(scenarios).map(([key,title])=><p key={key}>{title} · {
            row.debt_ceiling_below_margin[key]?'Sous 25 % même au plafond':'Seuil non exclu au plafond'
          }</p>)}
        </details>}
      </article>)}
      {rows.length>limit&&<button type="button" onClick={()=>setLimit(limit+12)}>Afficher la suite</button>}
    </>}
  </section>
}
