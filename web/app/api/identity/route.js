export async function POST(request){
 try{
  const body=await request.json();
  const api=(process.env.BUFFETTVALUE_API_URL||'http://127.0.0.1:8013').replace(/\/$/,'');
  const response=await fetch(api+'/v1/identity/resolve',{
   method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify(body),cache:'no-store',signal:AbortSignal.timeout(30000)
  });
  return Response.json(await response.json(),{status:response.status});
 }catch{
  return Response.json({detail:'Résolution SEC/MKD indisponible'},{status:503});
 }
}
