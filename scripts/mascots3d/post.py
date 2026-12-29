"""post.py <raw.glb> <out.glb>: orient (y up, face +Z, feet at y=0, height 1), smooth, decimate, keep vertex colours."""
import os, sys, numpy as np, trimesh
from scipy.spatial import cKDTree
from trimesh import smoothing

raw = trimesh.load(sys.argv[1], force='mesh')
mesh = raw.copy()
for ang, ax in ((-np.pi / 2, [1, 0, 0]), (3 * np.pi / 2, [0, 1, 0])):  # TripoSR frame -> y up, face +Z
    mesh.apply_transform(trimesh.transformations.rotation_matrix(ang, ax))
smoothing.filter_taubin(mesh, iterations=int(os.environ.get('SMOOTH', 12)))  # removes the marching-cubes stair-steps
low = mesh.simplify_quadric_decimation(face_count=int(os.environ.get('FACES', 40000)))  # needs fast_simplification
low.visual.vertex_colors = raw.visual.vertex_colors[cKDTree(mesh.vertices).query(low.vertices, k=6)[1]].mean(1).astype(np.uint8)  # decimation drops colours: average the 6 nearest original vertices
b = low.bounds
low.apply_translation([-(b[0, 0] + b[1, 0]) / 2, -b[0, 1], -(b[0, 2] + b[1, 2]) / 2]); low.apply_scale(1 / (b[1, 1] - b[0, 1]))
low.vertex_normals  # computed -> exported, so model-viewer shades smooth
low.export(sys.argv[2])
