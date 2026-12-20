// NanoEmu v1.3.0, 39A10023 ONLY. Run: node boot.cjs /path/to/qemu-system-arm /path/to/NI-firmware.bin /path/to/Firmware.MSE /path/to/bootrom-vrom.bin
const net=require('net'),fs=require('fs'),{spawn,spawnSync}=require('child_process'),path=require('path'),crypto=require('crypto');
if(process.argv.length!==6) throw Error('Usage: node boot.cjs QEMU CAPTURE Firmware.MSE bootrom-vrom.bin');
const [Q,capPath,fwPath,romPath]=process.argv.slice(2).map(p=>path.resolve(p));
const filesDir=process.env.NANO7_FILES ? path.resolve(process.env.NANO7_FILES) : '';
fs.accessSync(Q,fs.constants.X_OK);
const fixture=JSON.parse(fs.readFileSync(path.resolve(__dirname,process.env.NANO7_FIXTURE||'fixture.json'),'utf8'));
function input(file,hash){const b=fs.readFileSync(file);
if(crypto.createHash('sha256').update(b).digest('hex')!==hash)throw Error('Wrong build or wrong input: '+file);
return b}
const cap=input(capPath,fixture.inputs.cap);
const fw=input(fwPath,fixture.inputs.fw);
const rom=input(romPath,fixture.inputs.rom);
const dir=fs.mkdtempSync(path.resolve('nano7-run-'));process.chdir(dir); console.log('Test directory:',dir);
const name='boot',sock='local-'+process.pid+'.sock';
const legacyDisk=process.env.LEGACY_DISK==='1';
if(legacyDisk&&filesDir)throw Error('NANO7_FILES requires the assisted block image');
const probeCodecPio=process.env.CODEC_PIO_PROBE==='1';
const rtc=process.env.NANO7_RTC||'snapshot';
if(!/^(?:local|host|snapshot|[0-9]+)$/.test(rtc))throw Error('NANO7_RTC must be local, host, snapshot, or Unix seconds');
fs.copyFileSync(process.env.RESET?path.resolve(__dirname,process.env.RESET):path.join(__dirname,'reset.txt'),'fat.txt');
fs.mkdirSync('trial-state');
const patched=Buffer.from(cap);
cap.copy(patched,0x409e86,0x1836928,0x1836932);
for(const [dst,src,n] of [[0x215600,0x18368d0,8],[0x215684,0x18368e0,8],[0x4a27f6,0x1836908,12],[0x4a9adc,0x18368f0,8]]) cap.copy(patched,dst,src,src+n);
// Thumb literal at 0x084a9ae2, aligned pc+4 = 0x084a9ae4.
if(cap.readUInt32LE(0x4a9c5c)!==cap.readUInt32LE(0x1836900))throw Error('clock literal');
patched.writeUInt16LE(0x4800|((0x4a9c5c-0x4a9ae4)/4),0x4a9ae2);
// NanoApps hb_silver_uitask.h and silver_resident.c, stock Thumb targets.
for(const [slot,target] of [[0x7cba1c,0x085b49ad],[0x7cbb64,0x081c4505],[0x7cbb6c,0x082ae8dd],[0x7ab8a4,0x081e0a03]])patched.writeUInt32LE(target,slot);
// The emulator kit has a relocatable NanoApps bootstrap. Install only
// for a private scenario run, after restoring stock UI handlers above.
if(process.env.NANO7_CI_BOOTSTRAP==='1'){
  const folder=path.join(__dirname,'nanoapps-bootstrap');
  const meta=JSON.parse(fs.readFileSync(path.join(folder,'meta.json'),'utf8'));
  const data=fs.readFileSync(path.join(folder,'disk_bootstrap.relocated.bin'));
  const offset=meta.base-0x08000000;
  if(!Number.isInteger(offset)||offset<0||offset+data.length>patched.length)
    throw Error('Invalid NanoApps bootstrap placement');
  data.copy(patched,offset);
  for(const [slot,key] of [[0x7cbb6c,'wait_action'],[0x7cbb64,'wait_raw'],[0x7ab8a4,'wait_template']]){
    const handler=meta[key];
    if(!Number.isInteger(handler)||handler<0||handler>=data.length)
      throw Error('Invalid NanoApps bootstrap handler');
    patched.writeUInt32LE((meta.base+handler)|1,slot);
  }
}
// The captured NanoApps resident replaced the Home triple-click entry with
// an absolute branch into its private heap code. Restore the stock routing
// to Accessibility before starting a fresh heap. The stock tail is intact.
const homeTripleOffset=0x241750;
const capturedHomeTriple=Buffer.from(fixture.homeTriple.expected,'hex');
const restoredHomeTriple=Buffer.from(fixture.homeTriple.restore,'hex');
if(capturedHomeTriple.length!==20||restoredHomeTriple.length!==10)throw Error('Invalid Home triple-click fixture');
if(!patched.subarray(homeTripleOffset,homeTripleOffset+capturedHomeTriple.length).equals(capturedHomeTriple)){
  throw Error('Unexpected Home triple-click handler');
}
// push {r4,lr}; bl 0x083f4dfc; cbz r0,0x08241764; ldr r1,[r0]
restoredHomeTriple.copy(patched,homeTripleOffset);
cap.copy(patched,0x970740,0xab2170,0xab2170+0x3a20);
// During assisted startup, TCClock can process a clock update before its
// notification receiver exists. The cache is already updated at this
// point. Skip only the null receiver; keep the normal virtual callback.
for(const [off,before,after] of [
  [0x4a05ec,0x6801,0xb130], // cbz r0, 0x084a05fc
  [0x4a05ee,0x4c09,0x6801], // ldr r1, [r0]
  [0x4a05f6,0x4621,0x4907], // ldr r1, [pc, #28] (TCClock)
]){
  if(patched.readUInt16LE(off)!==before)throw Error('TCClock notification code changed');
  patched.writeUInt16LE(after,off);
}
if(!legacyDisk){
  // Thumb: load the mailbox address, write r1/r2/r3, submit, read status.
  // All three entry points are word aligned in 39A10023.
  for(const [entry,op] of [[0x85503e0,1],[0x855048c,2],[0x8550694,3]]){
    // Optional timed reads. Poll status 2 until the guest deadline, keeping
    // IRQs and the voice clock live. Space polls by 255 subs/bne pairs to avoid an MMIO exit each iteration.
    const code=op===2 && Number(process.env.NANO7_READ_US)>0
      ? [0x4807,0x6041,0x6082,0x60c3,0x2102,0x6001,0x6801,0x2902,0xd103,0x22ff,0x3a01,0xd1fd,0xe7f8,0x4608,0x4770,0xbf00]
      : [0x4803,0x6041,0x6082,0x60c3,0x2100|op,0x6001,0x6800,0x4770];
    for(const [i,insn] of code.entries())patched.writeUInt16LE(insn,entry-0x8000000+2*i);
    patched.writeUInt32LE(0x38a00f00,entry-0x8000000+2*code.length);
  }
  if(process.env.NANO7_REPLAY && process.env.NANO7_FILE_US){
    // Model the per-FOBJ_READ cost even on cache hits. Time is charged once
    // per OS read, separately from the assisted 4 KiB media transfers.
    const us=Number(process.env.NANO7_FILE_US), entry=0x41cddc, stub=0x5505c0;
    if(!Number.isInteger(us)||us<1||us>10000)throw Error('Invalid FOBJ read delay');
    if(patched.readUInt32LE(entry)!==0x2400b538)throw Error('Unexpected FOBJ_READ prologue');
    // Push the original frame, preserve temporaries, wait on the free-running
    // microsecond counter with wrap-safe subtraction, restore, resume at +4.
    patched.writeUInt32LE(0xbbf0f133,entry); // b.w 0x085505c0
    [0xb538,0xb423,0x4c06,0x4d07,0x6820,0x21ff,0x3901,0xd1fd,
     0x6821,0x1a09,0x42a9,0xd3f8,0xbc23,0x2400,0xf6cc,0xbc00].forEach(
      (v,i)=>patched.writeUInt16LE(v,stub+2*i));
    patched.writeUInt32LE(0x3c700084,stub+32);
    patched.writeUInt32LE(us,stub+36);
  }
  if(process.env.NANO7_HEAP_LIMIT){
    // Clamp the largest-block query on the assisted guest after RAOPEN.
    // Reuse the replaced read routine's tail. The app and loader stay intact.
    if(patched.readUInt32LE(0xcbc8)!==0xbd089800)throw Error('Unexpected heap epilogue');
    patched.writeUInt32LE(0xb4eaf143,0xcbc8); // b.w 0x085505a0
    // ldr r0,[sp]; read limit; cmp; it hi; movhi r0,r1; pop {r3,pc}
    [0x9800,0x4903,0x6809,0x4288,0xbf88,0x4608,0xbd08,0].forEach(
      (v,i)=>patched.writeUInt16LE(v,0x5505a0+2*i));
    patched.writeUInt32LE(0x38a00f10,0x5505b0);
  }
  if(process.env.NANO7_SFX==='1'){
    // 39A10023 only. Borrow the unreachable body of the replaced disk read
    // for a Thumb shim and synthetic voice (0x085504e0..0x0855055f).
    const play=0x41828c, stub=0x5504b0;
    if(patched.subarray(play,play+8).toString('hex')!=='2de9ff5f06460068')
      throw Error('Unexpected SFXPlayer::play prologue');
    // push {r0,r2}; submit r1 to the I2S mailbox; restore arguments;
    // if accepted, return. Otherwise replay the prologue and jump back.
    [0xb405,0x4806,0x6001,0x6802,0x2a00,0xbc05,0xd000,0x4770,
     0xe92d,0x5fff,0x4606,0x6800,0xf8df,0xf004].forEach((v,i)=>patched.writeUInt16LE(v,stub+2*i));
    patched.writeUInt32LE(0x3ca00ff0,stub+28);
    patched.writeUInt32LE(0x08418295,stub+32);
    patched.writeUInt32LE(0xf000f8df,play); // ldr.w pc,[pc]
    patched.writeUInt32LE(0x08000001+stub,play+4);
    patched.fill(0,0x5504e0,0x550560);
  }
  for(const entry of [0x8550444,0x8550664]){
    patched.writeUInt16LE(0x2000,entry-0x8000000);
    patched.writeUInt16LE(0x4770,entry-0x8000000+2);
  }
}
if(rtc==='local'){
  // RetailOS adds this cached PMU offset to the hardware counter at boot.
  patched.writeUInt32LE(0,0x90c0c0);
  // Seed the cached time-of-day so it agrees with the local RTC on boot.
  const now=new Date(), off=0xa6b7fc;
  const year=now.getFullYear(), month=now.getMonth(), day=now.getDate();
  const dayOfYear=(Date.UTC(year,month,day)-Date.UTC(year,0,1))/86400000;
  patched.writeUInt16LE(year,off);
  patched.set([month+1,day],off+2);
  patched.writeUInt16LE(dayOfYear,off+4);
  patched.set([0,0,now.getHours(),now.getMinutes(),now.getSeconds()],off+6);
}
fs.writeFileSync('prefix.bin',patched);
fs.writeFileSync('bootrom-vrom.bin',rom);
fs.writeFileSync('iram-region.bin',cap.subarray(0xab2170,0xab2170+0x30000));
const args=['-M','nano7,os-image=prefix.bin,entry=0x0800002c,cpsr=0xd3,bootrom=bootrom-vrom.bin,iram-image=iram-region.bin,os-zero=0x08918220:0x08909134,os-zero-file=fat.txt,state-dir=trial-state,disp-dump=frames,pcsample-ms=400','-display',process.env.SCREEN||'none','-qmp','unix:qmp.sock,server=on,wait=off','-serial','none','-nic','none','-monitor','none','-no-reboot','-qtest','stdio','-qtest-log','/dev/null','-d','in_asm,int','-D',name+'.trace','-device','loader,addr=0x38a00c08,data=0,data-len=4','-device','loader,addr=0x38a00c6c,data=16,data-len=4','-device','loader,addr=0x3c50001c,data=0x2001ffff,data-len=4','-device','loader,addr=0x3b000fe0,data=0x30,data-len=4','-device','loader,addr=0x3b000fe4,data=9,data-len=4','-icount','shift=0,sleep=off','-S','-gdb','unix:'+sock+',server=on,wait=off'];
if(rtc!=='snapshot')args[1]+=',rtc='+rtc;
const ram=new Map(),hex=x=>x.toString(16),le=x=>{let b=Buffer.alloc(4);
b.writeUInt32LE(x>>>0);
return b};
const top=0x3b9aca,base=0xc040;
// Virtual disk: read firmware at 0x40, empty FAT32 at 0xc040, overlay writes in RAM.
function page(n){if(ram.has(n))return ram.get(n);
let b=Buffer.alloc(4096);
if(n===0)cap.copy(b,446,0x171a280+446,0x171a280+512);else if(n>=64&&n<base){let p=(n-64)*4096;
if(p<fw.length)fw.copy(b,0,p,p+4096)}
else if(n===base){b[446]=128;b[450]=12;
b.writeUInt32LE(63,454);
b.writeUInt32LE(top-base-64,458);
b.writeUInt16LE(0xaa55,510)}
else if(n===base+63||n===base+69){cap.copy(b,0,0x76c170,0x76c370);
b.writeUInt16LE(4096,11);b[13]=4;
b.writeUInt16LE(32,14);
b.writeUInt32LE(63,28);
b.writeUInt32LE(top-base-64,32);
b.writeUInt32LE(942,36);
b.writeUInt32LE(2,44);
b.write('IPOD       ',71);
b.writeUInt16LE(0xaa55,510)}
else if(n===base+64||n===base+70){b.writeUInt32LE(0x41615252);
b.writeUInt32LE(0x61417272,484);
b.writeUInt32LE(0xffffffff,488);
b.writeUInt32LE(3,492);
b.writeUInt16LE(0xaa55,510)}
else if(n===base+95||n===base+95+942){b.writeUInt32LE(0xffffff8);
b.writeUInt32LE(0xfffffff,4);
b.writeUInt32LE(0xfffffff,8)}return b}
if(!legacyDisk){
  const image='retail-disk.raw', bookBase=process.env.NANO7_BOOK_BASE;
  function populate(file,folder){
    const importer=path.resolve(__dirname,'../../emulator/tools/disk_import.py');
    const result=spawnSync('python3',[importer,file,'--tree',folder,'--write-image','--dir','/',
      '--part-block',String(base+63)],{stdio:'inherit'});
    if(result.error)throw result.error;
    if(result.status!==0)throw Error('Could not stage files on the guest FAT32 volume');
  }
  if(!bookBase||!fs.existsSync(bookBase)){
    const fd=fs.openSync(image,'wx+',0o600);
    const write=(data,lba)=>{
      if(fs.writeSync(fd,data,0,data.length,lba*4096)!==data.length)throw Error('Short write building private block image');
    };
    try{
      fs.ftruncateSync(fd,top*4096);
      write(fw,64);
      for(const lba of [0,base,base+63,base+69,base+64,base+70,base+95,base+95+942])write(page(lba),lba);
    }finally{fs.closeSync(fd)}
    if(bookBase){
      populate(image,path.resolve(__dirname,'book'));
      fs.renameSync(image,bookBase);
      console.log('Created book base',bookBase);
    }
  }
  if(bookBase){
    if(fs.statSync(bookBase).size!==top*4096)throw Error('Unexpected book volume length');
    const clone=path.resolve(__dirname,'../../emulator/tools/readalong_clone.py');
    const result=spawnSync('python3',[clone,bookBase,image],{stdio:'inherit'});
    if(result.error)throw result.error;
    if(result.status!==0)throw Error('Book cache needs clonefile or reflink support');
    console.log('Cloned book base',bookBase);
  }
  if(filesDir&&fs.readdirSync(filesDir).some(name=>name!=='.DS_Store'&&!name.startsWith('._')))
    populate(image,filesDir);
  args[1]+=',retail-disk='+image;
}
if(process.env.DINT)args[args.indexOf("-d")+1]=process.env.DINT;else if(!process.env.TRACE)args.splice(args.indexOf("-d"),4);
if(process.env.NO_WEB && !process.env.NANO7_LCD_AUDIT && !process.env.KEEP_FRAMES)
  args[1]=args[1].replace(',disp-dump=frames','');
if(process.env.HOST_AUDIO && process.env.HOST_AUDIO!=='0'){
  args[1]+=',audiodev=nano7-host';
  args.push('-audiodev','coreaudio,id=nano7-host');
}
if(process.env.PCM)args[1]+=',audio-out='+path.resolve(__dirname,process.env.PCM).replaceAll(',',',,');
if(process.env.BUTTONS)args[1]+=",buttons="+process.env.BUTTONS;
if(!process.env.FAST)args[args.indexOf("shift=0,sleep=off")]="shift=0,sleep=on";
if(process.env.ICOUNT==='off')args.splice(args.indexOf("-icount"),2);
else if(process.env.ICOUNT)args[args.indexOf("-icount")+1]=process.env.ICOUNT;
const q=spawn(Q,args,{stdio:['pipe','pipe','pipe']});
q.on('error',error=>{console.error(error);process.exitCode=1});
let save,log='',sent=0,alive=true,bytes=0,calls={},stream='';
const stop=()=>{q.resumeForExit?.();q.kill('SIGTERM')};
const timer=Number(process.env.MS)>0?setTimeout(stop,Number(process.env.MS)):null;
if(!process.env.NO_WEB)require('./view.cjs')(q);
process.on('SIGINT',stop);process.on('SIGTERM',stop);
q.stdout.on('data',()=>{});
q.stdin.on('error',()=>{});
const errorLog=fs.createWriteStream(name+'.err',{mode:0o600});
let unfinished='';
q.stderr.on('data',d=>{
errorLog.write(d);
log+=d;
if(log.length>40000)log=log.slice(-20000);
const lines=(unfinished+d).split('\n');
unfinished=lines.pop();
for(const line of lines){
if(line.includes('GO 0x00000800') && sent++<2)q.stdin.write('writel 0x38a00004 0x40000000\n');
if(/nano7-(lcd|touch|ui).*|shutdown cause:|guest reboot:|assertion failed/i.test(line))console.log(line);
if(line.includes('guest reboot:')){process.exitCode=1;stop()}
}});
q.on('close',(code,signal)=>{alive=false;clearTimeout(timer);
errorLog.end();
if(code && !process.exitCode)process.exitCode=code;
if(signal && !process.exitCode)process.exitCode=1;
console.log('QEMU exit:',signal||code);
console.log('IO',calls,bytes,log.split('\n').filter(l=>/stack 0x|error:|guest reboot|nano7-(disp|lcd).*summary|nano7-pc/.test(l)).slice(-7));
if(log.length<950)console.log(log);
if(fs.existsSync(sock))fs.unlinkSync(sock);
if(fs.existsSync('boot.trace')){let trace=fs.readFileSync('boot.trace','utf8'),prior=trace.split(/Taking exception [34] /)[0];
console.log('SVC',prior.match(/\[SVC\]/g)?.length,'IRQ',prior.match(/\[IRQ\]/g)?.length,'Last guest blocks',prior.match(/^0x[0-9a-f]+/gm)?.slice(-12));
console.log('First fault:',trace.match(/Taking exception [34] [^\n]+[\s\S]{0,135}/)?.[0]||'none in trace')}});
// Local QEMU GDB remote protocol. No TCP listener.
async function main(){while(!fs.existsSync(sock)&&alive)await new Promise(r=>setTimeout(r,5));
if(!alive)return;
let socket=net.createConnection(sock),answer;
socket.on('error',e=>{if(e.code!=='EPIPE')console.log(e.message);
stop()});
socket.on('data',d=>{stream+=d.toString();
let m=stream.match(/\$([^#]*)#../);
if(m){stream=stream.slice(m.index+m[0].length);
socket.write('+');answer(m[1])}});function cmd(v){return new Promise(ok=>{answer=ok;
socket.write('$'+v+'#'+hex([...v].reduce((a,c)=>a+c.charCodeAt(0),0)&255).padStart(2,'0'))})}async function ok(c){let r=await cmd(c);
if(r!=='OK')throw Error(c.slice(0,42)+' -> '+r)}async function write(a,b){for(let i=0;i<b.length;i+=1536){let d=b.subarray(i,i+1536);
await ok('M'+hex(a+i)+','+hex(d.length)+':'+d.toString('hex'))}}
console.log('paused',await cmd('?'));
const diskBreakpoints=legacyDisk?[0x8550444,0x8550664,0x85503e0,0x855048c,0x8550694]:[];
let pts=('813f574,8080bb8,82f390c,'+(process.env.PTS||'')).split(',').filter(Boolean).map(x=>parseInt(x,16));for(let a of [...pts,...diskBreakpoints,0x8001190,0x080fe3a0])await ok('Z0,'+hex(a)+',2');
if(probeCodecPio)await ok('Z0,8429ffe,2');
if(process.env.WATCH)for(let w of process.env.WATCH.split(','))console.log('watch',w,await cmd('Z2,'+w+',4'));
while(alive){let reason=await cmd('c');
if(reason==='W00')return;
if(!reason.startsWith('T')&&!reason.startsWith('S'))throw Error(reason);
let buf=Buffer.from(await cmd('g'),'hex'),reg=i=>buf.readUInt32LE(4*i);
let pc=reg(15),lr=reg(14),n=reg(1),count=reg(2),addr=reg(3);if(/watch/.test(reason)){let r=[...Array(17)].map((_,i)=>hex(buf.readUInt32LE(4*i)));console.log('WATCH',reason.match(/watch:([0-9a-f]+)/)[1],'now',await cmd('m'+reason.match(/watch:([0-9a-f]+)/)[1]+',4'),'regs',r.join(' '));continue}

calls[hex(pc)]=(calls[hex(pc)]||0)+1;
// Diagnostic for 39A10023. Select the real driver's polled branch once
// during the first SPI0 codec read. Normal boots leave the branch alone.
if(probeCodecPio && pc===0x08429ffe){
  console.log('PIO guest probe codec read register',hex(reg(0)));
  await ok('z0,8429ffe,2');
  await ok('Z0,83f4f54,2');
  continue;
}
if(probeCodecPio && pc===0x083f4f54){
  console.log('PIO guest probe selects polled driver branch at',hex(pc));
  buf.writeUInt32LE(0,0);    // SVC #70 result
  buf.writeUInt32LE(1,40);   // r10 selects byte-at-a-time transfer
  await ok('G'+buf.toString('hex'));
  await ok('z0,83f4f54,2');
  continue;
}
if(pc===0x82f390c){
  const report=line=>{
    console.log(line);
    errorLog.write(line+'\n');
  };
  const dump=async(label,start,size)=>{
    // Read only guest RAM. An invalid register may point at MMIO.
    if(![[0x08000000,0x0c000000],[0x22000000,0x22040000]].some(([base,end])=>
      start>=base&&start+size<=end))return;
    const data=await cmd('m'+hex(start)+','+hex(size));
    report(`ABORT ${label} 0x${hex(start)} ${data}`);
  };
  const faultPc=(lr-8)>>>0;
  const ip=(reg(12)&~1)>>>0;
  report('ABORT regs '+Array.from({length:17},(_,i)=>hex(reg(i))).join(' '));
  report(`ABORT fault PC 0x${hex(faultPc)} from LR_abt 0x${hex(lr)}`);
  await dump('around fault PC',faultPc-16,32);
  await dump('around r12',ip-16,32);
  await dump('sp_abt stack',reg(13)-64,128);
  await dump('around r2',reg(2)-64,128);
  process.exitCode=1;
  await ok('z0,'+hex(pc)+',2');
  continue;
}
if(process.env.VERBOSE&&calls[hex(pc)]<900)console.log(hex(pc),[reg(0),n,count,addr,lr].map(hex).join(' '));

if(pc===0x813f574){
const reply=new Promise(r=>{let out='';function ack(d){out+=d;if(out.includes('0x0000000000000009')||out.split('\n').length>4){q.stdout.off('data',ack);r(out)}}q.stdout.on('data',ack);setTimeout(()=>{q.stdout.off('data',ack);r(out)},350)});
q.stdin.write('writel 0x3b000fe0 0x30\nwritel 0x3b000fe4 0x9\nreadl 0x3b000fe0\nreadl 0x3b000fe4\n');console.log('GPU ID',await reply)}
if(pc===0x8080bb8){let mask=Buffer.from(await cmd('m397000c4,4'),'hex').readUInt32LE();console.log('GPIO 1 mask',hex(mask));if(!process.env.NOTOUCH){q.stdin.write('writel 0x397000c4 0x'+hex((mask|0x40000000)>>>0)+'\n');await new Promise(r=>setTimeout(r,15));console.log('touch ready',await cmd('m397000c4,4'))}}
if(pts.includes(pc)){
if(pc===0x8080bb8)console.log('LCD commit by RetailOS',hex(reg(0)));
if(pc===0x08241750)console.log('RetailOS entered the restored Home triple-click handler');
await ok('z0,'+hex(pc)+',2');continue}
// Run the guest singleton constructor on its main thread once, then restore CPU registers.
if(pc===0x080fe3a0){if(!save){save=Buffer.from(buf);
buf.writeUInt32LE(pc+1,56);
buf.writeUInt32LE(0x8414f40,60);
await ok('G'+buf.toString('hex'));
continue}console.log('initialized',hex(reg(0)));
await ok('z0,'+hex(pc)+',2');
await ok('G'+save.toString('hex'));
continue}if(pc===0x8001190){console.log('assert',buf.toString('hex').match(/.{8}/g).slice(0,16).map(x=>Buffer.from(x,'hex').readUInt32LE().toString(16)));
console.log('stack',await cmd('m'+hex(reg(13))+',70'));
process.exitCode=1;
stop();return}
// Handle init/read/write at the block boundary, not a hardware NAND implementation.
if(pc===0x85503e0){await write(0x891c7d0,Buffer.concat([le(1),le(top),le(4096)]))}
else if(pc===0x8550444||pc===0x8550664){/* The memory disk has no NAND power transition (AND 0x73). All writes already reside in ram. */console.log('disk-power',reg(0),'sectors',ram.size)}
else if(pc===0x855048c||pc===0x8550694){let dst=addr&0x7fffffff;
if(dst<0x8000000||dst+count*4096>0xc000000||count>512||n+count>top)throw Error('drive bounds');
for(let j=0;j<count;j++){let a=dst+j*4096;
if(pc===0x855048c)await write(a,page(n+j));else{let b=Buffer.alloc(4096);
for(let k=0;k<4096;k+=1024){let data=await cmd('m'+hex(a+k)+',400');
if(data.length!==2048)throw Error('bad read');Buffer.from(data,'hex').copy(b,k)}ram.set(n+j,b)}bytes+=4096}}
else throw Error('unexpected stop '+hex(pc)+' '+reason);
buf.writeUInt32LE(0,0);
buf.writeUInt32LE(lr&~1,60);
await ok('G'+buf.toString('hex'))}}
main().catch(e=>{console.log(e);
process.exitCode=1;
stop()});
