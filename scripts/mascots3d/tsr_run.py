"""tsr_run.py <TripoSR_repo> <weights_dir> <cutout.png> <raw.glb> [res]: cut-out -> TripoSR -> raw vertex-coloured mesh (CPU, ~2 min).
Stubs torchmcubes (needs a C++ build) with skimage marching cubes."""
import os, sys, types, numpy as np, torch
from PIL import Image
from skimage import measure

def _mc(vol, thr):
    v, f, _, _ = measure.marching_cubes(vol.cpu().numpy(), thr)
    return torch.from_numpy(v[:, ::-1].copy()).float(), torch.from_numpy(f.astype(np.int64)[:, ::-1].copy())  # (k,j,i) order like torchmcubes
sys.modules['torchmcubes'] = types.SimpleNamespace(marching_cubes=_mc)
sys.path.insert(0, sys.argv[1])
from tsr.system import TSR
from tsr.utils import resize_foreground

repo, wdir, src, out = sys.argv[1:5]
res = int(sys.argv[5]) if len(sys.argv) > 5 else 256
m = TSR.from_pretrained(wdir, config_name='config.yaml', weight_name='model.ckpt')
m.renderer.set_chunk_size(8192); m.to('cpu')
im = resize_foreground(Image.open(src).convert('RGBA'), 0.85)
a = np.asarray(im).astype(np.float32) / 255
rgb = a[..., :3] * a[..., 3:] + (1 - a[..., 3:]) * 0.5
im = Image.fromarray((rgb * 255).astype(np.uint8))
with torch.no_grad():
    codes = m([im], device='cpu')
    mesh = m.extract_mesh(codes, has_vertex_color=True, resolution=res)[0]

mesh.export(out)
