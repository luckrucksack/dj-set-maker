# Headphone correction and spatialisation — what exists, what we use, and why

`[primary]` = read from the project's own pages; `[measured]` = run here; `[practice]` = how the
audio trade does it.

The ask was: a module that shapes the mix for a *specific* pair of headphones, chosen from a list,
plus a standalone app. That splits into three problems that are usually conflated:

1. **Where do the curves come from?** (a data problem — solved, and solved openly)
2. **What is a correction, and what is a taste?** (a doctrine problem, and the one that matters)
3. **How do you get a sound *stage* on headphones?** (a DSP problem with a 60-year history)

## 1. The data problem is solved — use AutoEq

| project | what it is | licence | verdict |
|---|---|---|---|
| **AutoEq** (jaakkopasanen) | 8,800+ headphones, measured by oratory1990/crinacle/Rtings and others, with *precomputed parametric EQ* text files per device per target. 16.5k stars. `[primary]` | **MIT** | **chosen.** The parametric EQ file is exactly the input this module needs: a preamp and ≤10 biquad bands. No audio, no model, no runtime network. |
| **OPRA** (Roon Labs, opra-project) | Open Profiles for Revealing Audio: community parametric presets, JSON, the format Roon and others consume `[primary]` | **"Other"** — a bespoke licence, not MIT/CC `[primary]` | not vendored. Great format, and the right thing to read for a device we lack, but a bespoke licence is a conversation, not a `pip install`. |
| **squig.link** (many measurers) | Raw frequency-response graphs per measurer, browsable, thousands of models `[primary]` | per-measurer, no standard | reference only. The data is real; the format is a web app, not a dataset, and the targets differ between measurers — mixing them into one set silently changes what "flat" means. |
| **Equalizer APO** | Windows system-wide EQ, config-file driven | GPL | Windows only; the *config format* is worth reading. |
| **eqMac / Lurar / SoundSource** | macOS system-wide EQ apps, some with AutoEq built in `[primary]` | mixed / commercial | the "app" answer already exists for *monitoring*. Ours is different: it is a renderer module first and an app second, so the same curve shapes a file, not just playback. |

Mostly one source and one target, and the exception is labelled. 26 of the 27 profiles in
`djset/headphones/data/profiles.json` are oratory1990-measured and AutoEq-flattened to the
**oratory1990 (Harman over-ear 2018)** target. The 27th, `beats-studio-pro`, is a **Rtings**
measurement on a **Bruel & Kjaer 5128** rig against AutoEq's **5128** target — a different rig and a
different target, which puts its band gains on a different scale. It is kept because it is the only
measurement of the headphone this project ships as its default, and it is quarantined rather than
merged: every device carries its own `target` and `rig`, the render names both, and nothing may
average, rank or compare across that line. A set assembled across targets *without* saying so would
be a set where "corrected" means two different things.

Regenerate with `python -m djset.headphones.fetch`; `--check` reports drift against upstream and
changes nothing.

## 2. Correction vs taste, and the mistake to avoid

A headphone correction says *the file is right and the phones are wrong*. It belongs in the
**monitoring** path — the standalone app — so that what you hear is what is in the file.

Baking the curve into a render says *make this file sound right on these phones and nowhere else*.
That is a legitimate deliverable (a personal listening copy) and a bad default (a master). So it is
a flag on the renderer and never a default, and the module's notes say when it was applied.

The curve itself is a **preference**, not a fact: Harman-style targets are what a population
prefers, and "flat" on headphones is not the same physical thing as flat from speakers (no room,
no crossfeed, the driver 2 cm from the ear). Anyone who treats a target curve as truth ends up
correcting a preference they never checked.

## 3. Sound stage on headphones: crossfeed, not reverb

A speaker pair gives each ear both channels, with a level difference and a ~0.3 ms time difference,
and that is the cue the brain reads as "out there". Headphones deliver each channel to one ear only,
which is why a hard-panned mix sits inside your skull.

| technique | what it does | status here |
|---|---|---|
| **Bauer / bs2b crossfeed** | low-pass (~700 Hz) the opposite channel, delay it ~0.3 ms, mix a fraction in. Bass becomes shared, treble stays local. | **chosen.** Cheap, causal, no latency, no head-related database. `crossfeed` 0–1 in the module. |
| **HRTF convolution** (Apple `AVAudioEnvironmentNode`, SpatialAudio, HeSuVi) | convolve with a measured head-related impulse response; can place sources in 3D `[primary]` | **not used for the mix.** An HRTF is *someone else's head*; convolving a finished stereo mix through one adds a colouration the mixer did not choose and cannot undo. It is a monitoring toy, and Apple already ships it. |
| **Mid/side width** | scale the side signal | **chosen, as a taste knob** (`width`), applied *after* the correction. |
| **Reverb / "spatialiser"** | adds early reflections | rejected. It is an effect on the music, not a stage for it, and it is not what "good sound stage" means. |

## 4. What shipped

**In the repo** — `djset/headphones/` (27 curated profiles, MIT curves, attributed) and the
`headphones` effects module: correction biquads + preamp, then optional crossfeed, then width.
`djset headphones list | show | curve`, and the module is a normal rack stage:

```
$ cat hp-chain.json
{"modules":[{"type":"headphones","model":"beats-studio-pro","crossfeed":0.3},
            {"type":"master","lufs":-14.0}]}
$ djset effects apply --chain hp-chain.json -o out.wav in.wav
```

`--chain` reads a file rather than an inline string, the output is `-o`, and a module is a `type`
with flat parameters — not a `kind` with a `params` object. An earlier draft of this example was
wrong on all three and would have failed if pasted; this one was run.

Tests compare the *rendered* impulse response against the analytic curve (0.2 dB), check that the
preamp is applied rather than re-normalised, and check that crossfeed moves bass across while
leaving treble local — the failure mode that blurs an image.

**Standalone — not shipped, and this doc should not pretend otherwise.** The brief asked for an app
as well as a module. What exists is the module; there is no `soundstage` app in this repo, and an
earlier draft of this section described one as though there were. The curve data, the band cap and
the composition maths all live in `djset/headphones/`, so an app is a UI over a solved problem
rather than a second DSP — but until it is built, `djset headphones` is the interface.

## 5. How high does it matter? — measured, not assumed

The engine clamps every profile to a transport band, 16 kHz for Bluetooth AAC. The reason written
into the code was that AAC does not carry content above ~16 kHz. **That reason is half wrong, and
the bench that checks it is `bench/aac_bandwidth.py`.**

Apple's own encoder (`afconvert`, the same AudioToolbox encoder CoreAudio uses for Bluetooth AAC on
a Mac), 20 s of stereo white noise, decoded back and compared against the source in third-octave
bands — decoded minus source, in dB:

| band | 128 kbps | 256 kbps |
|------|---------:|---------:|
| 8 kHz  | +0.3 | −0.2 |
| 10 kHz | +0.4 | −0.2 |
| 12.5 kHz | +0.5 | −0.2 |
| 16 kHz | −1.2 | −0.2 |
| 18 kHz | **−7.2** | −0.2 |
| 20 kHz | **−78.5** | −0.2 |

**At 256 kbps the link is flat to 20 kHz.** At 128 kbps the cliff sits between 16 and 18 kHz, and
above 20 kHz there is nothing at all. Apple Music and Bluetooth A2DP on a Mac negotiate the high
end, so the honest statement is: *128 kbps AAC truncates around 17 kHz; 256 kbps AAC does not
truncate anything.* A cap justified by transport alone is therefore wrong at the bitrate he
actually runs.

**The cap survives, on the ear instead.** Adult hearing tops out around 15–17 kHz and falls with
age, so a correction at 18 kHz is a correction with no listener. That is a different argument and a
better one, and it is the one the docs should carry.

**And it is a transition band, not a cliff.** A filter is not a switch: a shelf or peak centred at
18 kHz has a skirt that reaches down into 10–14 kHz, where he does hear, and a Q that rings. So
"nothing up there matters" is a constraint on *where the correction's energy is allowed to land*,
not permission to place filters up there freely. Clamping to the band and naming the dropped
filters in the report is the right shape — the filters that would have leaked get dropped, and the
ones that remain are the ones whose skirts stay inside the audible region.

**The rule, generalised:** correct only where there is both signal and a listener, and treat the
top of the band as a place energy must not leak *from*, not as a boundary you may sit on.

**The bottom of the band is the same argument, but the engine does not enforce it — yet, and this
paragraph has to say so.** Beats Studio Pro cannot reproduce much below ~20 Hz no matter what the
curve says, and almost no music carries meaningful energy under 30 Hz — the fundamental of a bass
guitar's low E is 41 Hz, and what sits below that is room rumble, plosives and DC. Boosting 20 Hz on
a headphone that cannot move that air is the same mistake as boosting 18 kHz into an ear that cannot
hear it: it spends headroom to produce nothing. **There is no low floor in the code today.**
`TRANSPORT_BANDS` carries only an upper band, the catalogue has no `floor_hz`, and a profile whose
lowest band sits at 31 Hz is applied as written. The rule the module should adopt is symmetric with
the upper cap — a per-profile `floor_hz`, bands centred below it dropped and named in the report —
and until it does, this paragraph is intent, not behaviour. Headroom spent below the reproduction
floor is headroom taken from the band that matters.

## 6. The Beats question, answered by the catalogue

Chris's phones are **Beats Studio Pro (2023), over-ear, over Bluetooth on a Mac**. The catalogue
carries four Beats entries, and they are four different measured responses rather than variants of
one:

| id | measurement | rig | target | anc |
|---|---|---|---|---|
| `beats-pro` | oratory1990 | over-ear | Harman over-ear 2018 | n/a (wired) |
| `beats-solo-pro` | oratory1990 | over-ear | Harman over-ear 2018 | unstated |
| `beats-studio3-wireless` | oratory1990 | over-ear | Harman over-ear 2018 | unstated |
| `beats-studio-pro` | **Rtings** | **Bruel & Kjaer 5128** | **AutoEq 5128** | **unverified** |

`beats-studio-pro` is the shipped default because it measures the actual product rather than a
relative, and it is the one entry whose gains are not on the same scale as the other 26 (§1). Two
things it does not claim. The ANC state is **unverified**: Rtings' measurement does not say whether
noise cancelling was engaged, and the two states are different filters, so no output calls this
curve ANC-off. And its 16 kHz band is an audibility limit, not a codec limit (§5) — the Bluetooth
link at 256 kbps carries to 20 kHz; the ear does not.

## 7. What was rejected, and why

- **Vendoring OPRA** — bespoke licence; and its presets mix targets from many measurers, which is
  the one thing that would make our set incomparable with itself.
- **HRTF for the mix** — see §3; it is a monitoring technique, and Apple ships it.
- **A "spatial" reverb** — an effect wearing a stage's clothes.
- **Auto-downloading curves at render time** — a renderer that touches the network mid-render is a
  renderer that fails on a plane. The data is 30 KB; it is vendored.
- **One profile per "Beats"** — the family has four different measured responses; collapsing them
  to one would be a lie about which measurement is in the file.
