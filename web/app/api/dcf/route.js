export async function POST(request){
 try{
 const body=await request.json();
 const path=body.cik?'/v1/dcf/sec-market':body.sec_document?'/v1/dcf/sec':body.instrument_id?'/v1/dcf/market':'/v1/dcf';
 const api=(process.env.BUFFETTVALUE_API_URL||'http://127.0.0.1:8013').replace(/\/$/,'');
 const response=await fetch(api+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),cache:'no-store',signal:AbortSignal.timeout(60000)});
 return Response.json(await response.json(),{status:response.status});
 }catch{return Response.json({detail:'API BuffettValue indisponible'},{status:503});}
}
