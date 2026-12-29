# Mascot 3D pipeline (CPU, Windows)
Reference art -> 4x upscale -> cut-out -> TripoSR mesh -> GLB + poster. Keep tools/weights OUTSIDE the repo.
1. venv: `python -m venv V`; `V\Scripts\pip install torch==2.4.1 --index-url https://download.pytorch.org/whl/cpu`; then `pip install "numpy<2" pillow trimesh scikit-image omegaconf einops transformers==4.44.2 huggingface_hub "rembg[cpu]" opencv-python-headless scipy fast_simplification`
2. Upscale: official `realesrgan-ncnn-vulkan` release (xinntao/Real-ESRGAN v0.2.5.0, Windows zip): `realesrgan-ncnn-vulkan -i N.png -o N_x4plus.png -n realesrgan-x4plus -s 4` for the 3 source images + the collage (N = 1..4).
3. `V\Scripts\python prep.py <dir with N_x4plus.png> <cutdir>` (crop boxes for the collage are in the file).
4. Clone github.com/VAST-AI-Research/TripoSR; download `model.ckpt` + `config.yaml` from huggingface.co/stabilityai/TripoSR into a weights dir.
4b. `python accessorize.py <cutdir> <accdir>` first resizes nothing: give it 600px-tall bbox crops (see `work/` step: crop to bbox, resize height 600). It paints each persona's accessories (anchors are hand-picked per character; re-pick if cut-outs change). Look at the result, then use <accdir> below.
5. Per character: `python tsr_run.py <TripoSR repo> <weights dir> <cutdir>/<id>.png raw/<id>.glb` (~1 min), then `python post.py raw/<id>.glb <id>.glb`.
6. `python -I render.py <model-viewer.min.js> <outdir> <id>.glb ...` writes the transparent `<id>.png` posters (headless Chromium + playwright). Look at them before shipping.
Personas: see MASCOTS.md. Skipped (cut off in the collage): dog, penguin, raccoon.
