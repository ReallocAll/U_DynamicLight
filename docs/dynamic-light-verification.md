# Dynamic-light refactor verification

## Scope and behavior

This change keeps the existing self-only lighting model: a holder receives their
own fake block packets. It does not broadcast lights to other players or modify
server blocks, inventories, recipes, or item brightness values. Two players at
the same coordinate have independent client state.

- Every online player is processed, even when an earlier player's light is unchanged.
- When the head cell is air, send exactly one fake light at that position:
  the existing fast path performs one block lookup per refresh tick.
- When the head cell is non-air (buttons, doors, bars, vegetation, water,
  custom partial blocks), consider the feet, four horizontal head neighbours,
  above the head, four foot-level neighbours, and reachable diagonals. A
  diagonal only qualifies when an orthogonal neighbour on its level is air.
  The existing two-high passage through *known* vegetation/water can also
  reach one extra cell above; no search may jump diagonally over solid walls.
  Every source position must be **real air** in the current server world.
- Up to **three** nearby client-only light blocks may be active per holder
  during obstruction. Valid previous sources remain active whenever possible,
  even as the holder moves within the immediate neighbourhood. Newly needed
  sources are sent before stale sources are restored, so a change of anchor
  does not first extinguish all local lighting. All sources are tracked
  independently; brightness changes, stale-source removal, light-off and
  plugin disable update/restore every position.
- Keeping three valid sources in a blocked-head scene requires just four
  block checks per tick (one head plus three old source checks). The initial
  obstructed search and fully obstructed scenes require additional nearby
  reads. When stopped in normal air, the single-source path remains unchanged.
- Every source's packet is suppressed until moved, changed in brightness or
  due for a direct reapply after about 20 ticks (rounded to the refresh
  interval), to recover from ordinary world/chunk packets overwriting the
  client-only fake block. Movement can send up to three new/updated light
  packets plus three restores; steady obstruction reapply sends up to three.
- Every restore reads the current real block runtime ID; no actual world block
  is modified. Player lights are only visible to their own client, including
  when multiple players coincide. An unknown solid block is not interpreted
  as a general passable path for distant searches.
- Limitation: fully enclosed water, dense non-air terrain or an area with no
  reachable air still cannot host a light. Bedrock client light recalculation
  and visual smoothness are **not proven** by packet-level or unit tests.

- Join, quit, and dimension-change callbacks discard stale state. Old-dimension
  restoration is never sent to a player in a different dimension. Disable cancels
  the scheduled task and restores online players in the matching dimension.
- A valid `/ud` interval is written to `config.json` and immediately replaces the
  scheduler task. Changing offhand toggles alone does not restart the task.
  Reload stages the replacement before cancelling the old task and atomically
  replaces the JSON file; scheduler/write failures leave the previous live
  settings/task intact, report an error, and allow retrying the same values.

## Automated verification

From the repository root, with Python 3.11–3.15:

```sh
python -m pip install . build
python -m unittest discover -s tests -v
python -m compileall -q src tests
python -m build
```

The tests call the actual plugin methods and form/event callbacks through a small
Endstone API double. Packet serialization uses the real `mcbe-binarystream`
2.1.0 dependency, including a byte-level golden for a negative-height signed position.
They cover single- and multi-source updates around grass, water, iron bars,
buttons, doors, trapdoors and walls; stationary reapplication, moving without
blackouts, independent restoration and brightness changes; dimension/quit/
rejoin/disable cleanup, multiplayer isolation, scheduling, failure handling
and packet encoding. CI builds one universal wheel and source distribution,
then installs that exact wheel and its real dependency on Python 3.11, 3.12,
3.13, 3.14, and 3.15 to run the same 48 tests. The release is blocked unless every matrix entry passes.
The package declares `>=3.11,<3.16` and pins `mcbe-binarystream==2.1.0` to the
verified serializer version. This Python matrix does not establish that every
Endstone binary distribution embeds each supported Python version.

## Compatibility and remaining in-game checks

The packet layout remains the existing release's signed XYZ `BlockPos`, packet
21, flags 3, main block layer 0. This targets Bedrock protocol 944+ (1.26.14+) and
the reported Endstone 0.11.14 / Bedrock 1.26.52.3 environment. It does not add a
legacy unsigned-Y protocol path. Endstone API calls/events were checked against
v0.11.3 source; `api_version` remains 0.11.

Unit tests and a wheel build do not establish client-rendering behavior.
Previous single-source versions were checked using EndPilot on BDS 26.65 and
26.71; the **new multi-source version has not yet passed a real BDS/EndPilot
or graphical-client test**. Packet receipt alone cannot prove that lighting
renders smoothly. Before deploying widely, test with a graphical client:

1. At night, hold a torch and walk/sprint/jump between open ground, one-block
   grass, two-block grass, ferns, tall flowers, and a water edge. Check for visible
   gaps and verify the vegetation/water still looks normal.
   Repeat next to iron bars, buttons, closed/open iron doors, trapdoors
   and narrow stronghold passages; compare smoothness against 260522.post2.
2. Keep one holder still while another walks and changes main/offhand brightness.
   Put both at the same coordinate; removing one light should not affect the
   other holder's view.
3. Place/change a real block at the old fake-light coordinate, move away, and
   verify the block appears correctly. Let a normal chunk/block update overwrite
   a stationary light and check that it returns within the reapply period.
4. Change dimensions, reconnect, teleport, and reload/disable the plugin. Check
   for stale light at the old coordinate and unrelated block changes in the new
   dimension.
5. Save `/ud` intervals 1 and 3, confirm the JSON and update cadence, then restart
   and verify the saved value is used.

Nearby reads use Endstone's world API; it does not expose general world-height
bounds or guaranteed unloaded-block behavior. Custom-height dimensions, extreme
world boundaries, custom passable blocks, and client chunk-arrival timing still
need server-specific testing. A displaced air light can have a slightly different
illumination shape from a head-position light. Equal-distance stickiness reduces
packet churn but cannot guarantee even lighting in narrow or fully submerged spaces.

## API/protocol references

- [Endstone v0.11.3 block bindings](https://github.com/EndstoneMC/endstone/blob/v0.11.3/src/endstone/python/block.cpp)
- [Endstone v0.11.3 scheduler bindings](https://github.com/EndstoneMC/endstone/blob/v0.11.3/src/endstone/python/scheduler.cpp)
- [Dimension/quit event timing](https://github.com/EndstoneMC/endstone/blob/v0.11.3/src/endstone/runtime/bedrock_hooks/script_player_gameplay_handler.cpp)
- [Version-dependent UpdateBlock position schema](https://github.com/EndstoneMC/bedrock-protocol/blob/main/protocol/block.py)
- [Official vanilla block names](https://learn.microsoft.com/en-us/minecraft/creator/commands/enums/block?view=minecraft-bedrock-stable)
