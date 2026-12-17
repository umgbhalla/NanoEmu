// Loopback only. Serve only QEMU's panel scanout and a tightly limited input API.
const fs=require('fs'),http=require('http'),net=require('net');
module.exports=function(q){
let url,sock,ready=false,stopped=false,paused=false,last=Date.now(),frame=0,rgb,seen=[],held=false,closed=false,buf='',nextId=0;
function send(execute,args={}){if(sock?.writable)sock.write(JSON.stringify({execute,arguments:args,id:++nextId})+'\n')}
function connect(){if(closed)return;sock=net.createConnection('qmp.sock');sock.on('error',()=>{});sock.on('close',()=>{ready=false;if(!closed)setTimeout(connect,300)});sock.on('data',d=>{buf+=d;let lines=buf.split('\n');buf=lines.pop();for(let line of lines){let msg;try{msg=JSON.parse(line)}catch{continue}if(msg.QMP){send('qmp_capabilities');continue}if(msg.error)console.log('Monitor:',msg.error.desc);if(msg.id&&!msg.error)ready=true}})}
function pause(on){if(!ready||paused===on)return;if(!q.kill(on?'SIGSTOP':'SIGCONT'))return;paused=on;last=Date.now()}
function control(op,x,y){last=Date.now();if(op==='pause'){pause(!paused);return}if(paused)pause(false);if(op==='home'){send('send-key',{keys:[{type:'qcode',data:'h'}],'hold-time':130});return}if(!['down','move','up'].includes(op)||![x,y].every(Number.isFinite))return;
let axis=(axis,v)=>({type:'abs',data:{axis,value:Math.max(0,Math.min(32767,Math.round(v*32767)))}}),events=[axis('x',x),axis('y',y)];if(op!=='move'){held=op==='down';events.push({type:'btn',data:{button:'left',down:held}})}send('input-send-event',{events})}
const html=fs.readFileSync(__dirname+'/viewer.html');
const server=http.createServer((req,res)=>{if('http://'+req.headers.host!==url||req.headers.origin&&req.headers.origin!==url||!['same-origin','none',undefined].includes(req.headers['sec-fetch-site'])){res.writeHead(403);return res.end()}
res.setHeader('Cache-Control','no-store');res.setHeader('X-Frame-Options','DENY');res.setHeader('Content-Security-Policy',"default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'");if(req.url==='/'&&req.method==='GET'){res.setHeader('Content-Type','text/html; charset=utf-8');return res.end(html)}
if(/^\/frame\/\d+$/.test(req.url)&&req.method==='GET'){res.setHeader('X-State',closed?'Stopped':paused?'Paused':!ready||!frame?'Starting':'Running');res.setHeader('X-Frame',frame);if(!rgb||req.url==='/frame/'+frame){res.writeHead(204);return res.end()}res.setHeader('Content-Type','application/octet-stream');return res.end(rgb)}
if(req.method==='POST'&&req.headers.origin===url&&req.headers['x-nano']==='input'&&ready&&!closed){let [,op,x,y]=req.url.split('/');control(op,+x,+y);res.writeHead(204);return res.end()}res.writeHead(404);res.end()});
server.listen(0,'127.0.0.1',()=>{url='http://127.0.0.1:'+server.address().port;console.log('Live panel:',url+'/');fs.writeFileSync('viewer-url.txt',url+'/\n');connect()});
q.resumeForExit=()=>{if(paused)pause(false)};
const tick=setInterval(()=>{if(!paused&&ready&&frame>1&&Date.now()-last>35000&&!process.env.NO_PAUSE)pause(true);if(held&&Date.now()-last>3000)control('up',.5,.5);if(!fs.existsSync('frames'))return;
const entries=fs.readdirSync('frames').filter(f=>/^screen-\d+\.ppm$/.test(f)).sort((a,b)=>a.length-b.length||a.localeCompare(b));if(!entries.length)return;const file=entries.at(-1),id=Number(file.slice(7,-4));if(id<=frame)return;if(frame<2&&id>1)last=Date.now();const b=fs.readFileSync('frames/'+file);if(b.length!==311055||b.subarray(0,15).toString()!=='P6\n240 432\n255\n')return;rgb=b.subarray(15);frame=id;if(!process.env.KEEP_FRAMES)for(const f of entries.slice(0,-90))fs.unlinkSync('frames/'+f);
},42);
q.on('close',()=>{closed=true;clearInterval(tick);sock?.destroy();server.close()});
}
