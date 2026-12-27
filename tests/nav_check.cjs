// One sidebar on every page, and a way from each page to every other one and back. Sessions are made up.
// node tests/nav_check.cjs [folder]   (default: staged when it exists)
const {chromium}=require("./browser.cjs"),fs=require("fs"),path=require("path");
const R=path.resolve(__dirname,".."),V=process.argv[2]?path.resolve(process.argv[2]):fs.existsSync(R+"/staged")?R+"/staged":R;
const now=Date.now()/1000,S=(i,f,g,s)=>({source:i%2?"claude":"opencode",id:"s"+i,title:"Session "+i,folder:"C:\\w\\"+f,group:g,state:s,last_active:now-i*9e3});
const SESS={sessions:[S(1,"alpha","open","finished"),S(2,"alpha","before_shutdown","mid_task"),S(3,"beta & <b>","earlier","error"),S(4,"alpha","earlier","finished")],problems:[],boot:now-1e4,unexpected:false};
const I=JSON.parse(fs.readFileSync(R+"/tests/sample/insights.json")),U=JSON.parse(fs.readFileSync(R+"/tests/sample/usage.json"));
const PAGES={"/":"variants/linear-v2.html","/usage":"variants/insights.html","/failures":"variants/insights.html","/patterns":"variants/insights.html"};
let bad=0;const ok=(c,n,x="")=>{if(!c)bad++;console.log(c?"PASS":"FAIL",n,c?"":x)};
(async()=>{const b=await chromium.launch(),errs=[];
const ctx=async(w,h=860,records={records:[]})=>{const c=await b.newContext({viewport:{width:w,height:h}});c.setDefaultTimeout(9000);
 await c.route("**/*",r=>{const u=new URL(r.request().url()).pathname,j=x=>r.fulfill({json:x});if(u==="/api/sessions")return j(SESS);if(u==="/api/usage")return j(U);if(u==="/api/failures")return j(I.failures);if(u==="/api/patterns")return j(I.patterns);if(u.startsWith("/api/records"))return records?j(records):records===0?null:r.abort();
  let f=PAGES[u];if(f&&!fs.existsSync(V+"/"+f))f=u==="/usage"?"variants/usage.html":null;if(f)return r.fulfill({contentType:"text/html",body:fs.readFileSync(V+"/"+f)});if(u.startsWith("/fonts"))return r.fulfill({body:fs.readFileSync(R+u)});return r.fulfill({status:404,json:{}})});
 const p=await c.newPage();p.on("pageerror",e=>errs.push(e.message));return p};
const at="http://localhost:1",MAIN=["/","/usage","/failures","/patterns"],ready=p=>p.waitForFunction(()=>document.querySelector("#list")?.children.length&&!document.querySelector(".loading"));
const go=async(p,to,w)=>{if(w<600)await p.locator("#view-m").selectOption(to==="/"?"all":to,{timeout:9000});else await p.locator(to==="/"?'.side .nav:has-text("All sessions")':`.side a[href="${to}"]`).click({timeout:9000});await p.waitForURL(u=>u.pathname===to,{timeout:9000});await ready(p)};
await Promise.all([1280,800,390].map(async w=>{const p=await ctx(w);const fail=[];
 for(const a of MAIN)for(const z of MAIN)if(a!==z){try{await p.goto(at+a);await ready(p);await go(p,z,w);await go(p,a,w)}catch(e){fail.push(a+" > "+z)}}
 ok(!fail.length,`every page leads to every other one and back at ${w}`,fail.join(", "));
 const seen=[];for(const a of MAIN){try{await p.goto(at+a);await ready(p);await p.waitForTimeout(150);seen.push(await p.evaluate(w=>w<600?[...document.querySelectorAll("#view-m option")].map(o=>o.label):[...document.querySelectorAll(".side .nav,.side h2,.brand")].map(e=>{const r=e.getBoundingClientRect();return[e.innerText.replace(/\s+/g," "),r.x,r.y,r.width,r.height,getComputedStyle(e).fontSize].join("|")}),w))}catch(e){seen.push([a+" missing"])}}
 ok(seen.every(s=>s.length&&JSON.stringify(s)===JSON.stringify(seen[0])),`the ${w<600?"menu":"sidebar"} is the same on all pages at ${w}`,seen.map(s=>s.length+" items").join(", "));
 if(w>599){const on=[];for(const a of MAIN){await p.goto(at+a);await ready(p);on.push(await p.locator(".side [aria-current]").allInnerTexts())}ok(JSON.stringify(on.map(x=>x.map(t=>t.split("\n")[0])))===JSON.stringify([["All sessions"],["Tokens and cost"],["Repeated failures"],["Working patterns"]]),`the page you are on is lit at ${w}`,JSON.stringify(on))}
 else ok(await p.evaluate(()=>document.querySelector("#view-m").getBoundingClientRect().top<60),"the menu is at the top on a phone")}));
let p=await ctx(1280);try{await p.goto(at+"/failures");await ready(p);await p.locator('.side .nav:has-text("beta")').click();await p.waitForURL(/#view=/);await ready(p);
 ok(await p.locator("[data-row]").count()===1&&(await p.locator(".side [aria-current]").innerText()).includes("beta & <b>"),"a project opens from another page");
 await p.locator('.side .nav:has-text("Interrupted")').click();await p.locator('.side a[href="/patterns"]').click();await p.waitForURL("**/patterns");await p.goBack();await ready(p);await p.waitForTimeout(200);ok((await p.locator(".side [aria-current]").innerText()).startsWith("Interrupted"),"Back returns to the view you left",await p.locator(".side [aria-current]").innerText())}catch(e){ok(false,"views from another page",e.message.split("\n")[0])}
await p.goto(at+"/");await ready(p);await p.locator('.side a[href="/usage"]').focus();await p.locator("#q").evaluate(q=>q.dispatchEvent(new Event("input")));ok(await p.evaluate(()=>document.activeElement.getAttribute("href"))==="/usage","the sessions page keeps the keyboard on a sidebar link");ok(await p.locator('a[href="/old"]').count()===0,"no link to the old home page");
ok(await p.locator('a[href="/records"],option[value="/records"]').count()===0,"no link to the records page");
for(const a of ["/","/failures"]){await p.goto(at+a);await ready(p);const h=await p.locator(".side h2").evaluateAll(x=>x.map(e=>{const s=e.querySelector("svg"),r=s&&s.getBoundingClientRect();return[e.innerText.trim(),r&&r.width,r&&r.height,s&&s.innerHTML]}));ok(h.map(x=>x[0]).join()==="Projects,Insights"&&h.every(x=>x[1]===14&&x[2]===14)&&h[0][3]!==h[1][3],"Insights and Projects each have their own icon on "+a,JSON.stringify(h))}
{const p=await ctx(390);for(const a of MAIN){await p.goto(at+a);await ready(p);const g=await p.locator("#view-m optgroup").evaluateAll(x=>x.map(e=>e.label).join());ok(g==="Projects,Insights","the phone menu has the same order on "+a,g)}}
{const names=[];for(const a of Object.keys(PAGES)){await p.goto(at+a);await ready(p);names.push(await p.title())}ok(names.every(x=>x==="Open Recovery"),"the tab says only Open Recovery on every page",names.join(" | "))}
ok(!errs.length,"no page errors",errs.slice(0,3).join(" / "));console.log(bad?bad+" FAILED":"ALL PASS");await b.close();process.exit(bad?1:0)})();
