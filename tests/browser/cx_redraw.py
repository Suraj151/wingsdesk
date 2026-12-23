from workspace_channels import Desk,LiveRoom
with LiveRoom() as r:
 d=Desk(r);d.open()
 d.js("""(()=>{
 let count=0,resolve;
 const root=document.createElement('section');document.body.append(root)
 const draw=()=>ChannelPicker.button(root,'×',()=>{count++;return new Promise(r=>resolve=r)},'Remove from #design','rule:4:design');
 const a=draw(); a.click();a.click();a.remove();const b=draw();b.click();
 window.sample=()=>[count,b.disabled,b.getAttribute('aria-busy'),getComputedStyle(b,'::before').animationName];
 window.finish=()=>resolve(false);window.again=()=>b.click();
 })()""")
 print('during',d.js('sample()'))
 d.js('finish()')
 print('after failure',d.js('sample()'))
 d.js('again()')
 print('retry',d.js('sample()'))
 assert d.js('sample()[0]')==2
