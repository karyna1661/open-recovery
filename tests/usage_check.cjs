// The page against the numbers behind it, in every month. Every number is made up; damage and empty states are made up.
const {chromium}=require("./browser.cjs"),fs=require("fs"),path=require("path");
const R=path.resolve(__dirname,".."),V=fs.existsSync(R+"/staged/variants/insights.html")?R+"/staged/variants/":R+"/variants/",OUT=R+"/tests/out/",DATA=JSON.parse(fs.readFileSync(R+"/tests/sample/usage.json"));
fs.mkdirSync(OUT,{recursive:true});let bad=0;const ok=(c,n,x="")=>{if(!c)bad++;console.log(c?"PASS":"FAIL",n,x)};
(async()=>{const b=await chromium.launch(),errs=[];
const open=async(o={})=>{const p=await b.newPage({viewport:{width:o.w||1280,height:o.h||900}});p.on("pageerror",e=>errs.push(e.message));
 await p.route("**/*",r=>{const u=new URL(r.request().url()).pathname;if(u==="/api/usage")return o.down?r.abort():o.hang?null:r.fulfill({json:o.data||DATA});if(u==="/usage")return r.fulfill({contentType:"text/html",body:fs.readFileSync(V+"insights.html")});if(u.startsWith("/fonts/"))return r.fulfill({body:fs.readFileSync(R+u)});return r.fulfill({json:u==="/api/sessions"?{sessions:[],problems:[]}:{}})});
 await p.goto("http://localhost:1/usage");if(!o.hang)await p.waitForFunction(()=>!document.querySelector(".loading"));return p};
const N={claude:"Claude Code",opencode:"OpenCode",codex:"Codex",cline:"Cline"},n=s=>+String(s).replace(/\D/g,"");
let p=await open();let wrong=0,cells=0,squares=0;
for(let i=DATA.months.length-1;i>=0;i--){const t=DATA.months[i].t,rows=await p.locator("#list .wide").first().locator("tr:has(td)").evaluateAll(r=>r.map(x=>[...x.cells].map(c=>c.dataset.tip||c.innerText))).catch(()=>[]);
 const keys=Object.keys(t);if(!keys.length){if(!(await p.locator("#list").innerText()).includes("Nothing saved"))wrong++}else{if(rows.length!==keys.length)wrong++;for(const r of rows){const x=t[keys.find(k=>N[k]===r[0])];cells+=5;if(n(r[2])!==x.in+x.read+x.out||n(r[3])!==x.in||n(r[4])!==x.read||n(r[5])!==x.out)wrong++;if(x.cost===null?r[1]!=="Not saved":Math.abs(+r[1].replace(/[$,]/g,"")-x.cost)>.0051)wrong++}
 let on=0;for(let k=0;k<await p.locator("[data-pick]").count();k++){await p.locator(`[data-pick="${k}"]`).click();on+=await p.locator(".squares .on").count()}if(on!==100)squares++}
 if(i)await p.locator('[data-go="-1"]').click()}
ok(!wrong,"every month's table equals the count",cells+" numbers");ok(!squares,"squares add up to 100 in every month");
ok(await p.locator('[data-go="-1"]').getAttribute("aria-disabled")==="true","no month before the first");
await p.locator("summary").click();await p.locator('[data-go="1"]').click();ok(await p.evaluate(()=>document.activeElement.dataset.go)==="1","keyboard stays on the arrow");ok(await p.evaluate(()=>document.querySelector("details").open),"models stay open between months");
await p.locator("#refresh").click();await p.waitForFunction(()=>document.querySelector("#refresh").textContent==="Updated");ok((await p.locator(".step h2").innerText()).startsWith("March"),"Refresh keeps the month");
const hostile=JSON.parse(JSON.stringify(DATA)),h=hostile.months.at(-1).t.claude;h.proj={"<img src=x onerror=window.hit=1>":5};h.models={"<b id=bad>x</b>":[5,null]};h.unpriced=5e6;hostile.problems=[{tool:"opencode",unread:1,files:1},{tool:"codex",unread:2,files:9,skipped:0},{tool:"claude",unread:0,files:9,skipped:3}];
p=await open({data:hostile});const words=await p.locator("#list").innerText();ok(!(await p.evaluate(()=>window.hit||document.querySelector("#bad"))),"folder and model names are shown as text");ok(words.includes("OpenCode: its records could not be read")&&words.includes("Codex: 2 of 9 files")&&words.includes("Claude Code: 3 damaged records could not be read")&&words.includes("Claude Code: 5.0M tokens have no known price"),"damage and missing prices are said");
p=await open({data:{months:[],problems:[],read_at:1,prices_from:"x"}});ok((await p.locator("#list").innerText()).includes("No token counts found"),"empty state");
p=await open({down:1});ok((await p.locator("#list").innerText()).includes("not reachable"),"unreachable state");
p=await open({hang:1});await p.waitForTimeout(500);ok(await p.locator(".loading").isVisible(),"counting state");await p.screenshot({path:OUT+"us-wait.png"});
let over=[],small=[];for(const w of[320,390,600,768,960,1280]){p=await open({w});for(const m of[DATA.months.length-1,2,7]){await p.locator(`[data-month="${m}"]`).click();const o=await p.evaluate(()=>{const l=document.querySelector("#list");return[l.scrollWidth-l.clientWidth,document.documentElement.scrollWidth-innerWidth]});if(o[0]>1||o[1]>0)over.push([w,m,o])}
 if(w<600)small.push(...await p.evaluate(()=>[...document.querySelectorAll("button,a,summary")].filter(e=>e.offsetParent&&(e.getBoundingClientRect().height<44)).map(e=>e.textContent)))}
ok(!over.length,"nothing wider than the window, 320 to 1280",JSON.stringify(over));ok(!small.length,"44 to tap on a phone",JSON.stringify(small));
p=await open();await p.screenshot({path:OUT+"us-wide.png"});await p.locator('[data-month="2"]').click();await p.screenshot({path:OUT+"us-apr.png"});p=await open({w:390,h:1500});await p.screenshot({path:OUT+"us-phone.png"});
ok(!errs.length,"no page errors",errs.join());console.log(bad?bad+" FAILED":"ALL PASS");await b.close();process.exit(bad?1:0)})();
