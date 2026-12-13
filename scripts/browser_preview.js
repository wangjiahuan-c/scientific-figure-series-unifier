// Optional, local-only renderer and measured-layout audit. No web content is loaded.
const {chromium} = require('playwright');
const fs = require('fs');

async function render() {
  const [src, dst, scale, bg] = process.argv.slice(2);
  const executablePath = [chromium.executablePath(), '/usr/bin/chromium', '/usr/bin/google-chrome',
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(p => fs.existsSync(p));
  const browser = await chromium.launch({executablePath, headless: true});
  try {
    const page = await browser.newPage({deviceScaleFactor: Number(scale)});
    await page.route('**/*', route => route.abort());
    const size = await page.evaluate(({text, bg}) => {
      const doc = new DOMParser().parseFromString(text,'image/svg+xml');
      const svg = doc.documentElement;
      if (svg.localName !== 'svg' || svg.querySelector('script,foreignObject')) throw Error('Expected static SVG');
      for (const el of [svg,...svg.querySelectorAll('*')]) for (const a of [...el.attributes])
        if (/^on/i.test(a.name)) el.removeAttribute(a.name);
      const {width,height} = svg.viewBox.baseVal;
      document.body.style.cssText = 'margin:0;overflow:hidden';
      document.body.style.backgroundColor = bg;
      svg.style.display='block';
      svg.style.width=width+'px';
      svg.style.height=height+'px';
      document.body.replaceChildren(document.importNode(svg,true));
      return {width:Math.ceil(width),height:Math.ceil(height)};
    },{text:fs.readFileSync(src,'utf8'),bg});
    await page.setViewportSize(size);
    const errors = await page.evaluate(async () => {
      await document.fonts.ready;
      const issues=[], blocks=[];
      const svg = document.querySelector('svg');
      const view=svg.getBoundingClientRect();
      for (const el of svg.querySelectorAll('text, .unified-asset-instance')) {
        if (el.closest('defs,marker,clipPath')) continue;
        const box=el.getBoundingClientRect(), name=el.textContent.trim()||el.dataset.assetId;
        const style=getComputedStyle(el);
        if (!box.width || !box.height || style.visibility==='hidden' || Number(style.opacity)===0)
          issues.push('Invisible: '+name);
        if (box.left<view.left-1 || box.top<view.top-1 || box.right>view.right+1 || box.bottom>view.bottom+1)
          issues.push('Clipped: '+name);
        if (el.localName==='text') {
          const size=parseFloat(el.getAttribute('font-size'));
          if (Math.abs(parseFloat(style.fontSize)-size)>0.05) issues.push('Overridden size: '+name);
          const node=el.dataset.seriesNode && svg.querySelector('[data-series-key][data-series-node="'+el.dataset.seriesNode+'"]');
          if (node) {
            const b=node.getBoundingClientRect();
            if (box.left<b.left-1 || box.right>b.right+1) issues.push('Label exceeds node: '+name);
          }
        }
        for (const [other,b] of blocks) {
          if (Math.min(b.right,box.right)-Math.max(b.left,box.left)>1 &&
              Math.min(b.bottom,box.bottom)-Math.max(b.top,box.top)>1)
            issues.push('Overlap: '+other+' / '+name);
        }
        blocks.push([name,box]);
      }
      return issues;
    });
    await page.screenshot({path:dst});
    console.log(JSON.stringify(errors));
  } finally {
    await browser.close();
  }
}
render().catch(e => {console.error(e.message); process.exitCode=1});
