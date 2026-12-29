"""render.py <mv.js> <outdir> <glb>...: render each GLB with <model-viewer> in headless Chromium -> <outdir>/<id>.png (transparent, 520x700, front 3/4).
Env ANGLES="0,90,180" also writes <id>_<deg>.png for inspection."""
import os, shutil, sys, tempfile, threading, http.server, functools
from pathlib import Path
from playwright.sync_api import sync_playwright

mv, out, glbs = Path(sys.argv[1]), Path(sys.argv[2]), [Path(g) for g in sys.argv[3:]]
stage = Path(tempfile.mkdtemp()); shutil.copy(mv, stage / 'mv.js')
for g in glbs: shutil.copy(g, stage / g.name)
(stage / 'i.html').write_text('<body style="margin:0;background:transparent"><script type="module" src="mv.js"></script>'
  '<model-viewer id=m style="width:520px;height:700px;--poster-color:transparent" camera-controls interaction-prompt="none" shadow-intensity="0" exposure="1.1" interpolation-decay="0"></model-viewer>')
h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(stage))
h.log_message = lambda *a: None
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), h); threading.Thread(target=srv.serve_forever, daemon=True).start()
angles = [int(a) for a in os.environ.get('ANGLES', '').split(',') if a]
with sync_playwright() as p:
    b = p.chromium.launch(args=['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'])
    pg = b.new_page(viewport={'width': 520, 'height': 700}); pg.on('console', lambda m: m.type == 'error' and print('console:', m.text))
    pg.goto(f'http://127.0.0.1:{srv.server_address[1]}/i.html')
    for g in glbs:
        pg.evaluate("s=>{const m=document.getElementById('m');m.src=s;return new Promise(r=>m.addEventListener('load',r,{once:true}))}", g.name)
        for a in [20] + angles:
            pg.evaluate(f"()=>{{const m=document.getElementById('m');m.cameraOrbit='{a}deg 80deg auto';m.fieldOfView='30deg';m.jumpCameraToGoal()}}")
            pg.wait_for_timeout(1200)
            pg.screenshot(path=str(out / (g.stem + ('.png' if a == 20 and not angles else f'_{a}.png'))), omit_background=True)
    b.close()
