import {marketFor,records,paris} from './ledger.mjs';

export default function Ledger({status}){
  const trades=records(status);
  return <div className="ledger">
    <h3>Positions ouvertes</h3>
    {!status.positions?.length && <p>{status.cash_eur==null?'État indisponible':'Aucune position ouverte'}</p>}
    {(status.positions??[]).map(p=>{
      const m=marketFor(p);
      return <article key={p.instrument_id}>
        <strong>{m?.symbol??'Symbole non confirmé'} {m?.mic}</strong>
        <p>{p.quantity} titres · Entrée {p.entry_price} {p.currency}</p>
        <p>Stop {p.stop_price??'—'} {p.currency}</p>
        <p>Ouverture le {paris(p.opened_at)} (Paris)</p>
        {m && <p>Séance du cours {m.market_date} · Observé le {paris(m.observed_at)} (Paris)</p>}
        <details><summary>Identifiant et provenance</summary>{p.instrument_id}<p>{p.warning}</p></details>
      </article>;
    })}
    <h3>Historique des exécutions récentes</h3>
    {!trades.length && <p>Aucune exécution dans les cycles disponibles.</p>}
    {trades.map((t,i)=><article key={t.signal_key||i}>
      <strong>{({BUY:'Achat',SELL:'Vente'})[t.side]??t.side} · {t.symbol||'Symbole non confirmé'}</strong>
      <p>{t.quantity} titres · Frais {t.fill?.fee_eur??'—'} EUR</p>
      <p>Séance {t.execution_date??'—'} · Cycle PAPER du {t.cycle}</p>
      <p>Liquidités après opération {t.fill?.cash_eur??'—'} EUR</p>
    </article>)}
    <h3>Derniers cycles</h3>
  </div>;
}
