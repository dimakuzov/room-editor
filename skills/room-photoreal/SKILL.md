---
name: room-photoreal
description: Turns a preview frame of a 3D room model into a photorealistic interior image. ChatGPT and Codex only, it needs their built-in image generation.
---

# Photorealistic render of a room

## Requires

- ChatGPT or Codex with their built-in image generation. Nothing is installed.
- A picture of the model from the wanted viewpoint, see "Input".

Without image generation say so and offer only the prompt text.

This is an illustration, not a measured render: proportions and details can drift. For an exact picture use the Blender render.

## Input
- One frame of the model from the wanted viewpoint, without interface panels (the view saved by the 3D viewer, a screenshot or a Blender render). Required: ask for it if it is missing. When the user has pressed Render in the 3D viewer, it is `HOME/viewer/state/request.png`, and `request.json` beside it says which room, when, and what is in the view; HOME is the folder with `models`, see the skill `room-viewer`.
- Names of the objects, from `request.json`, from `room.json` of the room or from the frame itself. If their places and sizes are known too, use them only to tell which thing in the frame is which.
- The time of day, if the user names one.
- Optional photos of real items.

## References
At most 6 images, the frame included. Use only objects visible in the frame. When there are more photos than places, prefer items the user named, then items that are large in the frame, then distinctive ones. Describe everything else in the prompt.

## Freedom levels
- **Texture only**: coverings of walls and floor, baseboards. Shape, pattern and colors stay exactly.
- **Adapt**: every other object. The shape changes just enough to look real and stays within its main outline.
- **Free**: paintings, cornices and mouldings. Place, outer size, subject and general colors stay, the rest is redesigned.

The view outside the windows is **Adapt**. What the real camera shows beside the model, such as a real wall or a person's hand, is not part of the room: continue the model there.

The user can move any item to another level.

**Wishes** of the user for one picture, such as "evening, the floor lamp is on, a plaid on the bed", change light, time of day, weather and mood, and may add small soft things that lie or stand on what is there: a plaid, cushions, flowers, books. They win over the time of day. They never move, resize, replace or remove an object, never change the room or its coverings, and add no furniture; that belongs into the model, not into the picture.

## Prompt
Write it in English, one item per line, without list markers. Name objects in general words and add no description of their details: the image model invents them within the freedom level. Leave out empty groups.

```
Image 1 is a 3D preview of a real room. Turn it into a photorealistic interior photo with the same framing and camera angle.

Keep the camera, the room geometry and the place and size of every object. Do not add, remove or move objects.
Each object has one of three freedom levels.

Texture only: keep shape, pattern and colors exactly, add only real material texture.
Adapt: change the shape just enough to look real, strictly within the object's main outline. Invent natural details yourself.
Free: keep the place, outer size, subject and general colors, redesign everything inside freely.

Texture only
<names>

Adapt
<names>

Free
<name, and its subject if it has one>

Wishes
<what the user asked for, one per line, in plain words>

<light>
```

With wishes, the sentence about adding becomes: Do not remove or move objects, and add only what stands under Wishes.

The last line by the time of day, day if nothing is said. If the wishes name another light, write that light instead:
- day: Soft natural daylight and realistic shadows.
- evening: Low warm sunlight outside, the first lamps are on inside, realistic shadows.
- night: It is night outside, the room is lit by its lamps, realistic shadows.

With photos, add after the first line:

```
Images 2 to <n> are photos of real items. Use them only for the look of these items, take position and size from image 1.
Image 2 is <name>.
```

## Run
Make one image per request: each one uses up much of the plan's limit. Compare it with the frame: the same objects, in the same places, at the same sizes, with the same patterns. Tell the user what drifted and repeat only if they agree, naming the drift in one added line. Answer in the user's language.
