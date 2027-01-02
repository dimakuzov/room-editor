---
name: model-from-splat
description: Turns a 3D Gaussian Splatting scan (3DGS, a splat .ply) into a clean polygon model for Blender, .blend and .glb - straight walls with few polygons, furniture and ornament as separate named objects, baked colors. Asks first what the object is, its condition and what should become polygons. Use it when the user has a Gaussian splat of a room, a building or a historic interior and wants a mesh, a polygonal model or a Blender scene. For a GLB mesh from a phone scan use room-from-glb instead.
---

# Polygon model from a Gaussian splat

A splat is a cloud of soft colored spots, not a surface. Every automatic conversion gives wavy walls, holes and far too many triangles. This way is different: you decide **what each surface is**, and every kind gets its own treatment. What is flat in reality is measured and built anew. What is free in shape comes from the scan and is cleaned.

The scripts measure, build and draw. You look at the pictures, decide, and ask the user.

**What is tested.** The way was worked out on one scan: a new interior with 9 million Gaussians, without the photos. Result: 958 triangles for the architecture, 680,000 in all, 123 objects, the floor 6 mm from the scan in the median. These scripts are its general version; they were tested on an artificial room. Everything about historic buildings and single objects below is advice that is **not tested yet**. Tell the user so when it applies.

## Requires

- An assistant that can run Python on the computer of the user and look at pictures.
- Windows or Linux with an NVIDIA graphics card. Developed with 16 GB of its memory; with less, try a smaller zone. A Mac cannot run `views.py` and `frames.py`.
- About 6 GB for the tools and up to 20 GB for the work files of a big scan.
- Blender 4.0 or newer, free, from blender.org.
- The splat as plain, uncompressed `.ply`. Other formats (`.splat`, `.spz`, `.sog`, compressed `.ply`) are exported as plain PLY first, for example with the free editor SuperSplat.

Nothing is installed without the yes of the user. The tools used here (gsplat, PyTorch, Open3D, Blender) are free, also for commercial work. Do not replace gsplat by the renderer of the original 3DGS project or by 2DGS: their licenses forbid commercial use.

## The folder of the user

HOME is `data` in a clone of this project, otherwise the folder that the user has for it, or a new `RoomEditor` in the folder in which you work. `HOME/models/<short name>` is the work folder, called WORK below. `HOME/splat-python` has the tools. The scan stays where it is: **never change, move, upload or delete it.**

## The scripts

They are in `scripts/` next to this file. Each one is complete by itself: run it unchanged, from anywhere. Each explains itself at its top: read that before its first use. The user types nothing in a terminal.

**Setup, once per computer:** `python prepare_gpu.py HOME/splat-python --check`. Exit code 0: go on. Something is missing: say what and how big, ask once, then run it without `--check`. Use the Python that it prints for all other scripts.

## Step 1: look first, then ask

Before you ask anything, get your own picture, so that you do not ask what can be seen:

1. `inspect_splat.py WORK scan.ply`, then look at `pictures/map.png`. If the heights make no sense, the upright axis or the unit is wrong: `--up`, `--scale`.
2. `views.py WORK tour`, look at the sheets.

Then send **one** message: two sentences about what you see, and the questions that are still open. Leave out what the user has told you already. Give your guess with every question, so that "yes to all" is a possible answer.

| Ask | Why, and what it changes | If the user does not know |
|---|---|---|
| **What is the object?** In one to three sentences: what kind of building, room or thing, about when it was built and in what style, inside or outside, which rooms or parts belong to it, and what is special about it | Decides what counts as flat, where rich decoration is to be expected, and which things belong together | What the pictures show |
| **In what condition is it?** New; old and renovated; cracked, leaning, sagging, damaged | A new wall is straight, its waves are noise. An old one may really lean | By its look |
| **Show damage, or the intended shape?** Only if it is old or damaged: bent walls, cracks, missing ornament | See "Bent, but still a wall" | Straight walls; cracks stay in the texture; nothing missing is invented |
| **What matters most?** One to three things or places | They get the near views and more triangles | The middle of the scan |
| **One real size**, for example a door or a wall. Ask once, simply | A splat has no true unit | Say that the scale will be that of the scan, and go on |

Ask nothing else. Decide these yourself and name them in the report: what is flat and what has a shape (never let the user list the interior: a thin slice through the place shows whether an ornament stands out from the wall or is only painted; if it stays unclear, take it as painted), what becomes polygons and what does not (take what was scanned well, leave out people, junk and the view through windows), glass (left open, or a simple pane), mirrors (flat), the number of polygons (up to about 700,000 triangles). Photos, drawings and plans belong to a later stage, when the model is built. Do not ask what the model is for, or about licenses: that is the matter of the user.

Write the answers into `"answers"` of `WORK/job.json`. They decide all later doubts.

If the user says "decide yourself", take the last column, tell them in a few lines what you took, and go on.

## Step 2: decide what each surface is

Make a list of everything that is seen and give it **one** treatment:

| What it is | How | In job.json |
|---|---|---|
| Wall, floor, ceiling, door, shelf, table top | Measured plane, few polygons | `pieces`: `wall`, `box` |
| Skirting, cornice, frame, moulding | One profile drawn along a path | `pieces`: `sweep` |
| Round column, dome, apse, barrel vault, arch | True curve fitted to the scan, never a flat wall | `pieces`: `lathe`, `prism` |
| Pipe, lamp pole, thin leg | Tube | `pieces`: `tube` |
| Sofa, cushion, curtain | From the scan, strongly smoothed | `objects`: `soft` |
| Chair, stool | From the scan, legs kept | `objects`: `chair` |
| Small things, lamps, plants | From the scan, hardly smoothed | `objects`: `thing`, `plant` |
| Capital, sculpture, carved relief | From the scan, many triangles | `objects`: `relief` |
| Painting, mural, sign, crack, dirt | Only color, on a flat surface | `frames.py WORK front <plane>` |
| Glass, people, view outside, junk | Left out | `zones`, `leave_out` |

**Ask of every surface what it is in reality, not what the scan looks like.** A new wall is straight even if the scan is wavy. A sofa is round even if the scan is angular.

### By the kind of scan

**New interior (tested).** Every wall, floor and ceiling is a plane, at right angles unless a slice shows something else. All waves are noise of the scan. Furniture comes from the scan.

**Historic church or palace (not tested).** Separate the body from its decoration.

- The **wall body** stays simple: a plane behind the ornament. Measure it between the pilasters, not on them.
- **Cornices, pilasters, frames** are objects of their own in front of the wall, mostly `sweep` and `box`. Do not press rich classical decoration flat, and do not turn the whole wall into a dense scan because of it.
- **Things that repeat**, like capitals, balusters, windows: take the best scanned one and make one good `relief`. The others are copies of it, placed in Blender. Ask before you replace a damaged one by a copy.
- **Vaults, arches, domes and columns** are curves. Measure the radius in slices.
- Put heights up to the vault into `"cameras": {"heights": ...}` and raise `"reach"`. Scans are often poor high up: believe the quality map.

**Bent, but still a wall.** An old wall that leans or bulges after cracks is a wall, not a free shape. `planes.py` prints noise, bend, lean and turn.

- How much counts as straight depends on the quality of the scan. `planes.py` measures the noise on all planes of this scan and takes three times of it as the limit: about 1 cm for a very good scan, up to 5 cm for a rough one. It names every surface that is bent more.
- Change the limit when the pictures speak against it. All walls slightly over it, each in another way: the scan is wavy, take a bigger one. One wall over it, evenly in one direction, while its neighbours are fine: it is really bent.
- Up to the limit: a plane.
- More, and the user wants the intended shape: a plane, and name the deviation in the report.
- More, and the user wants the real condition: a few big panels along the bend, as a `prism` with `"open": true` and points that follow the plan. It can bend along the wall, not lean; build a leaning wall in Blender. Never take the dense scan for it.
- Cracks are texture, unless the user needs them as geometry.

**One object, a statue, a piece of furniture (not tested).** Only `objects`; `pieces` needs at least the floor or the base on which it stands.

## Step 3: choose the good zones

1. Set `zones` in `job.json`, boxes `[x0, x1, y0, y1, z0, z1]`, one for each room or part, slightly bigger than the room. Boxes in `leave_out` remove junk. Read coordinates off `views.py WORK slice top ...`.
2. `frames.py WORK room`, `fuse.py WORK coarse`, `quality.py WORK`.
3. Look at `pictures/quality.png` and at the views of the doubtful places.

The map compares every place with the best part of the **same** scan. Few Gaussians alone are no reason to drop a place, because a smooth wall needs few. What counts is whether the cameras agree.

**Show the user the map and say in a few lines what you keep, what you drop and why. Wait for the answer before you model.** A wrong choice here costs the most.

## Step 4: build the clean architecture

1. `planes.py WORK find` gives hints. Look at a thin horizontal slice of every room at 1.0 to 1.2 m and at an elevation of every wall. Write `planes` with the numbers from the slices.
2. `planes.py WORK` measures them. `within` must be a clean part of the wall. A surface that it names as bent, a share below 60 % within 3 cm, or a lean in a new building mean: look again. Measure the planes of all rooms in one run, so that the noise is that of the whole scan.
3. Write `pieces`, `build_pieces.py WORK`. Names of planes instead of numbers keep corners closed.
4. Read the distances to the scan, and look at every line with `LOOK HERE`.

Typical mistakes: a wardrobe taken for the wall; the plane of a picture frame instead of the wall; one wall that is in truth two with a step; a door that was open.

## Step 5: take the things from the scan

1. Write a box for every thing into `objects`, generous, because a connected lump goes to the box that holds most of it.
2. `frames.py WORK close`, `fuse.py WORK fine`, `objects.py WORK`.
3. Read what it prints. Folded above 1 % (plants 2 %) are burrs. "In no box" lists what you forgot.

The order inside of `objects.py` is the result of a failure: smoothing and then reducing a mesh with slivers folds triangles into burrs. Do not add more smoothing against burrs.

## Step 6: color, Blender, compare

1. `frames.py WORK front <plane> ...` for every wall with a picture, a mural or writing.
2. `bake.py WORK architecture`, `bake.py WORK objects`.
3. `blend_scene.py WORK <name>` writes `.blend` and `.glb`. It does not replace older files unless told so; give a new version a new name.
4. `side_by_side.py WORK`: splat, textured model and grey model from the same camera. Then the same from two or three places that matter to the user.

The light of the scan is in the texture. If the user wants to light the scene anew, say that lamps and shadows are painted in.

## Look at pictures, cheaply

Numbers missed a lost lamp leg, a red panel behind glass and a smeared mural. Pictures showed them at once. So look after **every** step. But pictures cost a lot of tokens:

- Look at sheets with several views first. Open one view in full size only where something is doubtful.
- Do not look twice at a picture that has not changed.
- If your app can give work to a smaller, cheaper model, and the user agrees to it, let that one sort: is the picture empty or black, is the thing in it, which views are blurred, which of these thirty deserve a closer look. Ask for a list, and for "not sure" where it is not sure.
- Look yourself, with the strong model, at everything that decides: what a surface is, the quality map, burrs and double walls in the grey pictures, the last comparison. Small faults are easily missed there.

## Done means

- [ ] Every room was seen in textured **and** grey pictures, beside the splat from the same camera.
- [ ] Straight walls are straight, without holes, with few polygons. No second surface behind them.
- [ ] Round things are round. No burrs; folded below 1 %.
- [ ] Nothing is missing that the user named as important. Thin legs and lamps are there.
- [ ] Every object has a sensible name and can be moved alone.
- [ ] Pictures on walls are sharp and in the right place.
- [ ] The file was opened in Blender without an error.

Then tell the user, in short words: where the files are, what was left out, where the color is invented (`bake.py` names it), what is weak, and whether the scale comes from a real size or from the scan. Small holes in plants and thin parts are normal; say it, and mend them only if asked.

## What goes wrong, and what helps

| You see | Cause | Do |
|---|---|---|
| Wavy walls, millions of triangles | The wall came from the scan | Make it a plane in `pieces` |
| Burrs on soft things | Folded triangles | Never another mesh reduction after `objects.py`. Smaller voxel, or `close` views are missing |
| Flickering double wall | Rest of the scan beside the plane | The plane is wrong by some cm: measure it again |
| Few clear pixels in `frames.py` | Junk in the air, wrong unit, `reach` too short | `leave_out`, `--scale`, `reach` |
| Smeared ceiling or columns | Junk or few cameras in the scan itself | Cannot be repaired. Offer an even color |
| A picture on the wall is shifted | Wall and scan are some cm apart | `frames.py WORK front`, measure the plane again |
| Lost legs | Thinner than two voxels | `tube` in `pieces` |
| Out of memory | Big scan | Smaller zones, one after the other; bigger voxel |
| Crashes at random places, other runs are fine | The computer, not the scan. Seen on one PC with an Intel i9-14900KF | Run again. There it helped to bind Python to the efficiency cores |

Time on an RTX 4070 Ti SUPER for the tested scan: the slowest script took about seven minutes. Looking, deciding and asking takes most of the time.

## Other ways

If the surface of the scan itself is too poor for an important object, other programs may do better from the original photos or video: photogrammetry, or PlanarGS for rooms with plain walls. We have not tested them. Mention it in the report then, not before.

## job.json

Metres, z up, the floor is 0: the same as in Blender. `inspect_splat.py` starts the file and owns `source` and `to_room`; you write the rest. The docstrings of `planes.py`, `build_pieces.py`, `objects.py` and `frames.py` describe every key.

```json
{
 "answers": {"what": "office, new", "scale": "door is 2.10 m, measured"},
 "zones": {"hall": [-4.2, 6.1, -3.0, 5.2, -0.1, 3.3]},
 "leave_out": {"view_outside": [6.0, 9.0, -3.0, 5.2, -0.1, 3.3]},
 "reach": 7,
 "planes": {
  "floor":   {"axis": "z", "side": 1,  "near": 0.0,  "within": {"x": [-3, 5], "y": [-2, 1]}},
  "ceiling": {"axis": "z", "side": -1, "near": 3.1,  "within": {"x": [-3, 5], "y": [-2, 4]}},
  "west":    {"axis": "x", "side": 1,  "near": -4.0, "within": {"y": [-2, 4], "z": [0.4, 2.8]}}
 },
 "pieces": [
  {"name": "Wall_west", "kind": "wall", "at": "west", "u": [-2.8, 5.0], "v": ["floor", "ceiling"],
   "holes": [{"u": [0.5, 1.4], "v": ["floor", 2.1], "deep": 0.1, "closed": "Door_west"}]},
  {"name": "Column_1", "kind": "lathe", "centre": [1.2, 0.4], "profile": [[0.3, 0], [0.25, 0.2], [0.22, 2.9], [0.35, 3.1]]}
 ],
 "objects": [{"name": "Sofa_1", "kind": "soft", "group": "Furniture", "box": [-1, 1.4, 2, 3.2, 0, 1.1]}]
}
```
