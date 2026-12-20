# In-game test results

Tests were run on Windows with the Steam build. All were leader battles unless noted.

## Safe fields [verified]
Changing these on a playable slot works, alone or combined:

- Voice ID, Weapon ID, Moveset ID, Model ID and Params 7-10
- Param 4 edits are safe
- Voice, Model, Moveset and Weapon ID work independently, so they can be mixed (the fork README gives Ayane's model with Ryu's moveset as an example)
- The full "Sayo" swap works, and the UI shows Sayo through Params 8-10 (the in-game name follows Params 8-10)

## Name ID crash [verified]
- Changing Name ID on a playable slot crashes at battle start. The menu shows "Zhao Yun" (fallback to name index 0).
- Analysis on an unprotected build (`Star_US_1.exe`): the crash is at RVA `0x3654cc`, where `mov rax,[rbx+0x58]` returns null and `[rax+0x20]` then faults. The `+0x60` pointer is null-checked and `+0x58` is not.
- `swap` therefore excludes Name ID by default, and adding it prints a warning. Keep it only for NPC-only slots.

## Weapon ID [verified]
- Swapping Weapon ID (Ayane or Sayo values) showed no visible change. The Hero Info card ("Ryu Hayabusa - Ice", Attack 32) stayed the same after the stats and weapon swaps.
- Weapon stats are therefore unchanged by a swap. This is the main unsolved part of the Ryu to Sayo mod.

## Unfixed [verified]
- The character-select model preview still shows Ryu. Candidate fields: Unknown 6, Unknown 11, flag 27 and the `018` / `027` tables.

## Not run yet
Everything in 05 under "Tests to run next".
