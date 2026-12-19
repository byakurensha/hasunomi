const assert = require("node:assert/strict");
const fs = require("node:fs");
const home = process.env.HOME;
const {chromium} = require(fs.globSync(home + "/Harness/deepseek-harness/node_modules/.pnpm/playwright@*/node_modules/playwright")[0]);
(async()=>{
  const browser = await chromium.launch({executablePath:fs.globSync(home+"/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")[0]});
  const origin = "http://127.0.0.1:"+process.argv[2], id=process.argv[3];
  try {
    const context = await browser.newContext();
    let fail=false;
    await context.route("**/*", r=>{
      const u=new URL(r.request().url());
      if(u.origin!==origin) return r.abort();
      if(u.pathname.startsWith("/upload/")) return r.fulfill({json:{drives:[]}});
      if(fail && u.pathname.endsWith("/blocks") && r.request().method()==="POST") return r.fulfill({status:503,json:{error:"test"}});
      return r.continue();
    });
    async function tab(){
      const p=await context.newPage();
      p.setDefaultTimeout(6500);
      p.on("pageerror",e=>console.error(e.message));
      await p.goto(origin+"/#/"+id);
      await p.waitForSelector("#editor textarea[data-block-index='2']");
      return p;
    }
    const a=await tab(), b=await tab();
    const posted=(p,suffix)=>p.waitForResponse(r=>r.request().method()==="POST" && r.url().endsWith(suffix));
    async function change(p,prefix){
      const done=posted(p,"/blocks");
      for(const i of [0,2]) await p.locator("#editor textarea[data-block-index='"+i+"']").fill(prefix+i);
      return (await done).status();
    }
    assert.equal(await change(a,"A"),200);
    assert.equal(await change(b,"B"),409);
    const btn=b.locator("#mergePanel button");
    await btn.waitFor();
    assert.ok(await btn.isDisabled());
    await b.check('input[name="merge-0"][value="theirs"]');
    assert.ok(await btn.isDisabled());
    await b.check('input[name="merge-1"][value="mine"]');
    fail=true;
    await btn.click();
    await b.waitForFunction(()=>document.querySelector("#saveStatus").textContent.includes("統合未保存"),null,{timeout:15000});
    assert.ok(await btn.isVisible());
    fail=false;
    const saved=posted(b,"/blocks");
    await btn.click();
    assert.equal((await saved).status(),200);
    await btn.waitFor({state:"hidden"});
    const data=await b.evaluate(async id=>(await fetch("/api/pages/"+id+"/blocks")).json(),id);
    assert.deepEqual(data.blocks.map(x=>x.text),["A0","mid","B2"]);
    for(const [p,title,code] of [[a,"決算",200],[b,"別名",409]]){
      const response=posted(p,"/title");
      await p.fill("#pageTitle",title);
      await p.press("#pageTitle","Enter");
      assert.equal((await response).status(),code);
    }
    await a.click("#searchButton");
    await a.fill("#searchInput","決算");
    await a.waitForFunction(()=>document.querySelector("#searchPanel").textContent.includes("決算"));
    console.log("browser PASS");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
