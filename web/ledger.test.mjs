import {test} from 'node:test';
import assert from 'node:assert/strict';
import {marketFor,records,paris} from './app/ledger.mjs';

const market={instrument_id:'a',currency:'USD',symbol:'TEST',mic:'XNAS',signal_key:'one'};
const position={instrument_id:'a',currency:'USD',evidence:{market}};
const signal={side:'BUY',status:'EXECUTED',signal_key:'one',payload:market};
const fill={side:'BUY',signal_key:'one',fill:{fee_eur:'0.01234567'}};
const status={positions:[position],recent_signals:[signal],recent_cycles:[{cycle_date:'2026-01-03',result:{fills:[fill]}}]};

test('identity requires matching instrument and currency',()=>{
  assert.equal(marketFor(position),market);
  assert.equal(marketFor({...position,currency:'EUR'}),undefined);
  assert.equal(marketFor({...position,instrument_id:'b'}),undefined);
});
test('recent fills use their own key and preserve fee precision',()=>{
  assert.equal(records(status)[0].symbol,'TEST');
  assert.equal(records(status)[0].fill.fee_eur,'0.01234567');
  assert.equal(records({...status,positions:[]})[0].symbol,'TEST');
  assert.equal(records({...status,positions:[],recent_signals:[{...signal,signal_key:'two'}]})[0].symbol,undefined);
  assert.equal(records({...status,recent_signals:[{...signal,payload:{...market,symbol:'OTHER'}}]})[0].symbol,null);
});
test('Paris day can differ from UTC day',()=>{
  assert.match(paris('2026-01-02T23:30:00Z'),/03.01.2026/);
  assert.equal(paris(null),'—');
});
