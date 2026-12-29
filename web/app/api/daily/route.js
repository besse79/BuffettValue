export async function GET(){
 try{
  const api=(process.env.BUFFETTVALUE_API_URL||'http://127.0.0.1:8013').replace(/\/$/,'');
  const r=await fetch(api+'/v1/research/daily/status',{cache:'no-store',signal:AbortSignal.timeout(5000)});
  if(r.ok)return Response.json(await r.json());
 }catch{}
 return Response.json({status:'UNAVAILABLE'},{status:503});
}
