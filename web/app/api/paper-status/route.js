export async function GET(){
 try{
  const api=(process.env.BUFFETTVALUE_API_URL||'http://127.0.0.1:8013').replace(/\/$/,'');
  const response=await fetch(api+'/v1/paper/status',{
   cache:'no-store',signal:AbortSignal.timeout(5000)
  });
  return Response.json(await response.json(),{status:response.status});
 }catch{
  return Response.json({mode:'RESEARCH_ONLY',paper_enabled:false,paper_eligible:false,
   initial_capital_eur:'500.00',cash_eur:null,equity_eur:null,positions:[],
   ineligibility_reasons:['API research indisponible; portefeuille PAPER non activé.']},
   {status:503});
 }
}
