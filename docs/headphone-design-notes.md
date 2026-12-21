HEADPHONE APP — Chris's decisions (2026-12-11):
1. His headphones: **Beats Studio Pro (2023), over-ear, ANC used OFF, Bluetooth, on a Mac** (confirmed from a list; the old wired Beats Pro is wrong). ANC-off differs from ANC-on — profiles named for the state, e.g. `beats-studio-pro-anc-off`.
2. Standalone Mac app: **system-wide AND renders.** Corrects everything the Mac plays via the free virtual device **BlackHole** + a menu-bar app, plus file-based processing for renders.
3. **Ten-band manual equalizer required.**
4. Same DSP engine ships as a module inside dj-set-maker AND as an independent Mac app in its own repo; that app's GUI must match the dj-set-maker GUI, so the GUI design decision comes first.
5. MIT-clean, no GPL/AGPL linked (subprocess at most), nothing phones home, no Apple Music. Cutting edge technically, sonically, code-wise, and aesthetically.
6. Correction foundation: **AutoEq** (jaakkopasanen, MIT, PyPI `autoeq`, thousands of headphones, parametric biquads + convolution FIR). Bluetooth AAC is not trustworthy above ~16 kHz, so cap the correction band instead of correcting what the codec discarded.

10-BAND EQ DESIGN RULE so nobody builds it wrong: profile-driven parametric correction and a fixed-octave graphic EQ are different objects; stacking them naively makes mush. Correction stays parametric (narrow, profile-driven); the ten-band is manual taste, not correction. Compose profile-then-manual, show the summed boost curve and consumed headroom, and say plainly that the 16 kHz band does almost nothing over Bluetooth AAC.
