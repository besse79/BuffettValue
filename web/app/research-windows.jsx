'use client';
import {useState} from 'react';

const decimal = x => x.toLocaleString('fr-FR',{minimumFractionDigits:2,maximumFractionDigits:2});
const amount = x => decimal(x)+' €';
const percent = x => decimal(100*x)+' %';
const metrics = [
  ['Brut','gross_return',percent],['Net','net_return',percent],['SPY en euros','spy_eur',percent],
  ['Capital final','equity_eur',amount],['Baisse maximale','max_drawdown',percent],
  ['Net annualisé','annualized_return',percent],['Sharpe','sharpe',decimal],['Sortino','sortino',decimal],
  ['Facteur de profit','profit_factor',decimal],['Transactions','transactions',String],
  ['Positions clôturées','closed_trades',String],['Taux de réussite','win_rate',percent],
  ['Exposition moyenne','average_exposure',percent],['Rotation cumulée','turnover',percent],
  ['Détention moyenne en séances','average_holding_sessions',decimal],
  ['Coûts cumulés','total_cost_eur',amount],['Commissions','fees_eur',amount],
  ['Glissement','slippage_eur',amount],['Change','fx_cost_eur',amount],
  ['Dividendes bruts','dividends_eur',amount]
];

export default function ResearchWindows({archive}){
  const [period,setPeriod]=useState('12');
  const [sizing,setSizing]=useState('fractional');
  const sample=archive.windows[period];
  const values=sample&&{...sample[sizing],spy_eur:sample.spy_eur};
  return <details className="windows">
    <summary>Simulations exploratoires · portefeuille indépendant de 500 €</summary>
    <p>Les dates de réception et les compositions historiques ne sont pas toutes vérifiées.
      Aucune validation hors échantillon. Les résultats restent hors du portefeuille PAPER.</p>
    <div className="fields">
      <label>Horizon simulé<select value={period} onChange={event=>setPeriod(event.target.value)}>
        {[1,3,6,12,24].map(n=><option key={n} value={n}>{n} mois</option>)}
        <option value="full">Tout l’historique</option>
      </select></label>
      <label>Quantités simulées<select value={sizing} onChange={event=>setSizing(event.target.value)}>
        <option value="fractional">Fractionnées</option>
        <option value="whole">Entières</option>
      </select></label>
    </div>
    {!sample?<p>Historique insuffisant pour cet horizon.</p>:<>
      <p>Du {values.start} au {values.end}. Le brut et le net utilisent les mêmes transactions.
        SPY inclut les dividendes convertis en euros. Les durées et les gains réalisés portent sur les positions clôturées.</p>
      <dl className="research-grid">
        {metrics.map(([label,key,format])=><div key={key}>
          <dt>{label}</dt><dd>{values[key]==null?'Non calculable':format(values[key])}</dd>
        </div>)}
      </dl>
    </>}
  </details>
}
