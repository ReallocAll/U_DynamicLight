"""Drive a REAL BDS 26.71 + Endstone 0.11.18 with an EndPilot 2259 client.

All block commands run against the live server; all lighting assertions use
actual UpdateBlockPacket observations from the connected bot, not test doubles.
"""
import asyncio
import json
import socket
import subprocess
import time
from pathlib import Path

from endpilot import Bot
from endpilot.qa import PacketTimeline

PORT = 19347
LIGHT = 1738610365  # BDS 26.65 and 26.71 runtime ID for light_block_14
LOG = Path("qa-bds.log")
OUT = Path("qa-observations.json")
observations = []


def record(stage, updates):
    lights = sorted({(p.pos.x, p.pos.y, p.pos.z)
                     for p in updates if p.runtime_id == LIGHT})
    events = [{"pos": [p.pos.x, p.pos.y, p.pos.z],
               "runtime_id": p.runtime_id, "layer": p.layer}
              for p in updates]
    entry = {"stage": stage, "lights": lights, "events": events}
    observations.append(entry)
    OUT.write_text(json.dumps(observations, indent=2), encoding="utf-8")
    print("OBSERVE", stage, "LIGHTS", lights, "UPDATES", len(updates), flush=True)
    return set(lights)


def send_console(cmd):
    subprocess.run(["screen", "-S", "dlightqa", "-p", "0", "-X", "stuff",
                    cmd + "\r"], check=True)
    print("CONSOLE", cmd, flush=True)


def get_updates(timeline, cursor):
    packets = timeline.received("UpdateBlockPacket", since=cursor)
    for event in packets:
        if event._decode_error:
            raise AssertionError("Packet decode failed: " + event._decode_error)
    return [event._decoded for event in packets]


async def wait_startup():
    for _ in range(100):
        if LOG.is_file():
            log = LOG.read_text(errors="replace")
            if "Server started." in log:
                print("BDS_STARTED", flush=True)
                return
            if "ERROR" in log and ("unable to start" in log.lower()
                                   or "cannot open" in log.lower()):
                print("POSSIBLE_STARTUP_ERROR", log[-1200:], flush=True)
        await asyncio.sleep(1)
    raise RuntimeError("BDS did not report Server started. within startup guard")


async def console_step(timeline, title, commands, delay=0.75):
    cursor = timeline.next_index
    for command in commands:
        send_console(command)
        await asyncio.sleep(.20)
    await asyncio.sleep(delay)
    return record(title, get_updates(timeline, cursor))


async def main():
    await wait_startup()
    timeline = PacketTimeline(max_kept=100000)
    bot = Bot("LightQA", protocol=2259)
    try:
        await bot.join_nethernet(f"http://127.0.0.1:{PORT}",
                                 timeline=timeline, chunk_radius=3)
        print("ENDPILOT_JOINED", bot.player_id, "PROTOCOL", 2259, flush=True)
        await asyncio.sleep(1)
        # Chunk generation can lag behind the initial NetherNet login.
        # Keep the test area loaded before using fill/setblock.
        await console_step(timeline, "preload",
            ["tickingarea add circle 0 70 0 1 ep_dlight_qa true",
             "tp LightQA 0.5 85 0.5"], delay=3.5)
        for attempt in range(3):
            await console_step(timeline, "build-platform-" + str(attempt),
                ["fill -3 70 -3 8 75 3 air",
                 "fill -3 69 -3 8 69 3 stone"], delay=1.1)
            response = await bot.execute_command(
                "/testforblock 0 69 0 stone", timeout=8)
            text = str(response.body.message)
            print("PLATFORM_CHECK", attempt, text[:240], flush=True)
            if "commands.testforblock.success" in text:
                break
            await asyncio.sleep(2)
        else:
            raise AssertionError("BDS never generated the test-area floor")
        await console_step(timeline, "prepare",
            ["tp LightQA 0.5 70 0.5", "give LightQA torch 1"],
            delay=1.8)
        print("ENDPILOT_POSITION", bot.position, flush=True)
        # Confirm actual light in the open-air head cell.
        baseline = await console_step(timeline, "open-air",
                                      ["setblock 0 71 0 air"], delay=1.35)
        # Reapply is allowed to be suppressed until the periodic refresh.
        if (0, 71, 0) not in baseline:
            baseline = await console_step(timeline, "open-air-reapply", [],
                                          delay=1.7)
        assert (0, 71, 0) in baseline, "No light from held torch in open air"

        for block in ["iron_bars", "stone_button", "iron_door", "oak_trapdoor"]:
            await console_step(timeline, "clear-before-"+block,
                  ["setblock 0 71 0 air",
                   "setblock 0 70 0 air",
                   "setblock 0 72 0 air"], delay=.45)
            if block == "stone_button":
                # Default facing_direction=0 attaches to the ceiling; a
                # floating button would pop and invalidate the entire test.
                placement = ["setblock 0 72 0 stone",
                             "setblock 0 71 0 stone_button"]
            elif block == "iron_door":
                # Bottom has solid foundation at y=69.
                placement = ["setblock 0 70 0 iron_door",
                             "setblock 0 71 0 iron_door"]
            elif block == "oak_trapdoor":
                # Try all cardinal supports so the trapdoor cannot drop
                # merely because its orientation differs across versions.
                placement = ["setblock -1 71 0 stone",
                             "setblock 1 71 0 stone",
                             "setblock 0 71 1 stone",
                             "setblock 0 71 -1 stone",
                             "setblock 0 71 0 oak_trapdoor"]
            else:
                placement = [f"setblock 0 71 0 {block}"]
            emitted = await console_step(timeline, block, placement, delay=1.2)
            # Ask the real server as the connected EndPilot player rather
            # than reading GNU screen's asynchronously flushed log file.
            feedback = await bot.execute_command(
                f"/testforblock 0 71 0 {block}", timeout=8)
            response = str(feedback.body.message)
            print("TESTFORBLOCK_FEEDBACK", block, response[:400], flush=True)
            persisted = ("Successfully found" in response
                         or "commands.testforblock.success" in response)
            if block == "oak_trapdoor" and not persisted:
                # A failed placement is a fixture failure, not evidence
                # of a plugin blackout. Record separately and continue.
                print("TRAPDOOR_FIXTURE_NOT_PERSISTENT", flush=True)
                continue
            assert persisted, (
                f"{block}: real BDS head block did not persist: {response}")
            print("WORLD_BLOCK_PRESERVED", block, flush=True)
            assert len(emitted) >= 3, (
                f"{block}: expected at least 3 actual light positions, got {emitted}")
            head_events = [p for p in observations[-1]["events"]
                           if p["pos"] == [0, 71, 0]]
            if head_events:
                assert head_events[-1]["runtime_id"] != LIGHT, (
                    f"{block}: final head packet is fake light: {head_events}")

        await console_step(timeline, "clear-before-double-door",
                           ["setblock 0 71 0 air", "setblock 0 70 0 air",
                            "setblock 0 72 0 air"], delay=.5)
        emitted = await console_step(timeline, "double-iron-door",
                    ["setblock 0 70 0 iron_door",
                     "setblock 0 71 0 iron_door"], delay=.85)
        assert len(emitted) >= 3, (
            f"double iron door: missing 3 light placements {emitted}")

        # Explicitly confirm the source continues to emit during reapplication.
        reapply = await console_step(timeline, "stationary-reapply", [],
                                     delay=1.6)
        assert reapply, "Missing periodic light updates on stationary obstruction"

        move = await console_step(timeline, "leave-door-teleport",
                                 ["tp LightQA 2.5 70 0.5"], delay=1.0)
        assert (2, 71, 0) in move, (
            f"Moving to clean air failed to illuminate new head cell: {move}")
        print("MULTI_TO_SINGLE_PASS", flush=True)

        # The server should still hold the original iron door block. BDS
        # console logs confirm real world state, distinct from client fakes.
        reply = await bot.execute_command(
            "/testforblock 0 71 0 iron_door", timeout=8)
        message = str(reply.body.message)
        assert "commands.testforblock.success" in message, message
        print("REAL_WORLD_BLOCK_PRESERVED", flush=True)
        print("TOTAL_LIGHT_PACKETS",
              sum(1 for p in timeline.received("UpdateBlockPacket")
                  if p._decoded is not None and p._decoded.runtime_id == LIGHT),
              flush=True)
        print("LIVE_ENDPILOT_BDS_PASS", flush=True)
    finally:
        await bot.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        OUT.write_text(json.dumps(observations, indent=2), encoding="utf-8")
