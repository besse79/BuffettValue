export async function POST(request){
 try{
 const body=await request.json();
 const market=Boolean(body.instrument_id);
 const response=await fetch('http://127.0.0.1:8013/v1/dcf'+(body.sec_document?'/sec':market?'/market':''),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),cache:'no-store',signal:AbortSignal.timeout(20000)});
 return Response.json(await response.json(),{status:response.status});
 }catch{return Response.json({detail:'API BuffettValue indisponible'},{status:503});}
}