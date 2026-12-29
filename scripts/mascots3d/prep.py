"""prep.py <dir_with_1_2_3_4_x4.png> <outdir>: 4x-upscaled originals -> per-character cut-outs (rembg isnet). 4 = collage, cropped per character; 1/2/3 = single characters."""
import sys
import numpy as np
from PIL import Image
from rembg import new_session, remove

CROPS = {  # id: (x0, y0, x1, y1) in the 1716x1236 upscaled collage
    'cat': (40, 40, 320, 460), 'schoolbunny': (620, 22, 900, 410), 'bear': (1230, 0, 1580, 340),
    'duck': (40, 500, 350, 920), 'fox': (640, 440, 1000, 870), 'panda': (1290, 360, 1640, 810),
}
ses = new_session('isnet-general-use')
d, out = sys.argv[1], sys.argv[2]
for k, n in {'redpanda': 1, 'wolf': 2, 'bunny': 3}.items():
    remove(Image.open(f'{d}/{n}_x4plus.png').convert('RGB'), session=ses).save(f'{out}/{k}.png')
sheet = Image.open(f'{d}/4_x4plus.png').convert('RGB')
for k, box in CROPS.items():
    c = remove(sheet.crop(box), session=ses)
    if k == 'duck':  # mint tile colour survives the cut-out around the lifebuoy
        a = np.array(c); r, g, b = (a[..., i].astype(int) for i in range(3)); a[(g > r + 40) & (g > b + 10), 3] = 0; c = Image.fromarray(a)
    if k == 'cat':  # faint tile-edge ghost on the left: drop semi-transparent pixels
        a = np.array(c); a[a[..., 3] < 140, 3] = 0; c = Image.fromarray(a)
    if k == 'schoolbunny':  # isnet drops the ear stubs cut by the collage edge: re-add what differs from the lilac tile, keep the biggest blob
        from scipy import ndimage
        a = np.array(c); rgb = np.array(sheet.crop(box)).astype(int); bg = np.median(rgb[40:120, :20], axis=(0, 1))
        a[:130, :, 3] = np.where((np.abs(rgb[:130] - bg).sum(-1) > 90) | (a[:130, :, 3] > 0), 255, 0); a[:130, :, :3] = rgb[:130]
        lab, n = ndimage.label(a[..., 3] > 0); a[..., 3] *= (lab == 1 + np.argmax(ndimage.sum(a[..., 3] > 0, lab, range(1, n + 1)))); c = Image.fromarray(a)
    c.save(f'{out}/{k}.png')
