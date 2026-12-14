export async function GET(){
  try{
    const api=(process.env.BUFFETTVALUE_API_URL||'http://127.0.0.1:8013').replace(/\/$/,'');
    const response=await fetch(api+'/v1/research/coverage',{
      cache:'no-store',signal:AbortSignal.timeout(8000)
    });
    if(response.ok)return Response.json(await response.json(),{headers:{'Cache-Control':'no-store'}});
  }catch{}
  return Response.json({status:'UNAVAILABLE'},{status:503});
}
