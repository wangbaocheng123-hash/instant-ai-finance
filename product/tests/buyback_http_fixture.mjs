// Explicit test process only. All source content and amounts are synthetic.
import http from 'node:http';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const [root,directory,seedFile,portText]=process.argv.slice(2);
const load=name=>import(pathToFileURL(path.join(root,'mcp',name)).href);
const {createZijinBuybackIntake}=await load('zijin-buyback-intake.mjs');
const {parseBuybackPages}=await load('zijin-buyback-sources.mjs');
const {assertDirectInstantAIRequest,isDirectLoopbackRequest}=await load('instant-ai-event-signal-service.mjs');
const now=new Date('2026-12-01T01:00:00Z');
const url='https://www.zjky.cn/upload/file/2026/11/30/'+'a'.repeat(32)+'.pdf';
const html=`紫金矿业 <a href="${new URL(url).pathname}" title="（H股）翌日披露报表"><span>2026 / 11 / 30</span></a>`;
const report='紫金矿业 601899 購回報告 證券代號 601899 交易日 2026年11月30日 100 於上海證券交易所 RMB 13 RMB 12 RMB 1250 合共購回股份總數 100 合共付出的價格總額 (元) RMB 1250 本公司日期為2026年11月19日並已在聯交所披露易網站披露的公告所載詳情並無重大變動。';
const service=createZijinBuybackIntake({directory,seedFile,readPublic:async value=>Buffer.from(value.endsWith('.pdf')?'synthetic':html),
  parsePdf:async (_bytes,filing)=>parseBuybackPages([[{text:report}]],filing)});
const server=http.createServer(async(req,res)=>{
 try{
  let body;
  if(req.method==='GET'&&req.url==='/api/v1/watch-events')body={zijinBuybackIngestion:isDirectLoopbackRequest(req)?await service.assignment({now}):undefined};
  else if(req.method==='GET'&&req.url==='/view')body=await service.view({now});
  else if(req.method==='POST'&&req.url==='/api/v1/integrations/instant-ai/buybacks'){
   assertDirectInstantAIRequest(req);const chunks=[];let bytes=0;
   for await(const chunk of req){bytes+=chunk.length;if(bytes>8192)throw Error('test body too large');chunks.push(chunk);}
   body=await service.receive(JSON.parse(Buffer.concat(chunks)),{now});
  }else{res.writeHead(404).end();return;}
  res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify(body));
 }catch(error){res.writeHead(error.statusCode||500,{'Content-Type':'application/json'}).end(JSON.stringify({error:error.code||'fixture_error'}));}
});
server.listen(Number(portText),'127.0.0.1');
