You are implementing module 7 of 10 of a Python project at /Users/chriscoon/workspace/dj-set-maker.

AUTHORITATIVE SPEC: read /Users/chriscoon/workspace/dj-set-maker/SPEC-phase1.md section 6.7 and docs/energy.md first.

ALREADY EXISTS (do not modify): djset/{types,errors,config,logging,camelot}.py, djset/store/*, djset/ingest/*, djset/analyze/{base,probe,tempo,chords,key,structure,cues,models,registry}.py.

TASK: the energy analyzer. Two phases, because energy is a library-relative score.

Create exactly this file: djset/analyze/energy.py

1. ENERGY_WEIGHTS: dict[str, float] = {"lufs":0.30, "spectral_flux":0.25, "pulse_clarity":0.20, "onset_density":0.15, "hf_ratio":0.10}

2. def features(y: np.ndarray, sr: int) -> dict[str, float] — the five MEASURED features, exactly:
   - "lufs": pyloudnorm.Meter(sr).integrated_loudness(y)
   - "spectral_flux": STFT with n_fft=2048, hop_length=512, magnitude |X|. For each consecutive frame pair compute mean over bins of max(0, log1p(|X_t|) - log1p(|X_{t-1}|)); then mean over frames.
   - "onset_density": len(librosa.onset.onset_detect(y=y, sr=sr, units="time")) / (len(y)/sr)
   - "pulse_clarity": onset envelope = librosa.onset.onset_strength(y=y, sr=sr, hop_length=512); autocorrelate it; normalise so the max is 1.0; if a beat period is supplied use the max within +/-5% of that lag. Signature must therefore be features(y, sr, beat_period_s: float | None = None).
   - "hf_ratio": from the same STFT, sum(|X|**2 for bins with frequency >= 4000 Hz) / sum(|X|**2 over all bins), averaged over frames.
   All values must be plain python floats. Guard against all-zero input: return 0.0 for the ratio-style features rather than nan or inf.

3. def zscore(x: float, mean: float, stdev: float) -> float : (x - mean) / max(stdev, 1e-6)

4. def energy_from_stats(feats: dict[str, float], stats: dict[str, tuple[int, float, float]]) -> float | None :
   E_raw = sum(ENERGY_WEIGHTS[k] * zscore(feats[k], stats[k][1], stats[k][2]) for k in ENERGY_WEIGHTS)
   return E_raw (unrounded). Return None if any of the five keys is missing from stats.

5. class EnergyAnalyzer(Analyzer): name="energy", version="1.0.0", requires=("tempo",), prefers=(), attrs=("lufs","spectral_flux","pulse_clarity","onset_density","hf_ratio","energy","energy_profile"), params={"weights": ENERGY_WEIGHTS, "min_library": 10, "profile_window_s": 30}
   - availability(): Availability(True) unless pyloudnorm is missing.
   - run(ctx) -> dict[str, Attribute]:
       * y, sr = ctx.load(sr=22050, mono=True); beat_period_s = 60/bpm from ctx.upstream["tempo"] if present.
       * compute the five features; write each as Provenance.MEASURED, source "energy:1.0.0".
       * energy_profile: if ctx.upstream has "structure" with >= 2 sections, compute the five features per section and map to 1..10 by percentile WITHIN THIS TRACK (1 + 9*p, rounded, clamped 1..10); otherwise use consecutive windows of profile_window_s. Write as Provenance.INFERRED, source "energy:1.0.0", value [{"start","end","energy"}].
       * energy: look up library stats via a callback passed on ctx as ctx.library_stats (dict or None). If present and every key exists, write energy = clamp(round(1 + 9*percentile), 1, 10) where percentile is the position of E_raw in the stored distribution — implement as a linear map from E_raw using the stored mean/stdev of E_raw itself (stats key "energy_raw"), i.e. percentile = normal CDF approximation via statistics.NormalDist().cdf, clamped to [0,1]. If stats are absent, do NOT write energy; instead return the features only and put {"code":"energy-insufficient-library","message":"..."} in the returned dict under "__warnings__".

6. def finalize(conn, cfg) -> dict : the library pass, called by the executor after a batch.
   - Collect every track that has all five feature attributes.
   - If fewer than 10 such tracks: return {"n": n, "computed": 0, "reason": "energy-insufficient-library"} and write nothing.
   - Else: compute mean/stdev per feature with statistics.fmean / statistics.stdev, store them via djset.store.queries.set_library_stats (one row per feature name), compute E_raw per track, store its mean/stdev as library_stats "energy_raw", then write each track's "energy" attribute as Provenance.INFERRED, source "energy:1.0.0", value = clamp(round(1 + 9*cdf), 1, 10).
   - Return {"n": n, "computed": k, "reason": None}.

RULES:
- numpy, librosa, pyloudnorm, statistics, math, stdlib, djset imports. No torch.
- Deterministic. No randomness. Plain floats only in output (no numpy scalars — convert with float()).
- Do NOT create other analyzers, the CLI or tests. Do NOT modify existing files.
- Verify by running on the real fixtures: print the five features for tests/fixtures/prog_am_120.wav and tests/fixtures/click128.wav, and confirm all are finite floats. Then run finalize() over a synthetic 12-track library (reuse the same features with small variations) and confirm every energy lands in 1..10 and that two tracks with clearly different LUFS get different energies. Report the actual numbers.
