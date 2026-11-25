---
name: image-cutout-white-background
description: Cut a product or subject out of an image and render it on a pure white background at an exact size and DPI.
---

# Image cutout on a pure white background

Use this skill when the user wants one subject extracted from an image and
delivered as a marketplace-ready image: RGB PNG, pure `#FFFFFF` background,
hard edges with no soft or semi-transparent fringe, and an exact pixel size and
resolution.

The actual cutout runs in the bundled `image-cutout` MCP server. Do not try to
remove the background with an image editor, a vision model, or a shell command;
call the tool and verify its result.

## Ask the user for the inputs

Before calling the tool, collect these values. Ask for them explicitly and do
not invent a file path.

| Input | Required | Meaning |
| --- | --- | --- |
| `image_path` | yes | Local path to one PNG, JPEG, or WebP image containing one clear subject. |
| `output_path` | yes | Local path where the finished PNG should be written. It must differ from `image_path`. |
| `width` | yes | Output width in pixels, 1–8192. |
| `height` | yes | Output height in pixels, 1–8192. |
| `dpi` | yes | PNG resolution metadata, 72–1200. Use 300 unless the user asks otherwise. |
| `mask_source` | no | `auto` (default), `alpha`, or `rembg`. Use `alpha` for an already transparent PNG; use `rembg` for an opaque photo. |
| `alpha_threshold` | no | 1–255, default 128. Lower keeps more semi-transparent pixels; higher removes more fringe. |
| `edge_erode` | no | 0–2, default 1. Pixels removed from the binary mask to eliminate a one-pixel halo. |

The subject should be clearly separated from its original background. If the
image contains several products, ask the user which one to keep; the bundled
server extracts the dominant foreground, not a user-selected region.

If the source is a JPEG or an opaque PNG, the first run may download the
`u2net` model used by `rembg`. Tell the user this can take a moment.

## Execute

1. Validate every input against `references/contracts/image-input.schema.json`.
   Reject sizes outside the ranges instead of silently clamping them.
2. Call the `cutout_white_background` tool on the `image-cutout` server with the
   collected arguments. The pipeline step is `cutout` and the capability is
   `image.cutout_white_background`.
3. Validate the returned object against
   `references/contracts/cutout-result.schema.json`.
4. Re-open the produced file and verify all of the following before reporting
   success:
   - the file exists and is a PNG;
   - the image mode is RGB and `has_alpha` is `false`;
   - the width, height, and DPI match the requested values (PNG stores DPI as
     pixels per metre, so allow a ±1 DPI rounding tolerance when reading it);
   - every pixel outside the subject is exactly `(255, 255, 255)`;
   - no pixel at the subject boundary is a blend of the subject and white.
5. Report the absolute output path, dimensions, DPI, `mask_source`, and
   `subject_pixels`.

If the tool returns `isError: true`, report the message and stop. Do not retry
with a different background colour, and do not post-process the output with a
resampling filter: that would reintroduce a soft edge.

## Why the edge is hard

The server converts the alpha channel (or the `rembg` mask) into a binary mask
at `alpha_threshold`, erodes it by `edge_erode` pixels, and resizes both the
subject and the mask with nearest-neighbour sampling. It then composites with
`paste(..., mask)` onto a new RGB canvas filled with exact white. The result has
no alpha channel and no interpolated edge colours, so there is no one-pixel
semi-transparent halo.

## Output contract

`cutout-result.schema.json` requires `output_path`, `width`, `height`, `dpi`,
`background` (always `#FFFFFF`), `has_alpha` (always `false`), `mask_source`,
`alpha_threshold`, `edge_erode`, `subject_pixels`, and `sha256`. Report these
values unchanged; do not rename the output file after the tool returns.

## Failure modes

- No readable file at `image_path`: ask again; do not guess.
- `no foreground` or an empty mask after erosion: the image has no visible
  subject, or `edge_erode` is too aggressive. Suggest a transparent PNG or a
  lower `edge_erode`.
- `rembg` missing or the model download fails: ask the user to install the
  bundled requirements or provide a transparent source and use `alpha`.
- Invalid width, height, or DPI: ask for a value in the documented range.
