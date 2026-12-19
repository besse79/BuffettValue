export function marketFor(p){
  const m=p.evidence?.market;
  if(m?.instrument_id && m.instrument_id===p.instrument_id && m.currency && m.currency===p.currency && m.symbol) return m;
}

export function records(status){
  return (status.recent_cycles??[]).flatMap(c=>(c.result?.fills??[]).map(f=>{
    const candidates=(status.recent_signals??[]).filter(s=>f.signal_key && s.signal_key===f.signal_key &&
      s.side===f.side && s.status==='EXECUTED');
    const signal=candidates.length===1 ? candidates[0].payload : null;
    const matches=(status.positions??[]).map(marketFor).filter(m=>f.side==='BUY' && f.signal_key &&
      m?.signal_key===f.signal_key);
    const m=matches.length===1 ? matches[0] : null;
    const conflict=m && signal && ['instrument_id','currency','symbol','mic'].some(k=>signal[k]!==m[k]);
    const symbol=conflict ? null : m?.symbol || signal?.symbol;
    return {...f,symbol,cycle:c.cycle_date};
  }));
}

export function paris(instant){
  if(!instant || !Number.isFinite(Date.parse(instant))) return '—';
  return new Intl.DateTimeFormat('fr-FR',{dateStyle:'short',timeStyle:'medium',timeZone:'Europe/Paris'}).format(new Date(instant));
}
