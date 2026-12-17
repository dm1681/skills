# Manufactured things: props, furniture, machines, buildings

## Think like the maker

Before modelling a part, say how it is made and held: turned, moulded, cut,
bent, cast, sewn; glued, screwed, hinged, resting. This decides its edges, its
draft, its gaps and where it touches its neighbours. Wood has a board
thickness; sheet metal has a bend radius; a moulded shell has a parting line.

## Build script shape

```python
def build(height=.095, radius=.041, wall=.0035, handle_gap=.028, edge=.0012):
    ...                      # bmesh / bpy.data, one object per part, metres
    return {"rim front": (0, -radius, height), "handle top": (...)}   # points you can also mark in a photo
if __name__ == "__main__":
    build()
```

- Derive positions from the neighbour, not from a typed number: the handle's
  root is *on* the cup's wall at that height. Then no parameter can detach it.
- Turned parts: revolve one profile with 8-15 points. Swept parts: a curve
  with a cross-section (`bake` cannot paint it: convert it to a mesh and unwrap it first). Repeats: one mesh, many objects.
- A scene of many pieces: one model and one spec each, with `"ground": false` for what rests on another, then
  one file that places them and is linted for contact. Texels per metre follow the distance from which each is seen.
- The same script runs under `m3d run`, `search` and `--save`.

## Fit

`search --optimise N`: about N evaluations in all. Start near 150 times
the number of parameters, shared by two restarts; a simple object scores 10-25 a
second. Include the anchors you can mark: they decide the things an
outline cannot see. Read the result's warnings: `undetermined` names what the
pictures do not fix, `not_seen_so_left_at_start` what made no difference to them, `at the edge of its range` a range or form that is wrong,
and `only one restart reached this score` a search that has not converged.

Define `penalty(**params)` in the build script to rule out what cannot be (a wall
thinner than 2 mm, a handle that crosses the body): return 0 when all is well and
about the size of the misfit you would accept instead. One view never separates
size from distance, and more views of unknown place settle the shape but not the size: fix one real
measure, or give cameras whose distance from each other was measured.

## Edges, the first thing that reads as fake

No real edge is sharp. It catches a thin highlight.

| Edge | Radius |
|---|---|
| Machined metal, glass rim | 0.2-0.5 mm |
| Moulded plastic | 0.5-2 mm |
| Furniture wood | 1-3 mm |
| Cast metal, ceramic | 1-4 mm |
| Concrete, stone, worn timber | 3-15 mm |

- Bevel modifier: width from the table, 2-3 segments, limit by angle, clamp
  overlap on. Then Weighted Normal last, so flats stay flat.
- Curved and flowing hard surfaces (car panels, helmets, moulded shells): a
  low cage with Subdivision Surface, edge creases or close support loops where
  it turns sharply, and Shrinkwrap to a smooth guide where the highlight must
  not ripple. Look at it in `raking` and with a striped reflection.
- A hard edge needs a UV seam, or the baked normal map shows a line.
- Booleans: exact solver, then bevel the new edge. A dark smear over a flat
  face is a shading fault: weighted normals, or a supporting edge.
- Flat n-gons on rigid things are fine. Quads matter where a surface bends or
  is subdivided.
- Round things: n >= pi / acos(1 - e / r) segments, with e one pixel in mm at
  the closest view. A 40 mm radius seen at 4 px/mm needs 29 as a
  minimum and looks smooth from 64.

## Details that carry realism

- Gaps between panels are 0.3-1.5 mm and have depth. Screws sit in
  recesses. Feet lift things off the table. Cables leave through something.
- Vary the copies: a degree or two of turn, 1% of size, another patch of the
  texture.
- Wear goes where hands, feet and corners touch; dust where they do not.

## Common sizes

Mug 95 x 82 mm, wall 3.5 mm, 25-30 mm behind the handle. Seat 450 mm, table
740 mm, worktop 900 mm. Door 2000 x 800 mm with the handle at 1000 mm. Stair
riser 170 mm, going 280 mm. Brick 215 x 102 x 65 mm. Laptop 310 x 220 x 16 mm.

## Buildings and modular pieces

Choose a grid (often 0.5 or 1 m), put origins on it, and give walls their real
thickness (stud 100-125 mm, brick 215 mm or more). Test seams by placing two
copies side by side under `raking`. One trim texture shared by many pieces
keeps texel density equal.
