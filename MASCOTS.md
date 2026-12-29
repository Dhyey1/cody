# Adding student mascots

Each mascot is a student's profile character. A student should look at the list and think "that one is me", so the set needs variety in personality, not just species.

## 1. Generate the character image (one per mascot)

Use any image generator. Same style for all of them, so the list looks like one family.

Prompt template (replace the bracketed parts):

```
A cute 3D rendered animal mascot character, [ANIMAL] [PERSONALITY/OUTFIT], full body,
standing front view, friendly smile, soft clay/vinyl toy look, glossy soft studio
lighting, big expressive eyes, centered, plain flat light grey background, no text,
no props floating, whole body visible including feet, high detail, 1024x1536
```

Personalities to cover (pick 8–10), each with its own look:

| Personality | Example |
|---|---|
| Sporty | fox in headband and basketball jersey |
| Bookworm | owl or cat with round glasses, cardigan, holding a book |
| Artist | bunny in beret and paint-smudged apron |
| Gamer | raccoon in headset and hoodie |
| Musician | dog with headphones and a guitar strap |
| Scientist | panda in a lab coat and goggles |
| Explorer | bear in a scout vest with binoculars |
| Chef / foodie | duck in a chef hat |
| Techie | wolf in glasses and a hoodie with a laptop bag |
| Chill / sleepy | sloth or cat in an oversized hoodie |

Rules that make the next steps work:
- One character per image, full body, feet visible, nothing cropped.
- Plain flat background (grey or white). No gradient, no scenery.
- Arms away from the body if possible (image-to-3D handles that better).
- At least 800 px tall.

## 2. Make the 3D model (one GLB per mascot)

Run `scripts/mascots3d/` (local TripoSR), or upload the image to an image-to-3D service (for example Meshy, Tripo or Luma; check each one's free tier and license terms) and download the result as **GLB**. A rigged or animated result is a bonus, but a static model works. Export it **without Draco or meshopt compression**: the app's security policy (`app.py`, the CSP header) blocks the WebAssembly decoder those need. If a model fails to load, the app falls back to the PNG.

## 3. Add the files

Put both files in `web/public/mascots/`, with the same id:

- `<id>.png` is the character image with the background removed (transparent). This is used for small avatars. The background then needs removing.
- `<id>.glb` is the 3D model, used for the big preview on the setup page and the welcome screen.

Then add one line to `MASCOTS` in `web/src/shared/Mascot.tsx`:

```ts
{ id: 'fox', label: 'Fox', nick: 'Ziggy', glb: true },
```

`nick` is the default name the student sees (each mascot needs a different one). Without `glb: true` the app shows the PNG.

Rebuild with `cd web && npm run build`.

The eight mascots are "smart dream" personas: Scientist (red panda, Curie), Coder (wolf, Ada), Doctor (bunny, Salk), Inventor (fox, Edison), Graduate (panda, Newton), Astronaut (cat, Nova), Artist (duck, Vinci), Scholar (school bunny, Sage). Each is the user's art with glossy accessories painted on (`scripts/mascots3d/accessorize.py`), then turned into a GLB with TripoSR (local image-to-3D, CPU; README in that folder). Quality is "toy figure": real geometry, slightly soft colours, thin ears. The poster PNG is the accessorised, upscaled cut-out, not a render of the GLB. Bear, penguin, dog, raccoon are skipped: the collage crops them off.
