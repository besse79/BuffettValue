import {readFile} from 'node:fs/promises'
import {createHash} from 'node:crypto'
export const dynamic='force-dynamic'
export async function GET(){
  const headers={'Cache-Control':'private, no-store'}
  try{
    const bytes=await readFile(process.env.TF_B_DCF)
    if(createHash('sha256').update(bytes).digest('hex')!==process.env.TF_B_DCF_SHA256)throw Error()
    const {session,historical,additional,source}=JSON.parse(bytes)
    const symbols=[...historical,...additional]
    if(!Array.isArray(historical)||!Array.isArray(additional)||!historical.length||
      !symbols.every(s=>typeof s==='string'&&/^[A-Z0-9.-]{1,16}$/.test(s))||
      new Set(symbols).size!==symbols.length||!/^[a-f0-9]{64}$/.test(source))throw Error()
    return Response.json({session,historical,additional,source},{headers})
  }catch{
    return Response.json({status:'UNAVAILABLE'},{headers,status:503})
  }
}
