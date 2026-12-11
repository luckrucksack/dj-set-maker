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

## 5. How high does the correction go? — AutoEq's own fit limit

The engine fits a correction from 20 Hz to **10 kHz**, on every profile and every transport. The
number is not ours, and the reason has nothing to do with the codec.

**AutoEq's release notes for 2022-09-18**, describing the reworked parametric optimizer:

> "Parametric eq optimizer reworked. The new optimizer supports shelf filters, has a powerful
> configuration system, run 10x faster, has limits for Fc, Q and gain value ranges and **treats
> +10 kHz range as average value instead of trying to fix it precisely**."

**oratory1990**, whose measurements every preset here is built from, on why:

> "Why do you never use EQ to remove that drop at around 9-10 kHz on over-ear headphones? That drop
> is caused by the shape of the pinna, it depends strongly on how your exact ear is shaped. It's
> also very important for localization. On well designed headphones this drop is always present…
> when a headphone exhibits a peak in that area (it's often enough just to not exhibit a drop) is
> very often perceived as hissy, sharp or zingy."

So the rule the field actually follows: **fit 20 Hz–10 kHz; above 10 kHz average rather than fit.**
The response up there is dominated by pinna and ear-canal geometry that differs per person, so a
precise per-individual correction is not meaningful — you cannot correct this ear from a measurement
of somebody else's. The distinction that matters inside that region: **fixing a genuine peak is
legitimate; filling in the pinna dip is not.** A peak is the headphone being bright, a property of
the product. The dip is the ear, a property of the listener, and it is used for localization.

It is a limit of the *measurement*, not of the link, so it is 10 kHz on a wired connection too.

**What this replaces, and why the old number was wrong.** An earlier version of this module clamped
to 16 kHz on Bluetooth and 20 kHz on a wire, on the theory that AAC truncates near 16 kHz. It does
not, at the bitrate he runs. `bench/aac_bandwidth.py` — Apple's own encoder via `afconvert`, 20 s of
stereo white noise, decoded back and compared against the source in third-octave bands:

| band | 128 kbps | 256 kbps |
|------|---------:|---------:|
| 16 kHz | −1.2 | −0.2 |
| 18 kHz | **−7.2** | −0.2 |
| 20 kHz | **−78.5** | −0.2 |

128 kbps truncates between 16 and 18 kHz; 256 kbps — what Apple Music and Bluetooth A2DP negotiate
on a Mac — is flat to 20 kHz. **The measurement was right and the conclusion drawn from it was
wrong.** The codec was never the constraint, so no transport cap was ever the standard, and 16 kHz
was a number invented to fit a story rather than taken from anyone's practice. The audibility
argument that briefly replaced it — "correct only where there is signal and a listener" — was also
ours rather than the field's, and it is gone with it.

**This changes no audio today.** All 27 shipped profiles already stop at 10 kHz: AutoEq's parametric
exports top out at a 10 kHz high shelf, and not one curve reaches past it. The limit is a guard rail
for curves that do not exist yet. What changed is what the code *claims*, not what it does.

**A finding to document rather than act on.** 26 of the 27 profiles carry a ≥3 dB band inside the
7–10.5 kHz pinna region — `beats-studio-pro` has −5.1 dB at 8990 Hz, `hd-650` +5.1 dB at 8800 Hz. Per
the oratory quote above, correcting a peak there is right and filling a dip is wrong. The sign of the
gain is a hint, not a verdict: AutoEq fits the headphone toward a *target*, and the target carries its
own pinna shape, so a positive band at 8800 Hz may be following the target rather than filling that
headphone's dip. Which of the two a given band is doing takes the raw measurement compared against the
target, device by device — nobody has done that here. Those bands stay exactly as AutoEq produced them:
second-guessing the reference implementation device by device is a bigger decision than adopting its
limit, and this module does not make it.

**The low end is not capped, and that is the standard too.** AutoEq fits from 20 Hz, and sub-bass is
where correction is *most* trustworthy — sealed coupling, and little per-ear variation. Bass shelves
are ordinary practice in every preset set, including the Beats curve's own −3.1 dB shelf at 105 Hz.
An earlier draft of this section argued for a low floor on the grounds that little music lives below
30 Hz; that was another invented rule, and it is gone.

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
curve ANC-off. And its 10 kHz band is AutoEq's fit limit, not a codec limit (§5): above it the
optimizer averages rather than fits, because the response up there depends on your own ear.

## 7. What was rejected, and why

- **Vendoring OPRA** — bespoke licence; and its presets mix targets from many measurers, which is
  the one thing that would make our set incomparable with itself.
- **HRTF for the mix** — see §3; it is a monitoring technique, and Apple ships it.
- **A "spatial" reverb** — an effect wearing a stage's clothes.
- **Auto-downloading curves at render time** — a renderer that touches the network mid-render is a
  renderer that fails on a plane. The data is 30 KB; it is vendored.
- **One profile per "Beats"** — the family has four different measured responses; collapsing them
  to one would be a lie about which measurement is in the file.
