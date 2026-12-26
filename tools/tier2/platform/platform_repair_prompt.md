Your earlier front end did not pass the automatic gate (round {ROUND} of {MAX_ROUNDS}). The gate report is in gate_report.txt in this directory. Read it, then fix platform/pacman_play.c (and web/index.html, web/build_web.sh, Makefile if the report names them) so the gate passes.

How to read the report:
- "build" lines: compiler errors or warnings in one of the three configurations (headless, SDL2, browser). Fix them first.
- "pictures": the digest of the digest of the oracle's frame f is compared with the digests of your frames f+0 to f+24. A frame that matches at no offset is wrong. When a reference picture exists, the report lists the number of differing pixels, their bounding box and the first differing pixels as `x,y: yours / reference` in frame-buffer bytes (`(colour & 0x3F) | flag`, flag 0x80 normally). Use those to find the rule in SPEC.md (sections 4 and 5) that you implemented differently: scroll registers, nametable mirroring, attribute selection, sprite line timing (one line late), 8 sprites per line, priority, flips, left-edge masks, palette mirrors, the flag byte.
- "sound": silence before the game starts, audible afterwards, no flat clipping (SPEC.md section 7).
- "cli": a command-line option from SPEC.md section 9 did not behave as specified.

Test yourself as described in the first prompt (make headless; run the replays; inspect the PPM). Do not modify any file other than the deliverables. Finish with a short report: what was wrong, what you changed.
