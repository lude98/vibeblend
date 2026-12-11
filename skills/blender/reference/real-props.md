# Props without a reference model

An AAA prop reads as real because its measures, its manufacture and its wear are right, not because it was copied.
Build it from what the object is.

## Order

1. **Parts and how each is made.** A claw hammer: handle (hickory, sawn and sanded), head (forged steel: face,
   neck, eye block, claw), maybe a wedge. The manufacture decides the edge radius, the form tool and the wear.
2. **Measures.** From the table below, or derived from the hand and body (below). Write them as constants at the
   top of the build code; everything else follows from them.
3. **Big form, clay.** Block out every part at real size and look at the silhouette from the side, the front and
   above (view `view='quad'`, `shading='solid'`, `target=` the parts). It should name the object at thumbnail size
   before any detail exists. The `design:` line of the check sheet gives the size: compare it with the table.
4. **Medium and small forms** (about 60/30/10 % of the surface): transitions (neck into cheek), panels, beads,
   rims, rivets, knurls, wedge, ferrule. Small forms go on a `<Part>_high` when the budget is tight.
5. **Material story** from the manufacture and the use: what is bare, painted, oiled, polished by hands, chipped by
   blows, dirty near the ground. One material slot per finish (a bare striking face is its own slot).

## Manufacture -> edge radius, tool, finish

| made by | edge radius | tool | finish and wear |
|---|---|---|---|
| forged (hammer and axe heads, wrenches, tongs) | 1-3 mm, flowing transitions | `vb.loft` (shape 2.5-4) | paint or black oxide; striking faces and bits bare, polished (`steel`, rough 0.25-0.35) |
| turned (file and chisel handles, knobs, bottles, legs) | 0.5-2 mm, crisp shoulders | `vb.loft` straight path (round sizes; `smooth=False` for shoulders) | lacquer or oil; hand polish |
| cast (iron, aluminium housings, vices) | 2-6 mm, draft 1-3 degrees | `vb.mesh(bevel=)`, `vb.loft` | rough (0.6+), paint over casting texture |
| pressed sheet steel (cans, boxes, lockers) | 5-15 mm bends | `vb.mesh(bevel=)` + `vb.stamp`, `vb.tube` rolled rims, `vb.rivets` | paint chipped at edges to bare metal |
| bent rod or tube (handles, frames, rails) | bend 1-3 x the rod radius | `vb.tube(fillet=)` | paint or plating worn where held |
| injection-moulded plastic | 1-3 mm, ribs, bosses | `vb.mesh(bevel=)`, `vb.loft` | rougher (0.5-0.7), scuffs, no chipping |
| sawn and planed wood | 1-2 mm arrises, sanded handles 3-6 mm | `vb.mesh(bevel=)`, `vb.loft` | grain along the longest axis (`grain_axis`), darker end grain and hand-polished grip |
| machined steel | 0.3-1 mm chamfers, flat faces | `vb.mesh(bevel=)` | brushed or ground (`brushed`), oily dirt |
| rubber | 2-5 mm, soft | `vb.loft`, `vb.mesh(bevel=)` | matte (0.8+), lighter where rubbed, dust |

`vb.loft(path, sizes, shape=)` sweeps a cross-section that changes along a path: a handle swells and thins, a neck
runs into a square cheek (`shape=[2, 2, 3, 4]`), a claw tapers to its tip. A straight path with round sizes is a
lathe (bottles, knobs, legs, cans). Where two parts meet, run one a few mm into the other (the handle into the eye,
the face into the head): its end and end rounding stay hidden, and the checks skip edges buried inside a part.

## Body measures (for anything held, sat on, walked through)

| measure | value |
|---|---|
| palm width / power-grip length | 85-95 mm / handle grip 100-130 mm |
| power-grip diameter | 30-40 mm (oval 32 x 24 on striking tools) |
| precision grip (pen, screwdriver tip) | 8-15 mm |
| finger opening (trigger guard, handle loop) | >= 25 mm wide, >= 90 mm long for four fingers |
| button, key | >= 10 mm |
| seat height / table top / kitchen counter | 450 / 750 / 900 mm |
| door handle height / light switch | 1050 mm |
| stair step | 170-180 mm rise, 280 mm tread |
| eye height standing | 1600 mm |

## Real measures

| object | overall | key parts |
|---|---|---|
| claw hammer 16 oz | 330 mm | head 130 mm: face dia 30, neck dia 20, eye block 26 x 40, claw 2 prongs (V 0-5 mm) dropping 35 mm; handle oval 32 x 24, waist 26 x 19 |
| sledgehammer 4 kg | 900 mm | head 170 x 60 x 60, chamfered octagonal; handle oval 40 x 30 |
| hatchet / felling axe | 380 / 900 mm | head 150 / 200 mm long, bit 90 / 115 mm, eye 45 x 20 / 65 x 28 |
| combination wrench 13 mm | 170 mm | shank 18 x 6, ring end dia 22, open jaw 13 mm at 15 degrees |
| screwdriver | 200-250 mm | handle dia 32 x 100, shaft dia 6 x 100-150 |
| crowbar | 600 mm | hex bar 16 mm, curl radius 30, claw split 3 mm |
| shovel | 1150 mm | blade 230 x 290 x 2 mm, shaft dia 38, D-handle 120 wide |
| chef's knife | 330 mm | blade 200 x 45 x 2.5, handle 130 x 25 x 18 |
| arming sword | 950 mm | blade 760 x 50 x 6 (diamond section), guard 200, grip 100, pommel dia 45 |
| round shield | dia 800 mm | boss dia 150 x 70, planks 8-10 mm |
| pistol (full size) | 200 x 140 x 35 mm | barrel 115 mm, grip 55 x 30, trigger guard 25 x 40 |
| jerry can 20 l | 345 x 165 x 470 mm | 14 mm pressed corners, triple handle, X stamping |
| ammo box (.50 cal) | 305 x 155 x 190 mm | lid 35 mm, latch on the end, folding handle |
| oil drum 200 l | dia 585 x 880 mm | two rolling hoops, rims, bung dia 50 |
| euro pallet | 1200 x 800 x 144 mm | boards 22 mm, blocks 145 x 100 x 78 |
| bucket 10 l | dia 300 top, 250 base, 270 high | rolled rim, wire handle dia 4 |
| fire extinguisher 6 kg | dia 160 x 560 mm | valve 120 high, hose 500 |
| beer bottle 0.5 l | dia 68 x 245 mm | neck dia 26, crown cap dia 32 |
| coffee mug | dia 82 x 95 mm | wall 4-5 mm, handle loop 25 x 55 |
| brick (DIN NF) / concrete block | 240 x 115 x 71 / 390 x 190 x 190 mm | 3-5 mm worn arrises |
| chair | seat 450 high, 420 x 420 | back top 850-900, legs 30-40 mm |
| interior door (DE) | 2010 x 885 x 40 mm | frame 60-70 wide, handle at 1050 |
| traffic cone | 750 mm | base 380 square, two reflective bands |
| smartphone | 150 x 72 x 8 mm | corner radius 8-10 |

Unknown object: derive it. What does a hand, a foot, a body do with it? What load does it carry (wall and bar
thickness)? How was it made (the table above)? Prefer a size a reader can check (a door, a hand) over a guess.
